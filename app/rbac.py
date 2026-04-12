"""
app/rbac.py  (v2) — DB-backed dynamic RBAC
===========================================
All previous functionality is preserved.  New in v2:

  * ``PERMISSION_LABELS``  – human-readable name for every permission constant
  * ``PERMISSION_GROUPS``  – permission constants grouped for the matrix UI
  * ``get_db_permissions(role)`` – reads permission set from DB with
    request-level caching (one SELECT per role per request at most)
  * ``seed_permissions_to_db()``  – one-time seeding from static config
  * ``RBACMixin.can()`` now queries DB instead of the static dict, so
    changes made via the admin panel take effect immediately
"""

from __future__ import annotations

# ── 1. Permission constants ────────────────────────────────────────────────────

class P:
    """Namespace of all permission strings."""

    # Inventory
    INVENTORY_VIEW   = "inventory:view"
    INVENTORY_CREATE = "inventory:create"
    INVENTORY_EDIT   = "inventory:edit"
    INVENTORY_DELETE = "inventory:delete"
    INVENTORY_IMPORT = "inventory:import"
    INVENTORY_EXPORT = "inventory:export"

    # Categories
    CATEGORY_VIEW   = "category:view"
    CATEGORY_CREATE = "category:create"
    CATEGORY_EDIT   = "category:edit"
    CATEGORY_DELETE = "category:delete"

    # Stock movements
    STOCK_VIEW    = "stock:view"
    STOCK_MOVE    = "stock:move"
    STOCK_APPROVE = "stock:approve"

    # Purchase orders
    PO_VIEW    = "purchase_order:view"
    PO_CREATE  = "purchase_order:create"
    PO_EDIT    = "purchase_order:edit"
    PO_DELETE  = "purchase_order:delete"
    PO_RECEIVE = "purchase_order:receive"
    PO_EXPORT  = "purchase_order:export"

    # Vendors
    VENDOR_VIEW   = "vendor:view"
    VENDOR_CREATE = "vendor:create"
    VENDOR_EDIT   = "vendor:edit"
    VENDOR_DELETE = "vendor:delete"

    # Bills / Finance
    BILL_VIEW   = "bill:view"
    BILL_CREATE = "bill:create"
    BILL_EDIT   = "bill:edit"
    BILL_DELETE = "bill:delete"

    # Financial reports
    REPORT_FINANCIAL = "report:financial"
    REPORT_INVENTORY = "report:inventory"
    REPORT_USAGE     = "report:usage"
    REPORT_EXPIRY    = "report:expiry"

    # Item requests
    REQUEST_VIEW    = "request:view"
    REQUEST_CREATE  = "request:create"
    REQUEST_APPROVE = "request:approve"
    REQUEST_DELETE  = "request:delete"

    # Equipment
    EQUIPMENT_VIEW   = "equipment:view"
    EQUIPMENT_BOOK   = "equipment:book"
    EQUIPMENT_MANAGE = "equipment:manage"

    # User management
    USER_VIEW   = "user:view"
    USER_CREATE = "user:create"
    USER_EDIT   = "user:edit"
    USER_DELETE = "user:delete"

    # Audit log
    AUDIT_LOG_VIEW = "audit_log:view"

    # System settings
    SYSTEM_SETTINGS = "system:settings"


# ── 2. Role → permissions mapping (static defaults / seed source) ──────────────

_INV_FULL    = {P.INVENTORY_VIEW, P.INVENTORY_CREATE, P.INVENTORY_EDIT,
                P.INVENTORY_DELETE, P.INVENTORY_IMPORT, P.INVENTORY_EXPORT}
_INV_READONLY = {P.INVENTORY_VIEW, P.INVENTORY_EXPORT}
_INV_STAFF   = {P.INVENTORY_VIEW, P.INVENTORY_CREATE, P.INVENTORY_EXPORT}

_CAT_FULL    = {P.CATEGORY_VIEW, P.CATEGORY_CREATE, P.CATEGORY_EDIT, P.CATEGORY_DELETE}
_CAT_READONLY = {P.CATEGORY_VIEW}
_CAT_STAFF   = {P.CATEGORY_VIEW, P.CATEGORY_CREATE}

_STOCK_FULL  = {P.STOCK_VIEW, P.STOCK_MOVE, P.STOCK_APPROVE}
_STOCK_STAFF = {P.STOCK_VIEW, P.STOCK_MOVE}

_PO_FULL     = {P.PO_VIEW, P.PO_CREATE, P.PO_EDIT, P.PO_DELETE, P.PO_RECEIVE, P.PO_EXPORT}
_PO_READONLY = {P.PO_VIEW, P.PO_EXPORT}
_PO_STAFF    = {P.PO_VIEW, P.PO_CREATE, P.PO_EXPORT}

