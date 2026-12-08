"""Subscription state machine.

Every change to a subscription's status, plan, dates or payments goes through
this module, and only with state that came from Razorpay: a signed webhook or a
server-to-server API fetch made with the key secret. Browser callbacks never
reach these functions with data of their own.

Rules
-----
* Events can arrive late, twice, or out of order. A status from an event older
  than the newest one already applied is ignored; billing dates only move
  forward; payments are de-duplicated by gateway payment id.
* Paid access is granted by ``paid_through`` (the end of the last cycle Razorpay
  reports as paid), not by the status string. See ``access.entitlement``.
* Activating a subscription retires every other live subscription of the same
  organisation in the same transaction, so an organisation never has two
  charging subscriptions. Remote cancellation of a retired paid subscription is
  flagged (``remote_cancel_pending``) and carried out after the commit.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal

from flask import current_app

from app.billing.pricing import quote
from app.extensions import db
from app.models import (SUBSCRIPTION_LIVE_STATES, SUBSCRIPTION_TERMINAL_STATES, BillingEvent, Membership,
                        Organization, plans, payments, subscription)

GATEWAY_STATES = {'created', 'authenticated', 'active', 'pending', 'halted', 'paused',
                  'cancelled', 'completed', 'expired'}

# Status implied by an event whose payload omits the subscription status.
EVENT_STATUS = {
    'subscription.authenticated': 'authenticated', 'subscription.activated': 'active',
    'subscription.charged': 'active', 'subscription.pending': 'pending',
    'subscription.halted': 'halted', 'subscription.paused': 'paused',
    'subscription.resumed': 'active', 'subscription.cancelled': 'cancelled',
    'subscription.completed': 'completed',
}

STATUS_LABELS = {
    'created': 'Awaiting payment', 'authenticated': 'Authorised, not started', 'active': 'Active',
    'pending': 'Payment failed, retrying', 'halted': 'Past due', 'paused': 'Paused',
    'cancelled': 'Cancelled', 'completed': 'Completed', 'expired': 'Checkout expired',
    'replaced': 'Replaced by a newer plan',
}


@dataclass
class Effects:
    """Work to do after the transaction commits (network calls, email)."""
    notices: list[tuple[str, uuid.UUID]] = field(default_factory=list)
    remote_cancels: list[uuid.UUID] = field(default_factory=list)
    vendor_notices: list[tuple] = field(default_factory=list)

    def merge(self, other: 'Effects') -> 'Effects':
        self.notices += other.notices
        self.remote_cancels += other.remote_cancels
        self.vendor_notices += other.vendor_notices
        return self


# ── Time helpers ──────────────────────────────────────────────────────────────

def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def aware(dt: datetime | None) -> datetime | None:
    """SQLite returns naive datetimes; treat them as UTC."""
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def from_unix(value) -> datetime | None:
    if value in (None, '', 0):
        return None
    try:
        return datetime.fromtimestamp(int(value), tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        current_app.logger.warning('Ignoring invalid Razorpay timestamp: %r', value)
        return None


def _date(value) -> date | None:
    dt = from_unix(value)
    return dt.date() if dt else None


# ── Audit log ─────────────────────────────────────────────────────────────────

def log_event(event_type: str, *, source: str = 'user', org_id=None, sub: subscription | None = None,
              gateway_ref: str | None = None, actor_id=None, message: str | None = None,
              payload: dict | None = None, status: str = 'processed') -> BillingEvent:
    ev = BillingEvent(
        event_id=f'{source}:{uuid.uuid4().hex}', source=source, event_type=event_type, status=status,
        organization_id=org_id or (sub.organization_id if sub else None),
        subscription=sub,
        gateway_ref=gateway_ref or (sub.subscription_id if sub else None),
        actor_id=actor_id, message=message, payload=payload, processed_at=utcnow())
    db.session.add(ev)
    return ev


# ── Lookups ───────────────────────────────────────────────────────────────────

def lock_subscription(gateway_id: str) -> subscription | None:
    return (subscription.query.filter_by(subscription_id=gateway_id)
            .with_for_update().first())


def plan_for_gateway_id(razorpay_plan_id: str | None) -> plans | None:
    if not razorpay_plan_id:
        return None
    return plans.query.filter_by(razorpay_plan_id=razorpay_plan_id).first()


def adopt_remote_subscription(entity: dict) -> subscription | None:
    """Create the local row for a Razorpay subscription this server started but never stored.

    Happens if the local insert failed after Razorpay accepted the subscription.
    Ownership comes from the notes written by the server at creation, and the
    plan from Razorpay's own ``plan_id`` (not from the notes), so the row can
    only ever describe what Razorpay is actually charging.
    """
    if not entity.get('id'):
        return None
    notes = entity.get('notes') or {}
    try:
        org_id = uuid.UUID(str(notes.get('labcore_organization_id') or notes['labmate_organization_id']))
        user_id = uuid.UUID(str(notes.get('labcore_user_id') or notes['labmate_user_id']))
    except (KeyError, TypeError, ValueError):
        return None
    plan = plan_for_gateway_id(entity.get('plan_id'))
    member = Membership.query.filter_by(user_id=user_id, organization_id=org_id).first()
    if not plan or getattr(plan, 'audience', 'lab') != 'lab' or not member or not db.session.get(Organization, org_id):
        current_app.logger.warning('Razorpay subscription %s failed ownership validation', entity['id'])
        return None
    today = utcnow().date()
    local = subscription(id=uuid.uuid4(), user_id=user_id, organization_id=org_id, plan_id=plan.id,
                         subscription_id=entity['id'], status='created', start_date=today, end_date=today,
                         amount=quote(plan).total, razorpay_plan_id=plan.razorpay_plan_id)
    db.session.add(local)
    db.session.flush()
    log_event('subscription.adopted', source='system', sub=local,
              message='Created the local record from a verified Razorpay subscription.')
    return local


# ── Applying gateway state ────────────────────────────────────────────────────

def _retire_other_live(local: subscription, effects: Effects) -> None:
    """Retire the organisation's other live subscriptions before ``local`` goes live."""
    others = (subscription.query
              .filter(subscription.organization_id == local.organization_id,
                      subscription.id != local.id,
                      subscription.status.in_(SUBSCRIPTION_LIVE_STATES + ('authenticated', 'paused')))
              .with_for_update().all())
    for other in others:
        other.status = 'replaced'
        other.ended_at = utcnow()
        if not other.is_free:
            other.remote_cancel_pending = True
            effects.remote_cancels.append(other.id)
        log_event('subscription.replaced', source='system', sub=other,
                  message=f'Replaced by {local.subscription_id}.')
    db.session.flush()       # the one-live-subscription index must see these first


