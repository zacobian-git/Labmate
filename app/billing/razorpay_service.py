"""Server-only wrapper around the Razorpay Plans, Subscriptions, Payments and Refunds APIs.

Only RAZORPAY_KEY_ID ever reaches the browser. Every function here runs with the
key secret on the server.
"""
from __future__ import annotations

import calendar
import hashlib
import hmac

from flask import current_app

from app.billing.pricing import quote


class RazorpayConfigurationError(RuntimeError):
    pass


class GatewayError(RuntimeError):
    """A Razorpay API call failed. The message is safe to log, not to show."""


def is_configured() -> bool:
    return bool(current_app.config.get('RAZORPAY_KEY_ID') and current_app.config.get('RAZORPAY_KEY_SECRET'))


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
    proxy = current_app.config.get('RAZORPAY_PROXY_URL')
    if not proxy:
        return razorpay.Client(auth=(key_id, secret))
    # Razorpay accepts live-key API calls only from allow-listed IPs. Serverless
    # hosts have no fixed outbound IP, so these calls (and only these) can be
    # sent through a static-IP proxy whose IP is allow-listed in Razorpay.
    import requests
    session = requests.Session()
    session.trust_env = False
    session.proxies = {'http': proxy, 'https': proxy}
    return razorpay.Client(session=session, auth=(key_id, secret))


def _call(label: str, fn, *args):
    try:
        return fn(*args)
    except RazorpayConfigurationError:
        raise
    except Exception as exc:                       # SDK raises several error types
        raise GatewayError(f'Razorpay {label} failed: {exc}') from exc


def verify_checkout_signature(payment_id: str, stored_subscription_id: str, signature: str) -> bool:
    """Checkout handler signature for subscriptions.

    Razorpay: hmac_sha256(razorpay_payment_id + "|" + subscription_id, key_secret),
    where subscription_id is the id stored on the server, never the one the
    browser sends back.
    """
    secret = current_app.config.get('RAZORPAY_KEY_SECRET', '')
    if not (secret and payment_id and stored_subscription_id and signature):
        return False
    msg = f'{payment_id}|{stored_subscription_id}'.encode()
    expected = hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


# Backwards-compatible name used by older tests and callers.
verify_payment_signature = verify_checkout_signature


# ── Plans ─────────────────────────────────────────────────────────────────────

def create_plan(plan) -> dict:
    """Create the Razorpay plan for a LABCORE plan. Razorpay plans are immutable."""
    q = quote(plan)
    return _call('plan create', client().plan.create, {
        'period': 'yearly' if plan.is_yearly else 'monthly',
        'interval': 1,
        'item': {
            'name': f'LABCORE {plan.name} ({"annual" if plan.is_yearly else "monthly"})',
            'amount': q.total_paise,
            'currency': 'INR',
            'description': f'{plan.name}: ₹{q.base} + {q.tax_percent}% GST per {q.period[:-2]}',
        },
        'notes': {'labcore_plan_id': str(plan.id), 'labcore_plan_code': plan.code or ''},
    })


def fetch_plan(razorpay_plan_id: str) -> dict:
    return _call('plan fetch', client().plan.fetch, razorpay_plan_id)


# ── Subscriptions ─────────────────────────────────────────────────────────────

_MAX_COUNT = {'monthly': 100, 'yearly': 10}


def _resolve_total_count(period: str | None = None, total_count: int | None = None) -> int:
    """Number of billing cycles, clamped to the limits Razorpay accepts."""
    norm = (period or '').strip().lower()
    if norm in {'yearly', 'annual'}:
        max_allowed, default = 10, int(current_app.config.get('RAZORPAY_SUBSCRIPTION_YEARLY_TOTAL_COUNT', 10))
    elif norm == 'weekly':
        max_allowed, default = 1040, int(current_app.config.get('RAZORPAY_SUBSCRIPTION_WEEKLY_TOTAL_COUNT', 52))
    elif norm == 'daily':
        max_allowed, default = 7300, int(current_app.config.get('RAZORPAY_SUBSCRIPTION_DAILY_TOTAL_COUNT', 365))
    else:
        max_allowed, default = 100, int(current_app.config.get('RAZORPAY_SUBSCRIPTION_TOTAL_COUNT', 60))
    count = total_count if total_count is not None else default
    if count < 1:
        count = default
    return min(count, max_allowed)


def create_subscription(razorpay_plan_id: str, notes: dict[str, str], *, period: str | None = None,
                        total_count: int | None = None, start_at: int | None = None,
                        expire_by: int | None = None) -> dict:
    body = {
        'plan_id': razorpay_plan_id,
        'total_count': _resolve_total_count(period=period, total_count=total_count),
        'customer_notify': 1,
        'notes': notes,
    }
    if start_at:
        body['start_at'] = int(start_at)
    if expire_by:
        body['expire_by'] = int(expire_by)
    return _call('subscription create', client().subscription.create, body)


def fetch_subscription(subscription_id: str) -> dict:
    return _call('subscription fetch', client().subscription.fetch, subscription_id)


def fetch_payment(payment_id: str) -> dict:
    return _call('payment fetch', client().payment.fetch, payment_id)


def update_subscription(subscription_id: str, razorpay_plan_id: str, at_cycle_end: bool) -> dict:
    """Change plan. Razorpay allows this only for card mandates in active/authenticated state."""
    return _call('subscription update', client().subscription.edit, subscription_id, {
        'plan_id': razorpay_plan_id,
        'schedule_change_at': 'cycle_end' if at_cycle_end else 'now',
        'customer_notify': 1,
    })


def cancel_subscription(subscription_id: str, at_cycle_end: bool = True) -> dict:
    return _call('subscription cancel', client().subscription.cancel, subscription_id, {
        'cancel_at_cycle_end': 1 if at_cycle_end else 0,
    })


def refund_payment(payment_id: str, amount_paise: int | None = None, notes: dict | None = None) -> dict:
    body = {'notes': notes or {}}
    if amount_paise:
        body['amount'] = int(amount_paise)
    return _call('refund create', client().payment.refund, payment_id, body)


def unix(dt_or_date) -> int:
    """Unix seconds for a datetime, or for 00:00 UTC of a date."""
    if hasattr(dt_or_date, 'timestamp'):
        return int(dt_or_date.timestamp())
    return calendar.timegm(dt_or_date.timetuple())