_VENDOR_FULL    = {P.VENDOR_VIEW, P.VENDOR_CREATE, P.VENDOR_EDIT, P.VENDOR_DELETE}
_VENDOR_READONLY = {P.VENDOR_VIEW}

_BILL_FULL   = {P.BILL_VIEW, P.BILL_CREATE, P.BILL_EDIT, P.BILL_DELETE}

_REPORTS_ALL = {P.REPORT_FINANCIAL, P.REPORT_INVENTORY, P.REPORT_USAGE, P.REPORT_EXPIRY}
_REPORTS_INV = {P.REPORT_INVENTORY, P.REPORT_USAGE, P.REPORT_EXPIRY}

_REQ_FULL    = {P.REQUEST_VIEW, P.REQUEST_CREATE, P.REQUEST_APPROVE, P.REQUEST_DELETE}
_REQ_STAFF   = {P.REQUEST_VIEW, P.REQUEST_CREATE}
_REQ_READONLY = {P.REQUEST_VIEW}

_EQ_FULL  = {P.EQUIPMENT_VIEW, P.EQUIPMENT_BOOK, P.EQUIPMENT_MANAGE}
_EQ_BOOK  = {P.EQUIPMENT_VIEW, P.EQUIPMENT_BOOK}
_EQ_VIEW  = {P.EQUIPMENT_VIEW}

_USER_FULL = {P.USER_VIEW, P.USER_CREATE, P.USER_EDIT, P.USER_DELETE}

# This dict is the canonical DEFAULT config – also used to seed the DB
ROLE_PERMISSIONS: dict[str, set[str]] = {

    "super_admin": set(v for k, v in vars(P).items()
                       if not k.startswith("_") and isinstance(v, str)),

    "admin": (
        _INV_FULL | _CAT_FULL | _STOCK_FULL |
        _PO_FULL  | _VENDOR_FULL | _BILL_FULL |
        _REPORTS_ALL | _REQ_FULL | _EQ_FULL |
        _USER_FULL | {P.AUDIT_LOG_VIEW, P.SYSTEM_SETTINGS}
    ),

    "lab_manager": (
        _INV_FULL | _CAT_FULL | _STOCK_FULL |
        _PO_FULL  | _VENDOR_FULL | _BILL_FULL |
        _REPORTS_ALL | _REQ_FULL | _EQ_FULL |
        {P.AUDIT_LOG_VIEW}
    ),

    "purchase_manager": (
        _INV_READONLY | _CAT_READONLY | _STOCK_FULL |
        _PO_FULL  | _VENDOR_FULL | _BILL_FULL |
        _REPORTS_ALL | _REQ_FULL | _EQ_BOOK
    ),

    "staff": (
        _INV_STAFF | _CAT_STAFF | _STOCK_STAFF |
        _PO_STAFF  | _VENDOR_READONLY |
        _REQ_STAFF | _EQ_BOOK |
        _REPORTS_INV
    ),

    "viewer": (
        _INV_READONLY | _CAT_READONLY | {P.STOCK_VIEW} |
        _PO_READONLY  | _VENDOR_READONLY |
        _REQ_READONLY | _EQ_VIEW
    ),
}


# ── 3. Human-readable metadata ─────────────────────────────────────────────────

ROLE_LABELS: dict[str, str] = {
    "super_admin":      "Super Admin",
    "admin":            "Admin",
    "lab_manager":      "Lab Manager",
    "purchase_manager": "Purchase Manager",
    "staff":            "Staff",
    "viewer":           "Viewer",
}

ROLE_ORDER     = ["super_admin", "admin", "lab_manager", "purchase_manager", "staff", "viewer"]
ASSIGNABLE_ROLES = ["admin", "lab_manager", "purchase_manager", "staff", "viewer"]

# Role accent colours (for the admin matrix UI)
ROLE_COLORS: dict[str, str] = {
    "admin":            "#6366f1",   # indigo
    "lab_manager":      "#0ea5e9",   # sky-blue
    "purchase_manager": "#10b981",   # emerald
    "staff":            "#f59e0b",   # amber
    "viewer":           "#94a3b8",   # slate-grey
}


# ── 4. Permission labels & groups (for the matrix UI) ─────────────────────────

