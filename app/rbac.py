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
    VENDOR_MARKETPLACE = "vendor:marketplace"   # browse marketplace vendors
    VENDOR_REQUEST     = "vendor:request"       # send / withdraw link requests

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

    # Samples & freezer storage
    SAMPLE_VIEW    = "sample:view"
    SAMPLE_EDIT    = "sample:edit"       # add, edit, move, thaw, take out, use up samples
    SAMPLE_STORAGE = "sample:storage"    # set up freezers, racks and boxes; delete samples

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

_VENDOR_FULL    = {P.VENDOR_VIEW, P.VENDOR_CREATE, P.VENDOR_EDIT, P.VENDOR_DELETE,
                   P.VENDOR_MARKETPLACE, P.VENDOR_REQUEST}
_VENDOR_READONLY = {P.VENDOR_VIEW, P.VENDOR_MARKETPLACE}

_BILL_FULL   = {P.BILL_VIEW, P.BILL_CREATE, P.BILL_EDIT, P.BILL_DELETE}

_REPORTS_ALL = {P.REPORT_FINANCIAL, P.REPORT_INVENTORY, P.REPORT_USAGE, P.REPORT_EXPIRY}
_REPORTS_INV = {P.REPORT_INVENTORY, P.REPORT_USAGE, P.REPORT_EXPIRY}

_REQ_FULL    = {P.REQUEST_VIEW, P.REQUEST_CREATE, P.REQUEST_APPROVE, P.REQUEST_DELETE}
_REQ_STAFF   = {P.REQUEST_VIEW, P.REQUEST_CREATE}
_REQ_READONLY = {P.REQUEST_VIEW}

_EQ_FULL  = {P.EQUIPMENT_VIEW, P.EQUIPMENT_BOOK, P.EQUIPMENT_MANAGE}
_EQ_BOOK  = {P.EQUIPMENT_VIEW, P.EQUIPMENT_BOOK}
_EQ_VIEW  = {P.EQUIPMENT_VIEW}

_SAMPLE_FULL  = {P.SAMPLE_VIEW, P.SAMPLE_EDIT, P.SAMPLE_STORAGE}
_SAMPLE_STAFF = {P.SAMPLE_VIEW, P.SAMPLE_EDIT}

_USER_FULL = {P.USER_VIEW, P.USER_CREATE, P.USER_EDIT, P.USER_DELETE}

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "super_admin": set(v for k, v in vars(P).items()
                       if not k.startswith("_") and isinstance(v, str)),

    "admin": (
        _INV_FULL | _CAT_FULL | _STOCK_FULL |
        _PO_FULL  | _VENDOR_FULL | _BILL_FULL |
        _REPORTS_ALL | _REQ_FULL | _EQ_FULL | _SAMPLE_FULL |
        _USER_FULL | {P.AUDIT_LOG_VIEW, P.SYSTEM_SETTINGS}
    ),

    "user": (
        _INV_STAFF | _CAT_STAFF | _STOCK_STAFF |
        _PO_STAFF  | _VENDOR_READONLY |
        _REQ_STAFF | _EQ_BOOK | _SAMPLE_STAFF |
        _REPORTS_INV
    ),
}


# ── 3. Role metadata & descriptions ───────────────────────────────────────────

ROLE_LABELS: dict[str, str] = {
    "super_admin":      "Super Admin",
    "admin":            "Admin",
    "user":             "User",
}

ROLE_DESCRIPTIONS: dict[str, str] = {
    "super_admin":      "Platform root administrator. Has unconditional bypass for all permission checks.",
    "admin":            "Organization administrator. Full control over users, settings, audit trails, and data.",
    "user":             "Organization member with standard laboratory operations access.",
}

ROLE_ORDER       = ["super_admin", "admin", "user"]
ASSIGNABLE_ROLES = ["user"]

ROLE_COLORS: dict[str, str] = {
    "admin":            "#6366f1",   # Indigo
    "user":             "#0ea5e9",   # Sky Blue
}

ROLE_ICONS: dict[str, str] = {
    "admin":            "fa-shield-halved",
    "user":             "fa-user",
}

_LEGACY_USER_ROLES = frozenset({
    "lab_manager", "purchase_manager", "staff", "viewer", "member",
})


def canonical_role(role: str | None) -> str:
    """Map legacy organization roles to the single standard User role."""
    if role in _LEGACY_USER_ROLES:
        return "user"
    return role or "user"


