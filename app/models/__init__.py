"""
Database models for LABMATE (multi-tenant).
Every tenant-scoped model carries org_id and exposes a .for_org() classmethod.
"""
from datetime import datetime

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db
from app.rbac import RBACMixin


# ── Tenant mixin ──────────────────────────────────────────────────────────────

class OrgScoped:
    """Mixin that adds org_id and a scoped query helper to any model."""
    org_id = db.Column(db.Integer, db.ForeignKey('organisation.id'),
                       nullable=False, index=True)

    @classmethod
    def for_org(cls, org_id):
        return cls.query.filter_by(org_id=org_id)


# ── Organisation ──────────────────────────────────────────────────────────────

class Organisation(db.Model):
    __tablename__ = 'organisation'

    id         = db.Column(db.Integer, primary_key=True)
    name       = db.Column(db.String(150), nullable=False)
    slug       = db.Column(db.String(60), unique=True, nullable=False, index=True)
    logo       = db.Column(db.String(255))
    is_active  = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Relationships
    users    = db.relationship('User',           backref='organisation', lazy=True)
    settings = db.relationship('SystemSettings', backref='organisation',
                               uselist=False, lazy=True)

    def __repr__(self):
        return f'<Organisation {self.slug}>'


# ── User ──────────────────────────────────────────────────────────────────────

class User(RBACMixin, UserMixin, db.Model):
    """
    Application user.

    Inherits from :class:`~app.rbac.RBACMixin` for fine-grained permission
    helpers (``user.can(P.INVENTORY_EDIT)``, ``user.role_label``, etc.).

    Roles (stored in ``role`` column)
    ----------------------------------
    super_admin     – platform-level omnipotent (cross-org)
    admin           – full access within their organisation
    lab_manager     – full access except user management / system settings
    purchase_manager– purchasing + inventory view focus
    staff           – operational day-to-day, no critical delete / billing
    viewer          – read-only across inventory and purchase orders
    """
    id              = db.Column(db.Integer, primary_key=True)
    org_id          = db.Column(db.Integer, db.ForeignKey('organisation.id'),
                                nullable=False, index=True)
    name            = db.Column(db.String(100), nullable=False)
    email           = db.Column(db.String(100), unique=True, nullable=False, index=True)
    password_hash   = db.Column(db.String(200), nullable=False)
    # Roles: super_admin | admin | lab_manager | purchase_manager | staff | viewer
    role            = db.Column(db.String(20), nullable=False, default='viewer')
    profile_picture = db.Column(db.String(255))
    phone           = db.Column(db.String(30))
    department      = db.Column(db.String(100))
    designation     = db.Column(db.String(100))
    bio             = db.Column(db.Text)
    created_at      = db.Column(db.DateTime, default=datetime.utcnow)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    # is_super_admin, can(), has_permission(), role_label, etc. come from RBACMixin

    def __repr__(self):
        return f'<User {self.email}>'


# ── Vendor ────────────────────────────────────────────────────────────────────

class Vendor(OrgScoped, db.Model):
    id             = db.Column(db.Integer, primary_key=True)
    name           = db.Column(db.String(100), nullable=False)
    contact_person = db.Column(db.String(100))
    email          = db.Column(db.String(100))
    phone          = db.Column(db.String(20))
    address        = db.Column(db.Text)
    gst_no         = db.Column(db.String(30))
    created_at     = db.Column(db.DateTime, default=datetime.utcnow)

    inventory_items = db.relationship('Inventory',     backref='vendor', lazy=True)
    purchase_orders = db.relationship('PurchaseOrder', backref='vendor', lazy=True)
    bills           = db.relationship('Bill',          backref='vendor', lazy=True)

    def __repr__(self):
        return f'<Vendor {self.name}>'


# ── Category ──────────────────────────────────────────────────────────────────

class Category(OrgScoped, db.Model):
    id          = db.Column(db.Integer, primary_key=True)
    name        = db.Column(db.String(50), nullable=False)
    description = db.Column(db.Text)

    inventory_items = db.relationship('Inventory', backref='category', lazy=True)

    def __repr__(self):
        return f'<Category {self.name}>'


# ── Inventory ─────────────────────────────────────────────────────────────────

