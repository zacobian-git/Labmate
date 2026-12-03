"""Database models for LABCORE.

All models use UUID primary keys and map to the PostgreSQL schema used by the app.
The app stores profile metadata and membership information directly in the database.
"""
import uuid as _uuid

from sqlalchemy.dialects.postgresql import UUID as PG_UUID


from app.extensions import db
from app.rbac import RBACMixin


# ── UUID helper ───────────────────────────────────────────────────────────────
def UUIDColumn(**kwargs):
    """Create a UUID column for PostgreSQL."""
    return db.Column(
        PG_UUID(as_uuid=True),
        default=_uuid.uuid4,
        **kwargs,
    )


# ── Tenant mixin ──────────────────────────────────────────────────────────────

class OrgScoped:
    """Mixin that adds organization_id and a scoped query helper to any model."""
    organization_id = db.Column(
        PG_UUID(as_uuid=True),
        db.ForeignKey('organizations.id'),
        nullable=False,
        index=True,
    )

    @classmethod
    def for_org(cls, org_id):
        return cls.query.filter_by(organization_id=org_id)


# ── Organization ──────────────────────────────────────────────────────────────

class Organization(db.Model):
    __tablename__ = 'organizations'

    id         = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    name       = db.Column(db.Text, nullable=False)
    slug       = db.Column(db.Text, unique=True, index=True)
    logo_url   = db.Column(db.Text)
    is_active  = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), server_default=db.func.now())

    @property
    def logo(self):
        """Return the public URL for the logo."""
        if not self.logo_url:
            return None
        if '/' in self.logo_url:
            from app.services.storage import StorageService
            return StorageService.get_url('logos', self.logo_url)
        return self.logo_url

    # Relationships
    settings = db.relationship('SystemSettings', backref='organization',
                               uselist=False, lazy=True)

    def __repr__(self):
        return f'<Organization {self.slug or self.name}>'


# ── Profile (replaces User) ──────────────────────────────────────────────────

class Profile(RBACMixin, db.Model):
    """User profile stored in PostgreSQL."""
    __tablename__ = 'profiles'

    id = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    full_name = db.Column(db.Text)
    email = db.Column(db.Text, unique=True, index=True)
    password_hash = db.Column(db.Text)
    avatar_url = db.Column(db.Text)
    phone = db.Column(db.Text)
    department = db.Column(db.Text)
    designation = db.Column(db.Text)
    bio = db.Column(db.Text)
    # Convenience denormalization for the webtool session context
    org_id     = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('organizations.id'))
    is_verified = db.Column(db.Boolean, default=False, nullable=False)
    verified_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), server_default=db.func.now())
    updated_at = db.Column(db.DateTime(timezone=True), server_default=db.func.now())

    # Dynamically resolved from memberships — cached in session after login
    _role = None
    _organization_id = None

    @property
    def name(self):
        """Backward-compat: templates and mailer use .name everywhere."""
        return self.full_name or self.email or 'Unknown'

    @name.setter
    def name(self, value):
        self.full_name = value

    @property
    def profile_picture(self):
        """Return the public URL for the avatar."""
        if not self.avatar_url:
            return None
        # If the stored value is a path, resolve it through the storage service
        if '/' in self.avatar_url:
            from app.services.storage import StorageService
            return StorageService.get_url('avatars', self.avatar_url)
        # Fallback for old local files (backward compatibility)
        return self.avatar_url

    @profile_picture.setter
    def profile_picture(self, value):
        self.avatar_url = value

    @property
    def role(self):
        """Role from session-cached membership lookup."""
        if self._role:
            from app.rbac import canonical_role
            return canonical_role(self._role)
        if Supplier.query.filter_by(portal_user_id=self.id).first():
            return 'supplier'
        # Fallback: query memberships table
        membership = Membership.query.filter_by(user_id=self.id).first()
        if membership:
            from app.rbac import canonical_role
            return canonical_role(membership.role)
        return 'user'

    @role.setter
    def role(self, value):
        self._role = value

    @property
    def organization_id(self):
        """Unified access to org context (from session cache or column)."""
        return self._organization_id or self.org_id

    @organization_id.setter
    def organization_id(self, value):
        self.org_id = value
        self._organization_id = value

    @property
    def is_authenticated(self):
        return True

    @property
    def is_active(self):
        return True

    @property
    def is_anonymous(self):
        return False

    def get_id(self):
        return str(self.id)

    def __repr__(self):
        return f'<Profile {self.email}>'


# ── Membership (org-user-role join) ───────────────────────────────────────────

class Membership(db.Model):
    __tablename__ = 'memberships'

    id              = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    user_id         = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('profiles.id'), nullable=False, index=True)
    organization_id = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('organizations.id'), nullable=False)
    role            = db.Column(db.Text, nullable=False, default='user', server_default='user')
    joined_at       = db.Column(db.DateTime(timezone=True), server_default=db.func.now())

    profile      = db.relationship('Profile', backref='memberships', foreign_keys=[user_id])
    organization = db.relationship('Organization', backref='memberships', foreign_keys=[organization_id])

    __table_args__ = (
        db.UniqueConstraint('user_id', 'organization_id', name='uq_membership'),
        db.CheckConstraint(
            "role IN ('admin', 'user', 'super_admin')",
            name='ck_membership_supported_role',
        ),
        db.Index(
            'uq_membership_single_admin_per_org',
            'organization_id',
            unique=True,
            postgresql_where=db.text("role = 'admin'"),
            sqlite_where=db.text("role = 'admin'"),
        ),
    )


# ── Supplier (was Vendor) ────────────────────────────────────────────────────

