"""Work that must happen after a billing transaction commits.

Network calls (Razorpay cancellations, email) never run inside the database
transaction, and in a webhook they run in a background thread so the response
reaches Razorpay well within its 5-second timeout. Set
``BILLING_ASYNC_SIDE_EFFECTS = False`` to run them inline (tests, CLI).
"""
from __future__ import annotations

import threading

from flask import current_app

from app.extensions import db
from app.models import subscription

_SUBJECTS = {
    'activated': 'Your {plan} plan is active',
    'recovered': 'Payment received: your {plan} plan is active again',
    'change_scheduled': 'Your change to {plan} is confirmed',
    'payment_failed': 'Payment for your {plan} plan failed',
    'halted': 'Action needed: your {plan} plan is past due',
    'cancelled': 'Your {plan} plan has been cancelled',
}

_BODIES = {
    'activated': 'Razorpay confirmed your payment. Your organisation now has the {plan} plan ({period}).',
    'recovered': 'Razorpay collected the overdue payment. Your {plan} plan continues as normal.',
    'change_scheduled': 'Your new {plan} plan is authorised and starts when your current paid period ends.',
    'payment_failed': 'Razorpay could not collect the renewal for your {plan} plan and will retry automatically. '
                      'Your plan stays available while it retries.',
    'halted': 'Razorpay could not collect the renewal for your {plan} plan after several attempts. '
              'Update your payment method from the billing page to keep the plan.',
    'cancelled': 'Your {plan} plan was cancelled. Paid features stay available until the end of the period you paid for.',
}


def run(effects) -> None:
    if not effects or not (effects.notices or effects.remote_cancels or effects.vendor_notices):
        return
    if current_app.config.get('BILLING_ASYNC_SIDE_EFFECTS', True) and not current_app.testing:
        app = current_app._get_current_object()

        def _worker():
            with app.app_context():
                _execute(effects)
        threading.Thread(target=_worker, name='billing-effects', daemon=True).start()
    else:
        _execute(effects)


def _execute(effects) -> None:
    for sub_id in effects.remote_cancels:
        try:
            cancel_remote(sub_id)
        except Exception:                              # retried by `flask billing reconcile`
            current_app.logger.exception('Remote cancel failed for subscription %s', sub_id)
            db.session.rollback()
    for kind, sub_id in effects.notices:
        try:
            _email(kind, sub_id)
        except Exception:
            current_app.logger.exception('Billing email %s failed for %s', kind, sub_id)
    if effects.vendor_notices:
        from app.vendor.billing import send_notices
        send_notices(effects.vendor_notices)


def cancel_remote(sub_id) -> bool:
    """Stop future charges on a retired Razorpay subscription. Idempotent."""
    from app.billing import razorpay_service
    from app.billing.lifecycle import log_event
    local = db.session.get(subscription, sub_id)
    if not local or not local.remote_cancel_pending or local.is_free:
        return False
    if local.cancel_at_period_end:          # already stopped (by the customer or an earlier run)
        local.remote_cancel_pending = False
        db.session.commit()
        return False
    try:
        razorpay_service.cancel_subscription(local.subscription_id, at_cycle_end=True)
    except razorpay_service.GatewayError:
        # No running cycle (created/authenticated) or already ended: cancel now.
        razorpay_service.cancel_subscription(local.subscription_id, at_cycle_end=False)
    local.remote_cancel_pending = False
    local.cancel_at_period_end = True
    log_event('subscription.remote_cancelled', source='system', sub=local,
              message='Future charges on the replaced Razorpay subscription were cancelled.')
    db.session.commit()
    return True


def _email(kind: str, sub_id) -> None:
    from app.services import mailer
    if current_app.testing and not current_app.config.get('BILLING_EMAILS_IN_TESTS'):
        return                      # tests must never reach a real mail provider
    local = db.session.get(subscription, sub_id)
    if not local or kind not in _SUBJECTS or not mailer._mail_configured():
        return
    recipient = local.purchaser.email if local.purchaser else None
    if not recipient:
        return
    plan = local.plan.name if local.plan else 'LabMate'
    period = 'billed annually' if local.plan and local.plan.is_yearly else 'billed monthly'
    body = f'<p>{_BODIES[kind].format(plan=plan, period=period)}</p>'
    if local.paid_through and kind in ('activated', 'recovered', 'cancelled'):
        body += mailer._field('Paid through', local.paid_through.strftime('%d %b %Y'))
    if local.amount:
        body += mailer._field('Amount per cycle', f'₹{local.amount:,.2f}')
    html = mailer._render(_SUBJECTS[kind].format(plan=plan), local.organization.name if local.organization else '', body)
    mailer._send(_SUBJECTS[kind].format(plan=plan), recipient, html)
