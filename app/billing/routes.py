"""Billing pages and JSON endpoints. Business rules live in ``service`` and ``lifecycle``."""
from __future__ import annotations

from collections import OrderedDict
from datetime import date
from functools import wraps

from flask import Blueprint, current_app, g, jsonify, render_template, request, url_for

from app.auth import current_user, login_required
from app.billing import razorpay_service, service, webhook
from app.billing.access import entitlement, get_plan_quotas
from app.billing.features import FEATURES, KIND_LABELS, LEVEL_NAMES, MONTHLY_LIMITS, has_feature, plan_feature_states, plan_level, quota
from app.billing.lifecycle import STATUS_LABELS
from app.billing.pricing import annual_saving, quote
from app.decorators import admin_required
from app.extensions import db
from app.models import BillingEvent, payments, plans, subscription

billing_bp = Blueprint('billing', __name__, url_prefix='/billing')


def _json_errors(view):
    """Turn billing refusals and gateway failures into clear JSON errors."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not g.get('org'):
            return jsonify(error='Open an organisation before managing billing.'), 400
        try:
            return view(*args, **kwargs)
        except service.BillingError as exc:
            db.session.rollback()
            return jsonify(error=exc.message, code=exc.code), exc.status
        except razorpay_service.RazorpayConfigurationError:
            db.session.rollback()
            return jsonify(error='Online payments are not set up yet. Please contact support.',
                           code='not_configured'), 503
        except razorpay_service.GatewayError:
            db.session.rollback()
            current_app.logger.exception('Razorpay call failed for org %s', g.org.id)
            return jsonify(error='Razorpay could not be reached. Nothing was charged; please try again.',
                           code='gateway_error'), 502
    return wrapped


def catalogue() -> list[dict]:
    """Public plans grouped by tier, each with its monthly and annual variant."""
    rows = (plans.query.filter(plans.is_active.is_(True), plans.is_public.is_(True), plans.audience == 'lab')
            .order_by(plans.sort_order, plans.price).all())
    tiers: OrderedDict[str, dict] = OrderedDict()
    for p in rows:
        key = p.tier or p.code or p.name
        tier = tiers.setdefault(key, {'key': key, 'name': p.name, 'description': p.description,
                                      'monthly': None, 'yearly': None, 'free': p.is_free})
        tier['yearly' if p.is_yearly else 'monthly'] = p
    for tier in tiers.values():
        for period in ('monthly', 'yearly'):
            p = tier[period]
            tier[f'{period}_quote'] = quote(p) if p else None
        tier['saving'] = annual_saving(tier['monthly'], tier['yearly'])
        ref = tier['monthly'] or tier['yearly']
        tier['plan'] = ref
        tier['level'] = plan_level(ref)
        # Effective features of this plan, super admin plan switches included.
        tier['states'] = plan_feature_states(ref)
        tier['included'] = [f for f, on, _ in tier['states'] if on]
    previous, previous_name = set(), None
    for tier in sorted(tiers.values(), key=lambda t: t['level']):
        tier['unlocks'] = [f for f in tier['included'] if f.key not in previous]
        tier['builds_on'] = previous_name
        previous, previous_name = {f.key for f in tier['included']}, tier['name']
    for tier in tiers.values():
        # Extra lines an administrator wrote on the plan; limits and the old
        # "all modules" line are shown from code instead.
        tier['features'] = [f for f in (tier['plan'].features or [])
                            if not any(w in f.lower() for w in ('user', 'item', 'storage', 'all modules'))]
    return list(tiers.values())


def _checkout_payload(local: subscription, starts_on: date | None = None) -> dict:
    q = quote(local.plan)
    return {
        'status': 'checkout',
        'subscription_id': local.subscription_id,
        'key_id': current_app.config.get('RAZORPAY_KEY_ID', ''),
        'plan_name': local.plan.name,
        'description': f'{local.plan.name} · ₹{q.total:,.2f} per {"year" if q.period == "yearly" else "month"} incl. GST',
        'starts_on': starts_on.isoformat() if starts_on else None,
        'prefill': {'name': current_user.name or '', 'email': current_user.email or ''},
    }


# ── Pages ─────────────────────────────────────────────────────────────────────

@billing_bp.route('/pricing')
def pricing():
    signed_in = current_user.is_authenticated and g.get('org')
    ent = entitlement() if signed_in else None
    tiers = catalogue()
    listed = {p.id for t in tiers for p in (t['monthly'], t['yearly']) if p}
    return render_template('billing/pricing.html', tiers=tiers, ent=ent, listed_ids=listed,
                           features=FEATURES, level_names=LEVEL_NAMES, kind_labels=KIND_LABELS,
                           monthly_limits=MONTHLY_LIMITS, current_level=plan_level(ent.plan) if ent else None,
                           highlight=request.args.get('feature'),
                           can_buy=bool(signed_in and current_user.is_admin),
                           razorpay_ready=razorpay_service.is_configured(),
                           hide_navbar=not current_user.is_authenticated)


@billing_bp.route('/', methods=['GET'])
@login_required
@admin_required
def dashboard():
    if not g.get('org'):
        return render_template('errors/404.html'), 404
    org_id = g.org.id
    quotas = get_plan_quotas(org_id)
    ent = quotas['entitlement']
    open_checkout = (subscription.query
                     .filter(subscription.organization_id == org_id, subscription.status.in_(('created', 'authenticated')))
                     .order_by(subscription.created_at.desc()).first())
    history = (payments.query.join(subscription, payments.subscription_id == subscription.id)
               .filter(subscription.organization_id == org_id)
               .order_by(payments.payment_date.desc(), payments.created_at.desc()).limit(12).all())
    events = (BillingEvent.query.filter_by(organization_id=org_id)
              .order_by(BillingEvent.created_at.desc()).limit(8).all())
    return render_template('billing/billing.html', ent=ent, quotas=quotas, sub=ent.subscription,
                           open_checkout=open_checkout, payment_history=history, events=events,
                           tiers=catalogue(), labels=STATUS_LABELS, kind_labels=KIND_LABELS,
                           org_features=[(f, has_feature(f.key, org_id)) for f in FEATURES],
                           usage_quotas={k: quota(k, org_id) for k in ('requests', 'purchase_orders')},
                           quote=quote(ent.plan) if ent.plan else None)


@billing_bp.route('/history', methods=['GET'])
@login_required
@admin_required
def payment_history():
    if not g.get('org'):
        return render_template('errors/404.html'), 404
    records = (payments.query.join(subscription, payments.subscription_id == subscription.id)
               .filter(subscription.organization_id == g.org.id)
               .order_by(payments.payment_date.desc(), payments.created_at.desc()).all())
    return render_template('billing/payment_history.html', payments=records)


# ── JSON actions ──────────────────────────────────────────────────────────────

def _subscribe_or_change():
    body = request.get_json(silent=True) or {}
    plan = service.get_plan(body.get('plan_id'))
    result = service.change_plan(g.org, plan, current_user)
    if 'checkout' in result:
        return jsonify(_checkout_payload(result['checkout'], result.get('starts_on')))
    return jsonify(status='scheduled', message=result['message'])


@billing_bp.route('/subscribe', methods=['POST'])
@billing_bp.route('/create-subscription', methods=['POST'])       # legacy path
@login_required
@admin_required
@_json_errors
def create_subscription():
    return _subscribe_or_change()


@billing_bp.route('/change-plan', methods=['POST'])
@login_required
@admin_required
@_json_errors
def change_plan():
    return _subscribe_or_change()


@billing_bp.route('/cancel', methods=['POST'])
@login_required
@admin_required
@_json_errors
def cancel():
    sub = service.cancel(g.org, current_user)
    until = sub.paid_through.strftime('%d %b %Y') if sub.paid_through else 'the end of the paid period'
    return jsonify(status='scheduled', message=f'Renewal stopped. Your plan stays available until {until}.')


@billing_bp.route('/checkout/confirm', methods=['POST'])
@billing_bp.route('/verify-payment', methods=['POST'])             # legacy path
@login_required
@admin_required
@_json_errors
def verify_payment():
    body = request.get_json(silent=True) or {}
    payment_id = (body.get('razorpay_payment_id') or '').strip()
    gateway_id = (body.get('razorpay_subscription_id') or '').strip()
    signature = (body.get('razorpay_signature') or '').strip()
    if not (payment_id and gateway_id and signature):
        return jsonify(error='The payment response was incomplete.', code='invalid'), 400
    local = service.confirm_checkout(g.org, gateway_id, payment_id, signature)
    return jsonify(_status_payload(local))


def _status_payload(local: subscription) -> dict:
    ent = entitlement(local.organization_id)
    live = bool(ent and ent.subscription and ent.subscription.id == local.id)
    return {
        'status': local.status,
        'label': STATUS_LABELS.get(local.status, local.status),
        'active': live and local.status == 'active',
        'scheduled': local.status == 'authenticated' and bool(local.replaces_id),
        'plan_name': local.plan.name if local.plan else None,
        'paid_through': local.paid_through.isoformat() if local.paid_through else None,
        'redirect_url': url_for('billing.dashboard'),
    }


@billing_bp.route('/status', methods=['GET'])
@login_required
@admin_required
@_json_errors
def status():
    gateway_id = (request.args.get('subscription_id') or '').strip()
    local = subscription.query.filter_by(subscription_id=gateway_id, organization_id=g.org.id).first()
    if not local:
        return jsonify(error='Unknown subscription.', code='not_found'), 404
    if local.status in ('created', 'authenticated'):
        effects = service.sync(local, min_interval_seconds=5)
        db.session.commit()
        from app.billing import effects as side_effects
        side_effects.run(effects)
    return jsonify(_status_payload(local))


@billing_bp.route('/webhooks/razorpay', methods=['POST'])
def razorpay_webhook():
    """Razorpay's public callback: raw-body HMAC verification is mandatory."""
    body, code = webhook.handle(request.get_data(cache=False), request.headers)
    return jsonify(body), code
