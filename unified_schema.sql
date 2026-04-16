-- ============================================================
-- UNIFIED SCHEMA — LabU + LabMate
-- Base: app_schema.sql (DO NOT MODIFY)
-- Extensions: webtool-specific tables added below
-- Compatible with Supabase (PostgreSQL)
-- ============================================================

-- ============================================================
-- PART 1: APP SCHEMA (UNCHANGED)
-- The entire app_schema.sql is preserved as-is.
-- Copy app_schema.sql here verbatim in production.
-- ============================================================

-- [INSERT app_schema.sql CONTENT HERE — DO NOT MODIFY]

-- ============================================================
-- PART 2: EXTEND USER_ROLE ENUM for webtool roles
-- Must run BEFORE webtool tables are created
-- ============================================================

-- Extend the app's user_role ENUM to support webtool-specific roles
DO $$ BEGIN
  ALTER TYPE user_role ADD VALUE IF NOT EXISTS 'super_admin';
  ALTER TYPE user_role ADD VALUE IF NOT EXISTS 'purchase_manager';
  ALTER TYPE user_role ADD VALUE IF NOT EXISTS 'staff';
EXCEPTION WHEN others THEN NULL;
END $$;

-- ============================================================
-- PART 3: EXTEND APP TABLES with webtool-needed columns
-- These ALTER TABLE statements add webtool columns without
-- breaking the Android app (new columns are nullable/defaulted)
-- ============================================================

-- Extend organizations with webtool fields
ALTER TABLE organizations
  ADD COLUMN IF NOT EXISTS slug          TEXT UNIQUE,
  ADD COLUMN IF NOT EXISTS is_active     BOOLEAN NOT NULL DEFAULT TRUE;

-- Extend profiles with webtool fields
ALTER TABLE profiles
  ADD COLUMN IF NOT EXISTS department    TEXT,
  ADD COLUMN IF NOT EXISTS designation   TEXT,
  ADD COLUMN IF NOT EXISTS bio           TEXT,
  ADD COLUMN IF NOT EXISTS org_id        UUID REFERENCES organizations(id) ON DELETE SET NULL;
-- Note: primary org membership still lives in the memberships table.
-- org_id here is a convenience denormalization for the webtool session context.

-- Extend suppliers with GST (webtool-specific)
ALTER TABLE suppliers
  ADD COLUMN IF NOT EXISTS gst_no        TEXT;

-- Extend categories with description (webtool uses it; app uses color/icon)
ALTER TABLE categories
  ADD COLUMN IF NOT EXISTS description   TEXT;

-- Extend locations with webtool convenience fields
ALTER TABLE locations
  ADD COLUMN IF NOT EXISTS is_active     BOOLEAN NOT NULL DEFAULT TRUE;

-- Extend inventory_items with webtool-specific chemical/safety fields
ALTER TABLE inventory_items
  ADD COLUMN IF NOT EXISTS catalog_number  TEXT,
  ADD COLUMN IF NOT EXISTS pack_size       TEXT,
  ADD COLUMN IF NOT EXISTS is_chemical     BOOLEAN NOT NULL DEFAULT FALSE,
  ADD COLUMN IF NOT EXISTS hazard_flags    TEXT,
  ADD COLUMN IF NOT EXISTS storage_reqs    TEXT,
  ADD COLUMN IF NOT EXISTS company         TEXT;
-- msds files go into attachment_urls (already TEXT[])
-- unit_price goes into purchase_records (already there)

-- Extend purchase_records with full PO lifecycle fields
ALTER TABLE purchase_records
  ADD COLUMN IF NOT EXISTS po_number       TEXT,
  ADD COLUMN IF NOT EXISTS project_id      UUID REFERENCES projects(id) ON DELETE SET NULL,
  ADD COLUMN IF NOT EXISTS status          TEXT NOT NULL DEFAULT 'received'
                                           CHECK (status IN ('draft','submitted','approved','received','cancelled')),
  ADD COLUMN IF NOT EXISTS subtotal        NUMERIC NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS tax             NUMERIC NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS shipping        NUMERIC NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS round_off       NUMERIC NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS quotation_number TEXT,
  ADD COLUMN IF NOT EXISTS received_date   TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS received_by     UUID REFERENCES auth.users(id) ON DELETE SET NULL,
  ADD COLUMN IF NOT EXISTS approved_by     UUID REFERENCES auth.users(id) ON DELETE SET NULL;

