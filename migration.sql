-- ============================================================
-- MIGRATION SCRIPT: LabMate (webtool) → Unified Schema
-- Run AFTER unified_schema.sql is applied on the new Supabase DB
-- Assumes old LabMate data is accessible via a linked server
-- or imported as a staging schema: "labmate"
-- ============================================================
-- USAGE:
--   1. Import LabMate's PostgreSQL dump into schema "labmate"
--      e.g. pg_restore --schema=labmate labmate_dump.sql
--   2. Apply unified_schema.sql (app schema first, then extensions)
--   3. Run this migration script
-- ============================================================

BEGIN;

-- ============================================================
-- STEP 1: Migrate organisations → organizations
-- ============================================================
-- We generate a stable UUID from the old serial ID using MD5
-- so FK references can be resolved consistently.

INSERT INTO organizations (id, name, logo_url, created_at)
SELECT
  uuid_generate_v5(uuid_ns_url(), 'labmate:org:' || id::text) AS id,
  name,
  logo,
  created_at
FROM labmate.organisation
ON CONFLICT (id) DO NOTHING;

-- Store slug and is_active in system_settings (handled in Step 9)

-- ============================================================
-- STEP 2: Migrate users → profiles + memberships
-- NOTE: Supabase auth.users must be pre-populated separately
--       using Supabase Admin API or auth import tool.
--       This script assumes auth.users already exist with emails.
-- ============================================================

-- Create profiles for users (auth UUID looked up by email)
INSERT INTO profiles (id, email, full_name, phone, avatar_url, department, designation, bio, created_at)
SELECT
  au.id,                         -- UUID from auth.users matched by email
  lmu.email,
  lmu.name,
  lmu.phone,
  lmu.profile_picture,
  lmu.department,
  lmu.designation,
  lmu.bio,
  lmu.created_at
FROM labmate."user" lmu
JOIN auth.users au ON au.email = lmu.email
ON CONFLICT (id) DO UPDATE SET
  full_name   = EXCLUDED.full_name,
  phone       = EXCLUDED.phone,
  avatar_url  = EXCLUDED.avatar_url,
  department  = EXCLUDED.department,
  designation = EXCLUDED.designation,
  bio         = EXCLUDED.bio;

-- Create memberships (map webtool roles to app roles)
INSERT INTO memberships (user_id, organization_id, role)
SELECT
  au.id AS user_id,
  uuid_generate_v5(uuid_ns_url(), 'labmate:org:' || lmu.org_id::text) AS organization_id,
  CASE lmu.role
    WHEN 'super_admin'      THEN 'admin'::user_role
    WHEN 'admin'            THEN 'admin'::user_role
    WHEN 'lab_manager'      THEN 'lab_manager'::user_role
    WHEN 'purchase_manager' THEN 'lab_manager'::user_role
    WHEN 'staff'            THEN 'technician'::user_role
    WHEN 'technician'       THEN 'technician'::user_role
    ELSE                         'viewer'::user_role
  END AS role,
  lmu.created_at AS joined_at
FROM labmate."user" lmu
JOIN auth.users au ON au.email = lmu.email
ON CONFLICT (user_id, organization_id) DO NOTHING;

-- ============================================================
-- STEP 3: Migrate vendors → suppliers
-- ============================================================

INSERT INTO suppliers (id, organization_id, name, contact_person, email, phone, address, gst_no, created_at)
SELECT
  uuid_generate_v5(uuid_ns_url(), 'labmate:vendor:' || id::text),
  uuid_generate_v5(uuid_ns_url(), 'labmate:org:' || org_id::text),
  name,
  contact_person,
  email,
  phone,
  address,
  gst_no,
  created_at
FROM labmate.vendor
ON CONFLICT (id) DO NOTHING;

-- ============================================================
-- STEP 4: Migrate categories → categories
-- ============================================================

INSERT INTO categories (id, organization_id, name, description, created_at)
SELECT
  uuid_generate_v5(uuid_ns_url(), 'labmate:cat:' || id::text),
  uuid_generate_v5(uuid_ns_url(), 'labmate:org:' || org_id::text),
  name,
  description,
  NOW()
FROM labmate.category
ON CONFLICT (id) DO NOTHING;

