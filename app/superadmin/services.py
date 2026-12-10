"""Platform super admin actions.

Every state-changing function here checks its guards, makes the change, writes
an ``AuditLog`` row (action prefixed ``platform.``) and commits. Route handlers
only parse the request and report the result. A refusal raises
``SuperAdminError`` with a message that is safe to show.
"""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from flask import current_app, request, session
from sqlalchemy import func, or_

from app.extensions import db
from app.models import (AuditLog, Category, Equipment, InventoryItem, Location, Membership, Organization,
                        Profile, plans, subscription)

PER_PAGE = 25
SUBSCRIPTION_STATUSES = ('active', 'past_due', 'cancelled', 'free')
IMPERSONATOR_KEY = '_impersonator_id'


class SuperAdminError(Exception):
    """A refusal that is safe to show to the super admin."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ── Audit ─────────────────────────────────────────────────────────────────────

def audit(actor, action: str, target_type: str, target_id=None, details: dict | None = None,
          org_id=None) -> AuditLog:
    """Record one platform action. The caller commits."""
    try:
        ip = request.remote_addr
    except RuntimeError:            # CLI
        ip = None
    entry = AuditLog(user_id=getattr(actor, 'id', None), organization_id=org_id,
                     action=f'platform.{action}', table_name=target_type,
                     record_id=str(target_id) if target_id else None,
                     new_data=json.dumps(details or {}, default=str), ip_address=ip)
    db.session.add(entry)
    return entry


def audit_actions() -> list[str]:
    rows = (db.session.query(AuditLog.action).filter(AuditLog.action.like('platform.%'))
            .distinct().order_by(AuditLog.action).all())
    return [r[0] for r in rows]


def search_audit(actor_id=None, action: str | None = None, date_from: date | None = None,
                 date_to: date | None = None, page: int = 1):
    q = AuditLog.query.filter(AuditLog.action.like('platform.%'))
    if actor_id:
        q = q.filter(AuditLog.user_id == actor_id)
    if action:
        q = q.filter(AuditLog.action == action)
    if date_from:
        q = q.filter(AuditLog.created_at >= datetime.combine(date_from, datetime.min.time(), timezone.utc))
    if date_to:
        q = q.filter(AuditLog.created_at < datetime.combine(date_to + timedelta(days=1), datetime.min.time(),
                                                            timezone.utc))
    return q.order_by(AuditLog.created_at.desc()).paginate(page=page, per_page=PER_PAGE * 2, error_out=False)


def super_admins() -> list[Profile]:
    return Profile.query.filter(Profile.is_super_admin_flag.is_(True)).order_by(Profile.email).all()


# ── Subscription summary (derived from billing, never stored twice) ──────────

@dataclass
class SubscriptionSummary:
    plan_name: str
    status: str                  # active | past_due | cancelled | free
    ends_at: date | None
    granted: bool = False        # access granted by a super admin, not paid
    gateway_id: str | None = None


def subscription_summary(org: Organization) -> SubscriptionSummary:
    from app.billing.access import entitlement
    ent = entitlement(org.id)
    plan_name = ent.plan.name if ent and ent.plan else 'Free'
    if ent is None:
        return SubscriptionSummary('Free', 'free', None)
    if ent.is_granted:
        return SubscriptionSummary(plan_name, 'active', ent.paid_through, granted=True)
    sub = ent.subscription
    if sub is not None:
        if ent.payment_issue or ent.state == 'grace':
            status = 'past_due'
        elif sub.cancel_at_period_end or sub.status in ('cancelled', 'completed'):
            status = 'cancelled'
        else:
            status = 'active'
        return SubscriptionSummary(plan_name, status, ent.paid_through, gateway_id=sub.subscription_id)
    # On the free plan: say "cancelled" if the organisation used to pay.
    lapsed = (subscription.query
              .filter(subscription.organization_id == org.id, ~subscription.subscription_id.like('free\\_%', escape='\\'),
                      subscription.status.in_(('cancelled', 'completed', 'halted', 'expired')))
              .order_by(subscription.updated_at.desc()).first())
    if lapsed:
        return SubscriptionSummary(plan_name, 'cancelled', lapsed.paid_through)
    return SubscriptionSummary(plan_name, 'free', None)


def lab_plans() -> list[plans]:
    return (plans.query.filter(plans.is_active.is_(True), plans.audience == 'lab')
            .order_by(plans.sort_order, plans.price).all())


# ── Dashboard ─────────────────────────────────────────────────────────────────

def _paid_org_sets() -> tuple[set, set]:
    """(organisations with an active paid or granted plan, organisations that cancelled)."""
    live = (db.session.query(subscription.organization_id, subscription.cancel_at_period_end)
            .filter(subscription.status.in_(('active', 'pending', 'halted')),
                    ~subscription.subscription_id.like('free\\_%', escape='\\')).all())
    active = {org for org, cancelling in live if not cancelling}
    active |= {row[0] for row in db.session.query(Organization.id)
               .filter(Organization.access_until >= date.today(), Organization.access_plan_id.isnot(None))}
    cancelled = {org for org, cancelling in live if cancelling}
    cancelled |= {row[0] for row in db.session.query(subscription.organization_id)
                  .filter(subscription.status == 'cancelled').distinct()}
    return active, cancelled - active


def dashboard_stats() -> dict:
    since = utcnow() - timedelta(days=30)
    orgs = Organization.query.filter(Organization.deleted_at.is_(None))
    users = Profile.query.filter(Profile.is_super_admin_flag.is_(False))
    active, cancelled = _paid_org_sets()
    return {
        'total_orgs': orgs.count(),
        'suspended_orgs': orgs.filter(Organization.is_active.is_(False)).count(),
        'total_users': users.count(),
        'banned_users': users.filter(Profile.is_banned.is_(True)).count(),
        'active_subscriptions': len(active),
        'cancelled_subscriptions': len(cancelled),
        'new_users_30d': users.filter(Profile.created_at >= since).count(),
        'new_orgs_30d': orgs.filter(Organization.created_at >= since).count(),
        'recent_orgs': orgs.order_by(Organization.created_at.desc()).limit(5).all(),
        'recent_actions': (AuditLog.query.filter(AuditLog.action.like('platform.%'))
                           .order_by(AuditLog.created_at.desc()).limit(8).all()),
    }


# ── Organisations ─────────────────────────────────────────────────────────────

def _member_counts(org_ids) -> dict:
    if not org_ids:
        return {}
    rows = (db.session.query(Membership.organization_id, func.count(Membership.id))
            .filter(Membership.organization_id.in_(org_ids)).group_by(Membership.organization_id).all())
    return dict(rows)


def list_organizations(q: str = '', state: str = 'all', sub_status: str = '', page: int = 1):
    """Paginated organisations with user counts and subscription summaries.

    ``state``: all | active | suspended | deleted. ``sub_status`` filters the
    current page's rows only (it is derived from billing, not a column).
    """
    query = Organization.query
    if state == 'deleted':
        query = query.filter(Organization.deleted_at.isnot(None))
    else:
        query = query.filter(Organization.deleted_at.is_(None))
        if state == 'active':
            query = query.filter(Organization.is_active.is_(True))
        elif state == 'suspended':
            query = query.filter(Organization.is_active.is_(False))
    term = (q or '').strip()[:80]
    if term:
        like = f'%{term}%'
        query = query.filter(or_(Organization.name.ilike(like), Organization.slug.ilike(like)))
    pagination = query.order_by(Organization.created_at.desc()).paginate(page=page, per_page=PER_PAGE,
                                                                          error_out=False)
    counts = _member_counts([o.id for o in pagination.items])
    rows = [{'org': o, 'users': counts.get(o.id, 0), 'sub': subscription_summary(o)} for o in pagination.items]
    if sub_status in SUBSCRIPTION_STATUSES:
        rows = [r for r in rows if r['sub'].status == sub_status]
    return pagination, rows


def organization_detail(org: Organization) -> dict:
    members = (db.session.query(Membership, Profile).join(Profile, Profile.id == Membership.user_id)
               .filter(Membership.organization_id == org.id).order_by(Membership.role, Profile.email).all())
    low_stock = (InventoryItem.for_org(org.id)
                 .filter(InventoryItem.min_stock_level.isnot(None),
                         InventoryItem.quantity <= InventoryItem.min_stock_level).count())
    return {
        'members': members,
        'sub': subscription_summary(org),
        'counts': {
            'Inventory items': InventoryItem.for_org(org.id).count(),
            'Low stock items': low_stock,
            'Categories': Category.for_org(org.id).count(),
            'Locations': Location.for_org(org.id).count(),
            'Equipment': Equipment.for_org(org.id).count(),
        },
        'subscriptions': (subscription.query.filter_by(organization_id=org.id)
                          .order_by(subscription.created_at.desc()).limit(10).all()),
        'plans': lab_plans(),
        'feature_rows': org_feature_rows(org),
        'audit': (AuditLog.query.filter(AuditLog.organization_id == org.id, AuditLog.action.like('platform.%'))
                  .order_by(AuditLog.created_at.desc()).limit(15).all()),
    }


def get_org(org_id) -> Organization | None:
    try:
        return db.session.get(Organization, uuid.UUID(str(org_id)))
    except (TypeError, ValueError):
        return None


def suspend_org(actor, org: Organization, reason: str) -> None:
    if org.deleted_at:
        raise SuperAdminError('This organisation has been deleted.')
    if not org.is_active:
        raise SuperAdminError('This organisation is already suspended.')
    org.is_active = False
    org.suspended_reason = (reason or '').strip()[:500] or None
    audit(actor, 'org.suspend', 'Organization', org.id, {'name': org.name, 'reason': org.suspended_reason},
          org_id=org.id)
    db.session.commit()


def reactivate_org(actor, org: Organization) -> None:
    if org.is_active and not org.deleted_at:
        raise SuperAdminError('This organisation is already active.')
    was_deleted = org.deleted_at is not None
    org.is_active = True
    org.suspended_reason = None
    org.deleted_at = None
    audit(actor, 'org.restore' if was_deleted else 'org.reactivate', 'Organization', org.id,
          {'name': org.name}, org_id=org.id)
    db.session.commit()


def soft_delete_org(actor, org: Organization) -> None:
    """Hide the organisation and lock its members out. No data is removed."""
    if org.deleted_at:
        raise SuperAdminError('This organisation is already deleted.')
    cancelled = _stop_renewal_if_any(actor, org)
    org.deleted_at = utcnow()
    org.is_active = False
    audit(actor, 'org.delete', 'Organization', org.id,
          {'name': org.name, 'soft_delete': True, 'renewal_cancelled': cancelled}, org_id=org.id)
    db.session.commit()


# ── Subscriptions ─────────────────────────────────────────────────────────────

def _stop_renewal_if_any(actor, org: Organization) -> str | None:
    """Cancel a live Razorpay subscription (at period end). Returns its gateway id."""
    from app.billing import service as billing
    from app.billing.access import entitlement, invalidate_cache
    invalidate_cache()
    ent = entitlement(org.id)
    sub = ent.subscription if ent else None
    if not sub or sub.cancel_at_period_end or sub.status not in ('active', 'pending', 'halted', 'authenticated'):
        return None
    billing.cancel(org, actor)          # cancels at Razorpay first, then records it; commits
    return sub.subscription_id


def cancel_subscription(actor, org: Organization) -> str:
    """Stop the organisation's paid plan: cancel renewal at Razorpay and end any
    super-admin grant. Paid time already charged is honoured, as for a customer
    cancellation. Returns a message describing what happened."""
    from app.billing import razorpay_service
    from app.billing.access import invalidate_cache
    from app.billing.service import BillingError
    had_grant = bool(org.access_until and org.access_until >= date.today())
    try:
        gateway_id = _stop_renewal_if_any(actor, org)
    except BillingError as e:
        raise SuperAdminError(e.message) from e
    except razorpay_service.GatewayError as e:
        db.session.rollback()
        raise SuperAdminError(f'Razorpay did not accept the cancellation: {e}. Nothing was changed.') from e
    if not gateway_id and not had_grant:
        raise SuperAdminError('This organisation has no active subscription to cancel.')
    org.access_until = None
    org.access_plan_id = None
    audit(actor, 'subscription.cancel', 'Organization', org.id,
          {'gateway_subscription': gateway_id, 'grant_revoked': had_grant}, org_id=org.id)
    db.session.commit()
    invalidate_cache()
    parts = []
    if gateway_id:
        parts.append(f'Renewal cancelled at Razorpay ({gateway_id}); paid access runs to the end of the period.')
    if had_grant:
        parts.append('Granted access revoked.')
    return ' '.join(parts)


def _paying(org: Organization):
    from app.billing.access import entitlement, invalidate_cache
    invalidate_cache()
    ent = entitlement(org.id)
    if ent and ent.is_paid and ent.subscription and not ent.subscription.cancel_at_period_end:
        return ent
    return None


def change_plan(actor, org: Organization, plan: plans | None, until: date | None) -> None:
    """Grant ``plan`` without payment until ``until`` (a complimentary plan).

    A customer who pays through Razorpay changes plan from their billing page;
    overriding a running paid subscription here would charge them for one plan
    and give them another.
    """
    if plan is None or not plan.is_active or (plan.audience or 'lab') != 'lab':
        raise SuperAdminError('Choose a plan.')
    if _paying(org):
        raise SuperAdminError('This organisation pays through Razorpay. Its admin changes plan from the billing '
                              'page, or cancel the subscription here first.')
    if plan.is_free:
        old = org.access_plan.name if org.access_plan else None
        org.access_until = None
        org.access_plan_id = None
        audit(actor, 'subscription.change_plan', 'Organization', org.id, {'from': old, 'to': plan.name},
              org_id=org.id)
        db.session.commit()
        return
    if not until or until < date.today():
        raise SuperAdminError('Choose an end date in the future.')
    old = org.access_plan.name if org.access_plan else None
    org.access_plan_id = plan.id
    org.access_until = until
    audit(actor, 'subscription.change_plan', 'Organization', org.id,
          {'from': old, 'to': plan.name, 'until': until.isoformat()}, org_id=org.id)
    db.session.commit()


def extend_access(actor, org: Organization, days: int, plan: plans | None = None) -> date:
    """Extend the subscription or trial by ``days`` without payment.

    The extension starts where current access ends (paid period or earlier
    grant). It keeps the current plan unless another is chosen.
    """
    from app.billing.access import entitlement, invalidate_cache
    if not isinstance(days, int) or not 1 <= days <= 366:
        raise SuperAdminError('Extend by 1 to 366 days.')
    invalidate_cache()
    ent = entitlement(org.id)
    plan = plan or (ent.plan if ent and (ent.is_paid or ent.is_granted) else None)
    if plan is None or plan.is_free:
        raise SuperAdminError('This organisation is on the free plan. Choose the plan to grant.')
    start = max(d for d in (date.today(), ent.paid_through if ent else None, org.access_until) if d)
    until = start + timedelta(days=days)
    org.access_plan_id = plan.id
    org.access_until = until
    audit(actor, 'subscription.extend', 'Organization', org.id,
          {'days': days, 'plan': plan.name, 'until': until.isoformat()}, org_id=org.id)
    db.session.commit()
    invalidate_cache()
    return until


# ── Users ─────────────────────────────────────────────────────────────────────

def get_user(user_id) -> Profile | None:
    try:
        return db.session.get(Profile, uuid.UUID(str(user_id)))
    except (TypeError, ValueError):
        return None


def users_query(q: str = '', org_id=None, role: str = '', banned: str = ''):
    query = Profile.query
    term = (q or '').strip()[:80]
    if term:
        like = f'%{term}%'
        query = query.filter(or_(Profile.email.ilike(like), Profile.full_name.ilike(like)))
    if role == 'super_admin':
        query = query.filter(Profile.is_super_admin_flag.is_(True))
    elif role in ('admin', 'user') or org_id:
        members = db.session.query(Membership.user_id)
        if role in ('admin', 'user'):
            members = members.filter(Membership.role == role)
        if org_id:
            members = members.filter(Membership.organization_id == org_id)
        query = query.filter(Profile.id.in_(members), Profile.is_super_admin_flag.is_(False))
    if banned == 'yes':
        query = query.filter(Profile.is_banned.is_(True))
    elif banned == 'no':
        query = query.filter(Profile.is_banned.is_(False))
    return query.order_by(Profile.created_at.desc())


def list_users(q: str = '', org_id=None, role: str = '', banned: str = '', page: int = 1):
    pagination = users_query(q, org_id, role, banned).paginate(page=page, per_page=PER_PAGE, error_out=False)
    memberships = memberships_for([p.id for p in pagination.items])
    return pagination, [{'user': p, 'memberships': memberships.get(p.id, [])} for p in pagination.items]


def memberships_for(user_ids) -> dict:
    """{user_id: [(Membership, Organization), ...]}"""
    out: dict = {}
    if user_ids:
        for m, o in (db.session.query(Membership, Organization)
                     .join(Organization, Organization.id == Membership.organization_id)
                     .filter(Membership.user_id.in_(user_ids)).order_by(Membership.joined_at).all()):
            out.setdefault(m.user_id, []).append((m, o))
    return out


def audit_for_user(user: Profile) -> list[AuditLog]:
    return (AuditLog.query.filter(AuditLog.action.like('platform.%'),
                                  or_(AuditLog.record_id == str(user.id), AuditLog.user_id == user.id))
            .order_by(AuditLog.created_at.desc()).limit(15).all())


def org_choices() -> list[Organization]:
    return Organization.query.filter(Organization.deleted_at.is_(None)).order_by(Organization.name).all()


def _guard_target(actor, user: Profile, verb: str) -> None:
    if user.id == actor.id:
        raise SuperAdminError(f'You cannot {verb} your own account.')
    if user.is_super_admin_flag:
        raise SuperAdminError(f'You cannot {verb} a super admin. Super admin accounts are managed with the CLI.')


def ban_user(actor, user: Profile, reason: str) -> None:
    _guard_target(actor, user, 'ban')
    if user.is_banned:
        raise SuperAdminError('This user is already banned.')
    user.is_banned = True
    user.banned_reason = (reason or '').strip()[:500] or None
    user.banned_at = utcnow()
    audit(actor, 'user.ban', 'Profile', user.id, {'email': user.email, 'reason': user.banned_reason})
    db.session.commit()


def unban_user(actor, user: Profile) -> None:
    _guard_target(actor, user, 'unban')
    if not user.is_banned:
        raise SuperAdminError('This user is not banned.')
    user.is_banned = False
    user.banned_reason = None
    user.banned_at = None
    audit(actor, 'user.unban', 'Profile', user.id, {'email': user.email})
    db.session.commit()


def force_password_reset(actor, user: Profile) -> bool:
    """Sign the user out everywhere and email them a reset link. Returns
    whether the email was sent."""
    from app.auth import reset_password_for_email
    _guard_target(actor, user, 'force a password reset for')
    user.must_reset_password = True
    audit(actor, 'user.force_password_reset', 'Profile', user.id, {'email': user.email})
    db.session.commit()
    try:
        return bool(reset_password_for_email(user.email))
    except Exception:
        current_app.logger.exception('Reset email failed for %s', user.email)
        return False


# ── Impersonation ─────────────────────────────────────────────────────────────

def impersonate(actor, user: Profile) -> Organization:
    """Switch this browser session to ``user``. The super admin's id is kept
    in the session so they can return; both ends are audited."""
    from app.auth import store_session
    if session.get(IMPERSONATOR_KEY):
        raise SuperAdminError('Return to your own account before signing in as someone else.')
    _guard_target(actor, user, 'sign in as')
    if user.is_banned:
        raise SuperAdminError('This user is banned. Unban them first.')
    row = (db.session.query(Membership, Organization)
           .join(Organization, Organization.id == Membership.organization_id)
           .filter(Membership.user_id == user.id, Organization.is_active.is_(True),
                   Organization.deleted_at.is_(None))
           .order_by(Membership.joined_at).first())
    if row is None:
        raise SuperAdminError('This user has no active organisation to sign in to.')
    membership, org = row
    audit(actor, 'user.impersonate_start', 'Profile', user.id, {'email': user.email, 'organization': org.name},
          org_id=org.id)
    db.session.commit()
    session.clear()
    store_session({'user_id': str(user.id), 'email': user.email}, profile=user, membership=membership)
    session[IMPERSONATOR_KEY] = str(actor.id)
    return org


def stop_impersonation() -> Profile | None:
    """Return the session to the super admin who started impersonating."""
    from app.auth import store_session
    actor = get_user(session.get(IMPERSONATOR_KEY))
    target_id = session.get('user_id')
    session.clear()
    if actor is None or not actor.is_super_admin_flag or actor.is_banned:
        return None
    audit(actor, 'user.impersonate_end', 'Profile', target_id)
    db.session.commit()
    store_session({'user_id': str(actor.id), 'email': actor.email}, profile=actor)
    return actor


# ── Super admin accounts (CLI and own security settings) ──────────────────────

def create_super_admin(email: str, password: str, *, promote: bool = False) -> Profile:
    from werkzeug.security import generate_password_hash
    from app.auth import _normalize_email
    email = _normalize_email(email)
    if '@' not in email:
        raise SuperAdminError('Enter a valid email address.')
    if len(password or '') < 12:
        raise SuperAdminError('Use a password of at least 12 characters.')
    profile = Profile.query.filter_by(email=email).first()
    if profile is not None:
        if not promote:
            raise SuperAdminError(f'{email} already has an account. Re-run with --promote to make it a super admin.')
        if profile.is_super_admin_flag:
            raise SuperAdminError(f'{email} is already a super admin.')
        if Membership.query.filter_by(user_id=profile.id).first():
            raise SuperAdminError(f'{email} belongs to an organisation. A super admin belongs to none; '
                                  'use a separate email address.')
    else:
        profile = Profile(id=uuid.uuid4(), email=email, full_name=email.split('@')[0].title())
        db.session.add(profile)
    profile.password_hash = generate_password_hash(password)
    profile.is_super_admin_flag = True
    profile.is_verified = True
    profile.verified_at = profile.verified_at or utcnow()
    profile.org_id = None
    db.session.flush()
    audit(profile, 'superadmin.create', 'Profile', profile.id, {'email': email, 'via': 'cli', 'promoted': promote})
    db.session.commit()
    return profile


def enable_totp(actor, secret: str, code: str) -> None:
    from app.superadmin import totp
    if not totp.verify(secret, code):
        raise SuperAdminError('That code did not match. Check the time on your phone and try again.')
    actor.totp_secret = secret
    actor.totp_enabled = True
    audit(actor, 'superadmin.totp_enable', 'Profile', actor.id)
    db.session.commit()


def disable_totp(actor, code: str) -> None:
    from app.superadmin import totp
    if not actor.totp_enabled:
        raise SuperAdminError('Two-factor sign-in is not on.')
    if not totp.verify(actor.totp_secret, code):
        raise SuperAdminError('That code did not match.')
    actor.totp_secret = None
    actor.totp_enabled = False
    audit(actor, 'superadmin.totp_disable', 'Profile', actor.id)
    db.session.commit()


# ══════════════════════════════════════════════════════════════════════════════
# Console v2: overview, revenue, plans, search, bulk actions, exports
# ══════════════════════════════════════════════════════════════════════════════

_CAPTURED = ('captured', 'success')


def _monthly(sub: subscription) -> float:
    """Per-month value of one live subscription (yearly plans spread over 12)."""
    amount = float(sub.amount or (sub.plan.price if sub.plan else 0) or 0)
    return amount / 12 if sub.plan and sub.plan.is_yearly else amount


def _live_paid_subscriptions():
    return (subscription.query
            .filter(subscription.status.in_(('active', 'pending', 'halted')),
                    ~subscription.subscription_id.like('free\\_%', escape='\\')).all())


def weekly_signups(weeks: int = 12) -> list[dict]:
    """New user accounts per week, oldest first (super admins excluded)."""
    today = date.today()
    start = today - timedelta(days=today.weekday()) - timedelta(weeks=weeks - 1)   # a Monday
    rows = (db.session.query(Profile.created_at)
            .filter(Profile.is_super_admin_flag.is_(False),
                    Profile.created_at >= datetime.combine(start, datetime.min.time(), timezone.utc)).all())
    counts = [0] * weeks
    for (created,) in rows:
        if created is None:
            continue
        idx = (created.date() - start).days // 7
        if 0 <= idx < weeks:
            counts[idx] += 1
    return [{'week': start + timedelta(weeks=i), 'count': c} for i, c in enumerate(counts)]


def needs_attention() -> dict:
    from app.models import VendorAccount, payments
    week_ago = date.today() - timedelta(days=7)
    past_due = (db.session.query(subscription, Organization)
                .join(Organization, Organization.id == subscription.organization_id)
                .filter(subscription.status.in_(('pending', 'halted')), Organization.deleted_at.is_(None))
                .order_by(subscription.updated_at.desc()).limit(8).all())
    pending_vendors = (VendorAccount.query
                       .filter(VendorAccount.status == 'pending', VendorAccount.deleted_at.is_(None),
                               VendorAccount.submitted_at.isnot(None))
                       .order_by(VendorAccount.submitted_at).limit(8).all())
    failed = (payments.query.filter(payments.status == 'failed', payments.payment_date >= week_ago)
              .order_by(payments.payment_date.desc()).limit(8).all())
    granted_ending = (Organization.query
                      .filter(Organization.access_until.between(date.today(), date.today() + timedelta(days=7)),
                              Organization.deleted_at.is_(None))
                      .order_by(Organization.access_until).limit(8).all())
    return {'past_due': past_due, 'pending_vendors': pending_vendors, 'failed_payments': failed,
            'granted_ending': granted_ending,
            'total': len(past_due) + len(pending_vendors) + len(failed) + len(granted_ending)}


def pending_vendor_count() -> int:
    from app.models import VendorAccount
    return (VendorAccount.query.filter(VendorAccount.status == 'pending', VendorAccount.deleted_at.is_(None),
                                       VendorAccount.submitted_at.isnot(None)).count())


def revenue_summary() -> dict:
    from app.models import payments
    since = date.today() - timedelta(days=30)
    captured_30 = (db.session.query(func.coalesce(func.sum(payments.amount), 0))
                   .filter(payments.status.in_(_CAPTURED), payments.payment_date >= since).scalar())
    refunded_30 = (db.session.query(func.coalesce(func.sum(payments.amount_refunded), 0))
                   .filter(payments.payment_date >= since).scalar())
    all_time = (db.session.query(func.coalesce(func.sum(payments.amount), 0))
                .filter(payments.status.in_(_CAPTURED)).scalar())
    live = _live_paid_subscriptions()
    return {
        'mrr': round(sum(_monthly(s) for s in live if not s.cancel_at_period_end), 2),
        'revenue_30d': float(captured_30 or 0),
        'refunded_30d': float(refunded_30 or 0),
        'revenue_all_time': float(all_time or 0),
        'failed_30d': payments.query.filter(payments.status == 'failed', payments.payment_date >= since).count(),
        'paying_orgs': len({s.organization_id for s in live}),
    }


def dashboard_v2() -> dict:
    stats = dashboard_stats()
    stats.update(revenue_summary())
    stats['pending_vendors'] = pending_vendor_count()
    stats['signups'] = weekly_signups()
    stats['attention'] = needs_attention()
    return stats


PAYMENT_STATUSES = ('captured', 'failed', 'refunded', 'partially_refunded', 'authorized')
SUB_FILTERS = ('live', 'past_due', 'cancelling', 'ended', 'all')


def list_payments(status: str = '', q: str = '', page: int = 1):
    from app.models import payments
    query = (db.session.query(payments, Organization)
             .outerjoin(Organization, Organization.id == payments.organization_id))
    if status == 'captured':
        query = query.filter(payments.status.in_(_CAPTURED))
    elif status in PAYMENT_STATUSES:
        query = query.filter(payments.status == status)
    term = (q or '').strip()[:80]
    if term:
        like = f'%{term}%'
        query = query.filter(or_(Organization.name.ilike(like), payments.payment_id.ilike(like)))
    return query.order_by(payments.payment_date.desc(), payments.created_at.desc()).paginate(
        page=page, per_page=PER_PAGE, error_out=False)


def list_subscriptions(state: str = 'live', page: int = 1):
    query = (db.session.query(subscription, Organization)
             .join(Organization, Organization.id == subscription.organization_id)
             .filter(~subscription.subscription_id.like('free\\_%', escape='\\')))
    if state == 'live':
        query = query.filter(subscription.status == 'active', subscription.cancel_at_period_end.is_(False))
    elif state == 'past_due':
        query = query.filter(subscription.status.in_(('pending', 'halted')))
    elif state == 'cancelling':
        query = query.filter(subscription.status.in_(('active', 'pending', 'halted')),
                             subscription.cancel_at_period_end.is_(True))
    elif state == 'ended':
        query = query.filter(subscription.status.in_(('cancelled', 'completed', 'expired', 'replaced')))
    return query.order_by(subscription.updated_at.desc()).paginate(page=page, per_page=PER_PAGE, error_out=False)


# ── Plans ─────────────────────────────────────────────────────────────────────

def plan_overview() -> list[dict]:
    rows = (plans.query.filter(plans.audience == 'lab')
            .order_by(plans.is_active.desc(), plans.sort_order, plans.price).all())
    live = dict(db.session.query(subscription.plan_id, func.count(subscription.id))
                .filter(subscription.status.in_(('active', 'pending', 'halted')))
                .group_by(subscription.plan_id).all())
    granted = dict(db.session.query(Organization.access_plan_id, func.count(Organization.id))
                   .filter(Organization.access_until >= date.today())
                   .group_by(Organization.access_plan_id).all())
    return [{'plan': p, 'live': live.get(p.id, 0), 'granted': granted.get(p.id, 0)} for p in rows]


def toggle_plan(actor, plan: plans, field: str) -> bool:
    """Flip ``is_public`` (shown on the pricing page) or ``is_active`` (sellable).
    Existing subscribers are never affected. Returns the new value."""
    if field not in ('is_public', 'is_active'):
        raise SuperAdminError('Unknown setting.')
    if plan.is_free and field == 'is_active' and plan.is_active:
        raise SuperAdminError('The free plan is what organisations fall back to; it cannot be retired.')
    new = not getattr(plan, field)
    setattr(plan, field, new)
    audit(actor, f'plan.{field}', 'Plan', plan.id, {'plan': plan.name, 'code': plan.code, field: new})
    db.session.commit()
    return new


# What a customer is charged. Razorpay plans are immutable, so changing any of
# these on a plan that already has a Razorpay plan or subscribers creates a new
# plan row instead (see ``save_plan``).
PLAN_PRICE_FIELDS = ('price', 'tax_percent', 'billing_period')
PLAN_DETAIL_FIELDS = ('name', 'description', 'tier', 'features', 'max_user', 'max_items', 'storage_limit',
                      'sort_order', 'feature_overrides')
BILLING_PERIODS = ('monthly', 'yearly')
_PLAN_CODE_RE = re.compile(r'^[a-z][a-z0-9_]{1,39}$')


def parse_plan_form(form, creating: bool) -> dict:
    """Validate the plan editor's fields. Raises ``SuperAdminError`` with the first problem."""
    from decimal import Decimal, InvalidOperation

    def text(name, label, limit, required=False):
        value = (form.get(name) or '').strip()
        if required and not value:
            raise SuperAdminError(f'{label} is required.')
        if len(value) > limit:
            raise SuperAdminError(f'{label} must be at most {limit} characters.')
        return value or None

    def integer(name, label, low, high, blank=False):
        raw = (form.get(name) or '').strip()
        if not raw and blank:
            return None
        try:
            value = int(raw)
        except ValueError:
            raise SuperAdminError(f'{label} must be a whole number.') from None
        if not low <= value <= high:
            raise SuperAdminError(f'{label} must be between {low:,} and {high:,}.')
        return value

    def money(name, label, high):
        try:
            value = Decimal((form.get(name) or '').strip().replace(',', ''))
        except InvalidOperation:
            raise SuperAdminError(f'{label} must be a number.') from None
        if not value.is_finite() or not 0 <= value <= high:
            raise SuperAdminError(f'{label} must be between 0 and {high:,}.')
        return value.quantize(Decimal('0.01'))

    features = [line.strip() for line in (form.get('features') or '').splitlines() if line.strip()]
    if len(features) > 12 or any(len(f) > 200 for f in features):
        raise SuperAdminError('Use at most 12 feature lines of up to 200 characters each.')
    period = (form.get('billing_period') or '').strip().lower()
    if period not in BILLING_PERIODS:
        raise SuperAdminError('Choose monthly or yearly billing.')
    values = {
        'name': text('name', 'Name', 80, required=True),
        'description': text('description', 'Description', 300),
        'tier': text('tier', 'Tier', 40, required=True).lower(),
        'features': features,
        'max_user': integer('max_user', 'Users', 1, 100_000),
        'max_items': integer('max_items', 'Inventory items', 0, 100_000_000, blank=True),
        'storage_limit': integer('storage_limit', 'Storage', 0, 10_000_000),
        'sort_order': integer('sort_order', 'Sort order', -10_000, 10_000),
        'price': money('price', 'Price', Decimal('10000000')),
        'tax_percent': money('tax_percent', 'GST', Decimal('100')),
        'billing_period': period,
    }
    if form.get('feature_controls') == '1':
        values['feature_overrides'] = parse_feature_switches(form)
    if creating:
        code = (form.get('code') or '').strip().lower()
        if not _PLAN_CODE_RE.match(code):
            raise SuperAdminError('Code must start with a letter and use 2–40 lowercase letters, digits or _.')
        values['code'] = code
        values['is_public'] = form.get('is_public') == 'on'
    return values


