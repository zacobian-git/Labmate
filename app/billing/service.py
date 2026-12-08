"""Customer billing actions: start checkout, change plan, cancel, confirm checkout.

None of these grant access. They create or modify Razorpay subscriptions and
record what was asked for; access changes only when Razorpay reports the
result (see ``lifecycle``). The browser only ever sends a plan id; every
price, plan and organisation is resolved on the server.
"""
from __future__ import annotations

import uuid
from datetime import date, timedelta

from flask import current_app

from app.billing import lifecycle, razorpay_service
from app.billing.access import entitlement, invalidate_cache
from app.billing.pricing import quote
from app.extensions import db
from app.models import Organization, plans, subscription


class BillingError(Exception):
    """A refusal that is safe to show to the user."""

    def __init__(self, message: str, status: int = 400, code: str = 'invalid'):
        super().__init__(message)
        self.message, self.status, self.code = message, status, code


def _checkout_ttl() -> timedelta:
    return timedelta(hours=int(current_app.config.get('BILLING_CHECKOUT_TTL_HOURS', 24)))


def get_plan(plan_id) -> plans:
    try:
        plan = db.session.get(plans, uuid.UUID(str(plan_id)))
    except (TypeError, ValueError):
        plan = None
    if not plan or not plan.is_active or (plan.audience or 'lab') != 'lab':
        raise BillingError('This plan is not available. Refresh the page and choose again.', 404, 'plan_unavailable')
    return plan


def ensure_sellable(plan: plans) -> None:
    """The Razorpay plan must exist and charge exactly the total shown to the customer."""
    if plan.is_free:
        return
    if not razorpay_service.is_configured():
        raise BillingError('Online payments are not set up yet. Please contact support.', 503, 'not_configured')
    if not plan.razorpay_plan_id:
        current_app.logger.error('Plan %s (%s) has no Razorpay plan id; run `flask billing sync-plans`.',
                                 plan.code or plan.name, plan.id)
        raise BillingError('This plan cannot be bought online yet. Please contact support.', 503, 'plan_not_synced')
    if plan.razorpay_amount is None:
        remote = razorpay_service.fetch_plan(plan.razorpay_plan_id)
        plan.razorpay_amount = int((remote.get('item') or {}).get('amount') or 0)
    if plan.razorpay_amount != quote(plan).total_paise:
        current_app.logger.error('Price mismatch for plan %s: Razorpay charges %s paise, LABCORE shows %s',
                                 plan.id, plan.razorpay_amount, quote(plan).total_paise)
        raise BillingError('This plan\'s price is being updated. Please try again later or contact support.',
                           409, 'price_mismatch')


def _lock_org(org_id) -> Organization:
    return db.session.query(Organization).filter_by(id=org_id).with_for_update().one()


def start_checkout(org, plan: plans, user, *, replaces: subscription | None = None,
                   start_on: date | None = None) -> subscription:
    """Create (or reuse) a Razorpay subscription awaiting the customer's payment."""
    if plan.is_free:
        raise BillingError('The free plan does not need a checkout.')
    ensure_sellable(plan)
    _lock_org(org.id)
    now = lifecycle.utcnow()
    reusable = (subscription.query
                .filter(subscription.organization_id == org.id, subscription.plan_id == plan.id,
                        subscription.status == 'created',
                        subscription.replaces_id == (replaces.id if replaces else None))
                .order_by(subscription.created_at.desc()).all())
    for row in reusable:
        if lifecycle.aware(row.checkout_expires_at) and lifecycle.aware(row.checkout_expires_at) > now + timedelta(minutes=10):
            db.session.commit()        # release the lock
            return row                  # a double click or a retry reuses the open checkout

    expires = now + _checkout_ttl()
    start_at = razorpay_service.unix(start_on) if start_on and start_on > date.today() else None
    remote = razorpay_service.create_subscription(
        plan.razorpay_plan_id,
        {'labcore_organization_id': str(org.id), 'labcore_plan_id': str(plan.id), 'labcore_user_id': str(user.id),
         'labcore_plan_code': plan.code or ''},
        period=plan.billing_period, start_at=start_at, expire_by=razorpay_service.unix(expires))
    if not remote.get('id'):
        raise razorpay_service.GatewayError('Razorpay returned no subscription id.')
    today = date.today()
    local = subscription(id=uuid.uuid4(), user_id=user.id, organization_id=org.id, plan_id=plan.id,
                         subscription_id=remote['id'], status=remote.get('status') or 'created',
                         start_date=today, end_date=today, amount=quote(plan).total,
                         razorpay_plan_id=plan.razorpay_plan_id, checkout_expires_at=expires,
                         replaces_id=replaces.id if replaces else None)
    db.session.add(local)
    lifecycle.log_event('checkout.started', sub=local, actor_id=user.id,
                        message=f'{plan.name} ({plan.billing_period}) at ₹{quote(plan).total} per cycle'
                                + (f', starting {start_on:%d %b %Y}' if start_at else ''))
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        try:   # never leave a payable subscription without a local record
            razorpay_service.cancel_subscription(remote['id'], at_cycle_end=False)
        except Exception:
            current_app.logger.exception('Could not cancel orphaned Razorpay subscription %s', remote['id'])
        raise
    return local


def _rank(plan: plans | None):
    return quote(plan).per_month if plan else 0