-- ============================================================
-- PART 4: WEBTOOL-ONLY TABLES (new, reference app tables)
-- These tables have no equivalent in the app schema.
-- They use UUID PKs and reference app tables properly.
-- ============================================================

-- ── projects ─────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS projects (
  id              UUID        PRIMARY KEY DEFAULT uuid_generate_v4(),
  organization_id UUID        NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  name            TEXT        NOT NULL,
  description     TEXT,
  created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_projects_org ON projects(organization_id);

-- ── purchase_order_items ──────────────────────────────────────
-- Line items for a purchase_record (PO)
CREATE TABLE IF NOT EXISTS purchase_order_items (
  id                UUID        PRIMARY KEY DEFAULT uuid_generate_v4(),
  purchase_record_id UUID       NOT NULL REFERENCES purchase_records(id) ON DELETE CASCADE,
  inventory_item_id UUID        REFERENCES inventory_items(id) ON DELETE SET NULL,
  item_name         TEXT,        -- snapshot in case item is later deleted
  quantity          NUMERIC     NOT NULL,
  unit_price        NUMERIC     NOT NULL,
  total_price       NUMERIC     NOT NULL,
  notes             TEXT
);
CREATE INDEX IF NOT EXISTS idx_poi_purchase_record ON purchase_order_items(purchase_record_id);
CREATE INDEX IF NOT EXISTS idx_poi_inventory_item  ON purchase_order_items(inventory_item_id);

-- ── bills ────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS bills (
  id                UUID        PRIMARY KEY DEFAULT uuid_generate_v4(),
  organization_id   UUID        NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  purchase_record_id UUID       REFERENCES purchase_records(id) ON DELETE SET NULL,
  supplier_id       UUID        NOT NULL REFERENCES suppliers(id) ON DELETE RESTRICT,
  date              DATE        NOT NULL,
  bill_number       TEXT,
  total_amount      NUMERIC     NOT NULL,
  tax               NUMERIC     NOT NULL DEFAULT 0,
  shipping          NUMERIC     NOT NULL DEFAULT 0,
  file_path         TEXT,
  payment_status    TEXT        NOT NULL DEFAULT 'pending'
                                CHECK (payment_status IN ('pending','paid','partial')),
  payment_method    TEXT,
  payment_date      DATE,
  notes             TEXT,
  created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_bills_org            ON bills(organization_id);
CREATE INDEX IF NOT EXISTS idx_bills_supplier       ON bills(supplier_id);
CREATE INDEX IF NOT EXISTS idx_bills_payment_status ON bills(payment_status);

-- ── new_item_requests ─────────────────────────────────────────
CREATE TABLE IF NOT EXISTS new_item_requests (
  id                UUID        PRIMARY KEY DEFAULT uuid_generate_v4(),
  organization_id   UUID        NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  item_name         TEXT        NOT NULL,
  catalog_number    TEXT,
  category_id       UUID        REFERENCES categories(id) ON DELETE SET NULL,
  supplier_id       UUID        REFERENCES suppliers(id) ON DELETE SET NULL,
  quantity          NUMERIC     NOT NULL,
  unit_price        NUMERIC,
  urgency           TEXT        NOT NULL DEFAULT 'normal'
                                CHECK (urgency IN ('low','normal','high','critical')),
  reason            TEXT,
  specifications    TEXT,
  requester_id      UUID        REFERENCES auth.users(id) ON DELETE SET NULL,
  status            TEXT        NOT NULL DEFAULT 'new'
                                CHECK (status IN ('new','approved','ordered','received','denied')),
  approved_by       UUID        REFERENCES auth.users(id) ON DELETE SET NULL,
  date_requested    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  date_approved     TIMESTAMPTZ,
  date_received     TIMESTAMPTZ,
  purchase_record_id UUID       REFERENCES purchase_records(id) ON DELETE SET NULL,
  tax               NUMERIC     NOT NULL DEFAULT 0,
  project_id        UUID        REFERENCES projects(id) ON DELETE SET NULL,
  company           TEXT,
  po_status         TEXT
);
CREATE INDEX IF NOT EXISTS idx_nir_org    ON new_item_requests(organization_id);
CREATE INDEX IF NOT EXISTS idx_nir_status ON new_item_requests(status);

-- ── equipment ────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS equipment (
  id              UUID        PRIMARY KEY DEFAULT uuid_generate_v4(),
  organization_id UUID        NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  name            TEXT        NOT NULL,
  serial_num      TEXT,
  location_id     UUID        REFERENCES locations(id) ON DELETE SET NULL,
  location_text   TEXT,        -- fallback if no structured location
  is_active       BOOLEAN     NOT NULL DEFAULT TRUE,
  last_maint      DATE,
  next_maint      DATE,
  created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_equipment_org ON equipment(organization_id);

-- ── equipment_maintenance ─────────────────────────────────────
CREATE TABLE IF NOT EXISTS equipment_maintenance (
  id             UUID        PRIMARY KEY DEFAULT uuid_generate_v4(),
  organization_id UUID       NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  equipment_id   UUID        NOT NULL REFERENCES equipment(id) ON DELETE CASCADE,
  date_performed DATE        NOT NULL,
  performed_by   TEXT,
  notes          TEXT,
  cost           NUMERIC     NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_equip_maint_org ON equipment_maintenance(organization_id);

-- ── equipment_bookings ────────────────────────────────────────
CREATE TABLE IF NOT EXISTS equipment_bookings (
  id           UUID        PRIMARY KEY DEFAULT uuid_generate_v4(),
  organization_id UUID     NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
  equipment_id UUID        NOT NULL REFERENCES equipment(id) ON DELETE CASCADE,
  user_id      UUID        NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  start_time   TIMESTAMPTZ NOT NULL,
  end_time     TIMESTAMPTZ NOT NULL,
  purpose      TEXT,
  status       TEXT        NOT NULL DEFAULT 'active'
               CHECK (status IN ('active','cancelled','completed'))
);
CREATE INDEX IF NOT EXISTS idx_equip_booking_org ON equipment_bookings(organization_id);

-- ── role_permissions ──────────────────────────────────────────
-- Complements Supabase RLS for webtool's granular permission model
CREATE TABLE IF NOT EXISTS role_permissions (
  id         UUID        PRIMARY KEY DEFAULT uuid_generate_v4(),
  role       TEXT        NOT NULL,
  permission TEXT        NOT NULL,
  granted_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  granted_by UUID        REFERENCES auth.users(id) ON DELETE SET NULL,
  CONSTRAINT uq_role_permission UNIQUE (role, permission)
);
CREATE INDEX IF NOT EXISTS idx_role_perm_role ON role_permissions(role);

-- ── system_settings (webtool org settings) ───────────────────
-- More structured than the app's JSONB settings table.
-- Coexists with the app's `settings` table.
CREATE TABLE IF NOT EXISTS system_settings (
  id                                 UUID        PRIMARY KEY DEFAULT uuid_generate_v4(),
  organization_id                    UUID        NOT NULL UNIQUE REFERENCES organizations(id) ON DELETE CASCADE,
  require_new_item_approval          BOOLEAN     NOT NULL DEFAULT TRUE,
  notify_admins_on_new_request       BOOLEAN     NOT NULL DEFAULT TRUE,
  notify_requesters_on_status_change BOOLEAN     NOT NULL DEFAULT TRUE,
  organization_slug                  TEXT,
  organization_logo                  TEXT,
  shipping_name                      TEXT,
  shipping_address                   TEXT,
  shipping_gst                       TEXT,
  shipping_phone                     TEXT,
  shipping_contact                   TEXT,
  same_as_shipping                   BOOLEAN     NOT NULL DEFAULT TRUE,
  billing_name                       TEXT,
  billing_address                    TEXT,
  billing_gst                        TEXT,
  terms_and_conditions               TEXT,
  payment_terms                      TEXT DEFAULT '50% advance and 50% upon delivery',
  delivery_terms                     TEXT DEFAULT 'The vendor is responsible for ensuring timely delivery',
  quality_terms                      TEXT DEFAULT 'Products must meet acceptable quality standards',
  created_at                         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at                         TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE OR REPLACE TRIGGER trg_system_settings_updated_at
  BEFORE UPDATE ON system_settings
  FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- ============================================================
-- PART 5: RLS FOR NEW WEBTOOL TABLES
-- ============================================================

ALTER TABLE projects             ENABLE ROW LEVEL SECURITY;
ALTER TABLE purchase_order_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE bills                ENABLE ROW LEVEL SECURITY;
ALTER TABLE new_item_requests    ENABLE ROW LEVEL SECURITY;
ALTER TABLE equipment            ENABLE ROW LEVEL SECURITY;
ALTER TABLE equipment_maintenance ENABLE ROW LEVEL SECURITY;
ALTER TABLE equipment_bookings   ENABLE ROW LEVEL SECURITY;
ALTER TABLE system_settings      ENABLE ROW LEVEL SECURITY;
ALTER TABLE role_permissions     ENABLE ROW LEVEL SECURITY;

-- Projects
CREATE POLICY "projects_select" ON projects FOR SELECT USING (is_org_member(organization_id));
CREATE POLICY "projects_manage" ON projects FOR ALL   USING (can_edit_org(organization_id));

-- Purchase order items (visible to org members; managed by editors)
CREATE POLICY "poi_select" ON purchase_order_items FOR SELECT USING (
  EXISTS (SELECT 1 FROM purchase_records pr WHERE pr.id = purchase_record_id AND is_org_member(pr.organization_id))
);
CREATE POLICY "poi_manage" ON purchase_order_items FOR ALL USING (
  EXISTS (SELECT 1 FROM purchase_records pr WHERE pr.id = purchase_record_id AND can_edit_org(pr.organization_id))
);

-- Bills
CREATE POLICY "bills_select" ON bills FOR SELECT USING (is_org_member(organization_id));
CREATE POLICY "bills_manage" ON bills FOR ALL   USING (can_manage_org(organization_id));

-- New item requests
CREATE POLICY "nir_select" ON new_item_requests FOR SELECT USING (is_org_member(organization_id));
CREATE POLICY "nir_insert" ON new_item_requests FOR INSERT WITH CHECK (is_org_member(organization_id));
CREATE POLICY "nir_manage" ON new_item_requests FOR ALL   USING (can_edit_org(organization_id));

-- Equipment
CREATE POLICY "equipment_select" ON equipment FOR SELECT USING (is_org_member(organization_id));
CREATE POLICY "equipment_manage" ON equipment FOR ALL   USING (can_edit_org(organization_id));

CREATE POLICY "equip_maint_select" ON equipment_maintenance FOR SELECT USING (is_org_member(organization_id));
CREATE POLICY "equip_maint_manage" ON equipment_maintenance FOR ALL   USING (can_edit_org(organization_id));

CREATE POLICY "equip_booking_select" ON equipment_bookings FOR SELECT USING (is_org_member(organization_id));
CREATE POLICY "equip_booking_manage" ON equipment_bookings FOR ALL   USING (is_org_member(organization_id));

-- System settings
CREATE POLICY "sys_settings_select" ON system_settings FOR SELECT USING (is_org_member(organization_id));
CREATE POLICY "sys_settings_manage" ON system_settings FOR ALL   USING (can_manage_org(organization_id));

-- Role permissions (admin only)
CREATE POLICY "role_perm_manage" ON role_permissions FOR ALL
  USING (EXISTS (SELECT 1 FROM memberships WHERE user_id = auth.uid() AND role = 'admin'));
