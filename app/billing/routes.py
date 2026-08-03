"""Billing screens and authenticated organization-admin operations."""
from __future__ import annotations

import json
import uuid
from datetime import date
from decimal import Decimal

from flask import Blueprint, current_app, flash, g, jsonify, redirect, render_template, request, url_for
from sqlalchemy.exc import IntegrityError

from app.auth import current_user, login_required
from app.decorators import admin_required
from app.extensions import db, limiter
from app.models import payments, plans, subscription
from app.billing import razorpay_service
from app.billing.access import active_subscription
from app.billing.webhook import process_event, verify_signature

billing_bp = Blueprint('billing', __name__, url_prefix='/billing')


def _org_or_error():
    if not g.get('org'):
        return None, (jsonify(error='No organization context is available.'), 400)
    return g.org, None


def _begin_paid_subscription(org, plan):
    """Create only a Razorpay Checkout subscription; no local plan is granted."""
    remote = razorpay_service.create_subscription(plan.razorpay_plan_id, {
        'labmate_organization_id': str(org.id),
        'labmate_plan_id': str(plan.id),
        'labmate_user_id': str(current_user.id),
    })
    remote_id = remote.get('id')
    if not remote_id:
        raise ValueError('Razorpay did not return a subscription ID.')
    return remote


@billing_bp.route('/pricing')
def pricing():
    listed_plans = plans.query.filter_by(is_active=True).order_by(plans.price.asc()).all()
    current = active_subscription() if current_user.is_authenticated and g.get('org') else None
    return render_template('billing/pricing.html', plans=listed_plans, current_subscription=current,
                           razorpay_key_id=current_app.config.get('RAZORPAY_KEY_ID', ''),
                           hide_navbar=not current_user.is_authenticated)


@billing_bp.route('/', methods=['GET'])
@login_required
@admin_required
def dashboard():
    org, error = _org_or_error()
    if error:
        return error
    # Checkout attempts are deliberately not stored as subscriptions. The
    # dashboard reflects only a plan that has actually become active.
    current = active_subscription(org.id)
    history = (payments.query.join(subscription, payments.subscription_id == subscription.id)
               .filter(subscription.organization_id == org.id)
               .order_by(payments.payment_date.desc()).limit(10).all())
    return render_template('billing/billing.html', subscription=current, payment_history=history)


@billing_bp.route('/history', methods=['GET'])
@login_required
@admin_required
def payment_history():
    org, error = _org_or_error()
    if error:
        return error
    records = (payments.query.join(subscription, payments.subscription_id == subscription.id)
               .filter(subscription.organization_id == org.id)
               .order_by(payments.payment_date.desc()).all())
    return render_template('billing/payment_history.html', payments=records)


@billing_bp.route('/create-subscription', methods=['POST'])
@login_required
@admin_required
@limiter.limit('10 per hour')
def create_subscription():
    org, error = _org_or_error()
    if error:
        return error
    body = request.get_json(silent=True) or {}
    try:
        plan_id = uuid.UUID(str(body.get('plan_id')))
    except (ValueError, TypeError):
        return jsonify(error='Please choose a valid plan.'), 400
    plan = db.session.get(plans, plan_id)
    if not plan or not plan.is_active:
        return jsonify(error='This plan is no longer available.'), 404

    if active_subscription(org.id):
        return jsonify(error='Your organization already has a subscription. Use Change Plan from Billing.'), 409

    # A zero-price database plan is provisioned locally. Paid plans always
    # require a configured Razorpay plan id; no browser price is accepted.
    if Decimal(plan.price or 0) == 0:
        local = subscription(user_id=current_user.id, organization_id=org.id, plan_id=plan.id,
                             subscription_id=f'free_{uuid.uuid4().hex}', status='active',
                             start_date=date.today(), end_date=date.max, next_billing_date=None)
        db.session.add(local)
        db.session.commit()
        return jsonify(status='active', redirect_url=url_for('billing.dashboard'))
    if not plan.razorpay_plan_id:
        current_app.logger.error('Paid plan %s lacks razorpay_plan_id', plan.id)
        return jsonify(error='This plan is not configured for online payment yet.'), 503

    try:
        remote = _begin_paid_subscription(org, plan)
    except razorpay_service.RazorpayConfigurationError as exc:
        current_app.logger.error('Razorpay configuration error: %s', exc)
        return jsonify(error='Online billing is not configured. Please contact support.'), 503
    except IntegrityError:
        db.session.rollback()
        return jsonify(error='A subscription request is already being processed.'), 409
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Razorpay subscription creation failed for org %s', org.id)
        return jsonify(error='We could not start checkout. Please try again.'), 502
    return jsonify(subscription_id=remote['id'], key_id=current_app.config['RAZORPAY_KEY_ID'],
                   plan_name=plan.name, status='checkout_started')