class Supplier(OrgScoped, db.Model):
    __tablename__ = 'suppliers'

    id             = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    name           = db.Column(db.Text, nullable=False)
    contact_person = db.Column(db.Text)
    email          = db.Column(db.Text)
    phone          = db.Column(db.Text)
    address        = db.Column(db.Text)
    gst_no         = db.Column(db.Text)
    portal_user_id = db.Column(
        PG_UUID(as_uuid=True),
        db.ForeignKey('profiles.id', ondelete='SET NULL'),
        unique=True,
    )
    created_at     = db.Column(db.DateTime(timezone=True), server_default=db.func.now())

    inventory_items  = db.relationship('InventoryItem',   back_populates='supplier', lazy=True)
    purchase_records = db.relationship('PurchaseRecord',  back_populates='supplier', lazy=True)
    bills            = db.relationship('Bill',            back_populates='supplier', lazy=True)
    organization     = db.relationship('Organization')
    portal_user      = db.relationship('Profile', foreign_keys=[portal_user_id])
    invoices         = db.relationship('SupplierInvoice', back_populates='supplier', lazy=True)

    def __repr__(self):
        return f'<Supplier {self.name}>'


# ── Category ──────────────────────────────────────────────────────────────────

class Category(OrgScoped, db.Model):
    __tablename__ = 'categories'

    id          = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    name        = db.Column(db.Text, nullable=False)
    description = db.Column(db.Text)
    color       = db.Column(db.Text)
    icon        = db.Column(db.Text)
    created_at  = db.Column(db.DateTime(timezone=True), server_default=db.func.now())

    inventory_items = db.relationship('InventoryItem', backref='category', lazy=True)

    def __repr__(self):
        return f'<Category {self.name}>'


# ── Location (was StorageLocation) ────────────────────────────────────────────

class Location(OrgScoped, db.Model):
    __tablename__ = 'locations'

    id         = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    name       = db.Column(db.Text, nullable=False)
    type       = db.Column(db.Text)       # 'building', 'room', 'shelf', etc.
    parent_id  = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('locations.id'))
    path       = db.Column(db.Text)       # hierarchical path e.g. "Building A > Room 101 > Shelf 3"
    is_active  = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), server_default=db.func.now())

    children = db.relationship('Location', backref=db.backref('parent', remote_side='Location.id'), lazy=True)

    def __repr__(self):
        return f'<Location {self.path or self.name}>'


# ── InventoryItem (was Inventory) ─────────────────────────────────────────────

class InventoryItem(OrgScoped, db.Model):
    __tablename__ = 'inventory_items'

    id              = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    name            = db.Column(db.Text, nullable=False, index=True)
    catalog_number  = db.Column(db.Text)
    category_id     = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('categories.id'))
    supplier_id     = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('suppliers.id'))
    quantity        = db.Column(db.Numeric, default=0)
    pack_size       = db.Column(db.Text)
    location_id     = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('locations.id'))
    unit_price      = db.Column(db.Numeric)
    expiry_date     = db.Column(db.Date)
    min_stock_level = db.Column(db.Numeric, default=5)
    company         = db.Column(db.Text)
    created_at      = db.Column(db.DateTime(timezone=True), server_default=db.func.now())
    updated_at      = db.Column(db.DateTime(timezone=True), server_default=db.func.now())

    # ── Barcode Tracking ──
    barcode         = db.Column(db.Text, index=True)

    # ── Chemical Safety & MSDS ──
    is_chemical     = db.Column(db.Boolean, default=False)
    hazard_flags    = db.Column(db.Text)
    storage_reqs    = db.Column(db.Text)
    msds_file_path  = db.Column(db.Text)
    notes           = db.Column(db.Text)

    @property
    def msds_url(self):
        """Returns a signed URL for the MSDS file."""
        if not self.msds_file_path:
            return None
        from app.services.storage import StorageService
        return StorageService.get_url('msds', self.msds_file_path)

    # Relationships
    location           = db.relationship('Location', backref='inventory_items', lazy=True)
    supplier           = db.relationship('Supplier', back_populates='inventory_items', lazy=True)
    stock_transactions = db.relationship('StockTransaction', backref='item', lazy=True)

    # ── Backward-compat property aliases ──
    @property
    def item_name(self):
        return self.name

    @item_name.setter
    def item_name(self, value):
        self.name = value

    @property
    def quantity_in_stock(self):
        return float(self.quantity or 0)

    @quantity_in_stock.setter
    def quantity_in_stock(self, value):
        self.quantity = value

    @property
    def min_stock_alert(self):
        return float(self.min_stock_level or 5)

    @min_stock_alert.setter
    def min_stock_alert(self, value):
        self.min_stock_level = value

    @property
    def vendor(self):
        """Backward-compat: templates reference item.vendor."""
        return self.supplier

    @property
    def vendor_id(self):
        return self.supplier_id

    @vendor_id.setter
    def vendor_id(self, value):
        self.supplier_id = value

    def __repr__(self):
        return f'<InventoryItem {self.name}>'


# ── StockTransaction (was StockMovement) ──────────────────────────────────────

