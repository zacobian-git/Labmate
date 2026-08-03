"""Small server-only wrapper around Razorpay's subscription API."""
from __future__ import annotations

from flask import current_app


class RazorpayConfigurationError(RuntimeError):
    pass


def client():
    """Build a Razorpay client only when private credentials are configured."""
    key_id = current_app.config.get('RAZORPAY_KEY_ID')
    secret = current_app.config.get('RAZORPAY_KEY_SECRET')
    if not key_id or not secret:
        raise RazorpayConfigurationError('Razorpay is not configured.')
    try:
        import razorpay
    except ImportError as exc:  # clear deployment error, no secret disclosure
        raise RazorpayConfigurationError('Razorpay SDK is not installed.') from exc
    return razorpay.Client(auth=(key_id, secret))


def create_subscription(razorpay_plan_id: str, notes: dict[str, str]) -> dict:
    return client().subscription.create({
        'plan_id': razorpay_plan_id,
        # A long-lived SaaS subscription; plan cycle/interval is defined in
        # Razorpay, not by a browser supplied amount.
        'total_count': int(current_app.config.get('RAZORPAY_SUBSCRIPTION_TOTAL_COUNT', 120)),
        'customer_notify': 1,
        'notes': notes,
    })


def update_subscription(subscription_id: str, razorpay_plan_id: str, at_cycle_end: bool) -> dict:
    return client().subscription.update(subscription_id, {
        'plan_id': razorpay_plan_id,
        'schedule_change_at': 'cycle_end' if at_cycle_end else 'now',
    })


def cancel_subscription(subscription_id: str, at_cycle_end: bool = True) -> dict:
    return client().subscription.cancel(subscription_id, {
        'cancel_at_cycle_end': at_cycle_end,
    })
