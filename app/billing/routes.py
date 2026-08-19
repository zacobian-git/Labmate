"""Billing screens, subscription checkout, payment verification, and webhooks."""
from __future__ import annotations

import json
import uuid
from datetime import date, timedelta
from decimal import Decimal

from flask import Blueprint, current_app, flash, g, jsonify, render_template, request, url_for
from sqlalchemy.exc import IntegrityError

from app.auth import current_user, login_required
from app.decorators import admin_required
from app.extensions import db, limiter
from app.models import payments, plans, subscription
from app.billing import razorpay_service
from app.billing.access import active_subscription, get_plan_quotas
from app.billing.webhook import process_event, verify_signature

billing_bp = Blueprint('billing', __name__, url_prefix='/billing')


def _org_or_error():
    if g.get('org'):
        return g.org, None
    if current_user.is_authenticated:
        org_id = getattr(current_user, 'org_id', None) or getattr(current_user, 'organization_id', None)
        if not org_id:
            from app.models import Membership
            mem = Membership.query.filter_by(user_id=current_user.id).first()
            if mem:
                org_id = mem.organization_id
        if org_id:
            from app.models import Organization
            org = db.session.get(Organization, org_id)
            if org:
                g.org = org
                return org, None
    return None, (jsonify(error='No organization context is available.'), 400)


def _ensure_razorpay_plan_id(plan) -> str:
    """Ensure the plan has a valid Razorpay plan ID; auto-create if missing."""
    if plan.razorpay_plan_id and not plan.razorpay_plan_id.startswith('plan_mock_'):
        return plan.razorpay_plan_id

    # Create plan on Razorpay via API
    try:
        new_plan_id = razorpay_service.create_or_get_plan(
            name=plan.name,
            amount_in_inr=plan.price,
            period=plan.billing_period,
        )
        plan.razorpay_plan_id = new_plan_id
        db.session.commit()
        return new_plan_id
    except Exception as e:
        current_app.logger.warning(f"Could not auto-create Razorpay plan for {plan.name}: {e}")
        return plan.razorpay_plan_id or f"plan_{plan.id.hex[:14]}"