def apply_subscription_entity(local: subscription, entity: dict, *, event_time: datetime,
                              event: str | None = None) -> Effects:
    """Apply a verified Razorpay subscription entity to the local row."""
    effects = Effects()
    event_time = aware(event_time) or utcnow()
    last = aware(local.last_event_at)
    stale = last is not None and event_time < last

    # Facts that are true whenever they are reported, so order does not matter.
    if entity.get('customer_id'):
        local.razorpay_customer_id = entity['customer_id']
    if entity.get('payment_method'):
        local.payment_method = entity['payment_method']

    start, end = _date(entity.get('current_start')), _date(entity.get('current_end'))
    if start and end and end >= start and (local.end_date is None or end >= local.end_date):
        local.start_date, local.end_date = start, end

    paid_count = entity.get('paid_count')
    if isinstance(paid_count, int) and paid_count > (local.paid_count or 0):
        local.paid_count = paid_count
        if end and (local.paid_through is None or end > local.paid_through):
            local.paid_through = end

    if stale:
        return effects                 # an older event must not change status, plan or schedule
    local.last_event_at = event_time

    if entity.get('charge_at') is not None:
        local.next_billing_date = _date(entity.get('charge_at'))

    plan = plan_for_gateway_id(entity.get('plan_id'))
    if plan and plan.id != local.plan_id:
        log_event('subscription.plan_changed', source='system', sub=local,
                  message=f'Plan changed to {plan.name} ({plan.billing_period}).')
        local.plan_id = plan.id
        local.amount = quote(plan).total
        local.razorpay_plan_id = plan.razorpay_plan_id
    if plan and local.pending_plan_id == plan.id:
        local.pending_plan_id = None

    status = entity.get('status') or EVENT_STATUS.get(event or '')
    if status not in GATEWAY_STATES or local.status in SUBSCRIPTION_TERMINAL_STATES:
        return effects
    old = local.status
    if status == old:
        return effects

    if status == 'active':
        _retire_other_live(local, effects)
        if local.replaces_id is None and old in ('created', 'authenticated') and local.activated_at is None:
            effects.notices.append(('activated', local.id))
        elif old in ('pending', 'halted'):
            effects.notices.append(('recovered', local.id))
        local.activated_at = local.activated_at or event_time
        local.failure_reason = None
    elif status == 'authenticated' and local.replaces_id:
        # The replacement is authorised: stop the old subscription renewing.
        # It keeps its paid period; the new one starts when that ends.
        old_sub = db.session.get(subscription, local.replaces_id)
        if old_sub and not old_sub.is_free and not old_sub.cancel_at_period_end                 and old_sub.status not in SUBSCRIPTION_TERMINAL_STATES:
            old_sub.remote_cancel_pending = True
            effects.remote_cancels.append(old_sub.id)
        effects.notices.append(('change_scheduled', local.id))
    elif status == 'pending':
        effects.notices.append(('payment_failed', local.id))
    elif status == 'halted':
        effects.notices.append(('halted', local.id))
    elif status in ('cancelled', 'completed', 'expired'):
        local.ended_at = from_unix(entity.get('ended_at')) or event_time
        if status == 'cancelled':
            local.cancelled_at = local.ended_at.date()
            effects.notices.append(('cancelled', local.id))

    local.status = status
    log_event(f'subscription.status.{status}', source='system', sub=local,
              message=f'{STATUS_LABELS.get(old, old)} → {STATUS_LABELS.get(status, status)}'
                      + (' (from webhook)' if event and event.startswith('subscription.') else ''))
    return effects


