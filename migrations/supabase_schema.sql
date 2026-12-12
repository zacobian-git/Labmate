-- LABCORE: complete database schema for Supabase (PostgreSQL).
-- Generated from the SQLAlchemy models by scripts/export_supabase_schema.py on 2026-12-08.
-- Do not edit by hand: change the models and run the script again.
--
-- 52 tables. Safe to run more than once, on an empty or an existing database:
--   * missing tables are created (CREATE TABLE IF NOT EXISTS);
--   * missing columns are added to existing tables (ADD COLUMN IF NOT EXISTS);
--   * data from older versions of the app is upgraded in place (guarded, repeatable);
--   * missing indexes and named constraints are added;
--   * no table, column or row of your data is dropped.
--
-- How to run: Supabase dashboard -> SQL Editor -> paste this file -> Run.
-- Or:  psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f migrations/supabase_schema.sql
--
-- Row Level Security is enabled on every table with no policies. The app connects
-- with the database owner (DATABASE_URL), which is not affected, while the public
-- Supabase REST API (anon / authenticated keys) can no longer read or write the data.
--
-- After it, seed data with:
--   flask billing seed-plans && flask billing sync-plans
--   flask vendors seed-categories

BEGIN;

-- ── plans ─────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS plans (
    id UUID NOT NULL,
    code TEXT,
    tier TEXT,
    name TEXT NOT NULL,
    description TEXT,
    price NUMERIC(12, 2) NOT NULL,
    tax_percent NUMERIC(5, 2) DEFAULT 0 NOT NULL,
    billing_period TEXT NOT NULL,
    max_user INTEGER NOT NULL,
    max_items INTEGER,
    storage_limit INTEGER NOT NULL,
    is_active BOOLEAN DEFAULT true NOT NULL,
    is_public BOOLEAN DEFAULT true NOT NULL,
    sort_order INTEGER DEFAULT 0 NOT NULL,
    audience TEXT DEFAULT 'lab' NOT NULL,
    razorpay_plan_id TEXT,
    razorpay_amount INTEGER,
    features JSON,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    PRIMARY KEY (id),
    CONSTRAINT ck_plans_nonnegative_price CHECK (price >= 0),
    CONSTRAINT ck_plans_positive_max_user CHECK (max_user > 0),
    CONSTRAINT ck_plans_nonnegative_storage_limit CHECK (storage_limit >= 0),
    CONSTRAINT ck_plans_tax_percent CHECK (tax_percent >= 0 AND tax_percent <= 100),
    UNIQUE (code),
    UNIQUE (razorpay_plan_id)
);
ALTER TABLE plans ADD COLUMN IF NOT EXISTS code TEXT;
ALTER TABLE plans ADD COLUMN IF NOT EXISTS tier TEXT;
ALTER TABLE plans ADD COLUMN IF NOT EXISTS name TEXT;
ALTER TABLE plans ADD COLUMN IF NOT EXISTS description TEXT;
ALTER TABLE plans ADD COLUMN IF NOT EXISTS price NUMERIC(12, 2);
ALTER TABLE plans ADD COLUMN IF NOT EXISTS tax_percent NUMERIC(5, 2) DEFAULT 0 NOT NULL;
ALTER TABLE plans ADD COLUMN IF NOT EXISTS billing_period TEXT;
ALTER TABLE plans ADD COLUMN IF NOT EXISTS max_user INTEGER;
ALTER TABLE plans ADD COLUMN IF NOT EXISTS max_items INTEGER;
ALTER TABLE plans ADD COLUMN IF NOT EXISTS storage_limit INTEGER;
ALTER TABLE plans ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT true NOT NULL;
ALTER TABLE plans ADD COLUMN IF NOT EXISTS is_public BOOLEAN DEFAULT true NOT NULL;
ALTER TABLE plans ADD COLUMN IF NOT EXISTS sort_order INTEGER DEFAULT 0 NOT NULL;
ALTER TABLE plans ADD COLUMN IF NOT EXISTS audience TEXT DEFAULT 'lab' NOT NULL;
ALTER TABLE plans ADD COLUMN IF NOT EXISTS razorpay_plan_id TEXT;
ALTER TABLE plans ADD COLUMN IF NOT EXISTS razorpay_amount INTEGER;
ALTER TABLE plans ADD COLUMN IF NOT EXISTS features JSON;
ALTER TABLE plans ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE plans ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── rate_limit_hits ───────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS rate_limit_hits (
    id BIGSERIAL NOT NULL,
    key TEXT NOT NULL,
    hit_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id)
);
ALTER TABLE rate_limit_hits ADD COLUMN IF NOT EXISTS key TEXT;
ALTER TABLE rate_limit_hits ADD COLUMN IF NOT EXISTS hit_at TIMESTAMP WITH TIME ZONE;

-- ── role_permissions ──────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS role_permissions (
    id UUID NOT NULL,
    role TEXT NOT NULL,
    permission TEXT NOT NULL,
    granted_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    granted_by UUID,
    PRIMARY KEY (id),
    CONSTRAINT uq_role_permission UNIQUE (role, permission)
);
ALTER TABLE role_permissions ADD COLUMN IF NOT EXISTS role TEXT;
ALTER TABLE role_permissions ADD COLUMN IF NOT EXISTS permission TEXT;
ALTER TABLE role_permissions ADD COLUMN IF NOT EXISTS granted_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE role_permissions ADD COLUMN IF NOT EXISTS granted_by UUID;
ALTER TABLE role_permissions ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── vendor_categories ─────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS vendor_categories (
    id UUID NOT NULL,
    slug TEXT NOT NULL,
    name TEXT NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (slug)
);
ALTER TABLE vendor_categories ADD COLUMN IF NOT EXISTS slug TEXT;
ALTER TABLE vendor_categories ADD COLUMN IF NOT EXISTS name TEXT;
ALTER TABLE vendor_categories ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── vendor_invoice_counters ───────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS vendor_invoice_counters (
    financial_year TEXT NOT NULL,
    last_number INTEGER NOT NULL,
    PRIMARY KEY (financial_year)
);
ALTER TABLE vendor_invoice_counters ADD COLUMN IF NOT EXISTS last_number INTEGER;

-- ── organizations ─────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS organizations (
    id UUID NOT NULL,
    name TEXT NOT NULL,
    slug TEXT,
    logo_url TEXT,
    is_active BOOLEAN NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    suspended_reason TEXT,
    deleted_at TIMESTAMP WITH TIME ZONE,
    access_until DATE,
    access_plan_id UUID,
    PRIMARY KEY (id),
    FOREIGN KEY(access_plan_id) REFERENCES plans (id)
);
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS name TEXT;
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS slug TEXT;
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS logo_url TEXT;
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS is_active BOOLEAN;
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS suspended_reason TEXT;
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS access_until DATE;
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS access_plan_id UUID REFERENCES plans (id);
ALTER TABLE organizations ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── audit_logs ────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS audit_logs (
    organization_id UUID,
    id UUID NOT NULL,
    user_id UUID,
    action TEXT NOT NULL,
    table_name TEXT,
    record_id TEXT,
    new_data TEXT,
    ip_address TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    PRIMARY KEY (id),
    FOREIGN KEY(organization_id) REFERENCES organizations (id)
);
ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id);
ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS user_id UUID;
ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS action TEXT;
ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS table_name TEXT;
ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS record_id TEXT;
ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS new_data TEXT;
ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS ip_address TEXT;
ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE audit_logs ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── categories ────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS categories (
    id UUID NOT NULL,
    name TEXT NOT NULL,
    description TEXT,
    color TEXT,
    icon TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    organization_id UUID NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(organization_id) REFERENCES organizations (id)
);
ALTER TABLE categories ADD COLUMN IF NOT EXISTS name TEXT;
ALTER TABLE categories ADD COLUMN IF NOT EXISTS description TEXT;
ALTER TABLE categories ADD COLUMN IF NOT EXISTS color TEXT;
ALTER TABLE categories ADD COLUMN IF NOT EXISTS icon TEXT;
ALTER TABLE categories ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE categories ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id);
ALTER TABLE categories ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── locations ─────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS locations (
    id UUID NOT NULL,
    name TEXT NOT NULL,
    type TEXT,
    parent_id UUID,
    path TEXT,
    is_active BOOLEAN NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    organization_id UUID NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(parent_id) REFERENCES locations (id),
    FOREIGN KEY(organization_id) REFERENCES organizations (id)
);
ALTER TABLE locations ADD COLUMN IF NOT EXISTS name TEXT;
ALTER TABLE locations ADD COLUMN IF NOT EXISTS type TEXT;
ALTER TABLE locations ADD COLUMN IF NOT EXISTS parent_id UUID REFERENCES locations (id);
ALTER TABLE locations ADD COLUMN IF NOT EXISTS path TEXT;
ALTER TABLE locations ADD COLUMN IF NOT EXISTS is_active BOOLEAN;
ALTER TABLE locations ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE locations ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id);
ALTER TABLE locations ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── profiles ──────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS profiles (
    id UUID NOT NULL,
    full_name TEXT,
    email TEXT,
    password_hash TEXT,
    avatar_url TEXT,
    phone TEXT,
    department TEXT,
    designation TEXT,
    bio TEXT,
    org_id UUID,
    is_verified BOOLEAN NOT NULL,
    verified_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    is_super_admin BOOLEAN DEFAULT false NOT NULL,
    is_banned BOOLEAN DEFAULT false NOT NULL,
    banned_reason TEXT,
    banned_at TIMESTAMP WITH TIME ZONE,
    last_login_at TIMESTAMP WITH TIME ZONE,
    must_reset_password BOOLEAN DEFAULT false NOT NULL,
    totp_secret TEXT,
    totp_enabled BOOLEAN DEFAULT false NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(org_id) REFERENCES organizations (id)
);
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS full_name TEXT;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS email TEXT;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS password_hash TEXT;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS avatar_url TEXT;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS phone TEXT;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS department TEXT;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS designation TEXT;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS bio TEXT;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS org_id UUID REFERENCES organizations (id);
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS is_verified BOOLEAN;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS verified_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS is_super_admin BOOLEAN DEFAULT false NOT NULL;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS is_banned BOOLEAN DEFAULT false NOT NULL;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS banned_reason TEXT;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS banned_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS last_login_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS must_reset_password BOOLEAN DEFAULT false NOT NULL;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS totp_secret TEXT;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS totp_enabled BOOLEAN DEFAULT false NOT NULL;
ALTER TABLE profiles ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── projects ──────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS projects (
    id UUID NOT NULL,
    name TEXT NOT NULL,
    description TEXT,
    parent_id UUID,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    organization_id UUID NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(parent_id) REFERENCES projects (id) ON DELETE SET NULL,
    FOREIGN KEY(organization_id) REFERENCES organizations (id)
);
ALTER TABLE projects ADD COLUMN IF NOT EXISTS name TEXT;
ALTER TABLE projects ADD COLUMN IF NOT EXISTS description TEXT;
ALTER TABLE projects ADD COLUMN IF NOT EXISTS parent_id UUID REFERENCES projects (id) ON DELETE SET NULL;
ALTER TABLE projects ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE projects ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id);
ALTER TABLE projects ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── system_settings ───────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS system_settings (
    id UUID NOT NULL,
    organization_id UUID NOT NULL,
    require_new_item_approval BOOLEAN,
    notify_admins_on_new_request BOOLEAN,
    notify_requesters_on_status_change BOOLEAN,
    enable_push_notifications BOOLEAN,
    organization_slug TEXT,
    organization_logo TEXT,
    shipping_name TEXT,
    shipping_address TEXT,
    shipping_gst TEXT,
    shipping_phone TEXT,
    shipping_contact TEXT,
    same_as_shipping BOOLEAN,
    billing_name TEXT,
    billing_address TEXT,
    billing_gst TEXT,
    terms_and_conditions TEXT,
    payment_terms TEXT,
    delivery_terms TEXT,
    quality_terms TEXT,
    contact_email TEXT,
    contact_phone TEXT,
    website TEXT,
    currency_code TEXT,
    expiry_warning_days INTEGER,
    default_reorder_level NUMERIC,
    low_stock_alerts BOOLEAN,
    po_prefix TEXT,
    session_timeout_minutes INTEGER,
    allowed_email_domains TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    updated_by UUID,
    PRIMARY KEY (id),
    UNIQUE (organization_id),
    FOREIGN KEY(organization_id) REFERENCES organizations (id)
);
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id);
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS require_new_item_approval BOOLEAN;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS notify_admins_on_new_request BOOLEAN;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS notify_requesters_on_status_change BOOLEAN;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS enable_push_notifications BOOLEAN;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS organization_slug TEXT;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS organization_logo TEXT;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS shipping_name TEXT;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS shipping_address TEXT;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS shipping_gst TEXT;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS shipping_phone TEXT;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS shipping_contact TEXT;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS same_as_shipping BOOLEAN;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS billing_name TEXT;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS billing_address TEXT;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS billing_gst TEXT;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS terms_and_conditions TEXT;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS payment_terms TEXT;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS delivery_terms TEXT;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS quality_terms TEXT;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS contact_email TEXT;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS contact_phone TEXT;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS website TEXT;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS currency_code TEXT;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS expiry_warning_days INTEGER;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS default_reorder_level NUMERIC;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS low_stock_alerts BOOLEAN;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS po_prefix TEXT;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS session_timeout_minutes INTEGER;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS allowed_email_domains TEXT;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS updated_by UUID;
ALTER TABLE system_settings ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── equipment ─────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS equipment (
    id UUID NOT NULL,
    name TEXT NOT NULL,
    serial_num TEXT,
    location_id UUID,
    location_text TEXT,
    is_active BOOLEAN,
    last_maint DATE,
    next_maint DATE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    organization_id UUID NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(location_id) REFERENCES locations (id),
    FOREIGN KEY(organization_id) REFERENCES organizations (id)
);
ALTER TABLE equipment ADD COLUMN IF NOT EXISTS name TEXT;
ALTER TABLE equipment ADD COLUMN IF NOT EXISTS serial_num TEXT;
ALTER TABLE equipment ADD COLUMN IF NOT EXISTS location_id UUID REFERENCES locations (id);
ALTER TABLE equipment ADD COLUMN IF NOT EXISTS location_text TEXT;
ALTER TABLE equipment ADD COLUMN IF NOT EXISTS is_active BOOLEAN;
ALTER TABLE equipment ADD COLUMN IF NOT EXISTS last_maint DATE;
ALTER TABLE equipment ADD COLUMN IF NOT EXISTS next_maint DATE;
ALTER TABLE equipment ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE equipment ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id);
ALTER TABLE equipment ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── member_permissions ────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS member_permissions (
    id UUID NOT NULL,
    organization_id UUID NOT NULL,
    user_id UUID NOT NULL,
    permission TEXT NOT NULL,
    granted BOOLEAN NOT NULL,
    updated_by UUID,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    PRIMARY KEY (id),
    CONSTRAINT uq_member_permission UNIQUE (organization_id, user_id, permission),
    FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE,
    FOREIGN KEY(user_id) REFERENCES profiles (id) ON DELETE CASCADE
);
ALTER TABLE member_permissions ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id) ON DELETE CASCADE;
ALTER TABLE member_permissions ADD COLUMN IF NOT EXISTS user_id UUID REFERENCES profiles (id) ON DELETE CASCADE;
ALTER TABLE member_permissions ADD COLUMN IF NOT EXISTS permission TEXT;
ALTER TABLE member_permissions ADD COLUMN IF NOT EXISTS granted BOOLEAN;
ALTER TABLE member_permissions ADD COLUMN IF NOT EXISTS updated_by UUID;
ALTER TABLE member_permissions ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE member_permissions ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── memberships ───────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS memberships (
    id UUID NOT NULL,
    user_id UUID NOT NULL,
    organization_id UUID NOT NULL,
    role TEXT DEFAULT 'user' NOT NULL,
    joined_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    PRIMARY KEY (id),
    CONSTRAINT uq_membership UNIQUE (user_id, organization_id),
    CONSTRAINT ck_membership_supported_role CHECK (role IN ('admin', 'user', 'super_admin')),
    FOREIGN KEY(user_id) REFERENCES profiles (id),
    FOREIGN KEY(organization_id) REFERENCES organizations (id)
);
ALTER TABLE memberships ADD COLUMN IF NOT EXISTS user_id UUID REFERENCES profiles (id);
ALTER TABLE memberships ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id);
ALTER TABLE memberships ADD COLUMN IF NOT EXISTS role TEXT DEFAULT 'user' NOT NULL;
ALTER TABLE memberships ADD COLUMN IF NOT EXISTS joined_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE memberships ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── platform_settings ─────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS platform_settings (
    key TEXT NOT NULL,
    value JSON NOT NULL,
    updated_by UUID,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    PRIMARY KEY (key),
    FOREIGN KEY(updated_by) REFERENCES profiles (id) ON DELETE SET NULL
);
ALTER TABLE platform_settings ADD COLUMN IF NOT EXISTS value JSON;
ALTER TABLE platform_settings ADD COLUMN IF NOT EXISTS updated_by UUID REFERENCES profiles (id) ON DELETE SET NULL;
ALTER TABLE platform_settings ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP WITH TIME ZONE DEFAULT now();

