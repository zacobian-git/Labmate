"""Reusable server-side subscription, quota, and plan-limit checks."""
from __future__ import annotations

import uuid
from datetime import date
from functools import wraps

from flask import current_app, flash, g, redirect, request, url_for

from app.auth import current_user
from app.extensions import db
from app.models import Membership, plans, subscription

ACCESS_STATUSES = {'active'}


def active_subscription(org_id=None):
    """
    Return the active subscription for an organization.
    If none exists in the DB, auto-provisions or links the default Starter plan.
    """
    org = org_id or (g.org.id if g.get('org') else None)
    if not org:
        return None

    sub = (subscription.query.filter_by(organization_id=org)
           .filter(subscription.status.in_(ACCESS_STATUSES))
           .order_by(subscription.created_at.desc()).first())

    if not sub:
        # Check if a Starter plan exists to auto-provision default free tier
        try:
            starter_plan = plans.query.filter_by(name='Starter').first()
            if not starter_plan:
                starter_plan = plans.query.filter_by(is_active=True).order_by(plans.price.asc()).first()

            if starter_plan:
                # Find an admin or profile for this org
                admin_mem = Membership.query.filter_by(organization_id=org).first()
                user_id = admin_mem.user_id if admin_mem else None
                if not user_id and current_user.is_authenticated:
                    user_id = current_user.id

                if user_id:
                    sub = subscription(
                        id=uuid.uuid4(),
                        user_id=user_id,
                        organization_id=org,
                        plan_id=starter_plan.id,
                        subscription_id=f'free_{uuid.uuid4().hex}',
                        status='active',
                        start_date=date.today(),
                        end_date=date.max,
                        next_billing_date=None,
                    )
                    db.session.add(sub)
                    db.session.commit()
                    current_app.logger.info(f"Auto-provisioned Starter subscription for org {org}")
        except Exception as e:
            db.session.rollback()
            current_app.logger.warning(f"Could not auto-provision starter plan: {e}")

    return sub


def user_has_active_subscription(org_id=None) -> bool:
    return active_subscription(org_id) is not None


def user_has_feature(feature: str, org_id=None) -> bool:
    sub = active_subscription(org_id)
    if not sub or not sub.plan:
        return False
    features = [f.lower() for f in (sub.plan.features or [])]
    return feature.lower() in features or any(feature.lower() in f for f in features)


def user_can_add_member(org_id=None) -> bool:
    org = org_id or (g.org.id if g.get('org') else None)
    if not org:
        return False
    sub = active_subscription(org)
    if not sub or not sub.plan:
        return False
    max_user = sub.plan.max_user or 2
    return Membership.query.filter_by(organization_id=org).count() < max_user


def user_can_add_inventory_item(org_id=None) -> bool:
    org = org_id or (g.org.id if g.get('org') else None)
    if not org:
        return False
    sub = active_subscription(org)
    if not sub or not sub.plan:
        return True

    plan_name = (sub.plan.name or '').lower()
    from app.models import InventoryItem
    current_count = InventoryItem.for_org(org).count()

    if 'starter' in plan_name or 'free' in plan_name:
        return current_count < 25
    elif 'basic' in plan_name:
        return current_count < 200
    return True  # Pro & Enterprise have unlimited items


def user_can_upload(org_id=None) -> bool:
    sub = active_subscription(org_id)
    return bool(sub and sub.plan and sub.plan.storage_limit > 0)


def user_can_create_project(org_id=None) -> bool:
    return True  # Projects enabled by default across all tiers


def get_plan_quotas(org_id=None) -> dict:
    """
    Return comprehensive usage quotas and limits for the organization dashboard.
    """
    org = org_id or (g.org.id if g.get('org') else None)
    if not org:
        return {}

    sub = active_subscription(org)
    plan = sub.plan if sub else None

    from app.models import InventoryItem
    current_users = Membership.query.filter_by(organization_id=org).count()
    current_items = InventoryItem.for_org(org).count()

    max_users = plan.max_user if plan else 2
    plan_name = (plan.name or '').lower() if plan else 'starter'

    if 'starter' in plan_name or 'free' in plan_name:
        max_items = 25
    elif 'basic' in plan_name:
        max_items = 200
    else:
        max_items = None  # Unlimited

    storage_limit_mb = plan.storage_limit if plan else 50

    return {
        'plan': plan,
        'subscription': sub,
        'plan_name': plan.name if plan else 'Starter (Free)',
        'current_users': current_users,
        'max_users': max_users,
        'can_add_user': current_users < max_users,
        'current_items': current_items,
        'max_items': max_items,
        'can_add_item': (current_items < max_items) if max_items else True,
        'storage_limit_mb': storage_limit_mb,
        'features': plan.features if plan else [],
    }


def active_subscription_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user.is_authenticated:
            return redirect(url_for('auth.login', next=request.url))
        if not user_has_active_subscription():
            flash('An active organization subscription is required for this feature.', 'warning')
            return redirect(url_for('billing.pricing'))
        return view(*args, **kwargs)
    return wrapped