-- ============================================================
-- STEP 5: Migrate storage_locations → locations
-- Since webtool locations are flat (name only), we create them
-- as top-level locations with type='room' as a best-effort guess
-- ============================================================

INSERT INTO locations (id, organization_id, name, type, parent_id, created_at)
SELECT
  uuid_generate_v5(uuid_ns_url(), 'labmate:loc:' || id::text),
  uuid_generate_v5(uuid_ns_url(), 'labmate:org:' || org_id::text),
  name,
  'room',   -- default type; can be updated manually
  NULL,
  created_at
FROM labmate.storage_location
ON CONFLICT (id) DO NOTHING;

-- Also create locations for any free-text inventory.location values
-- that don't match an existing storage_location
INSERT INTO locations (id, organization_id, name, type)
SELECT DISTINCT
  uuid_generate_v5(uuid_ns_url(), 'labmate:freeloc:' || inv.org_id::text || ':' || inv.location),
  uuid_generate_v5(uuid_ns_url(), 'labmate:org:' || inv.org_id::text),
  inv.location,
  'room'
FROM labmate.inventory inv
WHERE inv.location IS NOT NULL
  AND NOT EXISTS (
    SELECT 1 FROM labmate.storage_location sl
    WHERE sl.org_id = inv.org_id AND sl.name = inv.location
  )
ON CONFLICT (id) DO NOTHING;

-- ============================================================
-- STEP 6: Migrate inventory → inventory_items
-- ============================================================

INSERT INTO inventory_items (
  id, organization_id, name, catalog_number, category_id, supplier_id,
  quantity, unit, min_stock_level, expiry_date, location_id,
  barcode, is_chemical, hazard_flags, storage_reqs, company, pack_size,
  attachment_urls, created_at, updated_at
)
SELECT
  uuid_generate_v5(uuid_ns_url(), 'labmate:inv:' || inv.id::text),
  uuid_generate_v5(uuid_ns_url(), 'labmate:org:' || inv.org_id::text),
  inv.item_name,
  inv.catalog_number,
  -- category_id (remap to new UUID)
  CASE WHEN inv.category_id IS NOT NULL
    THEN uuid_generate_v5(uuid_ns_url(), 'labmate:cat:' || inv.category_id::text)
    ELSE NULL
  END,
  -- supplier_id (remap to new UUID)
  CASE WHEN inv.vendor_id IS NOT NULL
    THEN uuid_generate_v5(uuid_ns_url(), 'labmate:vendor:' || inv.vendor_id::text)
    ELSE NULL
  END,
  inv.quantity_in_stock,
  'units',   -- webtool had no unit column; default to units
  inv.min_stock_alert,
  inv.expiry_date,
  -- location_id: match by name and org
  COALESCE(
    (SELECT uuid_generate_v5(uuid_ns_url(), 'labmate:loc:' || sl.id::text)
     FROM labmate.storage_location sl
     WHERE sl.org_id = inv.org_id AND sl.name = inv.location LIMIT 1),
    CASE WHEN inv.location IS NOT NULL
      THEN uuid_generate_v5(uuid_ns_url(), 'labmate:freeloc:' || inv.org_id::text || ':' || inv.location)
      ELSE NULL
    END
  ),
  inv.barcode,
  inv.is_chemical,
  inv.hazard_flags,
  inv.storage_reqs,
  inv.company,
  inv.pack_size,
  -- Convert msds_file_path to attachment_urls array
  CASE WHEN inv.msds_file_path IS NOT NULL
    THEN ARRAY[inv.msds_file_path]
    ELSE '{}'::TEXT[]
  END,
  inv.created_at,
  inv.updated_at
FROM labmate.inventory inv
ON CONFLICT (id) DO NOTHING;

-- ============================================================
-- STEP 7: Migrate stock_movements → stock_transactions
-- ============================================================