class StockTransaction(OrgScoped, db.Model):
    __tablename__ = 'stock_transactions'

    id                = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    inventory_item_id = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('inventory_items.id'), nullable=False)
    type              = db.Column(db.Text, nullable=False)    # 'inbound', 'outbound', 'adjustment'
    quantity          = db.Column(db.Numeric, nullable=False)
    performed_by      = db.Column(PG_UUID(as_uuid=True))
    reason            = db.Column(db.Text)
    approved          = db.Column(db.Boolean, default=False)
    approved_by_id    = db.Column(PG_UUID(as_uuid=True))
    created_at        = db.Column(db.DateTime(timezone=True), server_default=db.func.now(), index=True)

    # ── Backward-compat property aliases ──
    @property
    def item_id(self):
        return self.inventory_item_id

    @item_id.setter
    def item_id(self, value):
        self.inventory_item_id = value

    @property
    def change_type(self):
        """Map new type values back to old 'add'/'remove' for templates."""
        mapping = {'inbound': 'add', 'outbound': 'remove', 'adjustment': 'adjustment'}
        return mapping.get(self.type, self.type)

    @change_type.setter
    def change_type(self, value):
        """Map old 'add'/'remove' to new 'inbound'/'outbound'."""
        mapping = {'add': 'inbound', 'remove': 'outbound'}
        self.type = mapping.get(value, value)

    @property
    def user_id(self):
        return self.performed_by

    @user_id.setter
    def user_id(self, value):
        self.performed_by = value

    @property
    def date(self):
        return self.created_at

    @property
    def user(self):
        """Backward-compat: look up profile by performed_by UUID."""
        if self.performed_by:
            return db.session.get(Profile, self.performed_by)
        return None

    @property
    def requested_by(self):
        return None  # not tracked in new schema

    @property
    def approved_by(self):
        if self.approved_by_id:
            return db.session.get(Profile, self.approved_by_id)
        return None

    @approved_by.setter
    def approved_by(self, value):
        if hasattr(value, 'id'):
            self.approved_by_id = value.id
        else:
            self.approved_by_id = value


# ── NewItemRequest ────────────────────────────────────────────────────────────

class NewItemRequest(OrgScoped, db.Model):
    __tablename__ = 'new_item_requests'

    id                 = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    item_name          = db.Column(db.Text, nullable=False)
    catalog_number     = db.Column(db.Text)
    category_id        = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('categories.id'))
    supplier_id        = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('suppliers.id'))
    quantity           = db.Column(db.Numeric, nullable=False)
    unit_price         = db.Column(db.Numeric)
    urgency            = db.Column(db.Text, default='normal')
    reason             = db.Column(db.Text)
    specifications     = db.Column(db.Text)
    requester_id       = db.Column(PG_UUID(as_uuid=True))
    status             = db.Column(db.Text, default='new', index=True)
    approved_by        = db.Column(PG_UUID(as_uuid=True))
    date_requested     = db.Column(db.DateTime(timezone=True), server_default=db.func.now(), index=True)
    date_approved      = db.Column(db.DateTime(timezone=True))
    date_received      = db.Column(db.DateTime(timezone=True))
    purchase_record_id = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('purchase_records.id'))
    tax                = db.Column(db.Numeric, default=0)
    project_id         = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('projects.id'))
    company            = db.Column(db.Text)
    po_status          = db.Column(db.Text)

    # Relationships
    requester_profile = db.relationship('Profile', foreign_keys=[requester_id],
                                        primaryjoin='NewItemRequest.requester_id == Profile.id',
                                        backref='new_item_requests')
    approver_profile  = db.relationship('Profile', foreign_keys=[approved_by],
                                        primaryjoin='NewItemRequest.approved_by == Profile.id')
    purchase_record   = db.relationship('PurchaseRecord', foreign_keys=[purchase_record_id])
    supplier_rel      = db.relationship('Supplier',  foreign_keys=[supplier_id])
    project           = db.relationship('Project',   foreign_keys=[project_id])
    category          = db.relationship('Category',  foreign_keys=[category_id])

    # ── Backward-compat aliases ──
    @property
    def vendor_id(self):
        return self.supplier_id

    @vendor_id.setter
    def vendor_id(self, value):
        self.supplier_id = value

    @property
    def vendor(self):
        return self.supplier_rel

    @property
    def requester(self):
        return self.requester_profile

    @property
    def approved_by_id(self):
        return self.approved_by

    @approved_by_id.setter
    def approved_by_id(self, value):
        self.approved_by = value

    @property
    def purchase_order_id(self):
        return self.purchase_record_id

    @purchase_order_id.setter
    def purchase_order_id(self, value):
        self.purchase_record_id = value

    @property
    def purchase_order(self):
        return self.purchase_record

    @property
    def display_status(self):
        """Return the display status based on status and PO state."""
        if self.status == 'approved' and not self.purchase_record_id:
            return 'Approved – Waiting for PO'
        elif self.status == 'approved' and self.purchase_record_id and self.po_status == 'draft':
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


# ── PurchaseRecord (was PurchaseOrder) ────────────────────────────────────────

