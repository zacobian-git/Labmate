"""Reusable server-side subscription and plan-limit checks."""
from __future__ import annotations

from datetime import date
from functools import wraps

from flask import flash, g, redirect, request, url_for

from app.auth import current_user
from app.models import Membership, subscription

# ``authenticated`` only means that the customer has authorised the mandate.
# Razorpay has not necessarily collected the first charge at that point, so it
# must not unlock paid features. A free plan is created locally as ``active``.
ACCESS_STATUSES = {'active'}


def active_subscription(org_id=None):
    org = org_id or (g.org.id if g.get('org') else None)
    if not org:
        return None
    return (subscription.query.filter_by(organization_id=org)
            .filter(subscription.status.in_(ACCESS_STATUSES))
            .order_by(subscription.created_at.desc()).first())


def user_has_active_subscription(org_id=None) -> bool:
    return active_subscription(org_id) is not None


def user_has_feature(feature: str, org_id=None) -> bool:
    sub = active_subscription(org_id)
    if not sub or not sub.plan:
        return False
    return feature in (sub.plan.features or [])


def user_can_add_member(org_id=None) -> bool:
    org = org_id or (g.org.id if g.get('org') else None)
    sub = active_subscription(org)
    if not org or not sub or not sub.plan:
        return False
    return Membership.query.filter_by(organization_id=org).count() < sub.plan.max_user


def user_can_upload(org_id=None) -> bool:
    # Storage usage is not currently recorded by this schema. A configured
    # positive storage limit is the safe entitlement check; the storage layer
    # remains responsible for measuring/enforcing consumed bytes.
    sub = active_subscription(org_id)
    return bool(sub and sub.plan and sub.plan.storage_limit > 0)


def user_can_create_project(org_id=None) -> bool:
    return user_has_feature('projects', org_id)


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