def membership_role(role: str | None) -> str:
    """Role an organisation membership grants. Platform super admin comes only
    from ``Profile.is_super_admin``, so a legacy 'super_admin' membership row
    grants plain User access in that organisation."""
    role = canonical_role(role)
    return "user" if role == "super_admin" else role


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
        "label": "Create Purchase Orders from requests",
        "category": "Purchase Orders",
        "type": "create",
        "risk": "medium",
        "description": "Turn approved item requests into purchase orders. Creating a purchase order directly, without a request, is reserved for admins.",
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
    P.VENDOR_MARKETPLACE: {
        "label": "Browse Vendor Marketplace",
        "category": "Vendors",
        "type": "read",
        "risk": "low",
        "description": "Search verified marketplace suppliers and view their public profiles.",
        "depends_on": [P.VENDOR_VIEW],
    },
    P.VENDOR_REQUEST: {
        "label": "Request Marketplace Vendors",
        "category": "Vendors",
        "type": "create",
        "risk": "medium",
        "description": "Send link requests to marketplace suppliers and withdraw pending requests.",
        "depends_on": [P.VENDOR_MARKETPLACE],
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

    # Samples & freezer storage
    P.SAMPLE_VIEW: {
        "label": "View Samples & Freezers",
        "category": "Samples",
        "type": "read",
        "risk": "low",
        "description": "Browse freezers, boxes and samples, where each tube is, and its history.",
        "depends_on": [],
    },
    P.SAMPLE_EDIT: {
        "label": "Add & Handle Samples",
        "category": "Samples",
        "type": "create",
        "risk": "low",
        "description": "Add samples, edit their details, move them, record thaws, take them out and mark them used up.",
        "depends_on": [P.SAMPLE_VIEW],
    },
    P.SAMPLE_STORAGE: {
        "label": "Manage Freezers & Boxes",
        "category": "Samples",
        "type": "admin",
        "risk": "medium",
        "description": "Set up freezers, racks and boxes, change their layout, and delete sample records.",
        "depends_on": [P.SAMPLE_VIEW, P.SAMPLE_EDIT],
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
        "description": "Invite organization Users and assign their standard access.",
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
        "description": "Revoke login access or remove Users from the organization.",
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
        P.VENDOR_MARKETPLACE, P.VENDOR_REQUEST,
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
    "🧊 Samples & Freezers": [
        P.SAMPLE_VIEW, P.SAMPLE_EDIT, P.SAMPLE_STORAGE,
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
    "standard_user": {
        "label": "Standard User",
        "description": "Routine day-to-day lab capabilities (inventory creation, requests, equipment booking, usage).",
        "permissions": ROLE_PERMISSIONS["user"],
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
                return g._perm_cache.get(
                    role, frozenset(ROLE_PERMISSIONS.get(role, set()))
                )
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


# Permissions added after a database was first seeded. Each is granted once to the
# roles that have it by default; a permission that already has any row is left
# alone, so an admin's later changes are never overwritten.
NEW_DEFAULT_PERMISSIONS = (P.VENDOR_MARKETPLACE, P.VENDOR_REQUEST)


def backfill_new_permissions() -> int:
    from app.extensions import db
    from app.models import RolePermission
    if RolePermission.query.count() == 0:
        return 0                                   # seed_permissions_to_db handles empty tables
    added = 0
    for perm in NEW_DEFAULT_PERMISSIONS:
        if RolePermission.query.filter_by(permission=perm).first():
            continue
        for role, perms in ROLE_PERMISSIONS.items():
            if role != "super_admin" and perm in perms:
                db.session.add(RolePermission(role=role, permission=perm))
                added += 1
    if added:
        db.session.commit()
    return added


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


# ── 9. Per-member permissions ──────────────────────────────────────────────────
# Admins always hold every permission. For everyone else the effective set is
#   role default  +  member grants  −  member revokes
# and only the differences from the role default are stored (MemberPermission).

FULL_ACCESS_ROLES = frozenset({"admin", "super_admin"})

# Managed through admin-only screens (team, billing, roles), so a per-member
# toggle would promise access the app never gives. Not offered per member.
ADMIN_ONLY_PERMISSIONS = frozenset({P.USER_VIEW, P.USER_CREATE, P.USER_EDIT, P.USER_DELETE})

MEMBER_PRESETS: dict[str, dict[str, Any]] = {
    "read_only": {
        "label": "Read only",
        "description": "Can look at everything, change nothing.",
        "icon": "fa-eye",
    },
    "standard": {
        "label": "Standard",
        "description": "The default for the User role.",
        "icon": "fa-user",
    },
    "manager": {
        "label": "Lab manager",
        "description": "Everything except team and organisation settings.",
        "icon": "fa-user-tie",
    },
}


def delegable_permissions() -> frozenset:
    """Permissions an admin can switch on or off for an individual member."""
    return _all_perm_strings() - ADMIN_ONLY_PERMISSIONS


def member_preset(name: str) -> frozenset:
    if name == "read_only":
        return frozenset(_all_read_perms()) & delegable_permissions()
    if name == "manager":
        return delegable_permissions() - {P.SYSTEM_SETTINGS}
    return frozenset(get_db_permissions("user")) & delegable_permissions()


def effective_permissions(role: str | None, grants=(), revokes=()) -> frozenset:
    role = canonical_role(role)
    if role in FULL_ACCESS_ROLES:
        return _all_perm_strings()
    return (frozenset(get_db_permissions(role)) | frozenset(grants)) - frozenset(revokes)


def drop_unmet_dependencies(perms) -> frozenset:
    """Remove permissions whose prerequisites are missing (e.g. edit without view).

    Dropping, rather than silently adding, means saving never grants more
    than the admin ticked.
    """
    result = set(perms)
    changed = True
    while changed:
        changed = False
        for perm in list(result):
            deps = PERMISSION_META.get(perm, {}).get("depends_on", [])
            if any(d not in result for d in deps):
                result.discard(perm)
                changed = True
    return frozenset(result)


def load_member_overrides(organization_id, user_id) -> tuple[frozenset, frozenset]:
    """(grants, revokes) for one member, in one query."""
    from app.models import MemberPermission
    rows = (MemberPermission.query
            .with_entities(MemberPermission.permission, MemberPermission.granted)
            .filter_by(organization_id=organization_id, user_id=user_id)
            .all())
    known = _all_perm_strings()
    grants = frozenset(p for p, ok in rows if ok and p in known)
    revokes = frozenset(p for p, ok in rows if not ok and p in known)
    return grants, revokes


def load_overrides_for_org(organization_id) -> dict:
    """{user_id: (grants, revokes)} for every customised member of an org."""
    from app.models import MemberPermission
    out: dict = {}
    for uid, perm, ok in (MemberPermission.query
                          .with_entities(MemberPermission.user_id, MemberPermission.permission,
                                         MemberPermission.granted)
                          .filter_by(organization_id=organization_id)):
        g_, r_ = out.setdefault(uid, (set(), set()))
        (g_ if ok else r_).add(perm)
    return {k: (frozenset(a), frozenset(b)) for k, (a, b) in out.items()}


def set_member_permissions(organization_id, user_id, role: str, wanted,
                           updated_by=None) -> tuple[frozenset, frozenset]:
    """Store *wanted* as the member's permissions; returns (added, removed).

    Only the difference from the role default is written. Admin-only
    permissions keep the role default. The caller commits.
    """
    from app.extensions import db
    from app.models import MemberPermission

    role = canonical_role(role)
    if role in FULL_ACCESS_ROLES:
        raise ValueError("Admins always have full access.")

    known = _all_perm_strings()
    default = frozenset(get_db_permissions(role)) & known
    before = effective_permissions(role, *load_member_overrides(organization_id, user_id))

    wanted = frozenset(wanted) & delegable_permissions()
    wanted |= default & ADMIN_ONLY_PERMISSIONS
    wanted = drop_unmet_dependencies(wanted)

    MemberPermission.query.filter_by(organization_id=organization_id,
                                     user_id=user_id).delete(synchronize_session=False)
    for perm in sorted(wanted - default):
        db.session.add(MemberPermission(organization_id=organization_id, user_id=user_id,
                                        permission=perm, granted=True, updated_by=updated_by))
    for perm in sorted(default - wanted):
        db.session.add(MemberPermission(organization_id=organization_id, user_id=user_id,
                                        permission=perm, granted=False, updated_by=updated_by))
    return wanted - before, before - wanted


def clear_member_permissions(organization_id, user_id) -> None:
    from app.models import MemberPermission
    MemberPermission.query.filter_by(organization_id=organization_id,
                                     user_id=user_id).delete(synchronize_session=False)


# ── 10. User model mixin ──────────────────────────────────────────────────────

class RBACMixin:
    """
    Mixin for the Profile model providing permission checks.

    ``load_user_from_session`` puts the member's overrides on the profile as
    ``_perm_grants`` / ``_perm_revokes``; without them the role default applies.
    """

    _perm_grants: frozenset = frozenset()
    _perm_revokes: frozenset = frozenset()

    @property
    def is_super_admin(self) -> bool:
        return self.role == "super_admin"

    @property
    def is_admin(self) -> bool:
        return self.role in ("admin", "super_admin")

    @property
    def is_lab_manager(self) -> bool:
        return self.role in ("admin", "super_admin")

    @property
    def is_staff_or_above(self) -> bool:
        return self.role in ("admin", "user", "super_admin")

    @property
    def role_label(self) -> str:
        role = canonical_role(self.role)
        return ROLE_LABELS.get(role, role.replace("_", " ").title())

    def _granted(self) -> frozenset:
        return effective_permissions(self.role, self._perm_grants, self._perm_revokes)

    def can(self, permission: str) -> bool:
        if self.is_admin:
            return True
        return permission in self._granted()

    def has_permission(self, permission: str) -> bool:
        return self.can(permission)

    def has_any_permission(self, *permissions: str) -> bool:
        if self.is_admin:
            return True
        granted = self._granted()
        return any(p in granted for p in permissions)

    def has_all_permissions(self, *permissions: str) -> bool:
        if self.is_admin:
            return True
        granted = self._granted()
        return all(p in granted for p in permissions)

    @property
    def permissions(self) -> set[str]:
        return set(self._granted())