INSERT INTO stock_transactions (
  id, organization_id, inventory_item_id, type, quantity,
  reason, notes, performed_by, created_at
)
SELECT
  uuid_generate_v5(uuid_ns_url(), 'labmate:sm:' || sm.id::text),
  uuid_generate_v5(uuid_ns_url(), 'labmate:org:' || sm.org_id::text),
  uuid_generate_v5(uuid_ns_url(), 'labmate:inv:' || sm.item_id::text),
  -- Map change_type to stock_movement_type enum
  CASE sm.change_type
    WHEN 'add'    THEN 'inbound'::stock_movement_type
    WHEN 'remove' THEN 'outbound'::stock_movement_type
    ELSE               'adjustment'::stock_movement_type
  END,
  sm.quantity,
  sm.reason,
  -- Encode approval metadata in notes as JSON string
  json_build_object(
    'approved',        sm.approved,
    'approved_by_id',  sm.approved_by_id,
    'requested_by_id', sm.requested_by_id
  )::TEXT,
  -- performed_by: look up auth UUID by webtool user ID
  (SELECT au.id FROM labmate."user" lmu
   JOIN auth.users au ON au.email = lmu.email
   WHERE lmu.id = sm.user_id LIMIT 1),
  sm.date
FROM labmate.stock_movement sm
ON CONFLICT (id) DO NOTHING;

-- ============================================================
-- STEP 8: Migrate purchase_orders → purchase_records
--         and purchase_order_items → purchase_order_items
-- ============================================================

-- Purchase records (one per PO)
INSERT INTO purchase_records (
  id, organization_id, supplier_id,
  -- inventory_item_id: use first line item's item (webtool PO can be multi-item)
  inventory_item_id,
  quantity, unit, unit_price, total_price, currency,
  invoice_number, purchase_date, notes,
  po_number, status, subtotal, tax, shipping, round_off,
  quotation_number, received_date,
  created_at
)
SELECT
  uuid_generate_v5(uuid_ns_url(), 'labmate:po:' || po.id::text),
  uuid_generate_v5(uuid_ns_url(), 'labmate:org:' || po.org_id::text),
  uuid_generate_v5(uuid_ns_url(), 'labmate:vendor:' || po.vendor_id::text),
  -- For multi-item POs, use first item as the primary inventory_item_id
  (SELECT uuid_generate_v5(uuid_ns_url(), 'labmate:inv:' || poi.item_id::text)
   FROM labmate.purchase_order_item poi
   WHERE poi.po_id = po.id AND poi.item_id IS NOT NULL
   LIMIT 1),
  -- quantity: sum of line items
  (SELECT COALESCE(SUM(poi.quantity), 0)
   FROM labmate.purchase_order_item poi WHERE poi.po_id = po.id),
  'units',
  NULL,          -- no single unit_price for multi-item POs
  po.total,
  po.currency,
  NULL,          -- invoice_number comes from bills table
  po.date::DATE,
  po.notes,
  po.po_number,
  po.status,
  po.subtotal,
  po.tax,
  po.shipping,
  po.round_off,
  po.quotation_number,
  po.received_date,
  po.date
FROM labmate.purchase_order po
ON CONFLICT (id) DO NOTHING;

-- Purchase order line items
INSERT INTO purchase_order_items (
  id, purchase_record_id, inventory_item_id, item_name, quantity, unit_price, total_price, notes
)
SELECT
  uuid_generate_v5(uuid_ns_url(), 'labmate:poi:' || poi.id::text),
  uuid_generate_v5(uuid_ns_url(), 'labmate:po:' || poi.po_id::text),
  CASE WHEN poi.item_id IS NOT NULL
    THEN uuid_generate_v5(uuid_ns_url(), 'labmate:inv:' || poi.item_id::text)
    ELSE NULL
  END,
  poi.item_name,
  poi.quantity,
  poi.unit_price,
  poi.total_price,
  poi.notes
FROM labmate.purchase_order_item poi
ON CONFLICT (id) DO NOTHING;

-- Migrate bills
INSERT INTO bills (
  id, organization_id, purchase_record_id, supplier_id,
  date, bill_number, total_amount, tax, shipping,
  file_path, payment_status, payment_method, payment_date,
  notes, created_at
)
SELECT
  uuid_generate_v5(uuid_ns_url(), 'labmate:bill:' || b.id::text),
  uuid_generate_v5(uuid_ns_url(), 'labmate:org:' || b.org_id::text),
  CASE WHEN b.po_id IS NOT NULL
    THEN uuid_generate_v5(uuid_ns_url(), 'labmate:po:' || b.po_id::text)
    ELSE NULL
  END,
  uuid_generate_v5(uuid_ns_url(), 'labmate:vendor:' || b.vendor_id::text),
  b.date,
  b.bill_number,
  b.total_amount,
  b.tax,
  b.shipping,
  b.file_path,
  b.payment_status,
  b.payment_method,
  b.payment_date,
  b.notes,
  b.created_at