-- ── project_assignees ─────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS project_assignees (
    project_id UUID NOT NULL,
    profile_id UUID NOT NULL,
    PRIMARY KEY (project_id, profile_id),
    FOREIGN KEY(project_id) REFERENCES projects (id) ON DELETE CASCADE,
    FOREIGN KEY(profile_id) REFERENCES profiles (id) ON DELETE CASCADE
);

-- ── project_custom_fields ─────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS project_custom_fields (
    id UUID NOT NULL,
    project_id UUID NOT NULL,
    name TEXT NOT NULL,
    field_type TEXT,
    organization_id UUID NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(project_id) REFERENCES projects (id) ON DELETE CASCADE,
    FOREIGN KEY(organization_id) REFERENCES organizations (id)
);
ALTER TABLE project_custom_fields ADD COLUMN IF NOT EXISTS project_id UUID REFERENCES projects (id) ON DELETE CASCADE;
ALTER TABLE project_custom_fields ADD COLUMN IF NOT EXISTS name TEXT;
ALTER TABLE project_custom_fields ADD COLUMN IF NOT EXISTS field_type TEXT;
ALTER TABLE project_custom_fields ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id);
ALTER TABLE project_custom_fields ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── subscription ──────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS subscription (
    id UUID NOT NULL,
    user_id UUID NOT NULL,
    organization_id UUID NOT NULL,
    plan_id UUID NOT NULL,
    subscription_id TEXT NOT NULL,
    status TEXT NOT NULL,
    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    next_billing_date DATE,
    cancelled_at DATE,
    pending_plan_id UUID,
    paid_through DATE,
    paid_count INTEGER DEFAULT 0 NOT NULL,
    amount NUMERIC(12, 2),
    payment_method TEXT,
    razorpay_customer_id TEXT,
    razorpay_plan_id TEXT,
    cancel_at_period_end BOOLEAN DEFAULT false NOT NULL,
    remote_cancel_pending BOOLEAN DEFAULT false NOT NULL,
    replaces_id UUID,
    checkout_expires_at TIMESTAMP WITH TIME ZONE,
    activated_at TIMESTAMP WITH TIME ZONE,
    ended_at TIMESTAMP WITH TIME ZONE,
    last_event_at TIMESTAMP WITH TIME ZONE,
    last_synced_at TIMESTAMP WITH TIME ZONE,
    failure_reason TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    PRIMARY KEY (id),
    CONSTRAINT ck_subscription_valid_date_range CHECK (end_date >= start_date),
    FOREIGN KEY(user_id) REFERENCES profiles (id),
    FOREIGN KEY(organization_id) REFERENCES organizations (id),
    FOREIGN KEY(plan_id) REFERENCES plans (id),
    UNIQUE (subscription_id),
    FOREIGN KEY(pending_plan_id) REFERENCES plans (id),
    FOREIGN KEY(replaces_id) REFERENCES subscription (id)
);
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS user_id UUID REFERENCES profiles (id);
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id);
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS plan_id UUID REFERENCES plans (id);
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS subscription_id TEXT;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS status TEXT;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS start_date DATE;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS end_date DATE;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS next_billing_date DATE;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS cancelled_at DATE;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS pending_plan_id UUID REFERENCES plans (id);
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS paid_through DATE;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS paid_count INTEGER DEFAULT 0 NOT NULL;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS amount NUMERIC(12, 2);
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS payment_method TEXT;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS razorpay_customer_id TEXT;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS razorpay_plan_id TEXT;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS cancel_at_period_end BOOLEAN DEFAULT false NOT NULL;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS remote_cancel_pending BOOLEAN DEFAULT false NOT NULL;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS replaces_id UUID REFERENCES subscription (id);
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS checkout_expires_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS activated_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS ended_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS last_event_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS last_synced_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS failure_reason TEXT;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE subscription ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── task_columns ──────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS task_columns (
    id UUID NOT NULL,
    project_id UUID NOT NULL,
    name TEXT NOT NULL,
    position INTEGER,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    organization_id UUID NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(project_id) REFERENCES projects (id) ON DELETE CASCADE,
    FOREIGN KEY(organization_id) REFERENCES organizations (id)
);
ALTER TABLE task_columns ADD COLUMN IF NOT EXISTS project_id UUID REFERENCES projects (id) ON DELETE CASCADE;
ALTER TABLE task_columns ADD COLUMN IF NOT EXISTS name TEXT;
ALTER TABLE task_columns ADD COLUMN IF NOT EXISTS position INTEGER;
ALTER TABLE task_columns ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE task_columns ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id);
ALTER TABLE task_columns ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── task_tags ─────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS task_tags (
    id UUID NOT NULL,
    project_id UUID NOT NULL,
    name TEXT NOT NULL,
    color TEXT,
    organization_id UUID NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(project_id) REFERENCES projects (id) ON DELETE CASCADE,
    FOREIGN KEY(organization_id) REFERENCES organizations (id)
);
ALTER TABLE task_tags ADD COLUMN IF NOT EXISTS project_id UUID REFERENCES projects (id) ON DELETE CASCADE;
ALTER TABLE task_tags ADD COLUMN IF NOT EXISTS name TEXT;
ALTER TABLE task_tags ADD COLUMN IF NOT EXISTS color TEXT;
ALTER TABLE task_tags ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id);
ALTER TABLE task_tags ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── vendor_accounts ───────────────────────────────────────────────────────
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
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS business_name TEXT;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS legal_name TEXT;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS slug TEXT;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS id_type TEXT;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS id_number TEXT;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS gstin TEXT;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS pan TEXT;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS contact_person TEXT;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS email TEXT;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS phone TEXT;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS address_line TEXT;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS city TEXT;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS state_code TEXT;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS pincode TEXT;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS website TEXT;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS description TEXT;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS service_states TEXT;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS logo_path TEXT;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS status TEXT DEFAULT 'pending' NOT NULL;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS status_reason TEXT;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS review_flags TEXT;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS submitted_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS verified_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS verified_by UUID REFERENCES profiles (id) ON DELETE SET NULL;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS verification_due_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS listed BOOLEAN DEFAULT true NOT NULL;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS legacy BOOLEAN DEFAULT false NOT NULL;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS rating_avg NUMERIC(3, 2);
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS rating_count INTEGER DEFAULT 0 NOT NULL;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS terms_version TEXT;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS terms_accepted_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS lapse_notified_for DATE;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE vendor_accounts ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE vendor_accounts ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── billing_events ────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS billing_events (
    id UUID NOT NULL,
    event_id TEXT NOT NULL,
    source TEXT NOT NULL,
    event_type TEXT NOT NULL,
    status TEXT NOT NULL,
    organization_id UUID,
    subscription_ref UUID,
    gateway_ref TEXT,
    actor_id UUID,
    message TEXT,
    payload JSON,
    event_created_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    processed_at TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (id),
    UNIQUE (event_id),
    FOREIGN KEY(organization_id) REFERENCES organizations (id),
    FOREIGN KEY(subscription_ref) REFERENCES subscription (id),
    FOREIGN KEY(actor_id) REFERENCES profiles (id)
);
ALTER TABLE billing_events ADD COLUMN IF NOT EXISTS event_id TEXT;
ALTER TABLE billing_events ADD COLUMN IF NOT EXISTS source TEXT;
ALTER TABLE billing_events ADD COLUMN IF NOT EXISTS event_type TEXT;
ALTER TABLE billing_events ADD COLUMN IF NOT EXISTS status TEXT;
ALTER TABLE billing_events ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id);
ALTER TABLE billing_events ADD COLUMN IF NOT EXISTS subscription_ref UUID REFERENCES subscription (id);
ALTER TABLE billing_events ADD COLUMN IF NOT EXISTS gateway_ref TEXT;
ALTER TABLE billing_events ADD COLUMN IF NOT EXISTS actor_id UUID REFERENCES profiles (id);
ALTER TABLE billing_events ADD COLUMN IF NOT EXISTS message TEXT;
ALTER TABLE billing_events ADD COLUMN IF NOT EXISTS payload JSON;
ALTER TABLE billing_events ADD COLUMN IF NOT EXISTS event_created_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE billing_events ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE billing_events ADD COLUMN IF NOT EXISTS processed_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE billing_events ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── equipment_bookings ────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS equipment_bookings (
    id UUID NOT NULL,
    equipment_id UUID NOT NULL,
    user_id UUID NOT NULL,
    start_time TIMESTAMP WITH TIME ZONE NOT NULL,
    end_time TIMESTAMP WITH TIME ZONE NOT NULL,
    purpose TEXT,
    status TEXT,
    organization_id UUID NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(equipment_id) REFERENCES equipment (id),
    FOREIGN KEY(organization_id) REFERENCES organizations (id)
);
ALTER TABLE equipment_bookings ADD COLUMN IF NOT EXISTS equipment_id UUID REFERENCES equipment (id);
ALTER TABLE equipment_bookings ADD COLUMN IF NOT EXISTS user_id UUID;
ALTER TABLE equipment_bookings ADD COLUMN IF NOT EXISTS start_time TIMESTAMP WITH TIME ZONE;
ALTER TABLE equipment_bookings ADD COLUMN IF NOT EXISTS end_time TIMESTAMP WITH TIME ZONE;
ALTER TABLE equipment_bookings ADD COLUMN IF NOT EXISTS purpose TEXT;
ALTER TABLE equipment_bookings ADD COLUMN IF NOT EXISTS status TEXT;
ALTER TABLE equipment_bookings ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id);
ALTER TABLE equipment_bookings ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── equipment_maintenance ─────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS equipment_maintenance (
    id UUID NOT NULL,
    equipment_id UUID NOT NULL,
    date_performed DATE NOT NULL,
    performed_by TEXT,
    notes TEXT,
    cost NUMERIC,
    organization_id UUID NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(equipment_id) REFERENCES equipment (id),
    FOREIGN KEY(organization_id) REFERENCES organizations (id)
);
ALTER TABLE equipment_maintenance ADD COLUMN IF NOT EXISTS equipment_id UUID REFERENCES equipment (id);
ALTER TABLE equipment_maintenance ADD COLUMN IF NOT EXISTS date_performed DATE;
ALTER TABLE equipment_maintenance ADD COLUMN IF NOT EXISTS performed_by TEXT;
ALTER TABLE equipment_maintenance ADD COLUMN IF NOT EXISTS notes TEXT;
ALTER TABLE equipment_maintenance ADD COLUMN IF NOT EXISTS cost NUMERIC;
ALTER TABLE equipment_maintenance ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id);
ALTER TABLE equipment_maintenance ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── payments ──────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS payments (
    id UUID NOT NULL,
    user_id UUID NOT NULL,
    organization_id UUID,
    subscription_id UUID NOT NULL,
    payment_id TEXT NOT NULL,
    razorpay_invoice_id TEXT,
    razorpay_order_id TEXT,
    amount NUMERIC(12, 2) NOT NULL,
    amount_refunded NUMERIC(12, 2) DEFAULT 0 NOT NULL,
    currency TEXT NOT NULL,
    status TEXT NOT NULL,
    payment_method TEXT NOT NULL,
    failure_reason TEXT,
    payment_date DATE NOT NULL,
    paid_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    PRIMARY KEY (id),
    CONSTRAINT ck_payments_nonnegative_amount CHECK (amount >= 0),
    FOREIGN KEY(user_id) REFERENCES profiles (id),
    FOREIGN KEY(organization_id) REFERENCES organizations (id),
    FOREIGN KEY(subscription_id) REFERENCES subscription (id),
    UNIQUE (payment_id)
);
ALTER TABLE payments ADD COLUMN IF NOT EXISTS user_id UUID REFERENCES profiles (id);
ALTER TABLE payments ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id);
ALTER TABLE payments ADD COLUMN IF NOT EXISTS subscription_id UUID REFERENCES subscription (id);
ALTER TABLE payments ADD COLUMN IF NOT EXISTS payment_id TEXT;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS razorpay_invoice_id TEXT;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS razorpay_order_id TEXT;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS amount NUMERIC(12, 2);
ALTER TABLE payments ADD COLUMN IF NOT EXISTS amount_refunded NUMERIC(12, 2) DEFAULT 0 NOT NULL;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS currency TEXT;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS status TEXT;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS payment_method TEXT;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS failure_reason TEXT;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS payment_date DATE;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS paid_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE payments ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── suppliers ─────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS suppliers (
    id UUID NOT NULL,
    name TEXT NOT NULL,
    contact_person TEXT,
    email TEXT,
    phone TEXT,
    address TEXT,
    gst_no TEXT,
    portal_user_id UUID,
    vendor_id UUID,
    is_active BOOLEAN DEFAULT true NOT NULL,
    disabled_at TIMESTAMP WITH TIME ZONE,
    disabled_by UUID,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    organization_id UUID NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (portal_user_id),
    FOREIGN KEY(portal_user_id) REFERENCES profiles (id) ON DELETE SET NULL,
    FOREIGN KEY(vendor_id) REFERENCES vendor_accounts (id) ON DELETE SET NULL,
    FOREIGN KEY(disabled_by) REFERENCES profiles (id) ON DELETE SET NULL,
    FOREIGN KEY(organization_id) REFERENCES organizations (id)
);
ALTER TABLE suppliers ADD COLUMN IF NOT EXISTS name TEXT;
ALTER TABLE suppliers ADD COLUMN IF NOT EXISTS contact_person TEXT;
ALTER TABLE suppliers ADD COLUMN IF NOT EXISTS email TEXT;
ALTER TABLE suppliers ADD COLUMN IF NOT EXISTS phone TEXT;
ALTER TABLE suppliers ADD COLUMN IF NOT EXISTS address TEXT;
ALTER TABLE suppliers ADD COLUMN IF NOT EXISTS gst_no TEXT;
ALTER TABLE suppliers ADD COLUMN IF NOT EXISTS portal_user_id UUID REFERENCES profiles (id) ON DELETE SET NULL;
ALTER TABLE suppliers ADD COLUMN IF NOT EXISTS vendor_id UUID REFERENCES vendor_accounts (id) ON DELETE SET NULL;
ALTER TABLE suppliers ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT true NOT NULL;
ALTER TABLE suppliers ADD COLUMN IF NOT EXISTS disabled_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE suppliers ADD COLUMN IF NOT EXISTS disabled_by UUID REFERENCES profiles (id) ON DELETE SET NULL;
ALTER TABLE suppliers ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE suppliers ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id);
ALTER TABLE suppliers ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── tasks ─────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS tasks (
    id UUID NOT NULL,
    project_id UUID NOT NULL,
    column_id UUID NOT NULL,
    title TEXT NOT NULL,
    description TEXT,
    priority TEXT,
    due_date TIMESTAMP WITH TIME ZONE,
    start_date TIMESTAMP WITH TIME ZONE,
    position FLOAT NOT NULL,
    created_by UUID,
    parent_task_id UUID,
    linked_item_type TEXT,
    linked_item_id UUID,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    organization_id UUID NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(project_id) REFERENCES projects (id) ON DELETE CASCADE,
    FOREIGN KEY(column_id) REFERENCES task_columns (id) ON DELETE CASCADE,
    FOREIGN KEY(created_by) REFERENCES profiles (id) ON DELETE SET NULL,
    FOREIGN KEY(parent_task_id) REFERENCES tasks (id) ON DELETE CASCADE,
    FOREIGN KEY(organization_id) REFERENCES organizations (id)
);
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS project_id UUID REFERENCES projects (id) ON DELETE CASCADE;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS column_id UUID REFERENCES task_columns (id) ON DELETE CASCADE;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS title TEXT;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS description TEXT;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS priority TEXT;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS due_date TIMESTAMP WITH TIME ZONE;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS start_date TIMESTAMP WITH TIME ZONE;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS position FLOAT;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS created_by UUID REFERENCES profiles (id) ON DELETE SET NULL;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS parent_task_id UUID REFERENCES tasks (id) ON DELETE CASCADE;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS linked_item_type TEXT;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS linked_item_id UUID;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id);
ALTER TABLE tasks ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── vendor_category_map ───────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS vendor_category_map (
    vendor_id UUID NOT NULL,
    category_id UUID NOT NULL,
    PRIMARY KEY (vendor_id, category_id),
    FOREIGN KEY(vendor_id) REFERENCES vendor_accounts (id) ON DELETE CASCADE,
    FOREIGN KEY(category_id) REFERENCES vendor_categories (id) ON DELETE CASCADE
);