class PurchaseRecord(OrgScoped, db.Model):
    __tablename__ = 'purchase_records'

    id               = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    supplier_id      = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('suppliers.id'), nullable=False)
    total_amount     = db.Column(db.Numeric, default=0)
    notes            = db.Column(db.Text)
    created_at       = db.Column(db.DateTime(timezone=True), server_default=db.func.now(), index=True)

    # Extended PO lifecycle fields (webtool-specific)
    po_number        = db.Column(db.Text, index=True)
    project_id       = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('projects.id'))
    project_name     = db.Column(db.Text)
    company          = db.Column(db.Text)
    status           = db.Column(db.Text, default='draft', index=True)
    subtotal         = db.Column(db.Numeric, default=0)
    tax              = db.Column(db.Numeric, default=0)
    shipping         = db.Column(db.Numeric, default=0)
    round_off        = db.Column(db.Numeric, default=0)
    total            = db.Column(db.Numeric, default=0)
    quantity         = db.Column(db.Numeric, nullable=False, default=0)
    currency         = db.Column(db.Text, default='INR')
    items_json       = db.Column(db.Text)
    catalog_number   = db.Column(db.Text)
    quotation_number = db.Column(db.Text)
    received_date    = db.Column(db.DateTime(timezone=True))
    received_by      = db.Column(PG_UUID(as_uuid=True))
    approved_by      = db.Column(PG_UUID(as_uuid=True))

    # Relationships
    supplier          = db.relationship('Supplier', back_populates='purchase_records')
    approved_by_rel   = db.relationship('Profile', foreign_keys=[approved_by],
                                        primaryjoin='PurchaseRecord.approved_by == Profile.id')
    received_by_rel   = db.relationship('Profile', foreign_keys=[received_by],
                                        primaryjoin='PurchaseRecord.received_by == Profile.id')
    bills             = db.relationship('Bill', backref='purchase_record', lazy=True)
    items             = db.relationship('PurchaseOrderItem', backref='purchase_record', lazy=True)
    project           = db.relationship('Project', foreign_keys=[project_id])
    delivery_updates  = db.relationship(
        'SupplierDeliveryUpdate', back_populates='purchase_record',
        order_by='SupplierDeliveryUpdate.created_at.desc()', lazy=True,
    )

    # ── Backward-compat aliases ──
    @property
    def vendor_id(self):
        return self.supplier_id

    @vendor_id.setter
    def vendor_id(self, value):
        self.supplier_id = value

    @property
    def vendor(self):
        return self.supplier

    @property
    def supplier_rel(self):
        """Backward-compat alias used by templates/services."""
        return self.supplier

    @property
    def date(self):
        return self.created_at

    @date.setter
    def date(self, value):
        self.created_at = value

    @property
    def grand_total(self):
        return self.total or self.total_amount or 0

    @property
    def approved_by_id(self):
        return self.approved_by

    @approved_by_id.setter
    def approved_by_id(self, value):
        self.approved_by = value

    @property
    def received_by_id(self):
        return self.received_by

    @received_by_id.setter
    def received_by_id(self, value):
        self.received_by = value

    @property
    def approved_by_profile(self):
        return self.approved_by_rel

    @property
    def approver_profile(self):
        """Backward-compat alias used by templates/services."""
        return self.approved_by_rel

    @property
    def received_by_profile(self):
        return self.received_by_rel

    def __repr__(self):
        return f'<PurchaseRecord {self.po_number}>'


class SupplierInvitation(db.Model):
    __tablename__ = 'supplier_invitations'

    id         = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    supplier_id = db.Column(
        PG_UUID(as_uuid=True),
        db.ForeignKey('suppliers.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    email       = db.Column(db.Text, nullable=False)
    token_hash  = db.Column(db.Text, nullable=False, unique=True)
    expires_at  = db.Column(db.DateTime(timezone=True), nullable=False)
    accepted_at = db.Column(db.DateTime(timezone=True))
    created_at  = db.Column(db.DateTime(timezone=True), server_default=db.func.now())

    supplier = db.relationship('Supplier')


class SupplierDeliveryUpdate(db.Model):
    __tablename__ = 'supplier_delivery_updates'

    id                 = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    purchase_record_id = db.Column(
        PG_UUID(as_uuid=True),
        db.ForeignKey('purchase_records.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    supplier_id        = db.Column(
        PG_UUID(as_uuid=True),
        db.ForeignKey('suppliers.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    status             = db.Column(db.Text, nullable=False)
    tracking_number    = db.Column(db.Text)
    expected_date      = db.Column(db.Date)
    note               = db.Column(db.Text)
    updated_by         = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('profiles.id'))
    created_at         = db.Column(db.DateTime(timezone=True), server_default=db.func.now())

    purchase_record = db.relationship('PurchaseRecord', back_populates='delivery_updates')
    supplier        = db.relationship('Supplier')
    updater         = db.relationship('Profile')


# ── PurchaseOrderItem ─────────────────────────────────────────────────────────

class PurchaseOrderItem(db.Model):
    __tablename__ = 'purchase_order_items'

    id                 = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    purchase_record_id = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('purchase_records.id'), nullable=False)
    inventory_item_id  = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('inventory_items.id'))
    item_name          = db.Column(db.Text)
    quantity           = db.Column(db.Numeric, nullable=False)
    unit_price         = db.Column(db.Numeric, nullable=False)
    total_price        = db.Column(db.Numeric, nullable=False)
    notes              = db.Column(db.Text)

    item = db.relationship('InventoryItem', backref='purchase_order_items')

    # ── Backward-compat aliases ──
    @property
    def po_id(self):
        return self.purchase_record_id

    @po_id.setter
    def po_id(self, value):
        self.purchase_record_id = value

    @property
    def item_id(self):
        return self.inventory_item_id

    @item_id.setter
    def item_id(self, value):
        self.inventory_item_id = value


# ── Bill ──────────────────────────────────────────────────────────────────────

class Bill(OrgScoped, db.Model):
    __tablename__ = 'bills'

    id                 = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    purchase_record_id = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('purchase_records.id'))
    supplier_id        = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('suppliers.id'), nullable=False)
    date               = db.Column(db.Date, nullable=False, index=True)
    bill_number        = db.Column(db.Text)
    total_amount       = db.Column(db.Numeric, nullable=False)
    tax                = db.Column(db.Numeric, default=0)
    shipping           = db.Column(db.Numeric, default=0)
    file_path          = db.Column(db.Text)
    payment_status     = db.Column(db.Text, default='pending', index=True)

    @property
    def file_url(self):
        """Returns a signed URL for the bill file."""
        if not self.file_path:
            return None
        from app.services.storage import StorageService
        return StorageService.get_url('bills', self.file_path)
    payment_method     = db.Column(db.Text)
    payment_date       = db.Column(db.Date)
    amount_paid        = db.Column(db.Numeric, default=0)
    notes              = db.Column(db.Text)
    created_at         = db.Column(db.DateTime(timezone=True), server_default=db.func.now())

    # ── Backward-compat aliases ──
    @property
    def po_id(self):
        return self.purchase_record_id

    @po_id.setter
    def po_id(self, value):
        self.purchase_record_id = value

    @property
    def vendor_id(self):
        return self.supplier_id

    @vendor_id.setter
    def vendor_id(self, value):
        self.supplier_id = value

    @property
    def vendor(self):
        return self.supplier_rel

    @property
    def purchase_order(self):
        """Backward-compat: templates reference bill.purchase_order."""
        return self.purchase_record

    supplier = db.relationship('Supplier', back_populates='bills')

    @property
    def supplier_rel(self):
        """Backward-compat alias for supplier."""
        return self.supplier


