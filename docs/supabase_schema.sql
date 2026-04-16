-- ============================================================
-- LABMATE – Supabase / PostgreSQL Schema
-- Generated from app/models/__init__.py
-- Run this in the Supabase SQL Editor
-- ============================================================

-- Enable UUID extension (optional, not used here but handy)
-- create extension if not exists "uuid-ossp";

-- ── organisation ─────────────────────────────────────────────
create table organisation (
  id         serial primary key,
  name       varchar(150) not null,
  slug       varchar(60)  not null unique,
  logo       varchar(255),
  is_active  boolean      not null default true,
  created_at timestamptz  not null default now()
);
create index idx_organisation_slug on organisation (slug);

-- ── user ─────────────────────────────────────────────────────
-- Roles: super_admin | admin | lab_manager | purchase_manager | staff | viewer
create table "user" (
  id              serial primary key,
  org_id          integer      not null references organisation (id),
  name            varchar(100) not null,
  email           varchar(100) not null unique,
  password_hash   varchar(200) not null,
  role            varchar(20)  not null default 'viewer',
  profile_picture varchar(255),
  phone           varchar(30),
  department      varchar(100),
  designation     varchar(100),
  bio             text,
  created_at      timestamptz  not null default now()
);
create index idx_user_org_id on "user" (org_id);
create index idx_user_email  on "user" (email);

-- ── vendor ───────────────────────────────────────────────────
create table vendor (
  id             serial primary key,
  org_id         integer      not null references organisation (id),
  name           varchar(100) not null,
  contact_person varchar(100),
  email          varchar(100),
  phone          varchar(20),
  address        text,
  gst_no         varchar(30),
  created_at     timestamptz  not null default now()
);
create index idx_vendor_org_id on vendor (org_id);

-- ── category ─────────────────────────────────────────────────
create table category (
  id          serial primary key,
  org_id      integer     not null references organisation (id),
  name        varchar(50) not null,
  description text
);
create index idx_category_org_id on category (org_id);

-- ── project ──────────────────────────────────────────────────
create table project (
  id          serial primary key,
  org_id      integer      not null references organisation (id),
  name        varchar(100) not null,
  description text,
  created_at  timestamptz  not null default now()
);
create index idx_project_org_id on project (org_id);

-- ── storage_location ─────────────────────────────────────────
create table storage_location (
  id         serial primary key,
  org_id     integer      not null references organisation (id),
  name       varchar(100) not null,
  created_at timestamptz  not null default now()
);
create index idx_storage_location_org_id on storage_location (org_id);

-- ── inventory ────────────────────────────────────────────────
create table inventory (
  id                serial primary key,
  org_id            integer      not null references organisation (id),
  item_name         varchar(100) not null,
  catalog_number    varchar(50),
  category_id       integer      references category (id),
  vendor_id         integer      references vendor (id),
  quantity_in_stock double precision not null default 0,
  pack_size         varchar(50),
  location          varchar(100),
  unit_price        double precision,
  expiry_date       date,
  min_stock_alert   double precision not null default 5,
  company           varchar(100),
  barcode           varchar(100),
  is_chemical       boolean          not null default false,
  hazard_flags      varchar(255),
  storage_reqs      varchar(255),
  msds_file_path    varchar(255),
  created_at        timestamptz      not null default now(),
  updated_at        timestamptz      not null default now()
);
create index idx_inventory_org_id   on inventory (org_id);
create index idx_inventory_item_name on inventory (item_name);
create index idx_inventory_barcode  on inventory (barcode);

-- ── stock_movement ───────────────────────────────────────────
-- change_type: 'add' | 'remove'
create table stock_movement (
  id              serial primary key,
  org_id          integer          not null references organisation (id),
  item_id         integer          not null references inventory (id),
  change_type     varchar(10)      not null,
  quantity        double precision not null,
  user_id         integer          not null references "user" (id),
  requested_by_id integer          references "user" (id),
  date            timestamptz      not null default now(),
  reason          text,
  approved        boolean          not null default false,
  approved_by_id  integer          references "user" (id)
);
create index idx_stock_movement_org_id on stock_movement (org_id);
create index idx_stock_movement_date   on stock_movement (date);

-- ── purchase_order ───────────────────────────────────────────
-- status: draft | submitted | approved | received | cancelled
create table purchase_order (
  id               serial primary key,
  org_id           integer          not null references organisation (id),
  po_number        varchar(20)      not null,
  vendor_id        integer          not null references vendor (id),
  project_id       integer          references project (id),
  project_name     varchar(100),
  company          varchar(100),
  date             timestamptz      not null default now(),
  approved_by_id   integer          references "user" (id),
  items_json       text,
  subtotal         double precision not null default 0,
  tax              double precision not null default 0,
  shipping         double precision not null default 0,
  total            double precision not null default 0,
  round_off        double precision not null default 0,
  currency         varchar(3)       not null default 'INR',
  status           varchar(20)      not null default 'draft',
  notes            text,
  received_date    timestamptz,
  received_by_id   integer          references "user" (id),
  catalog_number   varchar(50),
  quotation_number varchar(100)
);
create index idx_purchase_order_org_id    on purchase_order (org_id);
create index idx_purchase_order_po_number on purchase_order (po_number);
create index idx_purchase_order_status    on purchase_order (status);
create index idx_purchase_order_date      on purchase_order (date);

-- ── purchase_order_item ──────────────────────────────────────
create table purchase_order_item (
  id          serial primary key,
  po_id       integer          not null references purchase_order (id) on delete cascade,
  item_id     integer          references inventory (id),
  item_name   varchar(100),
  quantity    double precision not null,
  unit_price  double precision not null,
  total_price double precision not null,
  notes       text
);