-- ── vendor_documents ──────────────────────────────────────────────────────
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
ALTER TABLE vendor_documents ADD COLUMN IF NOT EXISTS vendor_id UUID REFERENCES vendor_accounts (id) ON DELETE CASCADE;
ALTER TABLE vendor_documents ADD COLUMN IF NOT EXISTS kind TEXT;
ALTER TABLE vendor_documents ADD COLUMN IF NOT EXISTS original_name TEXT;
ALTER TABLE vendor_documents ADD COLUMN IF NOT EXISTS file_path TEXT;
ALTER TABLE vendor_documents ADD COLUMN IF NOT EXISTS sha256 TEXT;
ALTER TABLE vendor_documents ADD COLUMN IF NOT EXISTS size_bytes INTEGER;
ALTER TABLE vendor_documents ADD COLUMN IF NOT EXISTS content_type TEXT;
ALTER TABLE vendor_documents ADD COLUMN IF NOT EXISTS review_state TEXT DEFAULT 'submitted' NOT NULL;
ALTER TABLE vendor_documents ADD COLUMN IF NOT EXISTS uploaded_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE vendor_documents ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── vendor_events ─────────────────────────────────────────────────────────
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
ALTER TABLE vendor_events ADD COLUMN IF NOT EXISTS vendor_id UUID REFERENCES vendor_accounts (id) ON DELETE CASCADE;
ALTER TABLE vendor_events ADD COLUMN IF NOT EXISTS actor_id UUID;
ALTER TABLE vendor_events ADD COLUMN IF NOT EXISTS actor_kind TEXT;
ALTER TABLE vendor_events ADD COLUMN IF NOT EXISTS action TEXT;
ALTER TABLE vendor_events ADD COLUMN IF NOT EXISTS old_status TEXT;
ALTER TABLE vendor_events ADD COLUMN IF NOT EXISTS new_status TEXT;
ALTER TABLE vendor_events ADD COLUMN IF NOT EXISTS reason TEXT;
ALTER TABLE vendor_events ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE vendor_events ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── vendor_ratings ────────────────────────────────────────────────────────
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
ALTER TABLE vendor_ratings ADD COLUMN IF NOT EXISTS vendor_id UUID REFERENCES vendor_accounts (id) ON DELETE CASCADE;
ALTER TABLE vendor_ratings ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id) ON DELETE CASCADE;
ALTER TABLE vendor_ratings ADD COLUMN IF NOT EXISTS rated_by UUID REFERENCES profiles (id) ON DELETE SET NULL;
ALTER TABLE vendor_ratings ADD COLUMN IF NOT EXISTS score SMALLINT;
ALTER TABLE vendor_ratings ADD COLUMN IF NOT EXISTS comment TEXT;
ALTER TABLE vendor_ratings ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE vendor_ratings ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE vendor_ratings ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── vendor_subscriptions ──────────────────────────────────────────────────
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
ALTER TABLE vendor_subscriptions ADD COLUMN IF NOT EXISTS vendor_id UUID REFERENCES vendor_accounts (id);
ALTER TABLE vendor_subscriptions ADD COLUMN IF NOT EXISTS plan_id UUID REFERENCES plans (id);
ALTER TABLE vendor_subscriptions ADD COLUMN IF NOT EXISTS gateway_id TEXT;
ALTER TABLE vendor_subscriptions ADD COLUMN IF NOT EXISTS status TEXT;
ALTER TABLE vendor_subscriptions ADD COLUMN IF NOT EXISTS current_start DATE;
ALTER TABLE vendor_subscriptions ADD COLUMN IF NOT EXISTS current_end DATE;
ALTER TABLE vendor_subscriptions ADD COLUMN IF NOT EXISTS paid_through DATE;
ALTER TABLE vendor_subscriptions ADD COLUMN IF NOT EXISTS paid_count INTEGER DEFAULT 0 NOT NULL;
ALTER TABLE vendor_subscriptions ADD COLUMN IF NOT EXISTS cancel_at_period_end BOOLEAN DEFAULT false NOT NULL;
ALTER TABLE vendor_subscriptions ADD COLUMN IF NOT EXISTS payment_method TEXT;
ALTER TABLE vendor_subscriptions ADD COLUMN IF NOT EXISTS failure_reason TEXT;
ALTER TABLE vendor_subscriptions ADD COLUMN IF NOT EXISTS last_event_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE vendor_subscriptions ADD COLUMN IF NOT EXISTS activated_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE vendor_subscriptions ADD COLUMN IF NOT EXISTS ended_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE vendor_subscriptions ADD COLUMN IF NOT EXISTS renewal_reminded_for DATE;
ALTER TABLE vendor_subscriptions ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE vendor_subscriptions ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE vendor_subscriptions ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── vendor_users ──────────────────────────────────────────────────────────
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
ALTER TABLE vendor_users ADD COLUMN IF NOT EXISTS vendor_id UUID REFERENCES vendor_accounts (id) ON DELETE CASCADE;
ALTER TABLE vendor_users ADD COLUMN IF NOT EXISTS email TEXT;
ALTER TABLE vendor_users ADD COLUMN IF NOT EXISTS full_name TEXT;
ALTER TABLE vendor_users ADD COLUMN IF NOT EXISTS password_hash TEXT;
ALTER TABLE vendor_users ADD COLUMN IF NOT EXISTS email_verified_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE vendor_users ADD COLUMN IF NOT EXISTS is_owner BOOLEAN DEFAULT true NOT NULL;
ALTER TABLE vendor_users ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT true NOT NULL;
ALTER TABLE vendor_users ADD COLUMN IF NOT EXISTS session_version INTEGER DEFAULT 1 NOT NULL;
ALTER TABLE vendor_users ADD COLUMN IF NOT EXISTS last_login_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE vendor_users ADD COLUMN IF NOT EXISTS legacy_profile_id UUID;
ALTER TABLE vendor_users ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE vendor_users ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── inventory_items ───────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS inventory_items (
    id UUID NOT NULL,
    name TEXT NOT NULL,
    catalog_number TEXT,
    category_id UUID,
    supplier_id UUID,
    quantity NUMERIC,
    pack_size TEXT,
    location_id UUID,
    unit_price NUMERIC,
    expiry_date DATE,
    min_stock_level NUMERIC,
    company TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    barcode TEXT,
    is_chemical BOOLEAN,
    hazard_flags TEXT,
    storage_reqs TEXT,
    msds_file_path TEXT,
    notes TEXT,
    organization_id UUID NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(category_id) REFERENCES categories (id),
    FOREIGN KEY(supplier_id) REFERENCES suppliers (id),
    FOREIGN KEY(location_id) REFERENCES locations (id),
    FOREIGN KEY(organization_id) REFERENCES organizations (id)
);
ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS name TEXT;
ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS catalog_number TEXT;
ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS category_id UUID REFERENCES categories (id);
ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS supplier_id UUID REFERENCES suppliers (id);
ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS quantity NUMERIC;
ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS pack_size TEXT;
ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS location_id UUID REFERENCES locations (id);
ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS unit_price NUMERIC;
ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS expiry_date DATE;
ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS min_stock_level NUMERIC;
ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS company TEXT;
ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS barcode TEXT;
ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS is_chemical BOOLEAN;
ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS hazard_flags TEXT;
ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS storage_reqs TEXT;
ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS msds_file_path TEXT;
ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS notes TEXT;
ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS track_lots BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id);
ALTER TABLE inventory_items ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── lab_vendor_links ──────────────────────────────────────────────────────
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
ALTER TABLE lab_vendor_links ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id) ON DELETE CASCADE;
ALTER TABLE lab_vendor_links ADD COLUMN IF NOT EXISTS vendor_id UUID REFERENCES vendor_accounts (id) ON DELETE CASCADE;
ALTER TABLE lab_vendor_links ADD COLUMN IF NOT EXISTS supplier_id UUID REFERENCES suppliers (id) ON DELETE SET NULL;
ALTER TABLE lab_vendor_links ADD COLUMN IF NOT EXISTS link_supplier_id UUID REFERENCES suppliers (id) ON DELETE SET NULL;
ALTER TABLE lab_vendor_links ADD COLUMN IF NOT EXISTS status TEXT;
ALTER TABLE lab_vendor_links ADD COLUMN IF NOT EXISTS message TEXT;
ALTER TABLE lab_vendor_links ADD COLUMN IF NOT EXISTS requested_by UUID REFERENCES profiles (id) ON DELETE SET NULL;
ALTER TABLE lab_vendor_links ADD COLUMN IF NOT EXISTS requested_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE lab_vendor_links ADD COLUMN IF NOT EXISTS responded_by UUID REFERENCES vendor_users (id) ON DELETE SET NULL;
ALTER TABLE lab_vendor_links ADD COLUMN IF NOT EXISTS responded_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE lab_vendor_links ADD COLUMN IF NOT EXISTS decline_reason TEXT;
ALTER TABLE lab_vendor_links ADD COLUMN IF NOT EXISTS removed_by UUID REFERENCES profiles (id) ON DELETE SET NULL;
ALTER TABLE lab_vendor_links ADD COLUMN IF NOT EXISTS removed_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE lab_vendor_links ADD COLUMN IF NOT EXISTS expires_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE lab_vendor_links ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── purchase_records ──────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS purchase_records (
    id UUID NOT NULL,
    supplier_id UUID NOT NULL,
    total_amount NUMERIC,
    notes TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    po_number TEXT,
    project_id UUID,
    project_name TEXT,
    company TEXT,
    status TEXT,
    subtotal NUMERIC,
    tax NUMERIC,
    shipping NUMERIC,
    round_off NUMERIC,
    total NUMERIC,
    quantity NUMERIC NOT NULL,
    currency TEXT,
    items_json TEXT,
    catalog_number TEXT,
    quotation_number TEXT,
    received_date TIMESTAMP WITH TIME ZONE,
    received_by UUID,
    approved_by UUID,
    organization_id UUID NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(supplier_id) REFERENCES suppliers (id),
    FOREIGN KEY(project_id) REFERENCES projects (id),
    FOREIGN KEY(organization_id) REFERENCES organizations (id)
);
ALTER TABLE purchase_records ADD COLUMN IF NOT EXISTS supplier_id UUID REFERENCES suppliers (id);
ALTER TABLE purchase_records ADD COLUMN IF NOT EXISTS total_amount NUMERIC;
ALTER TABLE purchase_records ADD COLUMN IF NOT EXISTS notes TEXT;
ALTER TABLE purchase_records ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE purchase_records ADD COLUMN IF NOT EXISTS recorded_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE purchase_records ALTER COLUMN recorded_at SET DEFAULT now();
-- Super admin feature switches (migrations/20261213_plan_feature_controls.sql)
ALTER TABLE plans ADD COLUMN IF NOT EXISTS feature_overrides JSONB;
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS feature_overrides JSONB;
ALTER TABLE purchase_records ADD COLUMN IF NOT EXISTS po_number TEXT;
ALTER TABLE purchase_records ADD COLUMN IF NOT EXISTS project_id UUID REFERENCES projects (id);
ALTER TABLE purchase_records ADD COLUMN IF NOT EXISTS project_name TEXT;
ALTER TABLE purchase_records ADD COLUMN IF NOT EXISTS company TEXT;
ALTER TABLE purchase_records ADD COLUMN IF NOT EXISTS status TEXT;
ALTER TABLE purchase_records ADD COLUMN IF NOT EXISTS subtotal NUMERIC;
ALTER TABLE purchase_records ADD COLUMN IF NOT EXISTS tax NUMERIC;
ALTER TABLE purchase_records ADD COLUMN IF NOT EXISTS shipping NUMERIC;
ALTER TABLE purchase_records ADD COLUMN IF NOT EXISTS round_off NUMERIC;
ALTER TABLE purchase_records ADD COLUMN IF NOT EXISTS total NUMERIC;
ALTER TABLE purchase_records ADD COLUMN IF NOT EXISTS quantity NUMERIC;
ALTER TABLE purchase_records ADD COLUMN IF NOT EXISTS currency TEXT;
ALTER TABLE purchase_records ADD COLUMN IF NOT EXISTS items_json TEXT;
ALTER TABLE purchase_records ADD COLUMN IF NOT EXISTS catalog_number TEXT;
ALTER TABLE purchase_records ADD COLUMN IF NOT EXISTS quotation_number TEXT;
ALTER TABLE purchase_records ADD COLUMN IF NOT EXISTS received_date TIMESTAMP WITH TIME ZONE;
ALTER TABLE purchase_records ADD COLUMN IF NOT EXISTS received_by UUID;
ALTER TABLE purchase_records ADD COLUMN IF NOT EXISTS approved_by UUID;
ALTER TABLE purchase_records ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id);
ALTER TABLE purchase_records ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── supplier_invitations ──────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS supplier_invitations (
    id UUID NOT NULL,
    supplier_id UUID NOT NULL,
    email TEXT NOT NULL,
    token_hash TEXT NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    accepted_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    PRIMARY KEY (id),
    FOREIGN KEY(supplier_id) REFERENCES suppliers (id) ON DELETE CASCADE,
    UNIQUE (token_hash)
);
ALTER TABLE supplier_invitations ADD COLUMN IF NOT EXISTS supplier_id UUID REFERENCES suppliers (id) ON DELETE CASCADE;
ALTER TABLE supplier_invitations ADD COLUMN IF NOT EXISTS email TEXT;
ALTER TABLE supplier_invitations ADD COLUMN IF NOT EXISTS token_hash TEXT;
ALTER TABLE supplier_invitations ADD COLUMN IF NOT EXISTS expires_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE supplier_invitations ADD COLUMN IF NOT EXISTS accepted_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE supplier_invitations ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE supplier_invitations ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── task_activity_logs ────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS task_activity_logs (
    id UUID NOT NULL,
    task_id UUID NOT NULL,
    profile_id UUID,
    action TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    organization_id UUID NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(task_id) REFERENCES tasks (id) ON DELETE CASCADE,
    FOREIGN KEY(profile_id) REFERENCES profiles (id) ON DELETE SET NULL,
    FOREIGN KEY(organization_id) REFERENCES organizations (id)
);
ALTER TABLE task_activity_logs ADD COLUMN IF NOT EXISTS task_id UUID REFERENCES tasks (id) ON DELETE CASCADE;
ALTER TABLE task_activity_logs ADD COLUMN IF NOT EXISTS profile_id UUID REFERENCES profiles (id) ON DELETE SET NULL;
ALTER TABLE task_activity_logs ADD COLUMN IF NOT EXISTS action TEXT;
ALTER TABLE task_activity_logs ADD COLUMN IF NOT EXISTS old_value TEXT;
ALTER TABLE task_activity_logs ADD COLUMN IF NOT EXISTS new_value TEXT;
ALTER TABLE task_activity_logs ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE task_activity_logs ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id);
ALTER TABLE task_activity_logs ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── task_assignees ────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS task_assignees (
    task_id UUID NOT NULL,
    profile_id UUID NOT NULL,
    PRIMARY KEY (task_id, profile_id),
    FOREIGN KEY(task_id) REFERENCES tasks (id) ON DELETE CASCADE,
    FOREIGN KEY(profile_id) REFERENCES profiles (id) ON DELETE CASCADE
);

