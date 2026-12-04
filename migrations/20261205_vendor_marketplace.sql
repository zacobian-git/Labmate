-- Vendor portal, vendor subscription and lab vendor marketplace.
--
-- Additive and idempotent: run once after a backup, before deploying the vendor
-- marketplace code. It deletes nothing. Requires 20261204_subscription_lifecycle.sql.
-- The app also creates these tables on startup (db.create_all); this file is for
-- databases managed by hand.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f migrations/20261205_vendor_marketplace.sql
--
-- After it: `flask billing seed-plans` (adds vendor_monthly), `flask billing sync-plans`
-- (creates its ₹100 Razorpay plan), `flask vendors seed-categories`, then
-- `flask vendors migrate-portal-accounts --dry-run` and without --dry-run.

BEGIN;

-- ── plans: lab plans and the vendor plan share the table ──────────────────────
ALTER TABLE plans ADD COLUMN IF NOT EXISTS audience TEXT NOT NULL DEFAULT 'lab';

-- ── vendor tables ─────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS vendor_categories (
    id UUID NOT NULL,
    slug TEXT NOT NULL,
    name TEXT NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (slug)
);

CREATE TABLE IF NOT EXISTS vendor_accounts (
    id UUID NOT NULL,
    business_name TEXT NOT NULL,
    legal_name TEXT,
    slug TEXT NOT NULL,
    id_type TEXT,
    id_number TEXT,
    gstin TEXT,
    pan TEXT,
    contact_person TEXT NOT NULL,
    email TEXT NOT NULL,
    phone TEXT NOT NULL,
    address_line TEXT,
    city TEXT,
    state_code TEXT,
    pincode TEXT,
    website TEXT,
    description TEXT,
    service_states TEXT,
    logo_path TEXT,
    status TEXT DEFAULT 'pending' NOT NULL,
    status_reason TEXT,
    review_flags TEXT,
    submitted_at TIMESTAMP WITH TIME ZONE,
    verified_at TIMESTAMP WITH TIME ZONE,
    verified_by UUID,
    verification_due_at TIMESTAMP WITH TIME ZONE,
    listed BOOLEAN DEFAULT true NOT NULL,
    legacy BOOLEAN DEFAULT false NOT NULL,
    rating_avg NUMERIC(3, 2),
    rating_count INTEGER DEFAULT 0 NOT NULL,
    terms_version TEXT,
    terms_accepted_at TIMESTAMP WITH TIME ZONE,
    lapse_notified_for DATE,
    deleted_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    PRIMARY KEY (id),
    CONSTRAINT ck_vendor_status CHECK (status IN ('pending','verified','rejected','suspended')),
    UNIQUE (slug),
    FOREIGN KEY(verified_by) REFERENCES profiles (id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS ix_vendor_accounts_pan ON vendor_accounts (pan);
CREATE INDEX IF NOT EXISTS ix_vendor_listing ON vendor_accounts (status, listed, state_code);
CREATE UNIQUE INDEX IF NOT EXISTS uq_vendor_id_number ON vendor_accounts (id_type, id_number) WHERE id_number IS NOT NULL AND status <> 'rejected' AND deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS vendor_category_map (
    vendor_id UUID NOT NULL,
    category_id UUID NOT NULL,
    PRIMARY KEY (vendor_id, category_id),
    FOREIGN KEY(vendor_id) REFERENCES vendor_accounts (id) ON DELETE CASCADE,
    FOREIGN KEY(category_id) REFERENCES vendor_categories (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS vendor_users (
    id UUID NOT NULL,
    vendor_id UUID NOT NULL,
    email TEXT NOT NULL,
    full_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    email_verified_at TIMESTAMP WITH TIME ZONE,
    is_owner BOOLEAN DEFAULT true NOT NULL,
    is_active BOOLEAN DEFAULT true NOT NULL,
    session_version INTEGER DEFAULT 1 NOT NULL,
    last_login_at TIMESTAMP WITH TIME ZONE,
    legacy_profile_id UUID,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    PRIMARY KEY (id),
    FOREIGN KEY(vendor_id) REFERENCES vendor_accounts (id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_vendor_users_vendor_id ON vendor_users (vendor_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_vendor_users_email ON vendor_users (lower(email));

CREATE TABLE IF NOT EXISTS vendor_documents (
    id UUID NOT NULL,
    vendor_id UUID NOT NULL,
    kind TEXT NOT NULL,
    original_name TEXT,
    file_path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    content_type TEXT,
    review_state TEXT DEFAULT 'submitted' NOT NULL,
    uploaded_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    PRIMARY KEY (id),
    FOREIGN KEY(vendor_id) REFERENCES vendor_accounts (id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_vendor_documents_vendor_id ON vendor_documents (vendor_id);

CREATE TABLE IF NOT EXISTS vendor_subscriptions (
    id UUID NOT NULL,
    vendor_id UUID NOT NULL,
    plan_id UUID NOT NULL,
    gateway_id TEXT NOT NULL,
    status TEXT NOT NULL,
    current_start DATE,
    current_end DATE,
    paid_through DATE,
    paid_count INTEGER DEFAULT 0 NOT NULL,
    cancel_at_period_end BOOLEAN DEFAULT false NOT NULL,
    payment_method TEXT,
    failure_reason TEXT,
    last_event_at TIMESTAMP WITH TIME ZONE,
    activated_at TIMESTAMP WITH TIME ZONE,
    ended_at TIMESTAMP WITH TIME ZONE,
    renewal_reminded_for DATE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    PRIMARY KEY (id),
    FOREIGN KEY(vendor_id) REFERENCES vendor_accounts (id),
    FOREIGN KEY(plan_id) REFERENCES plans (id),
    UNIQUE (gateway_id)
);

CREATE INDEX IF NOT EXISTS ix_vendor_subscriptions_vendor_id ON vendor_subscriptions (vendor_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_vendor_sub_one_live ON vendor_subscriptions (vendor_id) WHERE status IN ('active', 'pending', 'halted');

CREATE TABLE IF NOT EXISTS vendor_payments (
    id UUID NOT NULL,
    vendor_id UUID NOT NULL,
    subscription_id UUID NOT NULL,
    gateway_payment_id TEXT NOT NULL,
    razorpay_invoice_id TEXT,
    amount NUMERIC(12, 2) NOT NULL,
    amount_refunded NUMERIC(12, 2) DEFAULT 0 NOT NULL,
    currency TEXT NOT NULL,
    status TEXT NOT NULL,
    method TEXT,
    failure_reason TEXT,
    paid_at TIMESTAMP WITH TIME ZONE,
    period_start DATE,
    period_end DATE,
    invoice_number TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    PRIMARY KEY (id),
    FOREIGN KEY(vendor_id) REFERENCES vendor_accounts (id),
    FOREIGN KEY(subscription_id) REFERENCES vendor_subscriptions (id),
    UNIQUE (gateway_payment_id),
    UNIQUE (invoice_number)
);

CREATE INDEX IF NOT EXISTS ix_vendor_payments_vendor_id ON vendor_payments (vendor_id);

CREATE TABLE IF NOT EXISTS vendor_invoice_counters (
    financial_year TEXT NOT NULL,
    last_number INTEGER NOT NULL,
    PRIMARY KEY (financial_year)
);

CREATE TABLE IF NOT EXISTS lab_vendor_links (
    id UUID NOT NULL,
    organization_id UUID NOT NULL,
    vendor_id UUID NOT NULL,
    supplier_id UUID,
    link_supplier_id UUID,
    status TEXT NOT NULL,
    message TEXT,
    requested_by UUID,
    requested_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    responded_by UUID,
    responded_at TIMESTAMP WITH TIME ZONE,
    decline_reason TEXT,
    removed_by UUID,
    removed_at TIMESTAMP WITH TIME ZONE,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_link_status CHECK (status IN ('requested','accepted','declined','withdrawn','expired','removed')),
    FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE,
    FOREIGN KEY(vendor_id) REFERENCES vendor_accounts (id) ON DELETE CASCADE,
    FOREIGN KEY(supplier_id) REFERENCES suppliers (id) ON DELETE SET NULL,
    FOREIGN KEY(link_supplier_id) REFERENCES suppliers (id) ON DELETE SET NULL,
    FOREIGN KEY(requested_by) REFERENCES profiles (id) ON DELETE SET NULL,
    FOREIGN KEY(responded_by) REFERENCES vendor_users (id) ON DELETE SET NULL,
    FOREIGN KEY(removed_by) REFERENCES profiles (id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS ix_lab_vendor_links_organization_id ON lab_vendor_links (organization_id);
CREATE INDEX IF NOT EXISTS ix_links_vendor_status ON lab_vendor_links (vendor_id, status);
CREATE UNIQUE INDEX IF NOT EXISTS uq_lab_vendor_open ON lab_vendor_links (organization_id, vendor_id) WHERE status IN ('requested', 'accepted');

CREATE TABLE IF NOT EXISTS vendor_ratings (
    id UUID NOT NULL,
    vendor_id UUID NOT NULL,
    organization_id UUID NOT NULL,
    rated_by UUID,
    score SMALLINT NOT NULL,
    comment TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    PRIMARY KEY (id),
    CONSTRAINT uq_vendor_rating_per_lab UNIQUE (vendor_id, organization_id),
    CONSTRAINT ck_vendor_rating_score CHECK (score BETWEEN 1 AND 5),
    FOREIGN KEY(vendor_id) REFERENCES vendor_accounts (id) ON DELETE CASCADE,
    FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE,
    FOREIGN KEY(rated_by) REFERENCES profiles (id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS ix_vendor_ratings_vendor_id ON vendor_ratings (vendor_id);

CREATE TABLE IF NOT EXISTS vendor_events (
    id UUID NOT NULL,
    vendor_id UUID NOT NULL,
    actor_id UUID,
    actor_kind TEXT NOT NULL,
    action TEXT NOT NULL,
    old_status TEXT,
    new_status TEXT,
    reason TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    PRIMARY KEY (id),
    FOREIGN KEY(vendor_id) REFERENCES vendor_accounts (id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_vendor_events_vendor_id ON vendor_events (vendor_id);

-- ── existing tables ───────────────────────────────────────────────────────────
ALTER TABLE suppliers ADD COLUMN IF NOT EXISTS vendor_id UUID REFERENCES vendor_accounts(id) ON DELETE SET NULL;
ALTER TABLE suppliers ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE suppliers ADD COLUMN IF NOT EXISTS disabled_at TIMESTAMPTZ;
ALTER TABLE suppliers ADD COLUMN IF NOT EXISTS disabled_by UUID REFERENCES profiles(id) ON DELETE SET NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_suppliers_org_vendor ON suppliers (organization_id, vendor_id)
    WHERE vendor_id IS NOT NULL;

ALTER TABLE supplier_delivery_updates ADD COLUMN IF NOT EXISTS vendor_user_id UUID
    REFERENCES vendor_users(id) ON DELETE SET NULL;
ALTER TABLE supplier_invoices ADD COLUMN IF NOT EXISTS vendor_user_id UUID
    REFERENCES vendor_users(id) ON DELETE SET NULL;

COMMIT;