PERMISSION_LABELS: dict[str, str] = {
    # Inventory
    P.INVENTORY_VIEW:   "View Items",
    P.INVENTORY_CREATE: "Add Items",
    P.INVENTORY_EDIT:   "Edit Items",
    P.INVENTORY_DELETE: "Delete Items",
    P.INVENTORY_IMPORT: "Import Excel",
    P.INVENTORY_EXPORT: "Export Excel",
    # Categories
    P.CATEGORY_VIEW:    "View Categories",
    P.CATEGORY_CREATE:  "Add Category",
    P.CATEGORY_EDIT:    "Edit Category",
    P.CATEGORY_DELETE:  "Delete Category",
    # Stock
    P.STOCK_VIEW:       "View Stock History",
    P.STOCK_MOVE:       "Move Stock",
    P.STOCK_APPROVE:    "Approve Movements",
    # Purchase Orders
    P.PO_VIEW:          "View Orders",
    P.PO_CREATE:        "Create Order",
    P.PO_EDIT:          "Edit Order",
    P.PO_DELETE:        "Delete Order",
    P.PO_RECEIVE:       "Receive Order",
    P.PO_EXPORT:        "Export Order PDF",
    # Vendors
    P.VENDOR_VIEW:      "View Vendors",
    P.VENDOR_CREATE:    "Add Vendor",
    P.VENDOR_EDIT:      "Edit Vendor",
    P.VENDOR_DELETE:    "Delete Vendor",
    # Bills
    P.BILL_VIEW:        "View Bills",
    P.BILL_CREATE:      "Add Bill",
    P.BILL_EDIT:        "Edit Bill",
    P.BILL_DELETE:      "Delete Bill",
    # Reports
    P.REPORT_FINANCIAL: "Financial Dashboard",
    P.REPORT_INVENTORY: "Inventory Report",
    P.REPORT_USAGE:     "Usage Report",
    P.REPORT_EXPIRY:    "Expiry Report",
    # Requests
    P.REQUEST_VIEW:     "View Requests",
    P.REQUEST_CREATE:   "Create Request",
    P.REQUEST_APPROVE:  "Approve/Deny",
    P.REQUEST_DELETE:   "Delete Request",
    # Equipment
    P.EQUIPMENT_VIEW:   "View Equipment",
    P.EQUIPMENT_BOOK:   "Book Equipment",
    P.EQUIPMENT_MANAGE: "Manage Equipment",
    # Users
    P.USER_VIEW:        "View Users",
    P.USER_CREATE:      "Add User",
    P.USER_EDIT:        "Edit User",
    P.USER_DELETE:      "Delete User",
    # Admin
    P.AUDIT_LOG_VIEW:   "View Audit Logs",
    P.SYSTEM_SETTINGS:  "System Settings",
}

PERMISSION_GROUPS: dict[str, list[str]] = {
    "📦 Inventory": [
        P.INVENTORY_VIEW, P.INVENTORY_CREATE, P.INVENTORY_EDIT,
        P.INVENTORY_DELETE, P.INVENTORY_IMPORT, P.INVENTORY_EXPORT,
    ],
    "🏷️ Categories": [
        P.CATEGORY_VIEW, P.CATEGORY_CREATE, P.CATEGORY_EDIT, P.CATEGORY_DELETE,
    ],
    "📊 Stock Movements": [
        P.STOCK_VIEW, P.STOCK_MOVE, P.STOCK_APPROVE,
    ],
    "🛒 Purchase Orders": [
        P.PO_VIEW, P.PO_CREATE, P.PO_EDIT, P.PO_DELETE, P.PO_RECEIVE, P.PO_EXPORT,
    ],
    "🏢 Vendors": [
        P.VENDOR_VIEW, P.VENDOR_CREATE, P.VENDOR_EDIT, P.VENDOR_DELETE,
    ],
    "🧾 Billing": [
        P.BILL_VIEW, P.BILL_CREATE, P.BILL_EDIT, P.BILL_DELETE,
    ],
    "📈 Reports": [
        P.REPORT_FINANCIAL, P.REPORT_INVENTORY, P.REPORT_USAGE, P.REPORT_EXPIRY,
    ],
    "📋 Item Requests": [
        P.REQUEST_VIEW, P.REQUEST_CREATE, P.REQUEST_APPROVE, P.REQUEST_DELETE,
    ],
    "🔬 Equipment": [
        P.EQUIPMENT_VIEW, P.EQUIPMENT_BOOK, P.EQUIPMENT_MANAGE,
    ],
    "👥 User Management": [
        P.USER_VIEW, P.USER_CREATE, P.USER_EDIT, P.USER_DELETE,
    ],
    "🔐 Administration": [
        P.AUDIT_LOG_VIEW, P.SYSTEM_SETTINGS,
    ],
}


# ── 5. DB-backed permission resolution (with request-level cache) ──────────────

def _all_perm_strings() -> frozenset:
    """All known permission strings (from class P)."""
    return frozenset(
        v for k, v in vars(P).items()
        if not k.startswith("_") and isinstance(v, str)
    )