_PAYMENT_STATUS = {'captured': 'captured', 'authorized': 'authorized', 'failed': 'failed',
                   'refunded': 'refunded', 'created': 'authorized'}
_PAYMENT_RANK = {'failed': 0, 'authorized': 1, 'captured': 2, 'success': 2, 'partially_refunded': 3, 'refunded': 4}


def record_payment(local: subscription, entity: dict, event: str | None = None) -> payments | None:
    """Store or update one gateway payment. Idempotent on the payment id."""
    payment_id = entity.get('id')
    if not payment_id:
        return None
    status = _PAYMENT_STATUS.get(entity.get('status') or '', 'failed' if event == 'payment.failed' else None)
    if not status:
        return None
    refunded = Decimal(entity.get('amount_refunded') or 0) / 100
    row = payments.query.filter_by(payment_id=payment_id).with_for_update().first()
    if row:
        if row.subscription_id != local.id:
            current_app.logger.warning('Payment %s already belongs to another subscription', payment_id)
            return row
        if _PAYMENT_RANK.get(status, 0) > _PAYMENT_RANK.get(row.status, 0):
            row.status = status
        row.amount_refunded = max(Decimal(row.amount_refunded or 0), refunded)
        return row
    created = from_unix(entity.get('created_at')) or utcnow()
    row = payments(
        id=uuid.uuid4(), user_id=local.user_id, organization_id=local.organization_id,
        subscription_id=local.id, payment_id=payment_id,
        razorpay_invoice_id=entity.get('invoice_id'), razorpay_order_id=entity.get('order_id'),
        amount=Decimal(entity.get('amount') or 0) / 100, amount_refunded=refunded,
        currency=entity.get('currency') or 'INR', status=status,
        payment_method=entity.get('method') or 'unknown',
        failure_reason=entity.get('error_description') if status == 'failed' else None,
        payment_date=created.date(), paid_at=created if status == 'captured' else None)
    db.session.add(row)
    if entity.get('method') and not local.payment_method:
        local.payment_method = entity['method']
    return row


def apply_refund(entity: dict) -> payments | None:
    """Apply a processed refund to its payment. Called once per refund event id."""
    row = payments.query.filter_by(payment_id=entity.get('payment_id')).with_for_update().first()
    if not row:
        return None
    amount = Decimal(entity.get('amount') or 0) / 100
    row.amount_refunded = min(Decimal(row.amount or 0), Decimal(row.amount_refunded or 0) + amount)
    row.status = 'refunded' if row.amount_refunded >= Decimal(row.amount or 0) else 'partially_refunded'
    log_event('payment.refunded', source='system', sub=row.subscription, gateway_ref=entity.get('id'),
              message=f'Refund of ₹{amount} on {row.payment_id} processed.')
    return row


# ── Server-to-server verification ─────────────────────────────────────────────

def reconcile_from_gateway(local: subscription) -> Effects:
    """Fetch the subscription from Razorpay with the key secret and apply it."""
    from app.billing import razorpay_service
    entity = razorpay_service.fetch_subscription(local.subscription_id)
    now = utcnow()
    effects = apply_subscription_entity(local, entity, event_time=now, event='api.fetch')
    local.last_synced_at = now
    return effects