def change_plan(org, target: plans, user) -> dict:
    """Move the organisation to ``target``. Returns a dict for the JSON response."""
    ent = entitlement(org.id)
    current = ent.subscription if ent and ent.is_paid else None
    current_plan = ent.plan if ent else None

    if current is None:
        if target.is_free:
            raise BillingError('Your organisation is already on the free plan.')
        return {'checkout': start_checkout(org, target, user)}

    if target.id == current.plan_id and not current.cancel_at_period_end:
        raise BillingError('This is already your plan.')
    if current.pending_plan_id == target.id:
        raise BillingError('This change is already scheduled.')

    if target.is_free:
        cancel(org, user)
        current.pending_plan_id = target.id
        db.session.commit()
        return {'message': f'You keep {current_plan.name} until {current.paid_through:%d %b %Y}. '
                           f'After that your organisation moves to the {target.name} plan.'}

    ensure_sellable(target)
    upgrade = _rank(target) > _rank(current_plan)
    can_edit = (current.status == 'active' and not current.cancel_at_period_end
                and (current.payment_method or '').lower() == 'card')
    if can_edit:
        # Razorpay changes card subscriptions in place: an upgrade now (it charges
        # the prorated difference to the card), a downgrade at the cycle end.
        razorpay_service.update_subscription(current.subscription_id, target.razorpay_plan_id, at_cycle_end=not upgrade)
        current.pending_plan_id = target.id
        lifecycle.log_event('plan_change.requested', sub=current, actor_id=user.id,
                            message=f'{current_plan.name} → {target.name} ({"now" if upgrade else "at cycle end"})')
        db.session.commit()
        if upgrade:
            return {'message': f'Upgrade to {target.name} requested. Razorpay charges the prorated difference to '
                               'your card; the new limits apply as soon as Razorpay confirms it.'}
        return {'message': f'Your plan changes to {target.name} on {current.end_date:%d %b %Y}, '
                           'when the current billing period ends.'}

    # UPI and e-mandate subscriptions cannot be edited at Razorpay: start a new
    # subscription that begins when the paid period ends (or now if the current
    # one is failing), and stop the old one once the new one is authorised.
    start_on = None
    if current.status == 'active' and current.paid_through and current.paid_through >= date.today():
        start_on = current.paid_through + timedelta(days=1)
    return {'checkout': start_checkout(org, target, user, replaces=current, start_on=start_on),
            'starts_on': start_on}


def cancel(org, user) -> subscription:
    """Stop renewal at the end of the paid period. Paid access continues until then."""
    ent = entitlement(org.id)
    current = ent.subscription if ent else None
    if not current or current.status not in ('active', 'pending', 'halted', 'authenticated'):
        raise BillingError('There is no paid subscription to cancel.')
    if current.cancel_at_period_end:
        raise BillingError('Cancellation is already scheduled.')
    try:
        razorpay_service.cancel_subscription(current.subscription_id, at_cycle_end=current.status == 'active')
    except razorpay_service.GatewayError:
        razorpay_service.cancel_subscription(current.subscription_id, at_cycle_end=False)
    current.cancel_at_period_end = True
    lifecycle.log_event('subscription.cancel_requested', sub=current, actor_id=user.id,
                        message=f'Renewal stopped; access until {current.paid_through:%d %b %Y}.')
    db.session.commit()
    invalidate_cache()
    return current


def confirm_checkout(org, gateway_subscription_id: str, payment_id: str, signature: str) -> subscription:
    """Handle Checkout's success callback.

    The callback is only a hint to look now rather than wait for the webhook.
    The signature proves the payment belongs to *this server's* subscription,
    and the state that is applied is fetched from Razorpay with the key secret.
    """
    local = subscription.query.filter_by(subscription_id=gateway_subscription_id,
                                         organization_id=org.id).first()
    if not local:
        raise BillingError('This checkout does not belong to your organisation.', 404, 'not_found')
    if not razorpay_service.verify_checkout_signature(payment_id, local.subscription_id, signature):
        lifecycle.log_event('checkout.signature_invalid', sub=local, status='failed',
                            message=f'Rejected checkout callback for payment {payment_id[:40]}')
        db.session.commit()
        raise BillingError('We could not verify this payment. If money was taken, it will be matched '
                           'automatically or refunded; contact support with the payment id.', 400, 'bad_signature')
    lifecycle.log_event('checkout.callback_verified', sub=local, gateway_ref=payment_id)
    effects = sync(local)
    try:
        payment = razorpay_service.fetch_payment(payment_id)
        lifecycle.record_payment(local, payment)
    except razorpay_service.GatewayError:
        current_app.logger.warning('Could not fetch payment %s; the webhook will record it', payment_id)
    db.session.commit()
    from app.billing import effects as side_effects
    side_effects.run(effects)
    invalidate_cache()
    return local


def sync(local: subscription, *, min_interval_seconds: int = 0):
    """Refresh one subscription from Razorpay, at most once per interval. Caller commits."""
    last = lifecycle.aware(local.last_synced_at)
    if last and (lifecycle.utcnow() - last).total_seconds() < min_interval_seconds:
        return lifecycle.Effects()
    try:
        return lifecycle.reconcile_from_gateway(local)
    except razorpay_service.GatewayError:
        current_app.logger.warning('Razorpay fetch failed for %s; waiting for the webhook', local.subscription_id)
        return lifecycle.Effects()