def parse_feature_switches(form) -> dict | None:
    """``feat_<key>`` = on | off | (anything else: follow the default). None when nothing is switched."""
    from app.billing.features import FEATURES
    switches = {}
    for f in FEATURES:
        choice = (form.get(f'feat_{f.key}') or '').strip().lower()
        if choice in ('on', 'off'):
            switches[f.key] = choice == 'on'
    return switches or None


def org_feature_rows(org: Organization) -> list[dict]:
    """Each feature for one organisation: what applies now, and why."""
    from app.billing.access import entitlement
    from app.billing.features import FEATURES, LEVEL_NAMES, clean_overrides, feature_enabled, plan_level
    ent = entitlement(org.id)
    plan = ent.plan if ent else None
    org_switches = clean_overrides(org.feature_overrides)
    plan_switches = clean_overrides(getattr(plan, 'feature_overrides', None))
    rows = []
    for f in FEATURES:
        if f.key in org_switches:
            source = 'Organisation switch'
        elif f.key in plan_switches:
            source = f'Plan switch ({plan.name})'
        else:
            source = f'{LEVEL_NAMES[f.level]} and above · plan is {LEVEL_NAMES[plan_level(plan)]}'
        rows.append({'feature': f, 'enabled': feature_enabled(f.key, plan, org),
                     'plan_default': feature_enabled(f.key, plan), 'override': org_switches.get(f.key),
                     'source': source})
    return rows