class SupplierInvoice(OrgScoped, db.Model):
    __tablename__ = 'supplier_invoices'

    id                 = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    supplier_id        = db.Column(
        PG_UUID(as_uuid=True),
        db.ForeignKey('suppliers.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    purchase_record_id = db.Column(
        PG_UUID(as_uuid=True),
        db.ForeignKey('purchase_records.id', ondelete='SET NULL'),
    )
    invoice_number     = db.Column(db.Text, nullable=False)
    invoice_date       = db.Column(db.Date, nullable=False)
    amount             = db.Column(db.Numeric, nullable=False)
    file_path          = db.Column(db.Text, nullable=False)
    uploaded_by        = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('profiles.id'))
    status             = db.Column(db.Text, nullable=False, default='submitted')
    uploaded_at        = db.Column(db.DateTime(timezone=True), server_default=db.func.now())

    supplier        = db.relationship('Supplier', back_populates='invoices')
    purchase_record = db.relationship('PurchaseRecord')
    uploader        = db.relationship('Profile')

    @property
    def file_url(self):
        if not self.file_path:
            return None
        from app.services.storage import StorageService
        return StorageService.get_url('supplier_invoices', self.file_path)


# ── SystemSettings (one row per org, UUID PK) ─────────────────────────────────

class SystemSettings(db.Model):
    __tablename__ = 'system_settings'

    id                                 = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    organization_id                    = db.Column(PG_UUID(as_uuid=True),
                                                   db.ForeignKey('organizations.id'),
                                                   unique=True, nullable=False)
    require_new_item_approval          = db.Column(db.Boolean, default=True)
    notify_admins_on_new_request       = db.Column(db.Boolean, default=True)
    notify_requesters_on_status_change = db.Column(db.Boolean, default=True)
    enable_push_notifications          = db.Column(db.Boolean, default=True)
    organization_slug                  = db.Column(db.Text)
    organization_logo                  = db.Column(db.Text)
    
    @property
    def logo_url(self):
        """Returns the public URL for the organization logo."""
        if not self.organization_logo:
            return None
        if '/' in self.organization_logo:
            from app.services.storage import StorageService
            return StorageService.get_url('logos', self.organization_logo)
        return self.organization_logo
    shipping_name                      = db.Column(db.Text)
    shipping_address                   = db.Column(db.Text)
    shipping_gst                       = db.Column(db.Text)
    shipping_phone                     = db.Column(db.Text)
    shipping_contact                   = db.Column(db.Text)
    same_as_shipping                   = db.Column(db.Boolean, default=True)
    billing_name                       = db.Column(db.Text)
    billing_address                    = db.Column(db.Text)
    billing_gst                        = db.Column(db.Text)
    terms_and_conditions               = db.Column(db.Text)
    payment_terms  = db.Column(db.Text, default='50% advance and 50% upon delivery')
    delivery_terms = db.Column(db.Text, default='The vendor is responsible for ensuring timely delivery')
    quality_terms  = db.Column(db.Text, default='Products must meet acceptable quality standards')

    # Organisation contact (printed on purchase orders)
    contact_email  = db.Column(db.Text)
    contact_phone  = db.Column(db.Text)
    website        = db.Column(db.Text)
    # Regional
    currency_code  = db.Column(db.Text)            # ISO 4217; None → INR
    # Inventory
    expiry_warning_days   = db.Column(db.Integer)  # None → 30
    default_reorder_level = db.Column(db.Numeric)  # None → 5
    low_stock_alerts      = db.Column(db.Boolean, default=True)
    # Purchasing
    po_prefix      = db.Column(db.Text)            # None → "PO"
    # Security
    session_timeout_minutes = db.Column(db.Integer)  # None / 0 → no idle timeout
    allowed_email_domains   = db.Column(db.Text)     # comma separated; empty → any

    created_at     = db.Column(db.DateTime(timezone=True), server_default=db.func.now())
    updated_at     = db.Column(db.DateTime(timezone=True), server_default=db.func.now())
    updated_by     = db.Column(PG_UUID(as_uuid=True))

    # ── Backward-compat aliases ──
    @property
    def org_id(self):
        return self.organization_id

    @org_id.setter
    def org_id(self, value):
        self.organization_id = value

    @property
    def organization_name(self):
        """Organization name is now stored in organizations.name."""
        if self.organization:
            return self.organization.name
        return 'Lab Inventory System'

    @organization_name.setter
    def organization_name(self, value):
        """Set on the parent organization row."""
        if self.organization:
            self.organization.name = value


# ── Project ───────────────────────────────────────────────────────────────────

project_assignees = db.Table('project_assignees',
    db.Column('project_id', PG_UUID(as_uuid=True), db.ForeignKey('projects.id', ondelete='CASCADE'), primary_key=True),
    db.Column('profile_id', PG_UUID(as_uuid=True), db.ForeignKey('profiles.id', ondelete='CASCADE'), primary_key=True)
)