-- ── task_attachments ──────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS task_attachments (
    id UUID NOT NULL,
    task_id UUID NOT NULL,
    file_path TEXT NOT NULL,
    file_name TEXT NOT NULL,
    uploaded_by UUID,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    organization_id UUID NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(task_id) REFERENCES tasks (id) ON DELETE CASCADE,
    FOREIGN KEY(uploaded_by) REFERENCES profiles (id) ON DELETE SET NULL,
    FOREIGN KEY(organization_id) REFERENCES organizations (id)
);
ALTER TABLE task_attachments ADD COLUMN IF NOT EXISTS task_id UUID REFERENCES tasks (id) ON DELETE CASCADE;
ALTER TABLE task_attachments ADD COLUMN IF NOT EXISTS file_path TEXT;
ALTER TABLE task_attachments ADD COLUMN IF NOT EXISTS file_name TEXT;
ALTER TABLE task_attachments ADD COLUMN IF NOT EXISTS uploaded_by UUID REFERENCES profiles (id) ON DELETE SET NULL;
ALTER TABLE task_attachments ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE task_attachments ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id);
ALTER TABLE task_attachments ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── task_checklist_items ──────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS task_checklist_items (
    id UUID NOT NULL,
    task_id UUID NOT NULL,
    text TEXT NOT NULL,
    is_completed BOOLEAN,
    position INTEGER,
    organization_id UUID NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(task_id) REFERENCES tasks (id) ON DELETE CASCADE,
    FOREIGN KEY(organization_id) REFERENCES organizations (id)
);
ALTER TABLE task_checklist_items ADD COLUMN IF NOT EXISTS task_id UUID REFERENCES tasks (id) ON DELETE CASCADE;
ALTER TABLE task_checklist_items ADD COLUMN IF NOT EXISTS text TEXT;
ALTER TABLE task_checklist_items ADD COLUMN IF NOT EXISTS is_completed BOOLEAN;
ALTER TABLE task_checklist_items ADD COLUMN IF NOT EXISTS position INTEGER;
ALTER TABLE task_checklist_items ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id);
ALTER TABLE task_checklist_items ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── task_comments ─────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS task_comments (
    id UUID NOT NULL,
    task_id UUID NOT NULL,
    profile_id UUID NOT NULL,
    text TEXT NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    organization_id UUID NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(task_id) REFERENCES tasks (id) ON DELETE CASCADE,
    FOREIGN KEY(profile_id) REFERENCES profiles (id) ON DELETE CASCADE,
    FOREIGN KEY(organization_id) REFERENCES organizations (id)
);
ALTER TABLE task_comments ADD COLUMN IF NOT EXISTS task_id UUID REFERENCES tasks (id) ON DELETE CASCADE;
ALTER TABLE task_comments ADD COLUMN IF NOT EXISTS profile_id UUID REFERENCES profiles (id) ON DELETE CASCADE;
ALTER TABLE task_comments ADD COLUMN IF NOT EXISTS text TEXT;
ALTER TABLE task_comments ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE task_comments ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id);
ALTER TABLE task_comments ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── task_custom_field_values ──────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS task_custom_field_values (
    id UUID NOT NULL,
    task_id UUID NOT NULL,
    field_id UUID NOT NULL,
    value TEXT,
    organization_id UUID NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(task_id) REFERENCES tasks (id) ON DELETE CASCADE,
    FOREIGN KEY(field_id) REFERENCES project_custom_fields (id) ON DELETE CASCADE,
    FOREIGN KEY(organization_id) REFERENCES organizations (id)
);
ALTER TABLE task_custom_field_values ADD COLUMN IF NOT EXISTS task_id UUID REFERENCES tasks (id) ON DELETE CASCADE;
ALTER TABLE task_custom_field_values ADD COLUMN IF NOT EXISTS field_id UUID REFERENCES project_custom_fields (id) ON DELETE CASCADE;
ALTER TABLE task_custom_field_values ADD COLUMN IF NOT EXISTS value TEXT;
ALTER TABLE task_custom_field_values ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id);
ALTER TABLE task_custom_field_values ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── task_tag_map ──────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS task_tag_map (
    task_id UUID NOT NULL,
    tag_id UUID NOT NULL,
    PRIMARY KEY (task_id, tag_id),
    FOREIGN KEY(task_id) REFERENCES tasks (id) ON DELETE CASCADE,
    FOREIGN KEY(tag_id) REFERENCES task_tags (id) ON DELETE CASCADE
);