def set_org_features(actor, org: Organization, form) -> int:
    """Save the organisation's feature switches. Returns how many features changed."""
    from app.billing.features import clean_overrides
    if org.deleted_at:
        raise SuperAdminError('This organisation has been deleted.')
    before = clean_overrides(org.feature_overrides)
    after = parse_feature_switches(form) or {}
    changed = {k: {'from': before.get(k), 'to': after.get(k)}
               for k in set(before) | set(after) if before.get(k) != after.get(k)}
    if not changed:
        raise SuperAdminError('Nothing was changed.')
    org.feature_overrides = after or None
    audit(actor, 'org.features', 'Organization', org.id, {'name': org.name, 'changes': changed}, org_id=org.id)
    db.session.commit()
    from app.billing.access import invalidate_cache
    invalidate_cache()
    return len(changed)


def plan_has_history(plan: plans) -> bool:
    """True once the plan can no longer be repriced in place."""
    return bool(plan.razorpay_plan_id) or db.session.query(
        subscription.query.filter(subscription.plan_id == plan.id).exists()).scalar()


def _price_changed(plan: plans, values: dict) -> bool:
    from decimal import Decimal
    return (Decimal(str(plan.price)) != values['price']
            or Decimal(str(plan.tax_percent or 0)) != values['tax_percent']
            or (plan.billing_period or '').lower() != values['billing_period'])