FROM labmate.bill b
ON CONFLICT (id) DO NOTHING;

-- ============================================================
-- STEP 9: Migrate system_settings → system_settings (new table)
-- ============================================================

INSERT INTO system_settings (
  organization_id,
  require_new_item_approval,
  notify_admins_on_new_request,
  notify_requesters_on_status_change,
  organization_slug,
  organization_logo,
  shipping_name, shipping_address, shipping_gst, shipping_phone, shipping_contact,
  same_as_shipping, billing_name, billing_address, billing_gst,
  terms_and_conditions, payment_terms, delivery_terms, quality_terms,
  created_at, updated_at
)
SELECT
  uuid_generate_v5(uuid_ns_url(), 'labmate:org:' || ss.org_id::text),
  ss.require_new_item_approval,
  ss.notify_admins_on_new_request,
  ss.notify_requesters_on_status_change,
  (SELECT slug FROM labmate.organisation WHERE id = ss.org_id),
  ss.organization_logo,
  ss.shipping_name, ss.shipping_address, ss.shipping_gst, ss.shipping_phone, ss.shipping_contact,
  ss.same_as_shipping, ss.billing_name, ss.billing_address, ss.billing_gst,
  ss.terms_and_conditions, ss.payment_terms, ss.delivery_terms, ss.quality_terms,
  ss.created_at, ss.updated_at
FROM labmate.system_settings ss
ON CONFLICT (organization_id) DO UPDATE SET
  organization_slug = EXCLUDED.organization_slug,
  updated_at        = NOW();

-- ============================================================
-- STEP 10: Migrate projects → projects
-- ============================================================

INSERT INTO projects (id, organization_id, name, description, created_at)
SELECT
  uuid_generate_v5(uuid_ns_url(), 'labmate:proj:' || id::text),
  uuid_generate_v5(uuid_ns_url(), 'labmate:org:' || org_id::text),
  name,
  description,
  created_at
FROM labmate.project
ON CONFLICT (id) DO NOTHING;

-- ============================================================
-- STEP 11: Migrate new_item_requests
-- ============================================================

INSERT INTO new_item_requests (
  id, organization_id, item_name, catalog_number, category_id, supplier_id,
  quantity, unit_price, urgency, reason, specifications,
  requester_id, status, approved_by, date_requested, date_approved, date_received,
  purchase_record_id, tax, project_id, company, po_status
)
SELECT
  uuid_generate_v5(uuid_ns_url(), 'labmate:nir:' || nir.id::text),
  uuid_generate_v5(uuid_ns_url(), 'labmate:org:' || nir.org_id::text),
  nir.item_name, nir.catalog_number,
  CASE WHEN nir.category_id IS NOT NULL THEN uuid_generate_v5(uuid_ns_url(), 'labmate:cat:' || nir.category_id::text) ELSE NULL END,
  CASE WHEN nir.vendor_id   IS NOT NULL THEN uuid_generate_v5(uuid_ns_url(), 'labmate:vendor:' || nir.vendor_id::text) ELSE NULL END,
  nir.quantity, nir.unit_price, nir.urgency, nir.reason, nir.specifications,
  (SELECT au.id FROM labmate."user" lmu JOIN auth.users au ON au.email = lmu.email WHERE lmu.id = nir.requester_id LIMIT 1),
  nir.status,
  (SELECT au.id FROM labmate."user" lmu JOIN auth.users au ON au.email = lmu.email WHERE lmu.id = nir.approved_by_id LIMIT 1),
  nir.date_requested, nir.date_approved, nir.date_received,
  CASE WHEN nir.purchase_order_id IS NOT NULL THEN uuid_generate_v5(uuid_ns_url(), 'labmate:po:' || nir.purchase_order_id::text) ELSE NULL END,
  nir.tax,
  CASE WHEN nir.project_id IS NOT NULL THEN uuid_generate_v5(uuid_ns_url(), 'labmate:proj:' || nir.project_id::text) ELSE NULL END,
  nir.company, nir.po_status
FROM labmate.new_item_request nir
ON CONFLICT (id) DO NOTHING;

-- ============================================================
-- STEP 12: Migrate equipment, maintenance, bookings
-- ============================================================