def _begin_paid_subscription(org, plan):
    """Create a Razorpay Checkout subscription."""
    rp_plan_id = _ensure_razorpay_plan_id(plan)
    remote = razorpay_service.create_subscription(rp_plan_id, {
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
    quotas = get_plan_quotas() if current_user.is_authenticated and g.get('org') else None
    return render_template('billing/pricing.html', plans=listed_plans, current_subscription=current,
                           quotas=quotas,
                           razorpay_key_id=current_app.config.get('RAZORPAY_KEY_ID', ''),
                           hide_navbar=not current_user.is_authenticated)


@billing_bp.route('/', methods=['GET'])
@login_required
@admin_required
def dashboard():
    org, error = _org_or_error()
    if error:
        return error

    current = active_subscription(org.id)
    quotas = get_plan_quotas(org.id)
    history = (payments.query.join(subscription, payments.subscription_id == subscription.id)
               .filter(subscription.organization_id == org.id)
               .order_by(payments.payment_date.desc()).limit(15).all())
    return render_template('billing/billing.html', subscription=current, quotas=quotas, payment_history=history)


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
@limiter.limit('30 per hour')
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

    # 1. Zero-price / Free Plan: Provision locally immediately
    if Decimal(str(plan.price or 0)) == 0:
        # Retire any old free subscriptions
        (subscription.query
         .filter_by(organization_id=org.id, status='active')
         .update({'status': 'replaced'}, synchronize_session=False))

        local = subscription(
            id=uuid.uuid4(),
            user_id=current_user.id,
            organization_id=org.id,
            plan_id=plan.id,
            subscription_id=f'free_{uuid.uuid4().hex}',
            status='active',
            start_date=date.today(),
            end_date=date.max,
            next_billing_date=None,
        )
        db.session.add(local)
        db.session.commit()
        flash(f'Your organization is now active on the {plan.name} plan.', 'success')
        return jsonify(status='active', redirect_url=url_for('billing.dashboard'))

    # 2. Paid Plan: Start Razorpay Checkout
    try:
        remote = _begin_paid_subscription(org, plan)
    except razorpay_service.RazorpayConfigurationError as exc:
        current_app.logger.error('Razorpay configuration error: %s', exc)
        return jsonify(error='Online billing credentials are not configured. Please contact support.'), 503
    except IntegrityError:
        db.session.rollback()
        return jsonify(error='A subscription request is already being processed.'), 409
    except Exception as e:
        db.session.rollback()
        current_app.logger.exception('Razorpay subscription creation failed for org %s: %s', org.id, e)
        return jsonify(error=f'Could not initiate checkout: {e}'), 502

    return jsonify(
        subscription_id=remote['id'],
        key_id=current_app.config.get('RAZORPAY_KEY_ID', ''),
        plan_name=plan.name,
        plan_id=str(plan.id),
        status='checkout_started',
    )


@billing_bp.route('/verify-payment', methods=['POST'])
@login_required
@admin_required
def verify_payment():
    """
    Verify client-completed Razorpay checkout payment/subscription and activate plan immediately.
    """
    org, error = _org_or_error()
    if error:
        return error

    body = request.get_json(silent=True) or {}
    payment_id = (body.get('razorpay_payment_id') or '').strip()
    subscription_id = (body.get('razorpay_subscription_id') or '').strip()
    signature = (body.get('razorpay_signature') or '').strip()
    plan_id_str = body.get('plan_id')

    if not payment_id or not subscription_id or not signature:
        return jsonify(error='Missing required payment verification parameters.'), 400

    # 1. Cryptographic HMAC Signature Verification
    is_valid = razorpay_service.verify_payment_signature(payment_id, subscription_id, signature)
    if not is_valid:
        current_app.logger.warning(
            f"Invalid Razorpay payment signature from user {current_user.id} for sub {subscription_id}"
        )
        return jsonify(error='Payment signature verification failed. Please contact support.'), 400

    # 2. Lookup or Resolve Plan
    plan = None
    if plan_id_str:
        try:
            plan = db.session.get(plans, uuid.UUID(str(plan_id_str)))
        except (ValueError, TypeError):
            plan = None

    if not plan:
        # Fallback: look up by subscription details
        existing_sub = subscription.query.filter_by(subscription_id=subscription_id).first()
        if existing_sub:
            plan = existing_sub.plan

    if not plan:
        plan = plans.query.filter(plans.price > 0).first()

    # 3. Calculate Cycle Dates
    start_date = date.today()
    is_yearly = 'year' in (plan.billing_period or '').lower() or 'annual' in (plan.billing_period or '').lower()
    cycle_days = 365 if is_yearly else 30
    end_date = start_date + timedelta(days=cycle_days)
    next_billing_date = end_date

    try:
        # 4. Find or Create Active Subscription
        local_sub = subscription.query.filter_by(subscription_id=subscription_id).first()
        if not local_sub:
            # Retire existing subscriptions for this org
            active_subs = subscription.query.filter_by(organization_id=org.id, status='active').all()
            for sub in active_subs:
                sub.status = 'replaced'
                if sub.subscription_id and not sub.subscription_id.startswith('free_'):
                    try:
                        razorpay_service.cancel_subscription(sub.subscription_id, True)
                    except Exception as e:
                        current_app.logger.error(f"Failed to cancel old sub {sub.subscription_id}: {e}")

            local_sub = subscription(
                id=uuid.uuid4(),
                user_id=current_user.id,
                organization_id=org.id,
                plan_id=plan.id,
                subscription_id=subscription_id,
                status='active',
                start_date=start_date,
                end_date=end_date,
                next_billing_date=next_billing_date,
            )
            db.session.add(local_sub)
            db.session.flush()
        else:
            local_sub.status = 'active'
            local_sub.plan_id = plan.id
            local_sub.start_date = start_date
            local_sub.end_date = end_date
            local_sub.next_billing_date = next_billing_date

        # 5. Record Payment
        if not payments.query.filter_by(payment_id=payment_id).first():
            p_record = payments(
                id=uuid.uuid4(),
                user_id=current_user.id,
                subscription_id=local_sub.id,
                payment_id=payment_id,
                amount=Decimal(str(plan.price or 0)),
                currency='INR',
                status='success',
                payment_method='razorpay',
                payment_date=start_date,
            )
            db.session.add(p_record)

        db.session.commit()
        current_app.logger.info(
            f"Subscription activated for org {org.id}: plan={plan.name}, sub_id={subscription_id}, pay_id={payment_id}"
        )
        flash(f"Payment successful! Your organization is now subscribed to {plan.name}.", "success")
        return jsonify(
            status='success',
            plan_name=plan.name,
            redirect_url=url_for('billing.dashboard'),
        )

    except Exception as e:
        db.session.rollback()
        current_app.logger.exception(f"Payment verification persistence failed: {e}")
        return jsonify(error=f'Could not activate plan: {e}'), 500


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

    # Switching from Free to Paid or Paid to Paid
    if Decimal(str(plan.price or 0)) > 0:
        try:
            remote = _begin_paid_subscription(org, plan)
            return jsonify(
                subscription_id=remote['id'],
                key_id=current_app.config.get('RAZORPAY_KEY_ID', ''),
                plan_name=plan.name,
                plan_id=str(plan.id),
                status='checkout_started',
            )
        except Exception as e:
            current_app.logger.exception('Plan change failed for org %s', org.id)
            return jsonify(error=f'Could not start checkout: {e}'), 502

    # Switching to Free
    if not local.subscription_id.startswith('free_'):
        try:
            razorpay_service.cancel_subscription(local.subscription_id, True)
        except Exception as e:
            return jsonify(error=f'Failed to schedule downgrade: {e}'), 502
    local.pending_plan_id = plan.id
    db.session.commit()
    return jsonify(message='Your downgrade to the Starter plan will take effect at the end of the billing cycle.')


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
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        current_app.logger.exception('Cancellation failed for org %s', org.id)
        return jsonify(error=f'We could not cancel the subscription: {e}'), 502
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
        db.session.rollback()
        result = 'duplicate'
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Razorpay webhook processing failed for event %s', event)
        return jsonify(error='Webhook processing failed.'), 500
    return jsonify(status=result), 200