class Project(OrgScoped, db.Model):
    __tablename__ = 'projects'

    id          = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    name        = db.Column(db.Text, nullable=False)
    description = db.Column(db.Text)
    parent_id   = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('projects.id', ondelete='SET NULL'))
    created_at  = db.Column(db.DateTime(timezone=True), server_default=db.func.now())

    sub_projects = db.relationship('Project', backref=db.backref('parent', remote_side=[id]))
    assignees = db.relationship('Profile', secondary=project_assignees, lazy='subquery', backref=db.backref('projects', lazy=True))

    def __repr__(self):
        return f'<Project {self.name}>'


# ── Equipment Maintenance & Booking System ────────────────────────────────────

class Equipment(OrgScoped, db.Model):
    __tablename__ = 'equipment'

    id           = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    name         = db.Column(db.Text, nullable=False)
    serial_num   = db.Column(db.Text)
    location_id  = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('locations.id'))
    location_text = db.Column(db.Text)     # fallback if no structured location
    is_active    = db.Column(db.Boolean, default=True)
    last_maint   = db.Column(db.Date)
    next_maint   = db.Column(db.Date)
    created_at   = db.Column(db.DateTime(timezone=True), server_default=db.func.now())

    location     = db.relationship('Location', backref='equipment', lazy=True)
    maintenances = db.relationship('EquipmentMaintenance', backref='equipment', lazy=True, cascade='all, delete-orphan')
    bookings     = db.relationship('EquipmentBooking', backref='equipment', lazy=True, cascade='all, delete-orphan')

    # ── Backward-compat alias ──
    @property
    def location_name(self):
        if self.location:
            return self.location.path or self.location.name
        return self.location_text or ''


class EquipmentMaintenance(OrgScoped, db.Model):
    __tablename__ = 'equipment_maintenance'

    id             = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    equipment_id   = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('equipment.id'), nullable=False)
    date_performed = db.Column(db.Date, nullable=False)
    performed_by   = db.Column(db.Text)
    notes          = db.Column(db.Text)
    cost           = db.Column(db.Numeric, default=0)


class EquipmentBooking(OrgScoped, db.Model):
    __tablename__ = 'equipment_bookings'

    id           = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    equipment_id = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('equipment.id'), nullable=False)
    user_id      = db.Column(PG_UUID(as_uuid=True), nullable=False)
    start_time   = db.Column(db.DateTime(timezone=True), nullable=False)
    end_time     = db.Column(db.DateTime(timezone=True), nullable=False)
    purpose      = db.Column(db.Text)
    status       = db.Column(db.Text, default='active')

    @property
    def user(self):
        return db.session.get(Profile, self.user_id)


# ── Dynamic Role-Permission Store ──────────────────────────────────────────────

class RolePermission(db.Model):
    """
    Dynamic role-permission mapping — the DB backing for RBAC.

    Seeded from ``app.rbac.ROLE_PERMISSIONS`` on first boot.
    Managed via the admin Permission Matrix panel at /admin/permissions.

    ``super_admin`` is NOT stored here (it bypasses all checks).
    """
    __tablename__ = 'role_permissions'

    id         = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    role       = db.Column(db.Text, nullable=False, index=True)
    permission = db.Column(db.Text, nullable=False, index=True)
    granted_at = db.Column(db.DateTime(timezone=True), server_default=db.func.now())
    granted_by = db.Column(PG_UUID(as_uuid=True))

    __table_args__ = (
        db.UniqueConstraint('role', 'permission', name='uq_role_permission'),
    )

    def __repr__(self):
        return f'<RolePermission {self.role}:{self.permission}>'


class MemberPermission(db.Model):
    """
    Per-member override of the role's default permissions, inside one
    organisation. ``granted=True`` adds a permission the role lacks;
    ``granted=False`` removes one the role has. Only differences from the
    role default are stored, so changing a role default still reaches every
    member who has not been customised for that permission.

    Admins are never restricted: overrides are ignored for them.
    """
    __tablename__ = 'member_permissions'

    id              = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    organization_id = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('organizations.id', ondelete='CASCADE'),
                                nullable=False)
    user_id         = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('profiles.id', ondelete='CASCADE'),
                                nullable=False)
    permission      = db.Column(db.Text, nullable=False)
    granted         = db.Column(db.Boolean, nullable=False)
    updated_by      = db.Column(PG_UUID(as_uuid=True))
    updated_at      = db.Column(db.DateTime(timezone=True), server_default=db.func.now(),
                                onupdate=db.func.now())

    __table_args__ = (
        db.UniqueConstraint('organization_id', 'user_id', 'permission', name='uq_member_permission'),
        db.Index('ix_member_permissions_member', 'organization_id', 'user_id'),
    )

    def __repr__(self):
        return f'<MemberPermission {self.user_id}:{self.permission}={self.granted}>'


# ── Audit Log (GxP Compliance) ────────────────────────────────────────────────

class AuditLog(OrgScoped, db.Model):
    __tablename__ = 'audit_logs'

    id          = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    user_id     = db.Column(PG_UUID(as_uuid=True))
    action      = db.Column(db.Text, nullable=False)
    table_name  = db.Column(db.Text)         # was target_type
    record_id   = db.Column(db.Text)         # was target_id
    new_data    = db.Column(db.Text)          # JSONB in Postgres, stored as text for ORM compat
    ip_address  = db.Column(db.Text)
    created_at  = db.Column(db.DateTime(timezone=True), server_default=db.func.now(), index=True)

    # ── Backward-compat aliases ──
    @property
    def target_type(self):
        return self.table_name

    @target_type.setter
    def target_type(self, value):
        self.table_name = value

    @property
    def target_id(self):
        return self.record_id

    @target_id.setter
    def target_id(self, value):
        self.record_id = value

    @property
    def details(self):
        return self.new_data

    @details.setter
    def details(self, value):
        self.new_data = value

    @property
    def timestamp(self):
        return self.created_at

    @property
    def user(self):
        if self.user_id:
            return db.session.get(Profile, self.user_id)
        return None