class Inventory(OrgScoped, db.Model):
    id                = db.Column(db.Integer, primary_key=True)
    item_name         = db.Column(db.String(100), nullable=False, index=True)
    catalog_number    = db.Column(db.String(50))
    category_id       = db.Column(db.Integer, db.ForeignKey('category.id'))
    vendor_id         = db.Column(db.Integer, db.ForeignKey('vendor.id'))
    quantity_in_stock = db.Column(db.Float, default=0)
    pack_size         = db.Column(db.String(50))
    location          = db.Column(db.String(100))
    unit_price        = db.Column(db.Float)
    expiry_date       = db.Column(db.Date)
    min_stock_alert   = db.Column(db.Float, default=5)
    company           = db.Column(db.String(100))
    created_at        = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at        = db.Column(db.DateTime, default=datetime.utcnow,
                                  onupdate=datetime.utcnow)

    # ── Barcode Tracking ──
    barcode           = db.Column(db.String(100), index=True)

    # ── Chemical Safety & MSDS ──
    is_chemical       = db.Column(db.Boolean, default=False)
    hazard_flags      = db.Column(db.String(255))
    storage_reqs      = db.Column(db.String(255))
    msds_file_path    = db.Column(db.String(255))

    stock_movements = db.relationship('StockMovement', backref='item', lazy=True)

    def __repr__(self):
        return f'<Inventory {self.item_name}>'


# ── StockMovement ─────────────────────────────────────────────────────────────

class StockMovement(OrgScoped, db.Model):
    id              = db.Column(db.Integer, primary_key=True)
    item_id         = db.Column(db.Integer, db.ForeignKey('inventory.id'), nullable=False)
    change_type     = db.Column(db.String(10), nullable=False)
    quantity        = db.Column(db.Float, nullable=False)
    user_id         = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    requested_by_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    date            = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    reason          = db.Column(db.Text)
    approved        = db.Column(db.Boolean, default=False)
    approved_by_id  = db.Column(db.Integer, db.ForeignKey('user.id'))

    user         = db.relationship('User', foreign_keys=[user_id],
                                   backref='stock_movements')
    requested_by = db.relationship('User', foreign_keys=[requested_by_id])
    approved_by  = db.relationship('User', foreign_keys=[approved_by_id])


# ── NewItemRequest ────────────────────────────────────────────────────────────

class NewItemRequest(OrgScoped, db.Model):
    id                = db.Column(db.Integer, primary_key=True)
    item_name         = db.Column(db.String(100), nullable=False)
    catalog_number    = db.Column(db.String(50))
    category_id       = db.Column(db.Integer, db.ForeignKey('category.id'))
    vendor_id         = db.Column(db.Integer, db.ForeignKey('vendor.id'))
    quantity          = db.Column(db.Float, nullable=False)
    unit_price        = db.Column(db.Float)
    urgency           = db.Column(db.String(20), default='normal')
    reason            = db.Column(db.Text)
    specifications    = db.Column(db.Text)
    requester_id      = db.Column(db.Integer, db.ForeignKey('user.id'))
    status            = db.Column(db.String(20), default='new', index=True)
    approved_by_id    = db.Column(db.Integer, db.ForeignKey('user.id'))
    date_requested    = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    date_approved     = db.Column(db.DateTime)
    date_received     = db.Column(db.DateTime)
    purchase_order_id = db.Column(db.Integer, db.ForeignKey('purchase_order.id'))
    tax               = db.Column(db.Float, default=0)
    project_id        = db.Column(db.Integer, db.ForeignKey('project.id'))
    company           = db.Column(db.String(100))
    po_status         = db.Column(db.String(20))  # 'draft' or 'submitted'

    requester      = db.relationship('User', foreign_keys=[requester_id],
                                     backref='new_item_requests')
    approved_by    = db.relationship('User', foreign_keys=[approved_by_id])
    purchase_order = db.relationship('PurchaseOrder',
                                     foreign_keys=[purchase_order_id])
    vendor         = db.relationship('Vendor',   foreign_keys=[vendor_id])
    project        = db.relationship('Project',  foreign_keys=[project_id])
    category       = db.relationship('Category', foreign_keys=[category_id])

    @property
    def display_status(self):
        """Return the display status based on status and PO state."""
        if self.status == 'approved' and not self.purchase_order_id:
            return 'Approved – Waiting for PO'
        elif self.status == 'approved' and self.purchase_order_id and self.po_status == 'draft':
            return 'PO Draft Saved'
        elif self.status == 'ordered':
            return 'Ordered'
        elif self.status == 'received':
            return 'Received'
        elif self.status == 'denied':
            return 'Denied'
        elif self.status == 'new':
            return 'New'
        return self.status.capitalize()

    @property
    def status_color(self):
        return {'new': 'info', 'approved': 'success', 'ordered': 'primary',
                'received': 'dark', 'denied': 'danger'}.get(self.status, 'secondary')

    @property
    def urgency_color(self):
        return {'low': 'secondary', 'normal': 'info', 'high': 'warning',
                'critical': 'danger'}.get(self.urgency, 'secondary')