def _create_gateway_plan(plan: plans) -> bool:
    """Create the Razorpay plan for a paid, unsynced plan. Returns False when
    Razorpay is not configured (the plan stays 'Not synced'). A Razorpay
    failure rolls back the whole change."""
    from app.billing import razorpay_service
    if plan.is_free or plan.razorpay_plan_id or not plan.is_active:
        return True
    if not razorpay_service.is_configured():
        return False
    try:
        remote = razorpay_service.create_plan(plan)
    except (razorpay_service.GatewayError, razorpay_service.RazorpayConfigurationError) as exc:
        db.session.rollback()
        current_app.logger.warning('Razorpay plan create failed for %s: %s', plan.code or plan.name, exc)
        raise SuperAdminError('Razorpay could not create the plan, so nothing was changed. Try again later.') \
            from exc
    plan.razorpay_plan_id = remote['id']
    plan.razorpay_amount = int((remote.get('item') or {}).get('amount') or 0)
    return True


def save_plan(actor, plan: plans | None, values: dict) -> tuple[plans, list[str]]:
    """Create a lab plan (``plan`` is None) or edit one.

    Name, features and limits are edited in place: limits apply at once to
    everyone on the plan. Price, GST and billing period are edited in place only
    while nobody has bought the plan and it has no Razorpay plan. After that the
    current row is retired (renamed code, hidden, off sale; its subscribers keep
    it and keep renewing at their price) and a new row with the new price takes
    its code, place and visibility. Returns the plan now on sale and notes for
    the super admin.
    """
    from decimal import Decimal
    notes: list[str] = []
    if plan is not None and (plan.audience or 'lab') != 'lab':
        raise SuperAdminError('Only lab plans are edited here.')

    if plan is None:
        if values['price'] <= 0:
            raise SuperAdminError('A new plan must have a price. There is one free plan.')
        if plans.query.filter_by(code=values['code']).first():
            raise SuperAdminError(f'A plan with code "{values["code"]}" already exists.')
        target = plans(id=uuid.uuid4(), audience='lab', is_active=True, **values)
        db.session.add(target)
        action, details = 'plan.create', {k: values[k] for k in ('code', 'name', 'price', 'billing_period')}
    else:
        values.setdefault('feature_overrides', plan.feature_overrides)
        if plan.is_free:          # the free plan stays free; its pricing fields are not editable
            for k in PLAN_PRICE_FIELDS:
                values[k] = getattr(plan, k) if k != 'tax_percent' else Decimal(str(plan.tax_percent or 0))
        elif values['price'] <= 0:
            raise SuperAdminError('A paid plan cannot be made free. Retire it instead.')
        changes = {k: {'from': getattr(plan, k), 'to': values[k]} for k in PLAN_DETAIL_FIELDS + PLAN_PRICE_FIELDS
                   if (Decimal(str(getattr(plan, k) or 0)) != values[k] if k in ('price', 'tax_percent')
                       else getattr(plan, k) != values[k])}
        if not changes:
            raise SuperAdminError('Nothing was changed.')
        if _price_changed(plan, values) and plan_has_history(plan):
            code = plan.code
            plan.code = f'{code}@{utcnow():%Y%m%d%H%M%S}' if code else None
            db.session.flush()             # free the unique code before the new row takes it
            target = plans(id=uuid.uuid4(), code=code, audience=plan.audience, is_active=plan.is_active,
                           is_public=plan.is_public, **values)
            plan.is_active = plan.is_public = False
            db.session.add(target)
            action = 'plan.reprice'
            details = {'code': code, 'old_plan': str(plan.id), 'new_plan': str(target.id), 'changes': changes}
            notes.append('Existing subscribers stay on the old price; the old version is listed as retired.')
        else:
            for k, v in values.items():
                setattr(plan, k, v)
            if _price_changed(plan, values):
                plan.razorpay_amount = None
            target = plan
            action, details = 'plan.update', {'code': plan.code, 'changes': changes}
            if any(k in changes for k in ('max_user', 'max_items', 'storage_limit')):
                notes.append('The new limits apply now to every organisation on this plan.')
            if 'feature_overrides' in changes:
                notes.append('Feature changes apply now to every organisation on this plan.')

    db.session.flush()
    if not _create_gateway_plan(target):
        notes.append('Razorpay is not configured, so the plan cannot be bought yet (shown as Not synced).')
    audit(actor, action, 'Plan', target.id, details)
    db.session.commit()
    return target, notes