-- ── new_item_request ─────────────────────────────────────────
-- status:  new | approved | ordered | received | denied
-- urgency: low | normal | high | critical
-- po_status: draft | submitted
create table new_item_request (
  id                serial primary key,
  org_id            integer          not null references organisation (id),
  item_name         varchar(100)     not null,
  catalog_number    varchar(50),
  category_id       integer          references category (id),
  vendor_id         integer          references vendor (id),
  quantity          double precision not null,
  unit_price        double precision,
  urgency           varchar(20)      not null default 'normal',
  reason            text,
  specifications    text,
  requester_id      integer          references "user" (id),
  status            varchar(20)      not null default 'new',
  approved_by_id    integer          references "user" (id),
  date_requested    timestamptz      not null default now(),
  date_approved     timestamptz,
  date_received     timestamptz,
  purchase_order_id integer          references purchase_order (id),
  tax               double precision not null default 0,
  project_id        integer          references project (id),
  company           varchar(100),
  po_status         varchar(20)
);
create index idx_new_item_request_org_id         on new_item_request (org_id);
create index idx_new_item_request_status         on new_item_request (status);
create index idx_new_item_request_date_requested on new_item_request (date_requested);

-- ── bill ─────────────────────────────────────────────────────
-- payment_status: pending | paid | partial
create table bill (
  id             serial primary key,
  org_id         integer          not null references organisation (id),
  po_id          integer          references purchase_order (id),
  vendor_id      integer          not null references vendor (id),
  date           date             not null,
  bill_number    varchar(50),
  total_amount   double precision not null,
  tax            double precision not null default 0,
  shipping       double precision not null default 0,
  file_path      varchar(255),
  payment_status varchar(20)      not null default 'pending',
  payment_method varchar(50),
  payment_date   date,
  notes          text,
  created_at     timestamptz      not null default now()
);
create index idx_bill_org_id         on bill (org_id);
create index idx_bill_date           on bill (date);
create index idx_bill_payment_status on bill (payment_status);

-- ── system_settings (one row per org) ────────────────────────
create table system_settings (
  id                                 serial primary key,
  org_id                             integer      not null unique references organisation (id),
  require_new_item_approval          boolean      not null default true,
  notify_admins_on_new_request       boolean      not null default true,
  notify_requesters_on_status_change boolean      not null default true,
  organization_name                  varchar(100) not null default 'Lab Inventory System',
  organization_logo                  varchar(255),
  shipping_name                      varchar(100),
  shipping_address                   text,
  shipping_gst                       varchar(20),
  shipping_phone                     varchar(20),
  shipping_contact                   varchar(100),
  same_as_shipping                   boolean      not null default true,
  billing_name                       varchar(100),
  billing_address                    text,
  billing_gst                        varchar(20),
  terms_and_conditions               text,
  payment_terms  varchar(200) default '50% advance and 50% upon delivery',
  delivery_terms varchar(200) default 'The vendor is responsible for ensuring timely delivery',
  quality_terms  varchar(200) default 'Products must meet acceptable quality standards',
  created_at     timestamptz  not null default now(),
  updated_at     timestamptz  not null default now()
);

-- ── equipment ────────────────────────────────────────────────
create table equipment (
  id         serial primary key,
  org_id     integer      not null references organisation (id),
  name       varchar(150) not null,
  serial_num varchar(100),
  location   varchar(100),
  is_active  boolean      not null default true,
  last_maint date,
  next_maint date,
  created_at timestamptz  not null default now()
);
create index idx_equipment_org_id on equipment (org_id);

-- ── equipment_maintenance ────────────────────────────────────
create table equipment_maintenance (
  id             serial primary key,
  org_id         integer          not null references organisation (id),
  equipment_id   integer          not null references equipment (id) on delete cascade,
  date_performed date             not null,
  performed_by   varchar(150),
  notes          text,
  cost           double precision not null default 0
);
create index idx_equipment_maintenance_org_id on equipment_maintenance (org_id);

-- ── equipment_booking ────────────────────────────────────────
-- status: active | cancelled | completed
create table equipment_booking (
  id           serial primary key,
  org_id       integer     not null references organisation (id),
  equipment_id integer     not null references equipment (id) on delete cascade,
  user_id      integer     not null references "user" (id),
  start_time   timestamptz not null,
  end_time     timestamptz not null,
  purpose      text,
  status       varchar(20) not null default 'active'
);
create index idx_equipment_booking_org_id on equipment_booking (org_id);

-- ── role_permission ──────────────────────────────────────────
create table role_permission (
  id         serial primary key,
  role       varchar(30)  not null,
  permission varchar(100) not null,
  granted_at timestamptz  not null default now(),
  granted_by integer      references "user" (id),
  constraint uq_role_permission unique (role, permission)
);
create index idx_role_permission_role       on role_permission (role);
create index idx_role_permission_permission on role_permission (permission);

-- ── audit_log ────────────────────────────────────────────────
create table audit_log (
  id          serial primary key,
  org_id      integer     not null references organisation (id),
  user_id     integer     references "user" (id),
  action      varchar(100) not null,
  target_type varchar(50),
  target_id   varchar(50),
  details     text,
  ip_address  varchar(50),
  timestamp   timestamptz not null default now()
);
create index idx_audit_log_org_id    on audit_log (org_id);
create index idx_audit_log_timestamp on audit_log (timestamp);

-- ── updated_at trigger (mirrors SQLAlchemy onupdate) ─────────
create or replace function set_updated_at()
returns trigger language plpgsql as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

create trigger trg_inventory_updated_at
  before update on inventory
  for each row execute function set_updated_at();

create trigger trg_system_settings_updated_at
  before update on system_settings
  for each row execute function set_updated_at();