# ── PurchaseOrder ─────────────────────────────────────────────────────────────

class PurchaseOrder(OrgScoped, db.Model):
    id               = db.Column(db.Integer, primary_key=True)
    po_number        = db.Column(db.String(20), nullable=False, index=True)
    vendor_id        = db.Column(db.Integer, db.ForeignKey('vendor.id'), nullable=False)
    project_id       = db.Column(db.Integer, db.ForeignKey('project.id'))
    project_name     = db.Column(db.String(100))
    company          = db.Column(db.String(100))
    date             = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    approved_by_id   = db.Column(db.Integer, db.ForeignKey('user.id'))
    items_json       = db.Column(db.Text)
    subtotal         = db.Column(db.Float, default=0)
    tax              = db.Column(db.Float, default=0)
    shipping         = db.Column(db.Float, default=0)
    total            = db.Column(db.Float, default=0)
    currency         = db.Column(db.String(3), default='INR')
    status           = db.Column(db.String(20), default='draft', index=True)
    notes            = db.Column(db.Text)
    received_date    = db.Column(db.DateTime)
    received_by_id   = db.Column(db.Integer, db.ForeignKey('user.id'))
    catalog_number   = db.Column(db.String(50))
    round_off        = db.Column(db.Float, default=0)
    quotation_number = db.Column(db.String(100))

    approved_by = db.relationship('User', foreign_keys=[approved_by_id],
                                  backref='approved_purchase_orders')
    received_by = db.relationship('User', foreign_keys=[received_by_id],
                                  backref='received_purchase_orders')
    bills   = db.relationship('Bill',              backref='purchase_order', lazy=True)
    items   = db.relationship('PurchaseOrderItem', backref='purchase_order', lazy=True)
    project = db.relationship('Project', foreign_keys=[project_id])

    def __repr__(self):
        return f'<PurchaseOrder {self.po_number}>'


# ── PurchaseOrderItem ─────────────────────────────────────────────────────────

class PurchaseOrderItem(db.Model):
    id          = db.Column(db.Integer, primary_key=True)
    po_id       = db.Column(db.Integer, db.ForeignKey('purchase_order.id'), nullable=False)
    item_id     = db.Column(db.Integer, db.ForeignKey('inventory.id'))
    item_name   = db.Column(db.String(100))
    quantity    = db.Column(db.Float, nullable=False)
    unit_price  = db.Column(db.Float, nullable=False)
    total_price = db.Column(db.Float, nullable=False)
    notes       = db.Column(db.Text)

    item = db.relationship('Inventory', backref='purchase_order_items')


# ── Bill ──────────────────────────────────────────────────────────────────────

class Bill(OrgScoped, db.Model):
    id             = db.Column(db.Integer, primary_key=True)
    po_id          = db.Column(db.Integer, db.ForeignKey('purchase_order.id'))
    vendor_id      = db.Column(db.Integer, db.ForeignKey('vendor.id'), nullable=False)
    date           = db.Column(db.Date, nullable=False, index=True)
    bill_number    = db.Column(db.String(50))
    total_amount   = db.Column(db.Float, nullable=False)
    tax            = db.Column(db.Float, default=0)
    shipping       = db.Column(db.Float, default=0)
    file_path      = db.Column(db.String(255))
    payment_status = db.Column(db.String(20), default='pending', index=True)
    payment_method = db.Column(db.String(50))
    payment_date   = db.Column(db.Date)
    notes          = db.Column(db.Text)
    created_at     = db.Column(db.DateTime, default=datetime.utcnow)


# ── SystemSettings (one row per org) ─────────────────────────────────────────

class SystemSettings(db.Model):
    id                                 = db.Column(db.Integer, primary_key=True)
    org_id                             = db.Column(db.Integer,
                                                   db.ForeignKey('organisation.id'),
                                                   unique=True, nullable=False)
    require_new_item_approval          = db.Column(db.Boolean, default=True)
    notify_admins_on_new_request       = db.Column(db.Boolean, default=True)
    notify_requesters_on_status_change = db.Column(db.Boolean, default=True)
    organization_name                  = db.Column(db.String(100),
                                                   default='Lab Inventory System')
    organization_logo                  = db.Column(db.String(255))
    shipping_name                      = db.Column(db.String(100))
    shipping_address                   = db.Column(db.Text)
    shipping_gst                       = db.Column(db.String(20))
    shipping_phone                     = db.Column(db.String(20))
    shipping_contact                   = db.Column(db.String(100))
    same_as_shipping                   = db.Column(db.Boolean, default=True)
    billing_name                       = db.Column(db.String(100))
    billing_address                    = db.Column(db.Text)
    billing_gst                        = db.Column(db.String(20))
    terms_and_conditions               = db.Column(db.Text)
    payment_terms  = db.Column(db.String(200),
                               default='50% advance and 50% upon delivery')
    delivery_terms = db.Column(db.String(200),
                               default='The vendor is responsible for ensuring timely delivery')
    quality_terms  = db.Column(db.String(200),
                               default='Products must meet acceptable quality standards')
    created_at     = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at     = db.Column(db.DateTime, default=datetime.utcnow,
                               onupdate=datetime.utcnow)