_GATEWAY_PLAN_RE = re.compile(r'^plan_[A-Za-z0-9]{6,40}$')


def link_gateway_plan(actor, plan: plans, razorpay_plan_id: str) -> None:
    """Attach a Razorpay plan made in the Razorpay dashboard to a plan that has none.

    Razorpay is asked for the plan first; it must charge exactly what LABCORE
    shows (price + GST, in INR) on the same cycle, or checkout would bill the
    customer a different amount.
    """
    from app.billing import razorpay_service
    from app.billing.pricing import quote
    rp_id = (razorpay_plan_id or '').strip()
    if plan.is_free:
        raise SuperAdminError('The free plan has no Razorpay plan.')
    if plan.razorpay_plan_id:
        raise SuperAdminError('This plan already has a Razorpay plan. Razorpay plans cannot be swapped once set.')
    if not _GATEWAY_PLAN_RE.match(rp_id):
        raise SuperAdminError('Enter the Razorpay plan id, which looks like plan_XXXXXXXXXXXXXX.')
    other = plans.query.filter_by(razorpay_plan_id=rp_id).first()
    if other:
        raise SuperAdminError(f'That Razorpay plan is already linked to {other.name} ({other.billing_period}).')
    try:
        remote = razorpay_service.fetch_plan(rp_id)
    except razorpay_service.RazorpayConfigurationError:
        raise SuperAdminError('Razorpay is not configured on this server.') from None
    except razorpay_service.GatewayError:
        raise SuperAdminError('Razorpay could not find that plan. Check the id and that the server uses the same '
                              'Razorpay account and mode (test or live).') from None
    item = remote.get('item') or {}
    amount = int(item.get('amount') or 0)
    expected = quote(plan).total_paise
    period = 'yearly' if plan.is_yearly else 'monthly'
    problems = []
    if amount != expected:
        problems.append(f'it charges ₹{amount / 100:,.2f} but this plan costs ₹{expected / 100:,.2f} including GST')
    if (item.get('currency') or 'INR') != 'INR':
        problems.append(f'its currency is {item.get("currency")}')
    if remote.get('period') != period or int(remote.get('interval') or 1) != 1:
        problems.append(f'it bills every {remote.get("interval")} {remote.get("period")}, not {period}')
    if problems:
        raise SuperAdminError('That Razorpay plan does not match: ' + '; '.join(problems) + '.')
    plan.razorpay_plan_id, plan.razorpay_amount = rp_id, amount
    audit(actor, 'plan.link', 'Plan', plan.id, {'code': plan.code, 'razorpay_plan_id': rp_id, 'amount': amount})
    db.session.commit()


