"""
app/rbac.py  (v3) — DB-backed dynamic RBAC with Rich Metadata & Optimization
=============================================================================
Provides:
  * ``P``                   – Permission namespace constants
  * ``ROLE_PERMISSIONS``    – Default role-permission mappings (seed source)
  * ``ROLE_LABELS``         – Human-readable display names for roles
  * ``ROLE_DESCRIPTIONS``   – Plain-English purpose descriptions for roles
  * ``ROLE_COLORS``         – Color tokens for matrix UI & badges
  * ``ROLE_ORDER``          – Canonical hierarchy order for roles
  * ``ASSIGNABLE_ROLES``    – Roles that can be customized in the UI
  * ``ROLE_PRESETS``        – Pre-built permission presets (Read-Only, Manager, etc.)
  * ``PERMISSION_LABELS``   – Short display names for permissions
  * ``PERMISSION_GROUPS``   – Categorized groupings for UI rendering
  * ``PERMISSION_META``     – Comprehensive metadata: description, action type, risk, dependencies
  * ``ACTION_TYPES``        – Category badges for action classification
  * ``get_db_permissions``  – DB-backed cached permission resolver
  * ``bulk_update_role_permissions`` – Single atomic multi-role update
  * ``apply_role_preset``   – Instant preset applicator
  * ``copy_role_permissions`` – Clone permission set from one role to another
  * ``get_role_permission_stats`` – High-performance SQL aggregated stats
  * ``RBACMixin``           – User model mixin for permission evaluation
"""

from __future__ import annotations
import uuid
from datetime import datetime
from typing import Any, Optional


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


# ── 3. Role metadata & descriptions ───────────────────────────────────────────

ROLE_LABELS: dict[str, str] = {
    "super_admin":      "Super Admin",
    "admin":            "Admin",
    "lab_manager":      "Lab Manager",
    "purchase_manager": "Purchase Manager",
    "staff":            "Staff",
    "viewer":           "Viewer",
}

ROLE_DESCRIPTIONS: dict[str, str] = {
    "super_admin":      "Platform root administrator. Has unconditional bypass for all permission checks.",
    "admin":            "Organization administrator. Full control over users, settings, audit trails, and data.",
    "lab_manager":      "Laboratory director. Full oversight over lab equipment, stock movements, and approvals.",
    "purchase_manager": "Procurement officer. Handles vendor relationships, purchase orders, invoices, and billing.",
    "staff":            "Daily lab technician. Manages inventory entries, item requests, and equipment reservations.",
    "viewer":           "Read-only auditor. Can review inventory catalog, logs, and stock without modification rights.",
}

ROLE_ORDER       = ["super_admin", "admin", "lab_manager", "purchase_manager", "staff", "viewer"]
ASSIGNABLE_ROLES = ["admin", "lab_manager", "purchase_manager", "staff", "viewer"]

ROLE_COLORS: dict[str, str] = {
    "admin":            "#6366f1",   # Indigo
    "lab_manager":      "#0ea5e9",   # Sky Blue
    "purchase_manager": "#10b981",   # Emerald Green
    "staff":            "#f59e0b",   # Amber / Orange
    "viewer":           "#94a3b8",   # Slate Grey
}

ROLE_ICONS: dict[str, str] = {
    "admin":            "fa-shield-halved",
    "lab_manager":      "fa-flask-vial",
    "purchase_manager": "fa-cart-shopping",
    "staff":            "fa-user-nurse",
    "viewer":           "fa-eye",
}


# ── 4. Action Types & Badges ──────────────────────────────────────────────────

ACTION_TYPES = {
    "read":    {"label": "READ",    "color": "#10b981", "badge_class": "badge-read",    "desc": "Viewing & browsing data"},
    "create":  {"label": "CREATE",  "color": "#0ea5e9", "badge_class": "badge-create",  "desc": "Adding new records"},
    "edit":    {"label": "EDIT",    "color": "#f59e0b", "badge_class": "badge-edit",    "desc": "Modifying existing records"},
    "delete":  {"label": "DELETE",  "color": "#ef4444", "badge_class": "badge-delete",  "desc": "Permanently deleting records"},
    "approve": {"label": "APPROVE", "color": "#8b5cf6", "badge_class": "badge-approve", "desc": "Authorizing requests & transfers"},
    "export":  {"label": "EXPORT",  "color": "#06b6d4", "badge_class": "badge-export",  "desc": "Downloading files & spreadsheets"},
    "admin":   {"label": "ADMIN",   "color": "#ec4899", "badge_class": "badge-admin",   "desc": "High-privilege system controls"},
}