# ── Project ───────────────────────────────────────────────────────────────────

class Project(OrgScoped, db.Model):
    id          = db.Column(db.Integer, primary_key=True)
    name        = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text)
    created_at  = db.Column(db.DateTime, default=datetime.utcnow)

    def __repr__(self):
        return f'<Project {self.name}>'


# ── StorageLocation ───────────────────────────────────────────────────────────

class StorageLocation(OrgScoped, db.Model):
    id         = db.Column(db.Integer, primary_key=True)
    name       = db.Column(db.String(100), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def __repr__(self):
        return f'<StorageLocation {self.name}>'

# ── Equipment Maintenance & Booking System ────────────────────────────────────

class Equipment(OrgScoped, db.Model):
    id         = db.Column(db.Integer, primary_key=True)
    name       = db.Column(db.String(150), nullable=False)
    serial_num = db.Column(db.String(100))
    location   = db.Column(db.String(100))
    is_active  = db.Column(db.Boolean, default=True)
    last_maint = db.Column(db.Date)
    next_maint = db.Column(db.Date)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    maintenances = db.relationship('EquipmentMaintenance', backref='equipment', lazy=True, cascade='all, delete-orphan')
    bookings     = db.relationship('EquipmentBooking', backref='equipment', lazy=True, cascade='all, delete-orphan')

class EquipmentMaintenance(OrgScoped, db.Model):
    id             = db.Column(db.Integer, primary_key=True)
    equipment_id   = db.Column(db.Integer, db.ForeignKey('equipment.id'), nullable=False)
    date_performed = db.Column(db.Date, nullable=False)
    performed_by   = db.Column(db.String(150))
    notes          = db.Column(db.Text)
    cost           = db.Column(db.Float, default=0)

class EquipmentBooking(OrgScoped, db.Model):
    id           = db.Column(db.Integer, primary_key=True)
    equipment_id = db.Column(db.Integer, db.ForeignKey('equipment.id'), nullable=False)
    user_id      = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    start_time   = db.Column(db.DateTime, nullable=False)
    end_time     = db.Column(db.DateTime, nullable=False)
    purpose      = db.Column(db.Text)
    status       = db.Column(db.String(20), default='active')

    user = db.relationship('User', foreign_keys=[user_id])


# ── Dynamic Role-Permission Store ──────────────────────────────────────────────

class RolePermission(db.Model):
    """
    Dynamic role-permission mapping — the DB backing for RBAC.

    Seeded from ``app.rbac.ROLE_PERMISSIONS`` on first boot.
    Managed via the admin Permission Matrix panel at /admin/permissions.

    ``super_admin`` is NOT stored here (it bypasses all checks).
    """
    __tablename__ = 'role_permission'

    id         = db.Column(db.Integer, primary_key=True)
    role       = db.Column(db.String(30), nullable=False, index=True)
    permission = db.Column(db.String(100), nullable=False, index=True)
    granted_at = db.Column(db.DateTime, default=datetime.utcnow)
    granted_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)

    __table_args__ = (
        db.UniqueConstraint('role', 'permission', name='uq_role_permission'),
    )

    grantor = db.relationship('User', foreign_keys=[granted_by],
                              backref='granted_permissions')

    def __repr__(self):
        return f'<RolePermission {self.role}:{self.permission}>'


# ── Audit Log (GxP Compliance) ────────────────────────────────────────────────

class AuditLog(OrgScoped, db.Model):
    id          = db.Column(db.Integer, primary_key=True)
    user_id     = db.Column(db.Integer, db.ForeignKey('user.id'))
    action      = db.Column(db.String(100), nullable=False)
    target_type = db.Column(db.String(50))
    target_id   = db.Column(db.String(50))
    details     = db.Column(db.Text)
    ip_address  = db.Column(db.String(50))
    timestamp   = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    user = db.relationship('User', foreign_keys=[user_id])
