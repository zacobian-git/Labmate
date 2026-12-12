"""Which plan tier unlocks which feature, and the super admin switches on top.

Plans are rows in the database, and their ``tier`` is free text (the live
catalogue uses ``legacy_free``/``legacy_basic``/…, the seed uses ``free``/``lab``/
``pro``). ``plan_level`` maps any of them onto four ordered levels:

    0 free · 1 basic · 2 pro · 3 enterprise

Whether an organisation has a feature is decided in this order:

1. ``Organization.feature_overrides[key]`` – a super admin switch for that lab;
2. ``plans.feature_overrides[key]``        – a super admin switch for the plan;
3. the feature's level against the plan's level.

Limits (users, items, storage) stay on the plan row. The free plan's monthly
request and purchase order caps are features too ("unlimited_*"), so a super
admin can lift them for a plan or an organisation.

Account emails (verification, password reset, invitations, billing receipts)
are never gated: an organisation must always be able to sign in and pay.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from functools import wraps
from typing import Callable

FREE, BASIC, PRO, ENTERPRISE = 0, 1, 2, 3

LEVEL_NAMES = {FREE: 'Free', BASIC: 'Basic', PRO: 'Pro', ENTERPRISE: 'Enterprise'}

# Monthly creation caps for organisations without the matching "unlimited_*" feature.
MONTHLY_LIMITS = {'requests': 20, 'purchase_orders': 10}

# Tier words seen in plan rows, after dropping a ``legacy_`` prefix.
_TIER_WORDS = {
    'free': FREE, 'starter': FREE, 'trial': FREE,
    'basic': BASIC, 'lab': BASIC, 'team': BASIC, 'standard': BASIC,
    'pro': PRO, 'professional': PRO, 'growth': PRO,
    'enterprise': ENTERPRISE, 'business': ENTERPRISE, 'institution': ENTERPRISE,
}


@dataclass(frozen=True)
class Feature:
    key: str
    level: int
    label: str
    description: str
    icon: str
    kind: str = 'module'        # module | limit | email


# Order matters: pricing, landing and super admin pages list features in this order.
FEATURES: tuple[Feature, ...] = (
    # ── Free ─────────────────────────────────────────────────────────────────
    Feature('inventory', FREE, 'Inventory & stock tracking',
            'Items, stock levels, expiry dates and every stock movement.', 'fa-boxes-stacked'),
    Feature('starter_catalog', FREE, 'Ready-made categories & locations',
            'Start with common lab categories and storage locations already set up.', 'fa-tags'),
    Feature('requests', FREE, 'Item requests & approvals',
            'Members raise requests; admins approve them and turn them into purchase orders.', 'fa-clipboard-list'),
    Feature('purchase_orders', FREE, 'Purchase orders & vendors',
            'Your vendor directory, PO drafting, PDF export and goods receipt.', 'fa-file-invoice'),
    Feature('projects', FREE, 'Projects & spend tracking',
            'Group requests and purchase orders by project and watch spend per project.', 'fa-diagram-project'),
    Feature('expiry_tracking', FREE, 'Low-stock & expiry tracking',
            'Reorder levels, expiry dates and in-app alerts when stock runs low.', 'fa-hourglass-half'),
    # ── Basic ────────────────────────────────────────────────────────────────
    Feature('unlimited_requests', BASIC, 'Unlimited item requests',
            f'The free plan allows {MONTHLY_LIMITS["requests"]} new requests a month.', 'fa-infinity', kind='limit'),
    Feature('unlimited_purchase_orders', BASIC, 'Unlimited purchase orders',
            f'The free plan allows {MONTHLY_LIMITS["purchase_orders"]} new purchase orders a month.', 'fa-infinity',
            kind='limit'),
    Feature('manage_categories', BASIC, 'Custom categories & locations',
            'Create your own categories, storage locations, rooms and shelves.', 'fa-folder-tree'),
    Feature('bills', BASIC, 'Bills & payments',
            'Record vendor bills, attach invoices and track what is paid and due.', 'fa-receipt'),
    Feature('marketplace', BASIC, 'Vendor marketplace',
            'Find verified suppliers, link them to your lab and order from them directly.', 'fa-store'),
    Feature('bulk_import', BASIC, 'Excel / CSV import',
            'Bring an existing inventory spreadsheet in, in one step.', 'fa-file-import'),
    Feature('usage_report', BASIC, 'Usage & consumption reports',
            'See what is consumed, by whom and how fast.', 'fa-chart-column'),
    Feature('scanning', BASIC, 'QR labels & phone scanning',
            'Print QR labels for items, lots, samples, boxes and instruments; scan them with a phone camera '
            'or barcode reader to open the record or record use.', 'fa-qrcode'),
    # ── Pro ──────────────────────────────────────────────────────────────────
    Feature('equipment', PRO, 'Equipment & bookings',
            'An instrument register with service and calibration dates and a shared booking calendar.',
            'fa-microscope'),
    Feature('excel_export', PRO, 'Export to Excel',
            'Download your whole inventory as a spreadsheet.', 'fa-file-export'),
    Feature('tasks', PRO, 'Project task boards',
            'Kanban boards, task lists, assignees, due dates and sub-tasks inside every project.', 'fa-table-columns'),
    Feature('financial_reports', PRO, 'Financial overview',
            'Spend by month, vendor and project, with outstanding bills.', 'fa-indian-rupee-sign'),
    Feature('lots', PRO, 'Lot & batch tracking',
            'Stock per lot with its own expiry and certificate of analysis; the lot that expires first is used first.',
            'fa-layer-group'),
    Feature('samples', PRO, 'Sample & freezer storage',
            'Freezers, racks and box grids showing where every tube is, with thaw counts and sample history.',
            'fa-vials'),
    # ── Enterprise ───────────────────────────────────────────────────────────
    Feature('audit_trail', ENTERPRISE, 'Audit trail (GxP)',
            'A tamper-evident record of who changed what, and when.', 'fa-shield-halved'),
    Feature('custom_permissions', ENTERPRISE, 'Fine-grained permissions',
            'Tune what each member can see and do.', 'fa-user-lock'),

    # ── Email notifications ──────────────────────────────────────────────────
    Feature('email_requests', BASIC, 'Request emails',
            'Admins are emailed about new requests; requesters about approvals and denials.',
            'fa-envelope', kind='email'),
    Feature('email_purchase_orders', PRO, 'Purchase order emails',
            'Admins are emailed when a purchase order is sent.', 'fa-envelope-open-text', kind='email'),
    Feature('email_low_stock', PRO, 'Low-stock alert emails',
            'Admins are emailed when an item falls below its reorder level.', 'fa-bell', kind='email'),
    Feature('email_expiry_digest', ENTERPRISE, 'Weekly expiry digest',
            'A Monday email listing items that have expired or expire soon.', 'fa-calendar-week', kind='email'),
)

_BY_KEY = {f.key: f for f in FEATURES}

KIND_LABELS = {'module': 'Modules', 'limit': 'Usage', 'email': 'Email notifications'}


def feature(key: str) -> Feature:
    return _BY_KEY[key]


def is_feature(key: str) -> bool:
    return key in _BY_KEY


# ── Levels ────────────────────────────────────────────────────────────────────

def plan_level(plan) -> int:
    """The feature level a plan row grants."""
    if plan is None:
        return FREE
    for raw in (plan.tier, plan.code, plan.name):
        word = (raw or '').strip().lower()
        if word.startswith('legacy_'):
            word = word[len('legacy_'):]
        for part in word.replace('-', '_').replace(' ', '_').split('_'):
            if part in _TIER_WORDS:
                level = _TIER_WORDS[part]
                # A paid plan never counts as free, whatever it is called.
                return level if level > FREE or plan.is_free else BASIC
    return FREE if plan.is_free else BASIC


def clean_overrides(raw) -> dict[str, bool]:
    """Known feature keys only, as booleans. Tolerates None and JSON stored as text."""
    if isinstance(raw, str):
        import json
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    if not isinstance(raw, dict):
        return {}
    return {k: bool(v) for k, v in raw.items() if k in _BY_KEY}


def feature_enabled(key: str, plan=None, org=None) -> bool:
    """Is ``key`` on for an organisation (``org`` may be None) on ``plan``?"""
    for source in (org, plan):
        overrides = clean_overrides(getattr(source, 'feature_overrides', None)) if source is not None else {}
        if key in overrides:
            return overrides[key]
    return plan_level(plan) >= _BY_KEY[key].level


def plan_feature_states(plan) -> list[tuple[Feature, bool, bool]]:
    """Every feature with (included on this plan, switched by a super admin)."""
    overrides = clean_overrides(getattr(plan, 'feature_overrides', None)) if plan is not None else {}
    return [(f, feature_enabled(f.key, plan), f.key in overrides) for f in FEATURES]


# ── Per organisation ──────────────────────────────────────────────────────────

def _org_id(org_id=None):
    from flask import g
    return org_id or (g.org.id if g.get('org') else None)


def _org_and_plan(org_id=None):
    from app.billing.access import entitlement
    from app.extensions import db
    from app.models import Organization
    org_id = _org_id(org_id)
    if not org_id:
        return None, None
    ent = entitlement(org_id)
    return db.session.get(Organization, org_id), (ent.plan if ent else None)


def org_level(org_id=None) -> int:
    return plan_level(_org_and_plan(org_id)[1])


def has_feature(key: str, org_id=None) -> bool:
    org, plan = _org_and_plan(org_id)
    return feature_enabled(key, plan, org)


def required_plan_name(key: str) -> str:
    return LEVEL_NAMES[_BY_KEY[key].level]


def upgrade_message(key: str) -> str:
    f = _BY_KEY[key]
    return f'{f.label} is available on the {LEVEL_NAMES[f.level]} plan and above. Upgrade to unlock it.'


def features_by_level(kind=None) -> dict[int, list[Feature]]:
    kinds = (kind,) if isinstance(kind, str) else kind
    out: dict[int, list[Feature]] = {lvl: [] for lvl in LEVEL_NAMES}
    for f in FEATURES:
        if kinds is None or f.kind in kinds:
            out[f.level].append(f)
    return out


# ── Monthly creation limits ───────────────────────────────────────────────────

_LIMIT_FEATURE = {'requests': 'unlimited_requests', 'purchase_orders': 'unlimited_purchase_orders'}


def _month_start() -> datetime:
    now = datetime.now(timezone.utc)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def monthly_usage(kind: str, org_id=None) -> int:
    from app.models import NewItemRequest, PurchaseRecord
    org_id = _org_id(org_id)
    start = _month_start()
    if kind == 'requests':
        return NewItemRequest.for_org(org_id).filter(NewItemRequest.date_requested >= start).count()
    return PurchaseRecord.for_org(org_id).filter(PurchaseRecord.recorded_at >= start).count()


def quota(kind: str, org_id=None) -> dict | None:
    """``None`` if unlimited, else {'limit', 'used', 'remaining'} for this calendar month."""
    if has_feature(_LIMIT_FEATURE[kind], org_id):
        return None
    limit = MONTHLY_LIMITS[kind]
    used = monthly_usage(kind, org_id)
    return {'limit': limit, 'used': used, 'remaining': max(0, limit - used)}


def quota_allows(kind: str, adding: int = 1, org_id=None) -> bool:
    q = quota(kind, org_id)
    return q is None or q['remaining'] >= adding


def quota_message(kind: str, org_id=None) -> str:
    q = quota(kind, org_id) or {'limit': MONTHLY_LIMITS[kind], 'remaining': 0}
    noun = 'item requests' if kind == 'requests' else 'purchase orders'
    left = f' You have {q["remaining"]} left.' if q['remaining'] else ''
    return (f'The free plan allows {q["limit"]} new {noun} a month.{left} '
            f'Upgrade to {required_plan_name(_LIMIT_FEATURE[kind])} for unlimited {noun}.')


# ── Route helpers ─────────────────────────────────────────────────────────────

def _wants_json() -> bool:
    from flask import request
    return (request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
            or (request.accept_mimetypes.accept_json and not request.accept_mimetypes.accept_html))


def blocked_response(key: str, message: str | None = None):
    """What a gated view returns when the organisation's plan does not include ``key``."""
    from flask import flash, jsonify, redirect, url_for
    message = message or upgrade_message(key)
    if _wants_json():
        return jsonify({'error': message, 'message': message, 'status': 'error',
                        'upgrade_url': url_for('billing.pricing')}), 402
    flash(message, 'warning')
    return redirect(url_for('billing.pricing', feature=key))


def feature_required(key: str) -> Callable:
    """Route decorator: send organisations without the feature to the pricing page."""
    if key not in _BY_KEY:
        raise KeyError(f'Unknown feature {key!r}')

    def decorator(view: Callable) -> Callable:
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not has_feature(key):
                return blocked_response(key)
            return view(*args, **kwargs)
        return wrapped
    return decorator
