"""Small server-only wrapper around Razorpay's subscription and payment API."""
from __future__ import annotations

import hashlib
import hmac
from decimal import Decimal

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
    except ImportError as exc:
        raise RazorpayConfigurationError('Razorpay SDK is not installed.') from exc
    return razorpay.Client(auth=(key_id, secret))


def verify_payment_signature(payment_id: str, subscription_id: str, signature: str) -> bool:
    """
    Verify client-returned subscription payment signature.
    Signature = HMAC-SHA256(payment_id + '|' + subscription_id, secret)
    """
    secret = current_app.config.get('RAZORPAY_KEY_SECRET', '')
    if not secret or not payment_id or not subscription_id or not signature:
        return False
    msg = f"{payment_id}|{subscription_id}".encode('utf-8')
    expected = hmac.new(secret.encode('utf-8'), msg, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def create_or_get_plan(name: str, amount_in_inr: float | Decimal, period: str = 'monthly') -> str:
    """
    Create a recurring plan in Razorpay if not existing.
    period: 'monthly' or 'yearly'
    amount_in_inr: plan price in INR
    """
    rzp = client()
    # Razorpay expects period to be 'monthly' or 'yearly'
    norm_period = 'yearly' if 'year' in period.lower() or 'annual' in period.lower() else 'monthly'
    amount_subunits = int(Decimal(str(amount_in_inr)) * 100)

    try:
        resp = rzp.plan.create({
            'period': norm_period,
            'interval': 1,
            'item': {
                'name': f"LABCORE {name}",
                'amount': amount_subunits,
                'currency': 'INR',
                'description': f"LABCORE {name} Subscription",
            }
        })
        return resp.get('id')
    except Exception as e:
        current_app.logger.error(f"Failed to create plan on Razorpay for {name}: {e}")
        raise


def _resolve_total_count(period: str | None = None, total_count: int | None = None) -> int:
    """
    Resolve total_count for Razorpay subscription creation within allowed bounds.
    Razorpay limits:
    - Monthly: maximum total_count is 100 cycles.
    - Yearly/Annual: maximum total_count is 10 cycles (for interval=1).
    - Weekly: maximum total_count is 1040 cycles.
    - Daily: maximum total_count is 7300 cycles.
    """
    norm_period = (period or '').strip().lower()
    if norm_period in {'yearly', 'annual'}:
        max_allowed = 10
        default_val = 10
        configured = int(current_app.config.get('RAZORPAY_SUBSCRIPTION_YEARLY_TOTAL_COUNT', default_val))
    elif norm_period == 'weekly':
        max_allowed = 1040
        default_val = 52
        configured = int(current_app.config.get('RAZORPAY_SUBSCRIPTION_WEEKLY_TOTAL_COUNT', default_val))
    elif norm_period == 'daily':
        max_allowed = 7300
        default_val = 365
        configured = int(current_app.config.get('RAZORPAY_SUBSCRIPTION_DAILY_TOTAL_COUNT', default_val))
    else:  # monthly / default
        max_allowed = 100
        default_val = 60
        configured = int(current_app.config.get('RAZORPAY_SUBSCRIPTION_TOTAL_COUNT', default_val))

    count = total_count if total_count is not None else configured
    if count < 1:
        count = default_val
    if count > max_allowed:
        count = max_allowed
    return count


def create_subscription(
    razorpay_plan_id: str,
    notes: dict[str, str],
    total_count: int | None = None,
    period: str | None = None,
) -> dict:
    resolved_count = _resolve_total_count(period=period, total_count=total_count)
    return client().subscription.create({
        'plan_id': razorpay_plan_id,
        # A long-lived SaaS subscription; plan cycle/interval is defined in
        # Razorpay, not by a browser supplied amount.
        'total_count': resolved_count,
        'customer_notify': 1,
        'notes': notes,
    })


def fetch_subscription(subscription_id: str) -> dict:
    """Fetch remote subscription status from Razorpay."""
    return client().subscription.fetch(subscription_id)


def fetch_payment(payment_id: str) -> dict:
    """Fetch remote payment details from Razorpay."""
    return client().payment.fetch(payment_id)


def update_subscription(subscription_id: str, razorpay_plan_id: str, at_cycle_end: bool) -> dict:
    return client().subscription.update(subscription_id, {
        'plan_id': razorpay_plan_id,
        'schedule_change_at': 'cycle_end' if at_cycle_end else 'now',
    })


def cancel_subscription(subscription_id: str, at_cycle_end: bool = True) -> dict:
    return client().subscription.cancel(subscription_id, {
        'cancel_at_cycle_end': at_cycle_end,
    })