def sync_plan(actor, plan: plans) -> None:
    """Create the missing Razorpay plan for a paid plan that is on sale."""
    if plan.is_free or not plan.is_active:
        raise SuperAdminError('Only paid plans that are on sale are synced with Razorpay.')
    if plan.razorpay_plan_id:
        raise SuperAdminError('This plan already has a Razorpay plan.')
    if not _create_gateway_plan(plan):
        raise SuperAdminError('Razorpay is not configured on this server.')
    audit(actor, 'plan.sync', 'Plan', plan.id, {'code': plan.code, 'razorpay_plan_id': plan.razorpay_plan_id})
    db.session.commit()


# ── Global search ─────────────────────────────────────────────────────────────

def global_search(q: str, limit: int = 10) -> dict:
    from app.models import VendorAccount
    term = (q or '').strip()[:80]
    if len(term) < 2:
        return {'orgs': [], 'users': [], 'vendors': [], 'term': term}
    like = f'%{term}%'
    orgs = (Organization.query.filter(or_(Organization.name.ilike(like), Organization.slug.ilike(like)))
            .order_by(Organization.name).limit(limit).all())
    users = (Profile.query.filter(or_(Profile.email.ilike(like), Profile.full_name.ilike(like)))
             .order_by(Profile.email).limit(limit).all())
    vendors = (VendorAccount.query
               .filter(VendorAccount.deleted_at.is_(None),
                       or_(VendorAccount.business_name.ilike(like), VendorAccount.email.ilike(like),
                           VendorAccount.id_number.ilike(like)))
               .order_by(VendorAccount.business_name).limit(limit).all())
    return {'orgs': orgs, 'users': users, 'vendors': vendors, 'term': term}