-- ── vendor_payments ───────────────────────────────────────────────────────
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
ALTER TABLE vendor_payments ADD COLUMN IF NOT EXISTS vendor_id UUID REFERENCES vendor_accounts (id);
ALTER TABLE vendor_payments ADD COLUMN IF NOT EXISTS subscription_id UUID REFERENCES vendor_subscriptions (id);
ALTER TABLE vendor_payments ADD COLUMN IF NOT EXISTS gateway_payment_id TEXT;
ALTER TABLE vendor_payments ADD COLUMN IF NOT EXISTS razorpay_invoice_id TEXT;
ALTER TABLE vendor_payments ADD COLUMN IF NOT EXISTS amount NUMERIC(12, 2);
ALTER TABLE vendor_payments ADD COLUMN IF NOT EXISTS amount_refunded NUMERIC(12, 2) DEFAULT 0 NOT NULL;
ALTER TABLE vendor_payments ADD COLUMN IF NOT EXISTS currency TEXT;
ALTER TABLE vendor_payments ADD COLUMN IF NOT EXISTS status TEXT;
ALTER TABLE vendor_payments ADD COLUMN IF NOT EXISTS method TEXT;
ALTER TABLE vendor_payments ADD COLUMN IF NOT EXISTS failure_reason TEXT;
ALTER TABLE vendor_payments ADD COLUMN IF NOT EXISTS paid_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE vendor_payments ADD COLUMN IF NOT EXISTS period_start DATE;
ALTER TABLE vendor_payments ADD COLUMN IF NOT EXISTS period_end DATE;
ALTER TABLE vendor_payments ADD COLUMN IF NOT EXISTS invoice_number TEXT;
ALTER TABLE vendor_payments ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE vendor_payments ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── bills ─────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS bills (
    id UUID NOT NULL,
    purchase_record_id UUID,
    supplier_id UUID NOT NULL,
    date DATE NOT NULL,
    bill_number TEXT,
    total_amount NUMERIC NOT NULL,
    tax NUMERIC,
    shipping NUMERIC,
    file_path TEXT,
    payment_status TEXT,
    payment_method TEXT,
    payment_date DATE,
    amount_paid NUMERIC,
    notes TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    organization_id UUID NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(purchase_record_id) REFERENCES purchase_records (id),
    FOREIGN KEY(supplier_id) REFERENCES suppliers (id),
    FOREIGN KEY(organization_id) REFERENCES organizations (id)
);
ALTER TABLE bills ADD COLUMN IF NOT EXISTS purchase_record_id UUID REFERENCES purchase_records (id);
ALTER TABLE bills ADD COLUMN IF NOT EXISTS supplier_id UUID REFERENCES suppliers (id);
ALTER TABLE bills ADD COLUMN IF NOT EXISTS date DATE;
ALTER TABLE bills ADD COLUMN IF NOT EXISTS bill_number TEXT;
ALTER TABLE bills ADD COLUMN IF NOT EXISTS total_amount NUMERIC;
ALTER TABLE bills ADD COLUMN IF NOT EXISTS tax NUMERIC;
ALTER TABLE bills ADD COLUMN IF NOT EXISTS shipping NUMERIC;
ALTER TABLE bills ADD COLUMN IF NOT EXISTS file_path TEXT;
ALTER TABLE bills ADD COLUMN IF NOT EXISTS payment_status TEXT;
ALTER TABLE bills ADD COLUMN IF NOT EXISTS payment_method TEXT;
ALTER TABLE bills ADD COLUMN IF NOT EXISTS payment_date DATE;
ALTER TABLE bills ADD COLUMN IF NOT EXISTS amount_paid NUMERIC;
ALTER TABLE bills ADD COLUMN IF NOT EXISTS notes TEXT;
ALTER TABLE bills ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE bills ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id);
ALTER TABLE bills ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── new_item_requests ─────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS new_item_requests (
    id UUID NOT NULL,
    item_name TEXT NOT NULL,
    catalog_number TEXT,
    category_id UUID,
    supplier_id UUID,
    quantity NUMERIC NOT NULL,
    unit_price NUMERIC,
    urgency TEXT,
    reason TEXT,
    specifications TEXT,
    requester_id UUID,
    status TEXT,
    approved_by UUID,
    date_requested TIMESTAMP WITH TIME ZONE DEFAULT now(),
    date_approved TIMESTAMP WITH TIME ZONE,
    date_received TIMESTAMP WITH TIME ZONE,
    purchase_record_id UUID,
    tax NUMERIC,
    project_id UUID,
    company TEXT,
    po_status TEXT,
    organization_id UUID NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(category_id) REFERENCES categories (id),
    FOREIGN KEY(supplier_id) REFERENCES suppliers (id),
    FOREIGN KEY(purchase_record_id) REFERENCES purchase_records (id),
    FOREIGN KEY(project_id) REFERENCES projects (id),
    FOREIGN KEY(organization_id) REFERENCES organizations (id)
);
ALTER TABLE new_item_requests ADD COLUMN IF NOT EXISTS item_name TEXT;
ALTER TABLE new_item_requests ADD COLUMN IF NOT EXISTS catalog_number TEXT;
ALTER TABLE new_item_requests ADD COLUMN IF NOT EXISTS category_id UUID REFERENCES categories (id);
ALTER TABLE new_item_requests ADD COLUMN IF NOT EXISTS supplier_id UUID REFERENCES suppliers (id);
ALTER TABLE new_item_requests ADD COLUMN IF NOT EXISTS quantity NUMERIC;
ALTER TABLE new_item_requests ADD COLUMN IF NOT EXISTS unit_price NUMERIC;
ALTER TABLE new_item_requests ADD COLUMN IF NOT EXISTS urgency TEXT;
ALTER TABLE new_item_requests ADD COLUMN IF NOT EXISTS reason TEXT;
ALTER TABLE new_item_requests ADD COLUMN IF NOT EXISTS specifications TEXT;
ALTER TABLE new_item_requests ADD COLUMN IF NOT EXISTS requester_id UUID;
ALTER TABLE new_item_requests ADD COLUMN IF NOT EXISTS status TEXT;
ALTER TABLE new_item_requests ADD COLUMN IF NOT EXISTS approved_by UUID;
ALTER TABLE new_item_requests ADD COLUMN IF NOT EXISTS date_requested TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE new_item_requests ADD COLUMN IF NOT EXISTS date_approved TIMESTAMP WITH TIME ZONE;
ALTER TABLE new_item_requests ADD COLUMN IF NOT EXISTS date_received TIMESTAMP WITH TIME ZONE;
ALTER TABLE new_item_requests ADD COLUMN IF NOT EXISTS purchase_record_id UUID REFERENCES purchase_records (id);
ALTER TABLE new_item_requests ADD COLUMN IF NOT EXISTS tax NUMERIC;
ALTER TABLE new_item_requests ADD COLUMN IF NOT EXISTS project_id UUID REFERENCES projects (id);
ALTER TABLE new_item_requests ADD COLUMN IF NOT EXISTS company TEXT;
ALTER TABLE new_item_requests ADD COLUMN IF NOT EXISTS po_status TEXT;
ALTER TABLE new_item_requests ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id);
ALTER TABLE new_item_requests ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── purchase_order_items ──────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS purchase_order_items (
    id UUID NOT NULL,
    purchase_record_id UUID NOT NULL,
    inventory_item_id UUID,
    item_name TEXT,
    quantity NUMERIC NOT NULL,
    unit_price NUMERIC NOT NULL,
    total_price NUMERIC NOT NULL,
    notes TEXT,
    PRIMARY KEY (id),
    FOREIGN KEY(purchase_record_id) REFERENCES purchase_records (id),
    FOREIGN KEY(inventory_item_id) REFERENCES inventory_items (id)
);
ALTER TABLE purchase_order_items ADD COLUMN IF NOT EXISTS purchase_record_id UUID REFERENCES purchase_records (id);
ALTER TABLE purchase_order_items ADD COLUMN IF NOT EXISTS inventory_item_id UUID REFERENCES inventory_items (id);
ALTER TABLE purchase_order_items ADD COLUMN IF NOT EXISTS item_name TEXT;
ALTER TABLE purchase_order_items ADD COLUMN IF NOT EXISTS quantity NUMERIC;
ALTER TABLE purchase_order_items ADD COLUMN IF NOT EXISTS unit_price NUMERIC;
ALTER TABLE purchase_order_items ADD COLUMN IF NOT EXISTS total_price NUMERIC;
ALTER TABLE purchase_order_items ADD COLUMN IF NOT EXISTS notes TEXT;
ALTER TABLE purchase_order_items ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── inventory_lots ────────────────────────────────────────────────────────
-- Lots (batches) of lot-tracked items; see migrations/20261214_inventory_lots.sql.
CREATE TABLE IF NOT EXISTS inventory_lots (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations (id),
    inventory_item_id UUID NOT NULL REFERENCES inventory_items (id) ON DELETE CASCADE,
    lot_number TEXT NOT NULL,
    quantity NUMERIC NOT NULL DEFAULT 0 CHECK (quantity >= 0),
    expiry_date DATE,
    received_on DATE,
    coa_file_path TEXT,
    notes TEXT,
    created_by UUID,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    CONSTRAINT uq_inventory_lots_item_lot UNIQUE (inventory_item_id, lot_number)
);
CREATE INDEX IF NOT EXISTS ix_inventory_lots_organization_id ON inventory_lots (organization_id);
CREATE INDEX IF NOT EXISTS ix_inventory_lots_item_expiry ON inventory_lots (inventory_item_id, expiry_date);

