"""Organisation entitlements: which plan's limits apply right now.

Policy
------
* A paid plan applies while ``today <= paid_through + grace``. ``paid_through``
  only advances when Razorpay reports a paid cycle, so nothing the browser does
  can extend it.
* The grace period (``BILLING_GRACE_DAYS``, default 5) covers a renewal webhook
  that is late and Razorpay's automatic retries (subscription ``pending`` and
  ``halted``). After it, the organisation falls back to the free plan.
* A cancelled or completed subscription keeps its paid plan until the end of
  the paid cycle, without grace.
* Data is never deleted on downgrade; over-limit organisations just cannot add
  more users or items until they upgrade or tidy up.
* A platform super admin can grant a plan without payment (trial, extension or
  complimentary plan) through ``Organization.access_until``/``access_plan_id``.
  The grant applies only when no paid subscription does; its state is
  ``granted`` and there is nothing for the customer to cancel.

Reading an entitlement never writes to the database.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from flask import current_app, g

from app.models import Membership, plans, subscription

# Used only if the database has no free plan at all.
FALLBACK_LIMITS = {'max_user': 2, 'max_items': 100, 'storage_limit': 100}

_PAID_STATES = ('active', 'pending', 'halted', 'paused', 'cancelled', 'completed')


@dataclass
class Entitlement:
    plan: plans | None
    subscription: subscription | None = None     # the paid subscription granting access, if any
    paid_through: date | None = None
    grace_until: date | None = None
    state: str = 'free'                          # paid | grace | granted | free
    notes: list[str] = field(default_factory=list)

    @property
    def is_paid(self) -> bool:
        return self.state in ('paid', 'grace')

    @property
    def is_granted(self) -> bool:
        return self.state == 'granted'

    @property
    def payment_issue(self) -> bool:
        return bool(self.subscription and self.subscription.status in ('pending', 'halted'))

    def limit(self, name: str):
        if self.plan is None:
            return FALLBACK_LIMITS[name]
        return getattr(self.plan, name)


def _org_id(org_id=None):
    return org_id or (g.org.id if g.get('org') else None)


def grace_days() -> int:
    try:
        return max(0, int(current_app.config.get('BILLING_GRACE_DAYS', 5)))
    except (TypeError, ValueError):
        return 5


def free_plan() -> plans | None:
    p = plans.query.filter_by(code='free', is_active=True, audience='lab').first()
    if p:
        return p
    return (plans.query.filter(plans.price == 0, plans.is_active.is_(True), plans.audience == 'lab')
            .order_by(plans.sort_order, plans.created_at).first())


def entitlement(org_id=None, today: date | None = None) -> Entitlement | None:
    org = _org_id(org_id)
    if not org:
        return None
    cache = g.setdefault('_billing_entitlements', {})
    if today is None and org in cache:
        return cache[org]
    today = today or date.today()
    grace = timedelta(days=grace_days())

    ent = None
    rows = (subscription.query
            .filter(subscription.organization_id == org,
                    subscription.status.in_(_PAID_STATES + ('replaced',)),
                    subscription.paid_through.isnot(None))
            .order_by(subscription.paid_through.desc(), subscription.created_at.desc())
            .all())
    for row in rows:
        if row.is_free:
            continue
        ended = row.status in ('cancelled', 'completed', 'replaced', 'paused')
        # A replaced subscription still covers the cycle it was paid for, but
        # only until its successor is live.
        if row.status == 'replaced' and any(r.status in ('active', 'pending', 'halted') and r.id != row.id
                                            for r in rows):
            continue
        until = row.paid_through if ended else row.paid_through + grace
        if today <= until:
            in_period = today <= row.paid_through and row.status in ('active', 'cancelled', 'completed', 'replaced')
            ent = Entitlement(plan=row.plan, subscription=row, paid_through=row.paid_through,
                              grace_until=None if ended else row.paid_through + grace,
                              state='paid' if in_period else 'grace')
            break

    if ent is None:
        ent = _granted(org, today)

    if ent is None:
        legacy_free = (subscription.query
                       .filter(subscription.organization_id == org, subscription.status == 'active',
                               subscription.subscription_id.like('free_%'))
                       .order_by(subscription.created_at.desc()).first())
        # The current free plan applies; a legacy free row only matters if none is on sale.
        ent = Entitlement(plan=free_plan() or (legacy_free.plan if legacy_free else None), state='free')
    cache[org] = ent
    return ent


def _granted(org_id, today: date) -> Entitlement | None:
    """Access granted by a super admin, if it covers ``today``."""
    from app.extensions import db
    from app.models import Organization
    org = db.session.get(Organization, org_id)
    if not org or not org.access_until or not org.access_plan or today > org.access_until:
        return None
    return Entitlement(plan=org.access_plan, paid_through=org.access_until, state='granted',
                       notes=['Granted by the platform administrator'])


def invalidate_cache() -> None:
    g.pop('_billing_entitlements', None)


# ── Compatibility helpers used across the app ─────────────────────────────────

def user_can_add_member(org_id=None) -> bool:
    org = _org_id(org_id)
    ent = entitlement(org)
    if not ent:
        return False
    return Membership.query.filter_by(organization_id=org).count() < ent.limit('max_user')


def user_can_add_inventory_item(org_id=None) -> bool:
    org = _org_id(org_id)
    ent = entitlement(org)
    if not ent:
        return False
    max_items = ent.limit('max_items')
    if max_items is None:
        return True
    from app.models import InventoryItem
    return InventoryItem.for_org(org).count() < max_items


def user_can_upload(org_id=None) -> bool:
    ent = entitlement(org_id)
    return bool(ent and (ent.limit('storage_limit') or 0) > 0)


def get_plan_quotas(org_id=None) -> dict:
    org = _org_id(org_id)
    ent = entitlement(org)
    if not ent:
        return {}
    from app.models import InventoryItem
    current_users = Membership.query.filter_by(organization_id=org).count()
    current_items = InventoryItem.for_org(org).count()
    max_users, max_items = ent.limit('max_user'), ent.limit('max_items')
    return {
        'entitlement': ent,
        'plan': ent.plan,
        'subscription': ent.subscription,
        'plan_name': ent.plan.name if ent.plan else 'Free',
        'current_users': current_users,
        'max_users': max_users,
        'can_add_user': current_users < max_users,
        'current_items': current_items,
        'max_items': max_items,
        'can_add_item': current_items < max_items if max_items is not None else True,
        'storage_limit_mb': ent.limit('storage_limit'),
        'features': (ent.plan.features or []) if ent.plan else [],
    }
