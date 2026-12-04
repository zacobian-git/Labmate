"""Verified, idempotent Razorpay webhook processing.

Razorpay delivers at least once, may deliver out of order, retries any non-2xx
response for 24 hours, and gives up on a request after 5 seconds. So:

* the signature is checked on the raw body before anything is parsed;
* each event is stored in ``billing_events`` under its ``x-razorpay-event-id``;
  a redelivery of a processed event is acknowledged without being re-applied;
* a processing error rolls back everything and answers 500, so Razorpay retries;
* network side effects run after the commit, outside the request.
"""
from __future__ import annotations

import hashlib
import hmac
import json

from flask import current_app
from sqlalchemy.exc import IntegrityError

from app.billing import effects as side_effects
from app.billing import lifecycle
from app.extensions import db
from app.models import BillingEvent

SUBSCRIPTION_EVENTS = {
    'subscription.authenticated', 'subscription.activated', 'subscription.charged',
    'subscription.completed', 'subscription.updated', 'subscription.pending',
    'subscription.halted', 'subscription.cancelled', 'subscription.paused',
    'subscription.resumed',
}
PAYMENT_EVENTS = {'payment.captured', 'payment.failed', 'payment.authorized'}
REFUND_EVENTS = {'refund.processed', 'refund.created', 'refund.failed'}
SUPPORTED_EVENTS = SUBSCRIPTION_EVENTS | PAYMENT_EVENTS | REFUND_EVENTS


def verify_signature(raw_body: bytes, signature: str | None) -> bool:
    secret = current_app.config.get('RAZORPAY_WEBHOOK_SECRET', '')
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode('utf-8'), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def handle(raw_body: bytes, headers) -> tuple[dict, int]:
    """Verify, record and apply one webhook delivery. Returns (json, http status)."""
    if not verify_signature(raw_body, headers.get('X-Razorpay-Signature')):
        current_app.logger.warning('Rejected Razorpay webhook with an invalid signature')
        return {'error': 'Invalid webhook signature.'}, 400
    try:
        payload = json.loads(raw_body)
    except (TypeError, ValueError):
        return {'error': 'Invalid webhook payload.'}, 400
    if not isinstance(payload, dict):
        return {'error': 'Invalid webhook payload.'}, 400

    event = payload.get('event') or 'unknown'
    event_id = headers.get('X-Razorpay-Event-Id') or 'sha256:' + hashlib.sha256(raw_body).hexdigest()
    event_time = lifecycle.from_unix(payload.get('created_at')) or lifecycle.utcnow()

    record = BillingEvent.query.filter_by(event_id=event_id).first()
    if record and record.status in ('processed', 'ignored'):
        return {'status': 'duplicate'}, 200
    if not record:
        record = BillingEvent(event_id=event_id, source='webhook', event_type=event, payload=payload,
                              event_created_at=event_time, status='received')
        db.session.add(record)

    try:
        result, effects = process_event(event, payload, record=record, event_time=event_time)
        record.status = 'processed' if result == 'processed' else 'ignored'
        record.message = result
        record.processed_at = lifecycle.utcnow()
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        done = BillingEvent.query.filter_by(event_id=event_id).first()
        if done and done.status in ('processed', 'ignored'):
            return {'status': 'duplicate'}, 200            # a concurrent delivery won the race
        current_app.logger.exception('Razorpay webhook %s (%s) hit a constraint', event_id, event)
        _record_failure(event_id, event, payload, event_time, 'Database constraint violated.')
        return {'error': 'Webhook processing failed.'}, 500
    except Exception as exc:
        db.session.rollback()
        current_app.logger.exception('Razorpay webhook %s (%s) failed', event_id, event)
        _record_failure(event_id, event, payload, event_time, type(exc).__name__)
        return {'error': 'Webhook processing failed.'}, 500

    from app.billing.access import invalidate_cache
    invalidate_cache()
    side_effects.run(effects)
    return {'status': result}, 200


def _record_failure(event_id, event, payload, event_time, message) -> None:
    try:
        record = BillingEvent.query.filter_by(event_id=event_id).first() or BillingEvent(
            event_id=event_id, source='webhook', event_type=event, payload=payload, event_created_at=event_time)
        record.status, record.message = 'failed', message
        db.session.add(record)
        db.session.commit()
    except Exception:
        db.session.rollback()


def process_event(event: str, payload: dict, *, record: BillingEvent | None = None,
                  event_time=None) -> tuple[str, lifecycle.Effects]:
    """Apply one verified event inside the caller's transaction."""
    effects = lifecycle.Effects()
    if event not in SUPPORTED_EVENTS:
        return 'ignored', effects
    event_time = event_time or lifecycle.from_unix(payload.get('created_at')) or lifecycle.utcnow()
    body = payload.get('payload') or {}
    sub_entity = (body.get('subscription') or {}).get('entity') or {}
    pay_entity = (body.get('payment') or {}).get('entity') or {}
    refund_entity = (body.get('refund') or {}).get('entity') or {}

    if event in REFUND_EVENTS:
        if record is not None:
            record.gateway_ref = refund_entity.get('id')
        if event != 'refund.processed':
            return 'ignored', effects
        row = lifecycle.apply_refund(refund_entity)
        if row and record is not None:
            record.organization_id, record.subscription_ref = row.organization_id, row.subscription_id
        if row is None:
            from app.vendor import billing as vendor_billing
            row = vendor_billing.apply_refund(refund_entity)
        return ('processed' if row else 'ignored'), effects

    gateway_id = sub_entity.get('id') or pay_entity.get('subscription_id')
    if record is not None:
        record.gateway_ref = gateway_id or pay_entity.get('id')
    if not gateway_id:
        return 'ignored', effects        # a payment not linked to a subscription (not ours)

    local = lifecycle.lock_subscription(gateway_id)
    if not local:
        from app.vendor import billing as vendor_billing
        vendor_row = vendor_billing.lock(gateway_id)
        if not vendor_row and sub_entity and (sub_entity.get('notes') or {}).get('owner') == 'vendor':
            vendor_row = vendor_billing.adopt(sub_entity)
        if vendor_row:
            effects.vendor_notices += vendor_billing.process_event(vendor_row, sub_entity, pay_entity,
                                                                   event, event_time)
            return 'processed', effects
    if not local and sub_entity:
        local = lifecycle.adopt_remote_subscription(sub_entity)
    if not local:
        current_app.logger.warning('Ignoring Razorpay event %s for unknown subscription %s', event, gateway_id)
        return 'untracked', effects
    if record is not None:
        record.organization_id, record.subscription_ref = local.organization_id, local.id

    if sub_entity:
        effects.merge(lifecycle.apply_subscription_entity(local, sub_entity, event_time=event_time, event=event))
    if pay_entity:
        lifecycle.record_payment(local, pay_entity, event)
    return 'processed', effects