@billing_bp.route('/change-plan', methods=['POST'])
@login_required
@admin_required
@limiter.limit('10 per hour')
def change_plan():
    org, error = _org_or_error()
    if error:
        return error
    body = request.get_json(silent=True) or {}
    try:
        plan = db.session.get(plans, uuid.UUID(str(body.get('plan_id'))))
    except (ValueError, TypeError):
        plan = None
    local = active_subscription(org.id)
    if not local or not plan or not plan.is_active:
        return jsonify(error='An active subscription and valid plan are required.'), 400
    if local.plan_id == plan.id:
        return jsonify(error='This is already your current plan.'), 400
    at_cycle_end = Decimal(plan.price) < Decimal(local.plan.price)
    try:
        if local.subscription_id.startswith('free_'):
            if Decimal(plan.price or 0) == 0:
                return jsonify(error='This is already your current plan.'), 400
            if not plan.razorpay_plan_id:
                return jsonify(error='This plan is not configured for online payment yet.'), 503
            remote = _begin_paid_subscription(org, plan)
            return jsonify(subscription_id=remote['id'], key_id=current_app.config['RAZORPAY_KEY_ID'],
                           plan_name=plan.name, status='checkout_started')
        if not plan.razorpay_plan_id:
            local.pending_plan_id = plan.id
            razorpay_service.cancel_subscription(local.subscription_id, True)
        else:
            razorpay_service.update_subscription(local.subscription_id, plan.razorpay_plan_id, at_cycle_end)
            if at_cycle_end:
                local.pending_plan_id = plan.id
            else:
                local.plan_id = plan.id
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Plan change failed for org %s', org.id)
        return jsonify(error='We could not change the plan. Please try again.'), 502
    return jsonify(message='Your plan change was accepted and will be confirmed by Razorpay.',
                   scheduled_for_cycle_end=at_cycle_end)


@billing_bp.route('/cancel', methods=['POST'])
@login_required
@admin_required
@limiter.limit('10 per hour')
def cancel():
    org, error = _org_or_error()
    if error:
        return error
    local = active_subscription(org.id)
    if not local or local.subscription_id.startswith('free_'):
        return jsonify(error='There is no paid active subscription to cancel.'), 400
    try:
        razorpay_service.cancel_subscription(local.subscription_id, True)
        # Keep access until Razorpay confirms cancellation/end-of-cycle.
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Cancellation failed for org %s', org.id)
        return jsonify(error='We could not cancel the subscription. Please try again.'), 502
    return jsonify(message='Cancellation is scheduled for the end of the current billing cycle.')


@billing_bp.route('/webhooks/razorpay', methods=['POST'])
def razorpay_webhook():
    """Razorpay's public callback: raw-body HMAC verification is mandatory."""
    raw = request.get_data(cache=True)
    if not verify_signature(raw, request.headers.get('X-Razorpay-Signature')):
        current_app.logger.warning('Rejected Razorpay webhook with invalid signature')
        return jsonify(error='Invalid webhook signature.'), 400
    try:
        event_payload = json.loads(raw)
    except (TypeError, ValueError):
        return jsonify(error='Invalid webhook payload.'), 400
    event = event_payload.get('event')
    try:
        result = process_event(event, event_payload)
    except IntegrityError:
        # A concurrent duplicate has won the unique payment-id race. It is
        # safe to acknowledge Razorpay after rolling back this transaction.
        db.session.rollback()
        result = 'duplicate'
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Razorpay webhook processing failed for event %s', event)
        return jsonify(error='Webhook processing failed.'), 500
    return jsonify(status=result), 200
