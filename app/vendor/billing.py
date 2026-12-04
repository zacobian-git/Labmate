"""Vendor subscription billing (₹100/month, GST inclusive).

Follows the same rules as the lab billing (app/billing/lifecycle.py):
* state changes only from a signed webhook or a server-side fetch from Razorpay;
* events can arrive late, twice or out of order: older events never change the
  status, dates only move forward, payments are de-duplicated by gateway id;
* listing is granted by ``paid_through`` (see services.entitlement), never by the
  status string.
Network side effects (emails) run after the commit.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from flask import current_app

from app.billing import lifecycle as lab_lifecycle
from app.billing import razorpay_service
from app.billing.service import BillingError, ensure_sellable
from app.extensions import db
from app.models import VendorAccount, VendorInvoiceCounter, VendorPayment, VendorSubscription, plans

PLAN_CODE = 'vendor_monthly'
LIVE = ('active', 'pending', 'halted')
TERMINAL = ('cancelled', 'completed', 'replaced', 'expired')
CHECKOUT_REUSE = timedelta(hours=23)
CENT = Decimal('0.01')

STATUS_LABELS = dict(lab_lifecycle.STATUS_LABELS)


def vendor_plan() -> plans | None:
    return plans.query.filter_by(code=PLAN_CODE, audience='vendor', is_active=True).first()


def gst_split(total) -> tuple[Decimal, Decimal, Decimal]:
    """(taxable value, GST, total) for a GST-inclusive amount."""
    rate = Decimal(str(current_app.config.get('VENDOR_PLAN_GST_PERCENT', 18)))
    total = Decimal(str(total)).quantize(CENT, ROUND_HALF_UP)
    taxable = (total * 100 / (100 + rate)).quantize(CENT, ROUND_HALF_UP)
    return taxable, total - taxable, total


# ── Checkout ──────────────────────────────────────────────────────────────────

def _lock_vendor(vendor_id) -> VendorAccount:
    return db.session.query(VendorAccount).filter_by(id=vendor_id).with_for_update().one()


def start_checkout(vendor: VendorAccount, user) -> VendorSubscription:
    if vendor.status in ('suspended', 'rejected') or vendor.deleted_at:
        raise BillingError('This account cannot subscribe right now. Contact support for help.', 403, 'not_allowed')
    plan = vendor_plan()
    if plan is None:
        raise BillingError('The supplier plan is not available yet. Please contact support.', 503, 'plan_missing')
    ensure_sellable(plan)
    _lock_vendor(vendor.id)
    live = VendorSubscription.query.filter(VendorSubscription.vendor_id == vendor.id,
                                           VendorSubscription.status.in_(LIVE)).first()
    start_on = None
    if live:
        if not live.cancel_at_period_end:
            db.session.commit()
            raise BillingError('You already have an active subscription.', 409, 'already_subscribed')
        if live.paid_through and live.paid_through >= date.today():
            start_on = live.paid_through + timedelta(days=1)     # resubscribe after a cancellation
    now = lab_lifecycle.utcnow()
    open_row = (VendorSubscription.query
                .filter(VendorSubscription.vendor_id == vendor.id, VendorSubscription.status == 'created')
                .order_by(VendorSubscription.created_at.desc()).first())
    if open_row and lab_lifecycle.aware(open_row.created_at) and \
            now - lab_lifecycle.aware(open_row.created_at) < CHECKOUT_REUSE:
        db.session.commit()
        return open_row                       # a double click reuses the open checkout
    expires = now + timedelta(hours=24)
    remote = razorpay_service.create_subscription(
        plan.razorpay_plan_id,
        {'owner': 'vendor', 'labcore_vendor_id': str(vendor.id), 'labcore_vendor_user_id': str(user.id),
         'labcore_plan_code': PLAN_CODE},
        period='monthly', total_count=100,
        start_at=razorpay_service.unix(start_on) if start_on else None,
        expire_by=razorpay_service.unix(expires))
    if not remote.get('id'):
        raise razorpay_service.GatewayError('Razorpay returned no subscription id.')
    row = VendorSubscription(id=uuid.uuid4(), vendor_id=vendor.id, plan_id=plan.id, gateway_id=remote['id'],
                             status=remote.get('status') or 'created')
    db.session.add(row)
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        try:
            razorpay_service.cancel_subscription(remote['id'], at_cycle_end=False)
        except Exception:
            current_app.logger.exception('Could not cancel orphaned vendor subscription %s', remote['id'])
        raise
    return row


def confirm_checkout(vendor: VendorAccount, gateway_id: str, payment_id: str, signature: str) -> list:
    row = VendorSubscription.query.filter_by(gateway_id=gateway_id, vendor_id=vendor.id).first()
    if row is None:
        raise BillingError('This checkout does not belong to your account.', 404, 'not_found')
    if not razorpay_service.verify_checkout_signature(payment_id, row.gateway_id, signature):
        raise BillingError('We could not verify this payment. If money was taken it will be matched '
                           'automatically or refunded; contact support with the payment id.', 400, 'bad_signature')
    notices = []
    try:
        entity = razorpay_service.fetch_subscription(row.gateway_id)
        notices += apply_entity(row, entity, event_time=lab_lifecycle.utcnow(), event='api.fetch')
        payment = razorpay_service.fetch_payment(payment_id)
        record_payment(row, payment)
    except razorpay_service.GatewayError:
        current_app.logger.warning('Vendor checkout fetch failed for %s; waiting for the webhook', row.gateway_id)
    db.session.commit()
    return notices


def cancel(vendor: VendorAccount) -> VendorSubscription:
    row = VendorSubscription.query.filter(VendorSubscription.vendor_id == vendor.id,
                                          VendorSubscription.status.in_(LIVE + ('authenticated',))).first()
    if row is None:
        raise BillingError('There is no subscription to cancel.')
    if row.cancel_at_period_end:
        raise BillingError('Cancellation is already scheduled.')
    try:
        razorpay_service.cancel_subscription(row.gateway_id, at_cycle_end=row.status == 'active')
    except razorpay_service.GatewayError:
        razorpay_service.cancel_subscription(row.gateway_id, at_cycle_end=False)
    row.cancel_at_period_end = True
    db.session.commit()
    return row


# ── Applying gateway state ────────────────────────────────────────────────────

def lock(gateway_id: str) -> VendorSubscription | None:
    return VendorSubscription.query.filter_by(gateway_id=gateway_id).with_for_update().first()


def adopt(entity: dict) -> VendorSubscription | None:
    """Local row for a verified Razorpay subscription this server created but never stored."""
    notes = entity.get('notes') or {}
    if notes.get('owner') != 'vendor' or not entity.get('id'):
        return None
    try:
        vendor = db.session.get(VendorAccount, uuid.UUID(str(notes['labcore_vendor_id'])))
    except (KeyError, TypeError, ValueError):
        return None
    plan = lab_lifecycle.plan_for_gateway_id(entity.get('plan_id'))
    if vendor is None or plan is None or plan.audience != 'vendor':
        current_app.logger.warning('Vendor subscription %s failed ownership validation', entity.get('id'))
        return None
    row = VendorSubscription(id=uuid.uuid4(), vendor_id=vendor.id, plan_id=plan.id,
                             gateway_id=entity['id'], status='created')
    db.session.add(row)
    db.session.flush()
    return row


def apply_entity(row: VendorSubscription, entity: dict, *, event_time: datetime, event: str | None = None) -> list:
    """Apply a verified Razorpay subscription entity. Returns (notice, vendor_id) pairs to send."""
    notices = []
    event_time = lab_lifecycle.aware(event_time) or lab_lifecycle.utcnow()
    last = lab_lifecycle.aware(row.last_event_at)
    stale = last is not None and event_time < last
    if entity.get('payment_method'):
        row.payment_method = entity['payment_method']
    start, end = lab_lifecycle._date(entity.get('current_start')), lab_lifecycle._date(entity.get('current_end'))
    if start and end and end >= start and (row.current_end is None or end >= row.current_end):
        row.current_start, row.current_end = start, end
    paid_count = entity.get('paid_count')
    if isinstance(paid_count, int) and paid_count > (row.paid_count or 0):
        row.paid_count = paid_count
        if end and (row.paid_through is None or end > row.paid_through):
            row.paid_through = end
    if stale:
        return notices
    row.last_event_at = event_time
    status = entity.get('status') or lab_lifecycle.EVENT_STATUS.get(event or '')
    if status not in lab_lifecycle.GATEWAY_STATES or row.status in TERMINAL or status == row.status:
        return notices
    old = row.status
    if status == 'active':
        for other in VendorSubscription.query.filter(VendorSubscription.vendor_id == row.vendor_id,
                                                     VendorSubscription.id != row.id,
                                                     VendorSubscription.status.in_(LIVE)).all():
            other.status = 'replaced'
            other.ended_at = lab_lifecycle.utcnow()
        db.session.flush()                      # the one-live index must see these first
        if old in ('created', 'authenticated') and row.activated_at is None:
            notices.append(('activated', row.vendor_id))
        row.activated_at = row.activated_at or event_time
        row.failure_reason = None
    elif status == 'pending':
        notices.append(('failed', row.vendor_id))
    elif status == 'halted':
        notices.append(('halted', row.vendor_id))
    elif status in ('cancelled', 'completed', 'expired'):
        row.ended_at = lab_lifecycle.from_unix(entity.get('ended_at')) or event_time
        if status == 'cancelled':
            notices.append(('cancelled', row.vendor_id))
    row.status = status
    return notices


_PAYMENT_STATUS = {'captured': 'captured', 'authorized': 'authorized', 'failed': 'failed', 'refunded': 'refunded'}
_RANK = {'failed': 0, 'authorized': 1, 'captured': 2, 'partially_refunded': 3, 'refunded': 4}


def financial_year(day: date) -> str:
    start = day.year if day.month >= 4 else day.year - 1
    return f'{start}-{str(start + 1)[-2:]}'


def next_invoice_number(day: date) -> str:
    """Gap-free per financial year: LCV/2026-27/000123. Locks the counter row."""
    fy = financial_year(day)
    counter = (db.session.query(VendorInvoiceCounter).filter_by(financial_year=fy)
               .with_for_update().first())
    if counter is None:
        counter = VendorInvoiceCounter(financial_year=fy, last_number=0)
        db.session.add(counter)
        db.session.flush()
    counter.last_number += 1
    prefix = current_app.config.get('VENDOR_INVOICE_PREFIX', 'LCV')
    return f'{prefix}/{fy}/{counter.last_number:06d}'


def record_payment(row: VendorSubscription, entity: dict, event: str | None = None) -> VendorPayment | None:
    pid = entity.get('id')
    status = _PAYMENT_STATUS.get(entity.get('status') or '', 'failed' if event == 'payment.failed' else None)
    if not pid or not status:
        return None
    refunded = Decimal(entity.get('amount_refunded') or 0) / 100
    pay = VendorPayment.query.filter_by(gateway_payment_id=pid).with_for_update().first()
    created = lab_lifecycle.from_unix(entity.get('created_at')) or lab_lifecycle.utcnow()
    if pay is None:
        pay = VendorPayment(id=uuid.uuid4(), vendor_id=row.vendor_id, subscription_id=row.id,
                            gateway_payment_id=pid, razorpay_invoice_id=entity.get('invoice_id'),
                            amount=Decimal(entity.get('amount') or 0) / 100, amount_refunded=refunded,
                            currency=entity.get('currency') or 'INR', status=status,
                            method=entity.get('method'),
                            failure_reason=entity.get('error_description') if status == 'failed' else None)
        db.session.add(pay)
    elif pay.subscription_id != row.id:
        current_app.logger.warning('Vendor payment %s belongs to another subscription', pid)
        return pay
    elif _RANK.get(status, 0) > _RANK.get(pay.status, 0):
        pay.status = status
    pay.amount_refunded = max(Decimal(pay.amount_refunded or 0), refunded)
    if pay.status == 'captured' and not pay.invoice_number:
        pay.paid_at = pay.paid_at or created
        pay.period_start, pay.period_end = row.current_start, row.current_end
        pay.invoice_number = next_invoice_number(lab_lifecycle.aware(pay.paid_at).date())
    if entity.get('method') and not row.payment_method:
        row.payment_method = entity['method']
    return pay


def apply_refund(entity: dict) -> VendorPayment | None:
    pay = VendorPayment.query.filter_by(gateway_payment_id=entity.get('payment_id')).with_for_update().first()
    if pay is None:
        return None
    amount = Decimal(entity.get('amount') or 0) / 100
    pay.amount_refunded = min(Decimal(pay.amount), Decimal(pay.amount_refunded or 0) + amount)
    pay.status = 'refunded' if pay.amount_refunded >= Decimal(pay.amount) else 'partially_refunded'
    return pay


def process_event(row: VendorSubscription, sub_entity: dict, pay_entity: dict, event: str, event_time) -> list:
    """Webhook entry point (called from app.billing.webhook inside its transaction)."""
    notices = []
    if sub_entity:
        notices += apply_entity(row, sub_entity, event_time=event_time, event=event)
    if pay_entity:
        pay = record_payment(row, pay_entity, event)
        if pay is not None and event == 'payment.captured' and pay.status == 'captured':
            notices.append(('charged', row.vendor_id, str(pay.amount)))
    return notices


def send_notices(notices) -> None:
    """After the commit: email each notice. Failures are logged, never raised."""
    from app.vendor.mail import send_billing_notice
    for notice in notices:
        kind, vendor_id = notice[0], notice[1]
        try:
            vendor = db.session.get(VendorAccount, vendor_id)
            if vendor:
                extra = {'amount': notice[2]} if kind == 'charged' and len(notice) > 2 else {}
                send_billing_notice(vendor, kind, **extra)
        except Exception:
            current_app.logger.exception('Vendor billing notice %s failed', kind)


# ── Daily sweep ───────────────────────────────────────────────────────────────

def sweep(today: date | None = None) -> dict:
    """Renewal reminders, lapse notices, request expiry, legacy verification deadline."""
    from app.vendor import services
    from app.vendor.mail import send_billing_notice, send_vendor_status
    today = today or date.today()
    counts = {'reminders': 0, 'lapsed': 0, 'expired_requests': 0, 'legacy_rejected': 0}
    outbox = []

    soon = today + timedelta(days=3)
    for row in VendorSubscription.query.filter(VendorSubscription.status == 'active',
                                               VendorSubscription.cancel_at_period_end.is_(False),
                                               VendorSubscription.current_end == soon).all():
        if row.renewal_reminded_for != row.current_end:
            row.renewal_reminded_for = row.current_end
            outbox.append((row.vendor, 'renewal', {'date': row.current_end.strftime('%d %b %Y')}))
            counts['reminders'] += 1

    for vendor in VendorAccount.query.filter(VendorAccount.status == 'verified',
                                             VendorAccount.deleted_at.is_(None)).all():
        ent = services.entitlement(vendor, today)
        if ent.state == 'lapsed' and vendor.lapse_notified_for != ent.paid_through:
            vendor.lapse_notified_for = ent.paid_through
            outbox.append((vendor, 'lapsed', {}))
            counts['lapsed'] += 1

    counts['expired_requests'] = services.expire_stale_requests()

    rejected = []
    now = services.utcnow()
    for vendor in VendorAccount.query.filter(VendorAccount.legacy.is_(True), VendorAccount.status == 'pending',
                                             VendorAccount.verification_due_at.isnot(None)).all():
        if services.aware(vendor.verification_due_at) < now:
            vendor.status = 'rejected'
            vendor.status_reason = 'Business ID was not submitted for verification within 30 days.'
            rejected.append(vendor)
    counts['legacy_rejected'] = len(rejected)
    db.session.commit()

    for vendor, kind, extra in outbox:
        try:
            send_billing_notice(vendor, kind, **extra)
        except Exception:
            current_app.logger.exception('Vendor sweep notice failed')
    for vendor in rejected:
        try:
            send_vendor_status(vendor, 'rejected', vendor.status_reason)
        except Exception:
            current_app.logger.exception('Vendor sweep status email failed')
    return counts