class plans(db.Model):
    __tablename__ = 'plans'

    id          = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    name        = db.Column(db.Text, nullable=False)
    price       = db.Column(db.Numeric(12, 2), nullable=False)
    billing_period = db.Column(db.Text, nullable=False)  # 'monthly', 'yearly', etc.
    max_user = db.Column(db.Integer, nullable=False)
    storage_limit = db.Column(db.Integer, nullable=False)  # in MB
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default=db.text('true'))
    razorpay_plan_id = db.Column(db.Text, unique=True)
    # A database-configured list, for example ["reports", "analytics"].
    # Null is deliberately supported for existing plans which have not yet
    # been enriched by an administrator.
    features = db.Column(db.JSON)
    created_at  = db.Column(db.DateTime(timezone=True), server_default=db.func.now())

    __table_args__ = (
        db.CheckConstraint('price >= 0', name='ck_plans_nonnegative_price'),
        db.CheckConstraint('max_user > 0', name='ck_plans_positive_max_user'),
        db.CheckConstraint('storage_limit >= 0', name='ck_plans_nonnegative_storage_limit'),
    )

class subscription(db.Model):
    __tablename__ = 'subscription'

    id = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    user_id = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('profiles.id'), nullable=False)
    # Billing is tenant-owned. user_id remains the purchaser/audit identity.
    organization_id = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('organizations.id'), nullable=False, index=True)
    plan_id = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('plans.id'), nullable=False)
    subscription_id = db.Column(db.Text, nullable=False, unique=True)  # Gateway or local free-plan ID
    status = db.Column(db.Text, nullable=False)  # 'active', 'cancelled', 'expired', etc.
    start_date = db.Column(db.Date, nullable=False)
    end_date= db.Column(db.Date, nullable=False)
    next_billing_date = db.Column(db.Date)
    cancelled_at = db.Column(db.Date)
    pending_plan_id = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('plans.id'))
    created_at = db.Column(db.DateTime(timezone=True), server_default=db.func.now())
    updated_at = db.Column(db.DateTime(timezone=True), server_default=db.func.now(), onupdate=db.func.now())

    plan = db.relationship('plans', foreign_keys=[plan_id])
    pending_plan = db.relationship('plans', foreign_keys=[pending_plan_id])
    purchaser = db.relationship('Profile', foreign_keys=[user_id])
    organization = db.relationship('Organization', foreign_keys=[organization_id])

    __table_args__ = (
        db.CheckConstraint('end_date >= start_date', name='ck_subscription_valid_date_range'),
        db.Index('ix_subscription_org_status_created', 'organization_id', 'status', 'created_at'),
    )

class payments(db.Model):
    __tablename__='payments'

    id = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    user_id = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('profiles.id'), nullable=False)
    subscription_id = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('subscription.id'), nullable=False)
    payment_id =  db.Column(db.Text, nullable=False, unique=True)  # ID from payment gateway
    amount = db.Column(db.Numeric(12, 2), nullable=False)
    currency = db.Column(db.Text, nullable=False)
    status = db.Column(db.Text, nullable=False)  # 'success', 'failed', etc.
    payment_method = db.Column(db.Text, nullable=False)  # 'card', 'upi
    payment_date = db.Column(db.Date, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), server_default=db.func.now())

    subscription = db.relationship('subscription', backref='payment_records')
    payer = db.relationship('Profile', foreign_keys=[user_id])

    __table_args__ = (
        db.CheckConstraint('amount >= 0', name='ck_payments_nonnegative_amount'),
        db.Index('ix_payments_subscription_date', 'subscription_id', 'payment_date'),
    )


# ══════════════════════════════════════════════════════════════════════════════
# BACKWARD-COMPAT ALIASES
# Keep old import names working so existing code doesn't break immediately.
# These can be removed once all route files are fully updated.
# ══════════════════════════════════════════════════════════════════════════════

Organisation = Organization
User = Profile
Vendor = Supplier
Inventory = InventoryItem
StockMovement = StockTransaction
PurchaseOrder = PurchaseRecord
StorageLocation = Location


# ── Kanban Task Management ────────────────────────────────────────────────────

task_assignees = db.Table('task_assignees',
    db.Column('task_id', PG_UUID(as_uuid=True), db.ForeignKey('tasks.id', ondelete='CASCADE'), primary_key=True),
    db.Column('profile_id', PG_UUID(as_uuid=True), db.ForeignKey('profiles.id', ondelete='CASCADE'), primary_key=True)
)

task_tag_map = db.Table('task_tag_map',
    db.Column('task_id', PG_UUID(as_uuid=True), db.ForeignKey('tasks.id', ondelete='CASCADE'), primary_key=True),
    db.Column('tag_id', PG_UUID(as_uuid=True), db.ForeignKey('task_tags.id', ondelete='CASCADE'), primary_key=True)
)

class TaskColumn(OrgScoped, db.Model):
    __tablename__ = 'task_columns'

    id         = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    project_id = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('projects.id', ondelete='CASCADE'), nullable=False)
    name       = db.Column(db.Text, nullable=False)
    position   = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime(timezone=True), server_default=db.func.now())

    project = db.relationship('Project', backref=db.backref('columns', lazy=True, cascade='all, delete-orphan', order_by='TaskColumn.position'))

    def __repr__(self):
        return f'<TaskColumn {self.name}>'