# ── 5. Rich Permission Metadata ───────────────────────────────────────────────

PERMISSION_META: dict[str, dict[str, Any]] = {
    # Inventory
    P.INVENTORY_VIEW: {
        "label": "View Inventory Items",
        "category": "Inventory",
        "type": "read",
        "risk": "low",
        "description": "Browse chemicals, reagents, consumables, search catalogs, and view stock details.",
        "depends_on": [],
    },
    P.INVENTORY_CREATE: {
        "label": "Create Inventory Items",
        "category": "Inventory",
        "type": "create",
        "risk": "medium",
        "description": "Register new chemicals, reagents, lot numbers, barcodes, and initial stock quantities.",
        "depends_on": [P.INVENTORY_VIEW],
    },
    P.INVENTORY_EDIT: {
        "label": "Edit Inventory Items",
        "category": "Inventory",
        "type": "edit",
        "risk": "medium",
        "description": "Update item specifications, reorder levels, storage locations, and safety datasheets.",
        "depends_on": [P.INVENTORY_VIEW],
    },
    P.INVENTORY_DELETE: {
        "label": "Delete Inventory Items",
        "category": "Inventory",
        "type": "delete",
        "risk": "high",
        "description": "Remove inventory entries and lot history from the database permanently.",
        "depends_on": [P.INVENTORY_VIEW, P.INVENTORY_EDIT],
    },
    P.INVENTORY_IMPORT: {
        "label": "Import Items via Excel / CSV",
        "category": "Inventory",
        "type": "create",
        "risk": "medium",
        "description": "Bulk import multiple inventory items and batches using spreadsheet uploads.",
        "depends_on": [P.INVENTORY_VIEW, P.INVENTORY_CREATE],
    },
    P.INVENTORY_EXPORT: {
        "label": "Export Inventory Catalog",
        "category": "Inventory",
        "type": "export",
        "risk": "low",
        "description": "Download current stock balances, batch summaries, and catalogues to Excel / CSV.",
        "depends_on": [P.INVENTORY_VIEW],
    },

    # Categories
    P.CATEGORY_VIEW: {
        "label": "View Categories & Locations",
        "category": "Categories",
        "type": "read",
        "risk": "low",
        "description": "View organizational taxonomy, storage rooms, shelves, and item categories.",
        "depends_on": [],
    },
    P.CATEGORY_CREATE: {
        "label": "Create Categories",
        "category": "Categories",
        "type": "create",
        "risk": "low",
        "description": "Add new inventory classifications, hazard groups, and room/freezer locations.",
        "depends_on": [P.CATEGORY_VIEW],
    },
    P.CATEGORY_EDIT: {
        "label": "Edit Categories",
        "category": "Categories",
        "type": "edit",
        "risk": "low",
        "description": "Rename categories, reassign sub-categories, and adjust storage hierarchies.",
        "depends_on": [P.CATEGORY_VIEW],
    },
    P.CATEGORY_DELETE: {
        "label": "Delete Categories",
        "category": "Categories",
        "type": "delete",
        "risk": "medium",
        "description": "Delete unused categories and storage hierarchy levels.",
        "depends_on": [P.CATEGORY_VIEW],
    },

    # Stock movements
    P.STOCK_VIEW: {
        "label": "View Stock History & Audits",
        "category": "Stock Movements",
        "type": "read",
        "risk": "low",
        "description": "Review transaction logs, usage history, check-in/out records, and audit timelines.",
        "depends_on": [],
    },
    P.STOCK_MOVE: {
        "label": "Record Stock Movements",
        "category": "Stock Movements",
        "type": "create",
        "risk": "medium",
        "description": "Log inventory check-out, consumption, disposal, transfers, and shelf adjustments.",
        "depends_on": [P.STOCK_VIEW, P.INVENTORY_VIEW],
    },
    P.STOCK_APPROVE: {
        "label": "Approve Stock Adjustments",
        "category": "Stock Movements",
        "type": "approve",
        "risk": "high",
        "description": "Authorize large-volume stock write-offs, variance reconciliations, and disposals.",
        "depends_on": [P.STOCK_VIEW, P.STOCK_MOVE],
    },

    # Purchase orders
    P.PO_VIEW: {
        "label": "View Purchase Orders",
        "category": "Purchase Orders",
        "type": "read",
        "risk": "low",
        "description": "Browse purchase orders, procurement statuses, shipment tracking, and order values.",
        "depends_on": [],
    },
    P.PO_CREATE: {
        "label": "Create Purchase Orders",
        "category": "Purchase Orders",
        "type": "create",
        "risk": "medium",
        "description": "Draft new procurement orders for reagents, consumables, and lab supplies.",
        "depends_on": [P.PO_VIEW],
    },
    P.PO_EDIT: {
        "label": "Edit Purchase Orders",
        "category": "Purchase Orders",
        "type": "edit",
        "risk": "medium",
        "description": "Modify line items, quantities, agreed unit prices, and delivery terms on draft orders.",
        "depends_on": [P.PO_VIEW],
    },
    P.PO_DELETE: {
        "label": "Delete / Cancel Purchase Orders",
        "category": "Purchase Orders",
        "type": "delete",
        "risk": "high",
        "description": "Void, cancel, or permanently purge draft purchase order records.",
        "depends_on": [P.PO_VIEW],
    },
    P.PO_RECEIVE: {
        "label": "Receive Orders & Intake Stock",
        "category": "Purchase Orders",
        "type": "approve",
        "risk": "medium",
        "description": "Mark goods received, log delivery notes, and automatically credit inventory stock.",
        "depends_on": [P.PO_VIEW, P.INVENTORY_VIEW],
    },
    P.PO_EXPORT: {
        "label": "Export PO PDF & Reports",
        "category": "Purchase Orders",
        "type": "export",
        "risk": "low",
        "description": "Generate official printable Purchase Order PDFs and procurement spreadsheets.",
        "depends_on": [P.PO_VIEW],
    },

    # Vendors
    P.VENDOR_VIEW: {
        "label": "View Vendor Directory",
        "category": "Vendors",
        "type": "read",
        "risk": "low",
        "description": "Browse supplier contacts, credit terms, lead times, and approved vendor ratings.",
        "depends_on": [],
    },
    P.VENDOR_CREATE: {
        "label": "Add New Vendors",
        "category": "Vendors",
        "type": "create",
        "risk": "medium",
        "description": "Register suppliers, compliance certifications, payment information, and catalogs.",
        "depends_on": [P.VENDOR_VIEW],
    },
    P.VENDOR_EDIT: {
        "label": "Edit Vendor Details",
        "category": "Vendors",
        "type": "edit",
        "risk": "medium",
        "description": "Update supplier phone numbers, representative contacts, discount agreements, and bank details.",
        "depends_on": [P.VENDOR_VIEW],
    },
    P.VENDOR_DELETE: {
        "label": "Delete Vendors",
        "category": "Vendors",
        "type": "delete",
        "risk": "high",
        "description": "Remove supplier records from the active vendor master list.",
        "depends_on": [P.VENDOR_VIEW],
    },

    # Bills / Invoices
    P.BILL_VIEW: {
        "label": "View Invoices & Bills",
        "category": "Billing",
        "type": "read",
        "risk": "low",
        "description": "Access accounts payable records, invoice scans, payment schedules, and balances.",
        "depends_on": [],
    },
    P.BILL_CREATE: {
        "label": "Record Invoices / Bills",
        "category": "Billing",
        "type": "create",
        "risk": "medium",
        "description": "Create vendor bills, match line items with purchase orders, and record tax amounts.",
        "depends_on": [P.BILL_VIEW],
    },
    P.BILL_EDIT: {
        "label": "Edit Invoices / Bills",
        "category": "Billing",
        "type": "edit",
        "risk": "medium",
        "description": "Update payment status, dispute amounts, attach revised invoices, and edit due dates.",
        "depends_on": [P.BILL_VIEW],
    },
    P.BILL_DELETE: {
        "label": "Delete Invoices / Bills",
        "category": "Billing",
        "type": "delete",
        "risk": "high",
        "description": "Remove accounts payable invoice records from financial ledgers.",
        "depends_on": [P.BILL_VIEW],
    },

    # Reports
    P.REPORT_FINANCIAL: {
        "label": "Financial & Spend Analytics",
        "category": "Reports",
        "type": "read",
        "risk": "low",
        "description": "View budgetary spend trends, cost-per-assay charts, and procurement valuation.",
        "depends_on": [],
    },
    P.REPORT_INVENTORY: {
        "label": "Inventory Valuation Reports",
        "category": "Reports",
        "type": "read",
        "risk": "low",
        "description": "Generate total inventory balance summaries and turnover rate reports.",
        "depends_on": [P.INVENTORY_VIEW],
    },
    P.REPORT_USAGE: {
        "label": "Consumption & Usage Reports",
        "category": "Reports",
        "type": "read",
        "risk": "low",
        "description": "Analyze usage by department, researcher, project, or testing protocol.",
        "depends_on": [P.INVENTORY_VIEW],
    },
    P.REPORT_EXPIRY: {
        "label": "Expiration & Lot Alerts",
        "category": "Reports",
        "type": "read",
        "risk": "low",
        "description": "Track expiring chemicals, expired lots, stability alerts, and wastage forecasts.",
        "depends_on": [P.INVENTORY_VIEW],
    },

    # Item Requests
    P.REQUEST_VIEW: {
        "label": "View Supply Requests",
        "category": "Item Requests",
        "type": "read",
        "risk": "low",
        "description": "View internal reagent and item requisition tickets submitted by lab personnel.",
        "depends_on": [],
    },
    P.REQUEST_CREATE: {
        "label": "Submit Requisition Requests",
        "category": "Item Requests",
        "type": "create",
        "risk": "low",
        "description": "Request chemicals, consumables, or new supplies for specific lab experiments.",
        "depends_on": [P.REQUEST_VIEW],
    },
    P.REQUEST_APPROVE: {
        "label": "Approve / Deny Requisitions",
        "category": "Item Requests",
        "type": "approve",
        "risk": "medium",
        "description": "Review, approve, modify, or reject requisition tickets before procurement.",
        "depends_on": [P.REQUEST_VIEW],
    },
    P.REQUEST_DELETE: {
        "label": "Cancel / Purge Requests",
        "category": "Item Requests",
        "type": "delete",
        "risk": "medium",
        "description": "Delete withdrawn or cancelled supply requests.",
        "depends_on": [P.REQUEST_VIEW],
    },

    # Equipment
    P.EQUIPMENT_VIEW: {
        "label": "View Equipment & Instruments",
        "category": "Equipment",
        "type": "read",
        "risk": "low",
        "description": "Browse lab instruments, operational statuses, calibration dates, and schedules.",
        "depends_on": [],
    },
    P.EQUIPMENT_BOOK: {
        "label": "Book Instrument Time Slots",
        "category": "Equipment",
        "type": "create",
        "risk": "low",
        "description": "Reserve equipment time slots, spectrometers, PCR cyclers, and centrifuges.",
        "depends_on": [P.EQUIPMENT_VIEW],
    },
    P.EQUIPMENT_MANAGE: {
        "label": "Manage Equipment & Maintenance",
        "category": "Equipment",
        "type": "admin",
        "risk": "high",
        "description": "Add new instruments, schedule calibration logs, mark out-of-service, and manage policies.",
        "depends_on": [P.EQUIPMENT_VIEW, P.EQUIPMENT_BOOK],
    },

    # User management
    P.USER_VIEW: {
        "label": "View User Directory",
        "category": "User Management",
        "type": "read",
        "risk": "medium",
        "description": "Access member roster, roles, assigned departments, and activity statuses.",
        "depends_on": [],
    },
    P.USER_CREATE: {
        "label": "Invite & Create Users",
        "category": "User Management",
        "type": "create",
        "risk": "high",
        "description": "Send invitations to new laboratory staff and assign initial security roles.",
        "depends_on": [P.USER_VIEW],
    },
    P.USER_EDIT: {
        "label": "Edit Users & Roles",
        "category": "User Management",
        "type": "edit",
        "risk": "critical",
        "description": "Change user roles, assign departmental access, and activate/deactivate accounts.",
        "depends_on": [P.USER_VIEW],
    },
    P.USER_DELETE: {
        "label": "Deactivate / Delete Users",
        "category": "User Management",
        "type": "delete",
        "risk": "critical",
        "description": "Revoke login access or delete staff profiles from the organization.",
        "depends_on": [P.USER_VIEW],
    },

    # Administration
    P.AUDIT_LOG_VIEW: {
        "label": "View GxP Compliance Audit Logs",
        "category": "Administration",
        "type": "admin",
        "risk": "high",
        "description": "Inspect tamper-evident change trails, login events, and security access histories.",
        "depends_on": [],
    },
    P.SYSTEM_SETTINGS: {
        "label": "Manage System & Security Settings",
        "category": "Administration",
        "type": "admin",
        "risk": "critical",
        "description": "Configure organization preferences, currency, barcode formats, integrations, and RBAC matrix.",
        "depends_on": [],
    },
}