INSERT INTO equipment (id, organization_id, name, serial_num, location_text, is_active, last_maint, next_maint, created_at)
SELECT
  uuid_generate_v5(uuid_ns_url(), 'labmate:equip:' || id::text),
  uuid_generate_v5(uuid_ns_url(), 'labmate:org:' || org_id::text),
  name, serial_num, location, is_active, last_maint, next_maint, created_at
FROM labmate.equipment
ON CONFLICT (id) DO NOTHING;

INSERT INTO equipment_maintenance (id, organization_id, equipment_id, date_performed, performed_by, notes, cost)
SELECT
  uuid_generate_v5(uuid_ns_url(), 'labmate:em:' || id::text),
  uuid_generate_v5(uuid_ns_url(), 'labmate:org:' || org_id::text),
  uuid_generate_v5(uuid_ns_url(), 'labmate:equip:' || equipment_id::text),
  date_performed, performed_by, notes, cost
FROM labmate.equipment_maintenance
ON CONFLICT (id) DO NOTHING;

INSERT INTO equipment_bookings (id, organization_id, equipment_id, user_id, start_time, end_time, purpose, status)
SELECT
  uuid_generate_v5(uuid_ns_url(), 'labmate:eb:' || eb.id::text),
  uuid_generate_v5(uuid_ns_url(), 'labmate:org:' || eb.org_id::text),
  uuid_generate_v5(uuid_ns_url(), 'labmate:equip:' || eb.equipment_id::text),
  (SELECT au.id FROM labmate."user" lmu JOIN auth.users au ON au.email = lmu.email WHERE lmu.id = eb.user_id LIMIT 1),
  eb.start_time, eb.end_time, eb.purpose, eb.status
FROM labmate.equipment_booking eb
ON CONFLICT (id) DO NOTHING;

-- ============================================================
-- STEP 13: Migrate audit_log → audit_logs
-- ============================================================

INSERT INTO audit_logs (id, organization_id, user_id, action, table_name, record_id, new_data, created_at)
SELECT
  uuid_generate_v5(uuid_ns_url(), 'labmate:al:' || al.id::text),
  uuid_generate_v5(uuid_ns_url(), 'labmate:org:' || al.org_id::text),
  (SELECT au.id FROM labmate."user" lmu JOIN auth.users au ON au.email = lmu.email WHERE lmu.id = al.user_id LIMIT 1),
  al.action,
  COALESCE(al.target_type, 'unknown'),
  CASE WHEN al.target_id ~ '^\d+$' THEN NULL ELSE NULL END,  -- old IDs were int, can't cast to UUID directly
  json_build_object('details', al.details, 'ip_address', al.ip_address, 'target_id', al.target_id)::JSONB,
  al.timestamp
FROM labmate.audit_log al
ON CONFLICT (id) DO NOTHING;

COMMIT;

-- ============================================================
-- POST-MIGRATION VERIFICATION QUERIES
-- Run these to confirm row counts match expectations
-- ============================================================

/*
SELECT 'organizations'    AS tbl, COUNT(*) FROM organizations;
SELECT 'profiles'         AS tbl, COUNT(*) FROM profiles;
SELECT 'memberships'      AS tbl, COUNT(*) FROM memberships;
SELECT 'suppliers'        AS tbl, COUNT(*) FROM suppliers;
SELECT 'categories'       AS tbl, COUNT(*) FROM categories;
SELECT 'locations'        AS tbl, COUNT(*) FROM locations;
SELECT 'inventory_items'  AS tbl, COUNT(*) FROM inventory_items;
SELECT 'stock_transactions' AS tbl, COUNT(*) FROM stock_transactions;
SELECT 'purchase_records' AS tbl, COUNT(*) FROM purchase_records;
SELECT 'purchase_order_items' AS tbl, COUNT(*) FROM purchase_order_items;
SELECT 'bills'            AS tbl, COUNT(*) FROM bills;
SELECT 'projects'         AS tbl, COUNT(*) FROM projects;
SELECT 'new_item_requests' AS tbl, COUNT(*) FROM new_item_requests;
SELECT 'equipment'        AS tbl, COUNT(*) FROM equipment;
SELECT 'system_settings'  AS tbl, COUNT(*) FROM system_settings;
*/