# ── Bulk actions ──────────────────────────────────────────────────────────────

USER_BULK_ACTIONS = {'ban': 'Ban', 'unban': 'Unban', 'force_reset': 'Force password reset'}
ORG_BULK_ACTIONS = {'suspend': 'Suspend', 'reactivate': 'Reactivate'}
BULK_LIMIT = 100


def _ids(raw) -> list:
    out = []
    for value in list(raw or [])[:BULK_LIMIT]:
        try:
            out.append(uuid.UUID(str(value)))
        except ValueError:
            continue
    return out


def bulk_users(actor, action: str, ids, reason: str = '') -> tuple[int, list[str]]:
    """Apply one action to many users. Returns (done, [refusals])."""
    if action not in USER_BULK_ACTIONS:
        raise SuperAdminError('Choose an action.')
    done, problems = 0, []
    for user in Profile.query.filter(Profile.id.in_(_ids(ids))).all():
        try:
            if action == 'ban':
                ban_user(actor, user, reason)
            elif action == 'unban':
                unban_user(actor, user)
            else:
                force_password_reset(actor, user)
            done += 1
        except SuperAdminError as e:
            db.session.rollback()
            problems.append(f'{user.email}: {e.message}')
    return done, problems


def bulk_orgs(actor, action: str, ids, reason: str = '') -> tuple[int, list[str]]:
    if action not in ORG_BULK_ACTIONS:
        raise SuperAdminError('Choose an action.')
    done, problems = 0, []
    for org in Organization.query.filter(Organization.id.in_(_ids(ids))).all():
        try:
            if action == 'suspend':
                suspend_org(actor, org, reason)
            else:
                reactivate_org(actor, org)
            done += 1
        except SuperAdminError as e:
            db.session.rollback()
            problems.append(f'{org.name}: {e.message}')
    return done, problems