-- ── stock_transactions ────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS stock_transactions (
    id UUID NOT NULL,
    inventory_item_id UUID NOT NULL,
    type TEXT NOT NULL,
    quantity NUMERIC NOT NULL,
    performed_by UUID,
    reason TEXT,
    approved BOOLEAN,
    approved_by_id UUID,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    organization_id UUID NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(inventory_item_id) REFERENCES inventory_items (id),
    FOREIGN KEY(organization_id) REFERENCES organizations (id)
);
ALTER TABLE stock_transactions ADD COLUMN IF NOT EXISTS inventory_item_id UUID REFERENCES inventory_items (id);
ALTER TABLE stock_transactions ADD COLUMN IF NOT EXISTS type TEXT;
ALTER TABLE stock_transactions ADD COLUMN IF NOT EXISTS quantity NUMERIC;
ALTER TABLE stock_transactions ADD COLUMN IF NOT EXISTS performed_by UUID;
ALTER TABLE stock_transactions ADD COLUMN IF NOT EXISTS reason TEXT;
ALTER TABLE stock_transactions ADD COLUMN IF NOT EXISTS approved BOOLEAN;
ALTER TABLE stock_transactions ADD COLUMN IF NOT EXISTS approved_by_id UUID;
ALTER TABLE stock_transactions ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE stock_transactions ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id);
ALTER TABLE stock_transactions ADD COLUMN IF NOT EXISTS lot_id UUID REFERENCES inventory_lots (id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS ix_stock_transactions_lot_id ON stock_transactions (lot_id) WHERE lot_id IS NOT NULL;
ALTER TABLE stock_transactions ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── sample storage ──────────────────────────────────────────────────────
-- Freezers → racks → boxes → samples; see migrations/20261215_sample_storage.sql.
-- The User role gets sample:view / sample:edit from the app's default seeding.
CREATE TABLE IF NOT EXISTS storage_units (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id),
    name            TEXT NOT NULL,
    kind            TEXT NOT NULL DEFAULT 'freezer_80',
    temperature     TEXT,
    location_id     UUID REFERENCES locations(id) ON DELETE SET NULL,
    notes           TEXT,
    created_at      TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_storage_units_organization_id ON storage_units (organization_id);

CREATE TABLE IF NOT EXISTS sample_racks (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id),
    unit_id         UUID NOT NULL REFERENCES storage_units(id) ON DELETE CASCADE,
    name            TEXT NOT NULL,
    sort_order      INTEGER NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_sample_racks_unit_id ON sample_racks (unit_id);

CREATE TABLE IF NOT EXISTS sample_boxes (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id),
    unit_id         UUID NOT NULL REFERENCES storage_units(id) ON DELETE CASCADE,
    rack_id         UUID REFERENCES sample_racks(id) ON DELETE SET NULL,
    name            TEXT NOT NULL,
    rows            INTEGER NOT NULL DEFAULT 9 CHECK (rows BETWEEN 1 AND 26),
    cols            INTEGER NOT NULL DEFAULT 9 CHECK (cols BETWEEN 1 AND 26),
    notes           TEXT,
    created_at      TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_sample_boxes_unit_id ON sample_boxes (unit_id);
CREATE INDEX IF NOT EXISTS ix_sample_boxes_rack_id ON sample_boxes (rack_id);

CREATE TABLE IF NOT EXISTS samples (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id),
    name            TEXT NOT NULL,
    sample_type     TEXT NOT NULL DEFAULT 'other',
    status          TEXT NOT NULL DEFAULT 'stored',
    box_id          UUID REFERENCES sample_boxes(id) ON DELETE RESTRICT,
    pos_row         INTEGER,
    pos_col         INTEGER,
    source          TEXT,
    collected_on    DATE,
    owner_id        UUID REFERENCES profiles(id) ON DELETE SET NULL,
    project_id      UUID REFERENCES projects(id) ON DELETE SET NULL,
    amount          TEXT,
    concentration   TEXT,
    thaw_count      INTEGER NOT NULL DEFAULT 0,
    notes           TEXT,
    created_by      UUID,
    created_at      TIMESTAMPTZ DEFAULT NOW(),
    updated_at      TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT ck_samples_position CHECK ((box_id IS NULL) = (pos_row IS NULL) AND (box_id IS NULL) = (pos_col IS NULL))
);
CREATE INDEX IF NOT EXISTS ix_samples_organization_id ON samples (organization_id);
CREATE INDEX IF NOT EXISTS ix_samples_project_id ON samples (project_id);
-- One sample per box position.
CREATE UNIQUE INDEX IF NOT EXISTS uq_samples_box_position
    ON samples (box_id, pos_row, pos_col) WHERE box_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS sample_events (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id),
    sample_id       UUID NOT NULL REFERENCES samples(id) ON DELETE CASCADE,
    kind            TEXT NOT NULL,
    detail          TEXT,
    user_id         UUID,
    created_at      TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_sample_events_sample_id ON sample_events (sample_id, created_at);

-- ── supplier_delivery_updates ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS supplier_delivery_updates (
    id UUID NOT NULL,
    purchase_record_id UUID NOT NULL,
    supplier_id UUID NOT NULL,
    status TEXT NOT NULL,
    tracking_number TEXT,
    expected_date DATE,
    note TEXT,
    updated_by UUID,
    vendor_user_id UUID,
    line_items JSON,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    PRIMARY KEY (id),
    FOREIGN KEY(purchase_record_id) REFERENCES purchase_records (id) ON DELETE CASCADE,
    FOREIGN KEY(supplier_id) REFERENCES suppliers (id) ON DELETE CASCADE,
    FOREIGN KEY(updated_by) REFERENCES profiles (id),
    FOREIGN KEY(vendor_user_id) REFERENCES vendor_users (id) ON DELETE SET NULL
);
ALTER TABLE supplier_delivery_updates ADD COLUMN IF NOT EXISTS purchase_record_id UUID REFERENCES purchase_records (id) ON DELETE CASCADE;
ALTER TABLE supplier_delivery_updates ADD COLUMN IF NOT EXISTS supplier_id UUID REFERENCES suppliers (id) ON DELETE CASCADE;
ALTER TABLE supplier_delivery_updates ADD COLUMN IF NOT EXISTS status TEXT;
ALTER TABLE supplier_delivery_updates ADD COLUMN IF NOT EXISTS tracking_number TEXT;
ALTER TABLE supplier_delivery_updates ADD COLUMN IF NOT EXISTS expected_date DATE;
ALTER TABLE supplier_delivery_updates ADD COLUMN IF NOT EXISTS note TEXT;
ALTER TABLE supplier_delivery_updates ADD COLUMN IF NOT EXISTS updated_by UUID REFERENCES profiles (id);
ALTER TABLE supplier_delivery_updates ADD COLUMN IF NOT EXISTS vendor_user_id UUID REFERENCES vendor_users (id) ON DELETE SET NULL;
ALTER TABLE supplier_delivery_updates ADD COLUMN IF NOT EXISTS line_items JSON;
ALTER TABLE supplier_delivery_updates ADD COLUMN IF NOT EXISTS created_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE supplier_delivery_updates ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── supplier_invoices ─────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS supplier_invoices (
    id UUID NOT NULL,
    supplier_id UUID NOT NULL,
    purchase_record_id UUID,
    invoice_number TEXT NOT NULL,
    invoice_date DATE NOT NULL,
    amount NUMERIC NOT NULL,
    file_path TEXT NOT NULL,
    uploaded_by UUID,
    vendor_user_id UUID,
    status TEXT NOT NULL,
    uploaded_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
    organization_id UUID NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(supplier_id) REFERENCES suppliers (id) ON DELETE CASCADE,
    FOREIGN KEY(purchase_record_id) REFERENCES purchase_records (id) ON DELETE SET NULL,
    FOREIGN KEY(uploaded_by) REFERENCES profiles (id),
    FOREIGN KEY(vendor_user_id) REFERENCES vendor_users (id) ON DELETE SET NULL,
    FOREIGN KEY(organization_id) REFERENCES organizations (id)
);
ALTER TABLE supplier_invoices ADD COLUMN IF NOT EXISTS supplier_id UUID REFERENCES suppliers (id) ON DELETE CASCADE;
ALTER TABLE supplier_invoices ADD COLUMN IF NOT EXISTS purchase_record_id UUID REFERENCES purchase_records (id) ON DELETE SET NULL;
ALTER TABLE supplier_invoices ADD COLUMN IF NOT EXISTS invoice_number TEXT;
ALTER TABLE supplier_invoices ADD COLUMN IF NOT EXISTS invoice_date DATE;
ALTER TABLE supplier_invoices ADD COLUMN IF NOT EXISTS amount NUMERIC;
ALTER TABLE supplier_invoices ADD COLUMN IF NOT EXISTS file_path TEXT;
ALTER TABLE supplier_invoices ADD COLUMN IF NOT EXISTS uploaded_by UUID REFERENCES profiles (id);
ALTER TABLE supplier_invoices ADD COLUMN IF NOT EXISTS vendor_user_id UUID REFERENCES vendor_users (id) ON DELETE SET NULL;
ALTER TABLE supplier_invoices ADD COLUMN IF NOT EXISTS status TEXT;
ALTER TABLE supplier_invoices ADD COLUMN IF NOT EXISTS uploaded_at TIMESTAMP WITH TIME ZONE DEFAULT now();
ALTER TABLE supplier_invoices ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations (id);
ALTER TABLE supplier_invoices ALTER COLUMN id SET DEFAULT gen_random_uuid();