def _ensure_perm_cache() -> None:
    """
    Lazily hydrate ``g._perm_cache`` from the DB.
    Loads ALL role permissions in a single SELECT to minimise round-trips.
    Falls back gracefully if the DB table doesn't exist yet.
    """
    from flask import g
    if hasattr(g, "_perm_cache"):
        return
    try:
        from app.models import RolePermission
        rows = RolePermission.query.all()
        if rows:
            cache: dict[str, set] = {}
            for row in rows:
                cache.setdefault(row.role, set()).add(row.permission)
            g._perm_cache   = {k: frozenset(v) for k, v in cache.items()}
            g._perm_seeded  = True
        else:
            # Table exists but is empty → use static defaults
            g._perm_cache  = {}
            g._perm_seeded = False
    except Exception:
        g._perm_cache  = {}
        g._perm_seeded = False


def get_db_permissions(role: str) -> frozenset:
    """
    Return the permission frozenset for *role*.

    Priority order:
    1. super_admin → all permissions (always bypasses DB)
    2. DB (if seeded and inside a request context)
    3. Static ``ROLE_PERMISSIONS`` fallback
    """
    if role == "super_admin":
        return _all_perm_strings()

    try:
        from flask import g, has_request_context
        if has_request_context():
            _ensure_perm_cache()
            if g._perm_seeded:
                return g._perm_cache.get(role, frozenset())
        # Outside request context or DB not seeded → static defaults
        return ROLE_PERMISSIONS.get(role, frozenset())
    except Exception:
        return ROLE_PERMISSIONS.get(role, frozenset())


def invalidate_permission_cache() -> None:
    """
    Clear the request-level permission cache.
    Call after updating ``RolePermission`` rows so the rest of the
    current request reflects the new grants immediately.
    """
    try:
        from flask import g
        if hasattr(g, "_perm_cache"):
            del g._perm_cache
        if hasattr(g, "_perm_seeded"):
            del g._perm_seeded
    except RuntimeError:
        pass  # no app context – nothing to clear


def seed_permissions_to_db(granted_by_id: int | None = None) -> int:
    """
    Seed the ``role_permission`` table from the static ``ROLE_PERMISSIONS``
    config.  Safe to call repeatedly – skips roles that already have rows.

    Returns the number of rows inserted.
    """
    from app.extensions import db
    from app.models import RolePermission

    inserted = 0
    for role, perms in ROLE_PERMISSIONS.items():
        if role == "super_admin":
            continue   # super_admin is not stored in the DB
        existing_count = RolePermission.query.filter_by(role=role).count()
        if existing_count > 0:
            continue   # already seeded for this role
        for perm in perms:
            db.session.add(RolePermission(
                role=role,
                permission=perm,
                granted_by=granted_by_id,
            ))
            inserted += 1
    if inserted:
        db.session.commit()
    return inserted


# ── 6. Static helper wrappers (backward-compatible; use DB path inside requests)

def get_permissions(role: str) -> set[str]:
    return set(get_db_permissions(role))


def role_has_permission(role: str, permission: str) -> bool:
    return permission in get_db_permissions(role)


def role_has_any(role: str, *permissions: str) -> bool:
    granted = get_db_permissions(role)
    return bool(granted.intersection(permissions))


def role_has_all(role: str, *permissions: str) -> bool:
    granted = get_db_permissions(role)
    return all(p in granted for p in permissions)


# ── 7. User model mixin ───────────────────────────────────────────────────────

class RBACMixin:
    """
    Mixin for the SQLAlchemy ``User`` model.
    All permission checks now go through ``get_db_permissions()`` so that
    changes made in the admin Permission Matrix take effect immediately.
    """

    @property
    def is_super_admin(self) -> bool:
        return self.role == "super_admin"

    @property
    def is_admin(self) -> bool:
        return self.role in ("admin", "super_admin")

    @property
    def is_lab_manager(self) -> bool:
        return self.role in ("admin", "lab_manager", "super_admin")

    @property
    def is_staff_or_above(self) -> bool:
        return self.role in ("admin", "lab_manager", "purchase_manager",
                             "staff", "super_admin")

    @property
    def role_label(self) -> str:
        return ROLE_LABELS.get(self.role, self.role.replace("_", " ").title())

    # ── granular permission checks (DB-backed) ─────────────────────────────
    def can(self, permission: str) -> bool:
        """Return True if the user's role grants *permission* (reads DB)."""
        if self.is_super_admin:
            return True
        return role_has_permission(self.role, permission)

    def has_permission(self, permission: str) -> bool:
        return self.can(permission)

    def has_any_permission(self, *permissions: str) -> bool:
        if self.is_super_admin:
            return True
        return role_has_any(self.role, *permissions)

    def has_all_permissions(self, *permissions: str) -> bool:
        if self.is_super_admin:
            return True
        return role_has_all(self.role, *permissions)

    @property
    def permissions(self) -> set[str]:
        return get_permissions(self.role)