class Task(OrgScoped, db.Model):
    __tablename__ = 'tasks'

    id               = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    project_id       = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('projects.id', ondelete='CASCADE'), nullable=False)
    column_id        = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('task_columns.id', ondelete='CASCADE'), nullable=False)
    title            = db.Column(db.Text, nullable=False)
    description      = db.Column(db.Text)
    priority         = db.Column(db.Text, default='normal') # low, normal, high, urgent
    due_date         = db.Column(db.DateTime(timezone=True))
    start_date       = db.Column(db.DateTime(timezone=True))
    position         = db.Column(db.Float, nullable=False, default=0.0) # Float for O(1) drag-and-drop
    created_by       = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('profiles.id', ondelete='SET NULL'))
    parent_task_id   = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('tasks.id', ondelete='CASCADE'))
    
    # Polymorphic linking to existing models like InventoryItem, Equipment, etc.
    linked_item_type = db.Column(db.Text)
    linked_item_id   = db.Column(PG_UUID(as_uuid=True))

    created_at       = db.Column(db.DateTime(timezone=True), server_default=db.func.now())
    updated_at       = db.Column(db.DateTime(timezone=True), server_default=db.func.now(), onupdate=db.func.now())

    column = db.relationship('TaskColumn', backref=db.backref('tasks', lazy=True, cascade='all, delete-orphan', order_by='Task.position'))
    project = db.relationship('Project', backref=db.backref('tasks', lazy=True, cascade='all, delete-orphan'))
    creator = db.relationship('Profile', foreign_keys=[created_by])
    parent_task = db.relationship('Task', remote_side=[id], backref=db.backref('subtasks', lazy=True, cascade='all, delete-orphan'))
    
    assignees = db.relationship('Profile', secondary=task_assignees, lazy='subquery', backref=db.backref('tasks', lazy=True))
    tags = db.relationship('TaskTag', secondary=task_tag_map, lazy='subquery', backref=db.backref('tasks', lazy=True))

    def __repr__(self):
        return f'<Task {self.title}>'

class TaskTag(OrgScoped, db.Model):
    __tablename__ = 'task_tags'

    id         = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    project_id = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('projects.id', ondelete='CASCADE'), nullable=False)
    name       = db.Column(db.Text, nullable=False)
    color      = db.Column(db.Text, default='#3b82f6') # Default blue

    project = db.relationship('Project', backref=db.backref('tags', lazy=True, cascade='all, delete-orphan'))

class TaskComment(OrgScoped, db.Model):
    __tablename__ = 'task_comments'

    id         = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    task_id    = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('tasks.id', ondelete='CASCADE'), nullable=False)
    profile_id = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('profiles.id', ondelete='CASCADE'), nullable=False)
    text       = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), server_default=db.func.now())

    task = db.relationship('Task', backref=db.backref('comments', lazy=True, cascade='all, delete-orphan', order_by='TaskComment.created_at'))
    author = db.relationship('Profile')

class TaskAttachment(OrgScoped, db.Model):
    __tablename__ = 'task_attachments'

    id          = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    task_id     = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('tasks.id', ondelete='CASCADE'), nullable=False)
    file_path   = db.Column(db.Text, nullable=False)
    file_name   = db.Column(db.Text, nullable=False)
    uploaded_by = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('profiles.id', ondelete='SET NULL'))
    created_at  = db.Column(db.DateTime(timezone=True), server_default=db.func.now())

    task = db.relationship('Task', backref=db.backref('attachments', lazy=True, cascade='all, delete-orphan'))
    uploader = db.relationship('Profile')

    @property
    def file_url(self):
        if not self.file_path:
            return None
        from app.services.storage import StorageService
        return StorageService.get_url('task_attachments', self.file_path)

class TaskChecklistItem(OrgScoped, db.Model):
    __tablename__ = 'task_checklist_items'

    id           = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    task_id      = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('tasks.id', ondelete='CASCADE'), nullable=False)
    text         = db.Column(db.Text, nullable=False)
    is_completed = db.Column(db.Boolean, default=False)
    position     = db.Column(db.Integer, default=0)

    task = db.relationship('Task', backref=db.backref('checklist', lazy=True, cascade='all, delete-orphan', order_by='TaskChecklistItem.position'))

class TaskActivityLog(OrgScoped, db.Model):
    __tablename__ = 'task_activity_logs'

    id         = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    task_id    = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('tasks.id', ondelete='CASCADE'), nullable=False)
    profile_id = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('profiles.id', ondelete='SET NULL'))
    action     = db.Column(db.Text, nullable=False) # e.g. "status_changed", "assigned", "created"
    old_value  = db.Column(db.Text)
    new_value  = db.Column(db.Text)
    created_at = db.Column(db.DateTime(timezone=True), server_default=db.func.now())

    task = db.relationship('Task', backref=db.backref('activity_logs', lazy=True, cascade='all, delete-orphan', order_by='TaskActivityLog.created_at.desc()'))
    actor = db.relationship('Profile')

class ProjectCustomField(OrgScoped, db.Model):
    __tablename__ = 'project_custom_fields'

    id         = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    project_id = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('projects.id', ondelete='CASCADE'), nullable=False)
    name       = db.Column(db.Text, nullable=False)
    field_type = db.Column(db.Text, default='text') # text, number, date, boolean

    project = db.relationship('Project', backref=db.backref('custom_fields', lazy=True, cascade='all, delete-orphan'))

class TaskCustomFieldValue(OrgScoped, db.Model):
    __tablename__ = 'task_custom_field_values'

    id       = db.Column(PG_UUID(as_uuid=True), primary_key=True, default=_uuid.uuid4)
    task_id  = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('tasks.id', ondelete='CASCADE'), nullable=False)
    field_id = db.Column(PG_UUID(as_uuid=True), db.ForeignKey('project_custom_fields.id', ondelete='CASCADE'), nullable=False)
    value    = db.Column(db.Text)

    task = db.relationship('Task', backref=db.backref('custom_field_values', lazy=True, cascade='all, delete-orphan'))
    field = db.relationship('ProjectCustomField')