-- ── Data upgrades for databases from older versions (no-ops on a new one) ──
ALTER TABLE audit_logs ALTER COLUMN organization_id DROP NOT NULL;
WITH ranked AS (
    SELECT id, ROW_NUMBER() OVER (PARTITION BY organization_id ORDER BY joined_at ASC NULLS LAST, id ASC) AS n
      FROM memberships WHERE role = 'admin')
UPDATE memberships m SET role = 'user' FROM ranked r WHERE m.id = r.id AND r.n > 1;
UPDATE memberships SET role = 'user' WHERE role IS NULL OR role NOT IN ('admin', 'user');
ALTER TABLE memberships ALTER COLUMN role SET DEFAULT 'user';
DELETE FROM role_permissions WHERE role NOT IN ('admin', 'user');
UPDATE plans SET max_items = 25 WHERE code IS NULL AND max_items IS NULL
   AND (lower(name) LIKE '%starter%' OR lower(name) LIKE '%free%');
UPDATE plans SET max_items = 200 WHERE code IS NULL AND max_items IS NULL AND lower(name) LIKE '%basic%';
UPDATE plans SET tier = CASE
        WHEN lower(name) LIKE '%starter%' OR lower(name) LIKE '%free%' THEN 'legacy_free'
        WHEN lower(name) LIKE '%basic%' THEN 'legacy_basic'
        WHEN lower(name) LIKE '%pro%' THEN 'legacy_pro'
        ELSE 'legacy_' || regexp_replace(lower(name), '[^a-z0-9]+', '_', 'g') END
 WHERE code IS NULL AND tier IS NULL;
UPDATE plans SET sort_order = CASE tier WHEN 'legacy_free' THEN 100 WHEN 'legacy_basic' THEN 110
        WHEN 'legacy_pro' THEN 120 ELSE 130 END
 WHERE code IS NULL AND sort_order = 0;
UPDATE subscription s
   SET paid_through = s.end_date,
       paid_count   = GREATEST(s.paid_count, (SELECT count(*) FROM payments p
                                              WHERE p.subscription_id = s.id AND p.status IN ('success', 'captured'))),
       activated_at = COALESCE(s.activated_at, s.created_at)
 WHERE s.paid_through IS NULL AND s.subscription_id NOT LIKE 'free\_%'
   AND s.status IN ('active', 'pending', 'halted', 'cancelled', 'completed');
UPDATE subscription s SET amount = p.price, razorpay_plan_id = p.razorpay_plan_id
  FROM plans p WHERE s.plan_id = p.id AND s.amount IS NULL AND s.subscription_id NOT LIKE 'free\_%';
UPDATE payments p SET organization_id = s.organization_id
  FROM subscription s WHERE p.subscription_id = s.id AND p.organization_id IS NULL;

-- ── Constraints ────────────────────────────────────────────────────────────
DO $$ BEGIN
    ALTER TABLE plans ADD CONSTRAINT ck_plans_positive_max_user CHECK (max_user > 0);
EXCEPTION WHEN duplicate_object OR duplicate_table THEN NULL;
END $$;
DO $$ BEGIN
    ALTER TABLE plans ADD CONSTRAINT ck_plans_nonnegative_storage_limit CHECK (storage_limit >= 0);
EXCEPTION WHEN duplicate_object OR duplicate_table THEN NULL;
END $$;
DO $$ BEGIN
    ALTER TABLE plans ADD CONSTRAINT ck_plans_nonnegative_price CHECK (price >= 0);
EXCEPTION WHEN duplicate_object OR duplicate_table THEN NULL;
END $$;
DO $$ BEGIN
    ALTER TABLE plans ADD CONSTRAINT ck_plans_tax_percent CHECK (tax_percent >= 0 AND tax_percent <= 100);
EXCEPTION WHEN duplicate_object OR duplicate_table THEN NULL;
END $$;
DO $$ BEGIN
    ALTER TABLE role_permissions ADD CONSTRAINT uq_role_permission UNIQUE (role, permission);
EXCEPTION WHEN duplicate_object OR duplicate_table THEN NULL;
END $$;
DO $$ BEGIN
    ALTER TABLE member_permissions ADD CONSTRAINT uq_member_permission UNIQUE (organization_id, user_id, permission);
EXCEPTION WHEN duplicate_object OR duplicate_table THEN NULL;
END $$;
DO $$ BEGIN
    ALTER TABLE memberships ADD CONSTRAINT ck_membership_supported_role CHECK (role IN ('admin', 'user', 'super_admin'));
EXCEPTION WHEN duplicate_object OR duplicate_table THEN NULL;
END $$;
DO $$ BEGIN
    ALTER TABLE memberships ADD CONSTRAINT uq_membership UNIQUE (user_id, organization_id);
EXCEPTION WHEN duplicate_object OR duplicate_table THEN NULL;
END $$;
DO $$ BEGIN
    ALTER TABLE subscription ADD CONSTRAINT ck_subscription_valid_date_range CHECK (end_date >= start_date);
EXCEPTION WHEN duplicate_object OR duplicate_table THEN NULL;
END $$;
DO $$ BEGIN
    ALTER TABLE vendor_accounts ADD CONSTRAINT ck_vendor_status CHECK (status IN ('pending','verified','rejected','suspended'));
EXCEPTION WHEN duplicate_object OR duplicate_table THEN NULL;
END $$;
DO $$ BEGIN
    ALTER TABLE payments ADD CONSTRAINT ck_payments_nonnegative_amount CHECK (amount >= 0);
EXCEPTION WHEN duplicate_object OR duplicate_table THEN NULL;
END $$;
DO $$ BEGIN
    ALTER TABLE vendor_ratings ADD CONSTRAINT ck_vendor_rating_score CHECK (score BETWEEN 1 AND 5);
EXCEPTION WHEN duplicate_object OR duplicate_table THEN NULL;
END $$;
DO $$ BEGIN
    ALTER TABLE vendor_ratings ADD CONSTRAINT uq_vendor_rating_per_lab UNIQUE (vendor_id, organization_id);
EXCEPTION WHEN duplicate_object OR duplicate_table THEN NULL;
END $$;
DO $$ BEGIN
    ALTER TABLE lab_vendor_links ADD CONSTRAINT ck_link_status CHECK (status IN ('requested','accepted','declined','withdrawn','expired','removed'));
EXCEPTION WHEN duplicate_object OR duplicate_table THEN NULL;
END $$;

