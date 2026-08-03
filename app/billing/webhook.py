"""Verified, idempotent Razorpay webhook processing."""
from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal

from flask import current_app
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models import Membership, Profile, payments, plans, subscription

# These are the subscription webhook event names documented by Razorpay, plus
# payment events that may accompany an attempted subscription charge.
SUPPORTED_EVENTS = {
    'subscription.authenticated', 'subscription.activated', 'subscription.charged',
    'subscription.completed', 'subscription.updated', 'subscription.pending',
    'subscription.halted', 'subscription.cancelled', 'subscription.paused',
    'subscription.resumed', 'payment.captured', 'payment.failed',
}


def verify_signature(raw_body: bytes, signature: str | None) -> bool:
    secret = current_app.config.get('RAZORPAY_WEBHOOK_SECRET', '')
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode('utf-8'), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def process_event(event: str, payload: dict) -> str:
    """Apply one verified event. Repeating it produces no extra payment rows."""
    if event not in SUPPORTED_EVENTS:
        return 'ignored'
    body = payload.get('payload') or {}
    sub_entity = (body.get('subscription') or {}).get('entity') or {}
    payment_entity = (body.get('payment') or {}).get('entity') or {}
    gateway_subscription_id = sub_entity.get('id') or payment_entity.get('subscription_id')
    if not gateway_subscription_id:
        return 'ignored'

    local = subscription.query.filter_by(subscription_id=gateway_subscription_id).with_for_update().first()
    if not local:
        local = _create_activated_subscription(event, sub_entity)
        if not local:
            current_app.logger.warning('Ignoring Razorpay event for untracked subscription %s', gateway_subscription_id)
            return 'untracked'

    _update_subscription(local, sub_entity, event)
    _activate_pending_free_plan(local)
    _retire_replaced_free_plan(local)
    _record_payment(local, payment_entity, event)
    db.session.commit()
    return 'processed'


def _create_activated_subscription(event: str, entity: dict) -> subscription | None:
    """Persist a paid plan only after Razorpay's signed activation callback."""
    if event != 'subscription.activated' or not entity.get('id'):
        return None
    notes = entity.get('notes') or {}
    try:
        organization_id = uuid.UUID(str(notes['labmate_organization_id']))
        plan_id = uuid.UUID(str(notes['labmate_plan_id']))
        user_id = uuid.UUID(str(notes['labmate_user_id']))
    except (KeyError, TypeError, ValueError):
        current_app.logger.warning('Activated Razorpay subscription %s has invalid LabMate notes', entity['id'])
        return None

    plan = db.session.get(plans, plan_id)
    member = Membership.query.filter_by(user_id=user_id, organization_id=organization_id).first()
    if (not plan or not plan.is_active or plan.razorpay_plan_id != entity.get('plan_id')
            or not db.session.get(Profile, user_id) or not member):
        current_app.logger.warning('Activated Razorpay subscription %s failed LabMate ownership validation', entity['id'])
        return None

    local = subscription(
        user_id=user_id, organization_id=organization_id, plan_id=plan.id,
        subscription_id=entity['id'], status='active',
        start_date=_date(entity.get('current_start')) or datetime.now(timezone.utc).date(),
        end_date=_date(entity.get('current_end')) or _date(entity.get('end_at')) or datetime.max.date(),
        next_billing_date=_date(entity.get('charge_at')),
    )
    db.session.add(local)
    return local


def _update_subscription(local: subscription, entity: dict, event: str) -> None:
    status = entity.get('status')
    # Some event payloads omit status. For those, use their exact lifecycle
    # state rather than allowing frontend input to decide access.
    fallback = {
        'subscription.authenticated': 'authenticated', 'subscription.activated': 'active',
        'subscription.pending': 'pending', 'subscription.halted': 'halted',
        'subscription.paused': 'paused', 'subscription.resumed': 'active',
        'subscription.cancelled': 'cancelled', 'subscription.completed': 'completed',
    }
    if status or event in fallback:
        local.status = status or fallback[event]

    plan_id = entity.get('plan_id')
    if plan_id:
        plan = plans.query.filter_by(razorpay_plan_id=plan_id).first()
        if plan:
            local.plan_id = plan.id
            if local.pending_plan_id == plan.id:
                local.pending_plan_id = None
    for source, target in (('current_start', 'start_date'), ('current_end', 'end_date'),
                           ('charge_at', 'next_billing_date'), ('ended_at', 'cancelled_at')):
        if entity.get(source):
            setattr(local, target, _date(entity[source]))


def _record_payment(local: subscription, entity: dict, event: str) -> None:
    payment_id = entity.get('id')
    if not payment_id or payments.query.filter_by(payment_id=payment_id).first():
        return
    # Amounts supplied by Razorpay are integer subunits; convert only on the
    # backend before storing in the existing decimal payment column.
    amount = Decimal(entity.get('amount') or 0) / Decimal(100)
    status = entity.get('status') or ('failed' if event == 'payment.failed' else 'success')
    payments_row = payments(
        user_id=local.user_id, subscription_id=local.id, payment_id=payment_id,
        amount=amount, currency=entity.get('currency') or 'INR', status=status,
        payment_method=entity.get('method') or 'unknown',
        payment_date=_date(entity.get('created_at')) or datetime.now(timezone.utc).date(),
    )
    db.session.add(payments_row)


def _activate_pending_free_plan(local: subscription) -> None:
    """Finish a paid-to-free change when Razorpay ends the paid cycle."""
    pending = local.pending_plan
    if (local.status not in {'cancelled', 'completed'} or not pending
            or Decimal(pending.price or 0) != 0):
        return
    # Clearing the pending plan in the same transaction makes repeated gateway
    # events idempotent and preserves the prior paid subscription as history.
    local.pending_plan_id = None
    db.session.add(subscription(
        user_id=local.user_id, organization_id=local.organization_id,
        plan_id=pending.id, subscription_id=f'free_{uuid.uuid4().hex}',
        status='active', start_date=local.end_date or datetime.now(timezone.utc).date(),
        end_date=datetime.max.date(), next_billing_date=None,
    ))


def _retire_replaced_free_plan(local: subscription) -> None:
    """Keep free access during paid checkout, then retire it on activation."""
    if local.status != 'active' or local.subscription_id.startswith('free_'):
        return
    (subscription.query
     .filter(subscription.organization_id == local.organization_id,
             subscription.id != local.id,
             subscription.status == 'active',
             subscription.subscription_id.like('free_%'))
     .update({'status': 'replaced'}, synchronize_session=False))


def _date(timestamp):
    if not timestamp:
        return None
    try:
        return datetime.fromtimestamp(int(timestamp), tz=timezone.utc).date()
    except (TypeError, ValueError, OverflowError, OSError):
        current_app.logger.warning('Ignoring invalid Razorpay timestamp: %r', timestamp)
        return None