def verify_email(actor, user: Profile) -> None:
    if user.is_verified:
        raise SuperAdminError('This email address is already verified.')
    user.is_verified = True
    user.verified_at = utcnow()
    audit(actor, 'user.verify_email', 'Profile', user.id, {'email': user.email})
    db.session.commit()


# ── CSV exports ───────────────────────────────────────────────────────────────

EXPORT_LIMIT = 50_000


def _cell(value) -> str:
    """Neutralise spreadsheet formulas (CSV injection)."""
    text = '' if value is None else str(value)
    return "'" + text if text[:1] in ('=', '+', '-', '@', '\t', '\r') else text


def export_rows(kind: str, args) -> tuple[list[str], list[list]]:
    if kind == 'organizations':
        query = Organization.query.order_by(Organization.created_at.desc()).limit(EXPORT_LIMIT)
        orgs = query.all()
        counts = _member_counts([o.id for o in orgs])
        header = ['id', 'name', 'slug', 'state', 'users', 'plan', 'subscription', 'ends', 'created']
        rows = []
        for o in orgs:
            s = subscription_summary(o)
            state = 'deleted' if o.deleted_at else ('active' if o.is_active else 'suspended')
            rows.append([o.id, o.name, o.slug, state, counts.get(o.id, 0), s.plan_name, s.status, s.ends_at,
                         o.created_at])
        return header, rows
    if kind == 'users':
        org_ids = _ids([args.get('org')])
        users = users_query(args.get('q', ''), org_ids[0] if org_ids else None, args.get('role', ''),
                            args.get('banned', '')).limit(EXPORT_LIMIT).all()
        members = memberships_for([u.id for u in users])
        header = ['id', 'email', 'name', 'organisations', 'super_admin', 'banned', 'verified', 'last_login', 'joined']
        return header, [[u.id, u.email, u.full_name,
                         '; '.join(f'{o.name} ({m.role})' for m, o in members.get(u.id, [])),
                         u.is_super_admin_flag, u.is_banned, u.is_verified, u.last_login_at, u.created_at]
                        for u in users]
    if kind == 'audit':
        q = AuditLog.query.filter(AuditLog.action.like('platform.%')).order_by(AuditLog.created_at.desc())
        entries = q.limit(EXPORT_LIMIT).all()
        emails = {p.id: p.email for p in Profile.query.filter(
            Profile.id.in_({e.user_id for e in entries if e.user_id})).all()} if entries else {}
        header = ['when', 'actor', 'action', 'target_type', 'target_id', 'details', 'ip']
        return header, [[e.created_at, emails.get(e.user_id, e.user_id), e.action, e.table_name, e.record_id,
                         e.new_data, e.ip_address] for e in entries]
    raise SuperAdminError('Unknown export.')


def export_csv(actor, kind: str, args) -> str:
    import csv
    import io
    header, rows = export_rows(kind, args)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    for row in rows:
        writer.writerow([_cell(v) for v in row])
    audit(actor, f'export.{kind}', 'Export', None, {'rows': len(rows)})
    db.session.commit()
    return buf.getvalue()