-- ── Indexes ────────────────────────────────────────────────────────────────
CREATE INDEX IF NOT EXISTS ix_rate_limit_hits_hit_at ON rate_limit_hits (hit_at);
CREATE INDEX IF NOT EXISTS ix_rate_limit_hits_key_at ON rate_limit_hits (key, hit_at);
CREATE INDEX IF NOT EXISTS ix_role_permissions_permission ON role_permissions (permission);
CREATE INDEX IF NOT EXISTS ix_role_permissions_role ON role_permissions (role);
CREATE UNIQUE INDEX IF NOT EXISTS ix_organizations_slug ON organizations (slug);
CREATE INDEX IF NOT EXISTS ix_audit_logs_created_at ON audit_logs (created_at);
CREATE INDEX IF NOT EXISTS ix_audit_logs_organization_id ON audit_logs (organization_id);
CREATE INDEX IF NOT EXISTS ix_categories_organization_id ON categories (organization_id);
CREATE INDEX IF NOT EXISTS ix_locations_organization_id ON locations (organization_id);
CREATE UNIQUE INDEX IF NOT EXISTS ix_profiles_email ON profiles (email);
CREATE INDEX IF NOT EXISTS ix_projects_organization_id ON projects (organization_id);
CREATE INDEX IF NOT EXISTS ix_equipment_organization_id ON equipment (organization_id);
CREATE INDEX IF NOT EXISTS ix_member_permissions_member ON member_permissions (organization_id, user_id);
CREATE INDEX IF NOT EXISTS ix_memberships_user_id ON memberships (user_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_membership_single_admin_per_org ON memberships (organization_id) WHERE role = 'admin';
CREATE INDEX IF NOT EXISTS ix_project_custom_fields_organization_id ON project_custom_fields (organization_id);
CREATE INDEX IF NOT EXISTS ix_subscription_org_status_created ON subscription (organization_id, status, created_at);
CREATE INDEX IF NOT EXISTS ix_subscription_organization_id ON subscription (organization_id);
DO $$ BEGIN
    IF EXISTS (SELECT organization_id FROM subscription WHERE status IN ('active', 'pending', 'halted') GROUP BY organization_id HAVING count(*) > 1) THEN
        RAISE NOTICE 'Some organisations have more than one live subscription; uq_subscription_one_live_per_org was NOT created. Cancel the duplicates in Razorpay, set the local rows to replaced, and run this file again.';
    ELSE
        CREATE UNIQUE INDEX IF NOT EXISTS uq_subscription_one_live_per_org ON subscription (organization_id) WHERE status IN ('active', 'pending', 'halted');
    END IF;
END $$;
CREATE INDEX IF NOT EXISTS ix_task_columns_organization_id ON task_columns (organization_id);
CREATE INDEX IF NOT EXISTS ix_task_tags_organization_id ON task_tags (organization_id);
CREATE INDEX IF NOT EXISTS ix_vendor_accounts_pan ON vendor_accounts (pan);
CREATE INDEX IF NOT EXISTS ix_vendor_listing ON vendor_accounts (status, listed, state_code);
CREATE UNIQUE INDEX IF NOT EXISTS uq_vendor_id_number ON vendor_accounts (id_type, id_number) WHERE id_number IS NOT NULL AND status <> 'rejected' AND deleted_at IS NULL;
CREATE INDEX IF NOT EXISTS ix_billing_events_created_at ON billing_events (created_at);
CREATE INDEX IF NOT EXISTS ix_billing_events_gateway_ref ON billing_events (gateway_ref);
CREATE INDEX IF NOT EXISTS ix_billing_events_organization_id ON billing_events (organization_id);
CREATE INDEX IF NOT EXISTS ix_equipment_bookings_organization_id ON equipment_bookings (organization_id);
CREATE INDEX IF NOT EXISTS ix_equipment_maintenance_organization_id ON equipment_maintenance (organization_id);
CREATE INDEX IF NOT EXISTS ix_payments_organization_id ON payments (organization_id);
CREATE INDEX IF NOT EXISTS ix_payments_subscription_date ON payments (subscription_id, payment_date);
CREATE INDEX IF NOT EXISTS ix_suppliers_organization_id ON suppliers (organization_id);
CREATE INDEX IF NOT EXISTS ix_suppliers_vendor_id ON suppliers (vendor_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_suppliers_org_vendor ON suppliers (organization_id, vendor_id) WHERE vendor_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_tasks_organization_id ON tasks (organization_id);
CREATE INDEX IF NOT EXISTS ix_vendor_documents_vendor_id ON vendor_documents (vendor_id);
CREATE INDEX IF NOT EXISTS ix_vendor_events_vendor_id ON vendor_events (vendor_id);
CREATE INDEX IF NOT EXISTS ix_vendor_ratings_vendor_id ON vendor_ratings (vendor_id);
CREATE INDEX IF NOT EXISTS ix_vendor_subscriptions_vendor_id ON vendor_subscriptions (vendor_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_vendor_sub_one_live ON vendor_subscriptions (vendor_id) WHERE status IN ('active', 'pending', 'halted');
CREATE INDEX IF NOT EXISTS ix_vendor_users_vendor_id ON vendor_users (vendor_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_vendor_users_email ON vendor_users (lower(email));
CREATE INDEX IF NOT EXISTS ix_inventory_items_barcode ON inventory_items (barcode);
CREATE INDEX IF NOT EXISTS ix_inventory_items_name ON inventory_items (name);
CREATE INDEX IF NOT EXISTS ix_inventory_items_organization_id ON inventory_items (organization_id);
CREATE INDEX IF NOT EXISTS ix_lab_vendor_links_organization_id ON lab_vendor_links (organization_id);
CREATE INDEX IF NOT EXISTS ix_links_vendor_status ON lab_vendor_links (vendor_id, status);
CREATE UNIQUE INDEX IF NOT EXISTS uq_lab_vendor_open ON lab_vendor_links (organization_id, vendor_id) WHERE status IN ('requested', 'accepted');
CREATE INDEX IF NOT EXISTS ix_purchase_records_created_at ON purchase_records (created_at);
CREATE INDEX IF NOT EXISTS ix_purchase_records_organization_id ON purchase_records (organization_id);
CREATE INDEX IF NOT EXISTS ix_purchase_records_po_number ON purchase_records (po_number);
CREATE INDEX IF NOT EXISTS ix_purchase_records_status ON purchase_records (status);
CREATE INDEX IF NOT EXISTS ix_supplier_invitations_supplier_id ON supplier_invitations (supplier_id);
CREATE INDEX IF NOT EXISTS ix_task_activity_logs_organization_id ON task_activity_logs (organization_id);
CREATE INDEX IF NOT EXISTS ix_task_attachments_organization_id ON task_attachments (organization_id);
CREATE INDEX IF NOT EXISTS ix_task_checklist_items_organization_id ON task_checklist_items (organization_id);
CREATE INDEX IF NOT EXISTS ix_task_comments_organization_id ON task_comments (organization_id);
CREATE INDEX IF NOT EXISTS ix_task_custom_field_values_organization_id ON task_custom_field_values (organization_id);
CREATE INDEX IF NOT EXISTS ix_vendor_payments_vendor_id ON vendor_payments (vendor_id);
CREATE INDEX IF NOT EXISTS ix_bills_date ON bills (date);
CREATE INDEX IF NOT EXISTS ix_bills_organization_id ON bills (organization_id);
CREATE INDEX IF NOT EXISTS ix_bills_payment_status ON bills (payment_status);
CREATE INDEX IF NOT EXISTS ix_new_item_requests_date_requested ON new_item_requests (date_requested);
CREATE INDEX IF NOT EXISTS ix_new_item_requests_organization_id ON new_item_requests (organization_id);
CREATE INDEX IF NOT EXISTS ix_new_item_requests_status ON new_item_requests (status);
CREATE INDEX IF NOT EXISTS ix_stock_transactions_created_at ON stock_transactions (created_at);
CREATE INDEX IF NOT EXISTS ix_stock_transactions_organization_id ON stock_transactions (organization_id);
CREATE INDEX IF NOT EXISTS ix_supplier_delivery_updates_purchase_record_id ON supplier_delivery_updates (purchase_record_id);
CREATE INDEX IF NOT EXISTS ix_supplier_delivery_updates_supplier_id ON supplier_delivery_updates (supplier_id);
CREATE INDEX IF NOT EXISTS ix_supplier_invoices_organization_id ON supplier_invoices (organization_id);
CREATE INDEX IF NOT EXISTS ix_supplier_invoices_supplier_id ON supplier_invoices (supplier_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_suppliers_portal_user ON suppliers (portal_user_id) WHERE portal_user_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_plans_razorpay_plan_id ON plans (razorpay_plan_id) WHERE razorpay_plan_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_subscription_gateway_id ON subscription (subscription_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_payments_gateway_id ON payments (payment_id);
CREATE INDEX IF NOT EXISTS ix_inventory_items_org_expiry ON inventory_items (organization_id, expiry_date);
CREATE INDEX IF NOT EXISTS ix_new_item_requests_org_requester_status ON new_item_requests (organization_id, requester_id, status);
CREATE INDEX IF NOT EXISTS ix_bills_org_date ON bills (organization_id, date);
CREATE INDEX IF NOT EXISTS ix_stock_transactions_org_created ON stock_transactions (organization_id, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS uq_plans_code ON plans (code) WHERE code IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_subscription_status_paid_through ON subscription (status, paid_through);
CREATE INDEX IF NOT EXISTS ix_payments_status_date ON payments (status, payment_date);
CREATE INDEX IF NOT EXISTS ix_profiles_is_super_admin ON profiles (is_super_admin) WHERE is_super_admin;
CREATE INDEX IF NOT EXISTS ix_audit_logs_action_created ON audit_logs (action, created_at);
CREATE INDEX IF NOT EXISTS ix_audit_logs_user_created ON audit_logs (user_id, created_at);
CREATE INDEX IF NOT EXISTS ix_project_assignees_profile_id ON project_assignees (profile_id);
CREATE INDEX IF NOT EXISTS ix_task_columns_project_pos ON task_columns (project_id, position);
CREATE INDEX IF NOT EXISTS ix_tasks_project_col ON tasks (project_id, column_id);
CREATE INDEX IF NOT EXISTS ix_tasks_created_by ON tasks (created_by);
CREATE INDEX IF NOT EXISTS ix_task_assignees_profile_id ON task_assignees (profile_id);
CREATE INDEX IF NOT EXISTS ix_task_tags_project_id ON task_tags (project_id);
CREATE INDEX IF NOT EXISTS ix_task_comments_task_created ON task_comments (task_id, created_at);
CREATE INDEX IF NOT EXISTS ix_task_attachments_task_id ON task_attachments (task_id);
CREATE INDEX IF NOT EXISTS ix_task_checklist_items_task_pos ON task_checklist_items (task_id, position);
CREATE INDEX IF NOT EXISTS ix_task_activity_logs_task_created ON task_activity_logs (task_id, created_at);
CREATE INDEX IF NOT EXISTS ix_project_custom_fields_project_id ON project_custom_fields (project_id);
CREATE INDEX IF NOT EXISTS ix_task_custom_field_values_task_field ON task_custom_field_values (task_id, field_id);

-- ── Row Level Security (blocks the public REST API; the app is unaffected) ──
ALTER TABLE plans ENABLE ROW LEVEL SECURITY;
ALTER TABLE rate_limit_hits ENABLE ROW LEVEL SECURITY;
ALTER TABLE role_permissions ENABLE ROW LEVEL SECURITY;
ALTER TABLE vendor_categories ENABLE ROW LEVEL SECURITY;
ALTER TABLE vendor_invoice_counters ENABLE ROW LEVEL SECURITY;
ALTER TABLE organizations ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_logs ENABLE ROW LEVEL SECURITY;
ALTER TABLE categories ENABLE ROW LEVEL SECURITY;
ALTER TABLE locations ENABLE ROW LEVEL SECURITY;
ALTER TABLE profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE projects ENABLE ROW LEVEL SECURITY;
ALTER TABLE system_settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE equipment ENABLE ROW LEVEL SECURITY;
ALTER TABLE member_permissions ENABLE ROW LEVEL SECURITY;
ALTER TABLE memberships ENABLE ROW LEVEL SECURITY;
ALTER TABLE platform_settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE project_assignees ENABLE ROW LEVEL SECURITY;
ALTER TABLE project_custom_fields ENABLE ROW LEVEL SECURITY;
ALTER TABLE subscription ENABLE ROW LEVEL SECURITY;
ALTER TABLE task_columns ENABLE ROW LEVEL SECURITY;
ALTER TABLE task_tags ENABLE ROW LEVEL SECURITY;
ALTER TABLE vendor_accounts ENABLE ROW LEVEL SECURITY;
ALTER TABLE billing_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE equipment_bookings ENABLE ROW LEVEL SECURITY;
ALTER TABLE equipment_maintenance ENABLE ROW LEVEL SECURITY;
ALTER TABLE payments ENABLE ROW LEVEL SECURITY;
ALTER TABLE suppliers ENABLE ROW LEVEL SECURITY;
ALTER TABLE tasks ENABLE ROW LEVEL SECURITY;
ALTER TABLE vendor_category_map ENABLE ROW LEVEL SECURITY;
ALTER TABLE vendor_documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE vendor_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE vendor_ratings ENABLE ROW LEVEL SECURITY;
ALTER TABLE vendor_subscriptions ENABLE ROW LEVEL SECURITY;
ALTER TABLE vendor_users ENABLE ROW LEVEL SECURITY;
ALTER TABLE inventory_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE lab_vendor_links ENABLE ROW LEVEL SECURITY;
ALTER TABLE purchase_records ENABLE ROW LEVEL SECURITY;
ALTER TABLE supplier_invitations ENABLE ROW LEVEL SECURITY;
ALTER TABLE task_activity_logs ENABLE ROW LEVEL SECURITY;
ALTER TABLE task_assignees ENABLE ROW LEVEL SECURITY;
ALTER TABLE task_attachments ENABLE ROW LEVEL SECURITY;
ALTER TABLE task_checklist_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE task_comments ENABLE ROW LEVEL SECURITY;
ALTER TABLE task_custom_field_values ENABLE ROW LEVEL SECURITY;
ALTER TABLE task_tag_map ENABLE ROW LEVEL SECURITY;
ALTER TABLE vendor_payments ENABLE ROW LEVEL SECURITY;
ALTER TABLE bills ENABLE ROW LEVEL SECURITY;
ALTER TABLE new_item_requests ENABLE ROW LEVEL SECURITY;
ALTER TABLE purchase_order_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE stock_transactions ENABLE ROW LEVEL SECURITY;
ALTER TABLE supplier_delivery_updates ENABLE ROW LEVEL SECURITY;
ALTER TABLE supplier_invoices ENABLE ROW LEVEL SECURITY;
ALTER TABLE inventory_lots ENABLE ROW LEVEL SECURITY;
ALTER TABLE storage_units ENABLE ROW LEVEL SECURITY;
ALTER TABLE sample_racks ENABLE ROW LEVEL SECURITY;
ALTER TABLE sample_boxes ENABLE ROW LEVEL SECURITY;
ALTER TABLE samples ENABLE ROW LEVEL SECURITY;
ALTER TABLE sample_events ENABLE ROW LEVEL SECURITY;

COMMIT;