# Derived simple labels mapping for backward compatibility
PERMISSION_LABELS: dict[str, str] = {
    k: v["label"] for k, v in PERMISSION_META.items()
}

# Grouping definitions for UI rendering
PERMISSION_GROUPS: dict[str, list[str]] = {
    "📦 Inventory": [
        P.INVENTORY_VIEW, P.INVENTORY_CREATE, P.INVENTORY_EDIT,
        P.INVENTORY_DELETE, P.INVENTORY_IMPORT, P.INVENTORY_EXPORT,
    ],
    "🏷️ Categories & Storage": [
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
    "🧾 Billing & Invoices": [
        P.BILL_VIEW, P.BILL_CREATE, P.BILL_EDIT, P.BILL_DELETE,
    ],
    "📈 Reports & Analytics": [
        P.REPORT_FINANCIAL, P.REPORT_INVENTORY, P.REPORT_USAGE, P.REPORT_EXPIRY,
    ],
    "📋 Item Requests": [
        P.REQUEST_VIEW, P.REQUEST_CREATE, P.REQUEST_APPROVE, P.REQUEST_DELETE,
    ],
    "🔬 Equipment & Instruments": [
        P.EQUIPMENT_VIEW, P.EQUIPMENT_BOOK, P.EQUIPMENT_MANAGE,
    ],
    "👥 User Management": [
        P.USER_VIEW, P.USER_CREATE, P.USER_EDIT, P.USER_DELETE,
    ],
    "🔐 Administration & Security": [
        P.AUDIT_LOG_VIEW, P.SYSTEM_SETTINGS,
    ],
}


# ── 6. Preset Profiles ────────────────────────────────────────────────────────

def _all_read_perms() -> set[str]:
    return {k for k, v in PERMISSION_META.items() if v["type"] in ("read", "export")}

def _all_perms_set() -> set[str]:
    return set(PERMISSION_META.keys())

ROLE_PRESETS: dict[str, dict[str, Any]] = {
    "factory_default": {
        "label": "Factory Default",
        "description": "Standard recommended permissions configured specifically for this role.",
    },
    "read_only": {
        "label": "Read-Only Auditor",
        "description": "Grants viewing and export capabilities across all modules with zero edit or delete rights.",
        "permissions": _all_read_perms(),
    },
    "standard_staff": {
        "label": "Standard Lab Staff",
        "description": "Routine day-to-day lab capabilities (inventory creation, requests, equipment booking, usage).",
        "permissions": ROLE_PERMISSIONS["staff"],
    },
    "manager": {
        "label": "Full Operations Manager",
        "description": "Complete access across inventory, purchasing, equipment, and approvals (excluding user admin).",
        "permissions": ROLE_PERMISSIONS["lab_manager"],
    },
    "full_access": {
        "label": "Full Administrator Access",
        "description": "Unrestricted privileges across all modules, user administration, and system settings.",
        "permissions": _all_perms_set(),
    },
}


# ── 7. DB-backed permission resolution & caching ──────────────────────────────

def _all_perm_strings() -> frozenset:
    """All known permission strings (from class P)."""
    return frozenset(PERMISSION_META.keys())


def _ensure_perm_cache() -> None:
    """
    Lazily hydrate ``g._perm_cache`` from the DB.
    Loads ALL role permissions in a single optimized SELECT to minimize round-trips.
    Falls back gracefully if the DB table doesn't exist yet.
    """
    from flask import g
    if hasattr(g, "_perm_cache"):
        return
    try:
        from app.models import RolePermission
        rows = RolePermission.query.with_entities(RolePermission.role, RolePermission.permission).all()
        if rows:
            cache: dict[str, set] = {}
            for role, perm in rows:
                cache.setdefault(role, set()).add(perm)
            g._perm_cache   = {k: frozenset(v) for k, v in cache.items()}
            g._perm_seeded  = True
        else:
            g._perm_cache  = {}
            g._perm_seeded = False
    except Exception:
        g._perm_cache  = {}
        g._perm_seeded = False


def get_db_permissions(role: str) -> frozenset:
    """
    Return the permission frozenset for *role*.
    """
    if role == "super_admin":
        return _all_perm_strings()

    try:
        from flask import g, has_request_context
        if has_request_context():
            _ensure_perm_cache()
            if getattr(g, "_perm_seeded", False):
                return g._perm_cache.get(role, frozenset())
        # Outside request context or DB not seeded → static defaults
        return frozenset(ROLE_PERMISSIONS.get(role, set()))
    except Exception:
        return frozenset(ROLE_PERMISSIONS.get(role, set()))


def invalidate_permission_cache() -> None:
    """Clear the request-level permission cache."""
    try:
        from flask import g
        if hasattr(g, "_perm_cache"):
            del g._perm_cache
        if hasattr(g, "_perm_seeded"):
            del g._perm_seeded
    except RuntimeError:
        pass


def seed_permissions_to_db(granted_by_id: str | uuid.UUID | None = None) -> int:
    """
    Seed the ``role_permissions`` table from static defaults in an optimized batch.
    """
    from app.extensions import db
    from app.models import RolePermission

    inserted = 0
    records_to_insert = []
    
    for role, perms in ROLE_PERMISSIONS.items():
        if role == "super_admin":
            continue
        existing_count = RolePermission.query.filter_by(role=role).count()
        if existing_count > 0:
            continue
        for perm in perms:
            records_to_insert.append(RolePermission(
                role=role,
                permission=perm,
                granted_by=granted_by_id,
            ))
            inserted += 1

    if records_to_insert:
        db.session.bulk_save_objects(records_to_insert)
        db.session.commit()
    return inserted


def get_role_permission_stats() -> dict[str, dict[str, Any]]:
    """
    High-performance aggregated query returning counts and latest modification
    timestamps for all assignable roles in a single database query.
    """
    from app.extensions import db
    from app.models import RolePermission

    # Group by role to get count and max(granted_at)
    rows = (
        db.session.query(
            RolePermission.role,
            db.func.count(RolePermission.id).label("total"),
            db.func.max(RolePermission.granted_at).label("last_changed"),
        )
        .filter(RolePermission.role.in_(ASSIGNABLE_ROLES))
        .group_by(RolePermission.role)
        .all()
    )

    stats_by_role = {r: {"count": 0, "last_changed": "Factory default"} for r in ASSIGNABLE_ROLES}
    
    for r, count, last_ts in rows:
        stats_by_role[r] = {
            "count": count,
            "last_changed": (last_ts.strftime("%d %b %Y, %H:%M") if last_ts else "Factory default"),
        }

    return stats_by_role


# ── 8. Batch Management Operations ────────────────────────────────────────────

def bulk_update_role_permissions(
    changes: dict[str, list[str]],
    user_id: Optional[str | uuid.UUID] = None,
    org_id: Optional[str | uuid.UUID] = None,
    remote_ip: Optional[str] = None,
) -> dict[str, Any]:
    """
    Atomically update permission sets for multiple roles in a single transaction.

    Args:
        changes: dict mapping role name -> list of permission strings
        user_id: ID of the admin performing the action
        org_id: Organization ID for audit log scoping
        remote_ip: Client IP address for audit trail

    Returns:
        Summary dict containing granted, revoked, and total counts per role.
    """
    from app.extensions import db
    from app.models import RolePermission, AuditLog

    all_known = set(PERMISSION_META.keys())
    results: dict[str, dict[str, Any]] = {}
    audit_entries = []

    # 1. Validation phase
    for role, new_perms_list in changes.items():
        if role not in ASSIGNABLE_ROLES:
            raise ValueError(f"Unknown or non-assignable role: {role}")
        new_perms_set = set(new_perms_list)
        unknown = new_perms_set - all_known
        if unknown:
            raise ValueError(f"Unknown permissions for role '{role}': {sorted(unknown)}")
        if role == "admin" and not new_perms_set:
            raise ValueError("Admin role must retain at least one permission.")

    # 2. Database update phase
    for role, new_perms_list in changes.items():
        new_perms = set(new_perms_list)
        existing_rows = RolePermission.query.filter_by(role=role).all()
        old_perms = set(r.permission for r in existing_rows)

        granted = new_perms - old_perms
        revoked = old_perms - new_perms

        if not granted and not revoked:
            results[role] = {"granted": [], "revoked": [], "total": len(new_perms), "changed": False}
            continue

        # Execute deletes
        if revoked:
            (RolePermission.query
             .filter_by(role=role)
             .filter(RolePermission.permission.in_(revoked))
             .delete(synchronize_session="fetch"))

        # Execute inserts
        now = datetime.utcnow()
        for perm in granted:
            db.session.add(RolePermission(
                role=role,
                permission=perm,
                granted_by=user_id,
                granted_at=now,
            ))

        results[role] = {
            "granted": sorted(granted),
            "revoked": sorted(revoked),
            "total": len(new_perms),
            "changed": True,
        }

        # Build audit log record
        if user_id:
            audit_entries.append(AuditLog(
                organization_id=org_id,
                user_id=user_id,
                action="update_permissions",
                table_name="role",
                record_id=role,
                new_data=(
                    f"Role [{role}] updated. "
                    f"Granted ({len(granted)}): {sorted(granted) or 'none'}. "
                    f"Revoked ({len(revoked)}): {sorted(revoked) or 'none'}."
                ),
                ip_address=remote_ip,
            ))

    for entry in audit_entries:
        db.session.add(entry)

    db.session.commit()
    invalidate_permission_cache()

    return results


def apply_role_preset(
    role: str,
    preset_name: str,
    user_id: Optional[str | uuid.UUID] = None,
    org_id: Optional[str | uuid.UUID] = None,
    remote_ip: Optional[str] = None,
) -> dict[str, Any]:
    """Apply a pre-configured permission preset to a role."""
    if role not in ASSIGNABLE_ROLES:
        raise ValueError(f"Unknown role: {role}")
    
    if preset_name == "factory_default":
        target_perms = list(ROLE_PERMISSIONS.get(role, set()))
    elif preset_name in ROLE_PRESETS and "permissions" in ROLE_PRESETS[preset_name]:
        target_perms = list(ROLE_PRESETS[preset_name]["permissions"])
    else:
        raise ValueError(f"Unknown preset: {preset_name}")

    return bulk_update_role_permissions(
        changes={role: target_perms},
        user_id=user_id,
        org_id=org_id,
        remote_ip=remote_ip,
    )


def copy_role_permissions(
    source_role: str,
    target_role: str,
    user_id: Optional[str | uuid.UUID] = None,
    org_id: Optional[str | uuid.UUID] = None,
    remote_ip: Optional[str] = None,
) -> dict[str, Any]:
    """Copy all permissions from source role to target role."""
    if source_role not in ASSIGNABLE_ROLES and source_role != "super_admin":
        raise ValueError(f"Invalid source role: {source_role}")
    if target_role not in ASSIGNABLE_ROLES:
        raise ValueError(f"Invalid target role: {target_role}")

    if source_role == "super_admin":
        source_perms = list(PERMISSION_META.keys())
    else:
        source_perms = list(get_db_permissions(source_role))

    return bulk_update_role_permissions(
        changes={target_role: source_perms},
        user_id=user_id,
        org_id=org_id,
        remote_ip=remote_ip,
    )


# ── 9. User model mixin ───────────────────────────────────────────────────────

class RBACMixin:
    """
    Mixin for the Profile model providing high-speed permission checks.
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

    def can(self, permission: str) -> bool:
        if self.is_super_admin:
            return True
        return permission in get_db_permissions(self.role)

    def has_permission(self, permission: str) -> bool:
        return self.can(permission)

    def has_any_permission(self, *permissions: str) -> bool:
        if self.is_super_admin:
            return True
        granted = get_db_permissions(self.role)
        return any(p in granted for p in permissions)

    def has_all_permissions(self, *permissions: str) -> bool:
        if self.is_super_admin:
            return True
        granted = get_db_permissions(self.role)
        return all(p in granted for p in permissions)

    @property
    def permissions(self) -> set[str]:
        return set(get_db_permissions(self.role))
