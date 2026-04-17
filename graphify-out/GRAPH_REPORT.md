# Graph Report - .  (2026-04-18)

## Corpus Check
- 58 files · ~73,515 words
- Verdict: corpus is large enough that graph structure adds value.

## Summary
- 508 nodes · 860 edges · 45 communities detected
- Extraction: 71% EXTRACTED · 29% INFERRED · 0% AMBIGUOUS · INFERRED: 252 edges (avg confidence: 0.71)
- Token cost: 0 input · 0 output

## Community Hubs (Navigation)
- [[_COMMUNITY_Database Models & RBAC|Database Models & RBAC]]
- [[_COMMUNITY_Requests & Notifications|Requests & Notifications]]
- [[_COMMUNITY_Authentication & Supabase|Authentication & Supabase]]
- [[_COMMUNITY_Permission Management|Permission Management]]
- [[_COMMUNITY_Inventory & Categories|Inventory & Categories]]
- [[_COMMUNITY_Purchasing & PDF Service|Purchasing & PDF Service]]
- [[_COMMUNITY_Administration & Audit Logs|Administration & Audit Logs]]
- [[_COMMUNITY_Main App Logic|Main App Logic]]
- [[_COMMUNITY_Static Assets & JS|Static Assets & JS]]
- [[_COMMUNITY_Migrations & Versions|Migrations & Versions]]
- [[_COMMUNITY_Community 10|Community 10]]
- [[_COMMUNITY_Community 11|Community 11]]
- [[_COMMUNITY_Community 12|Community 12]]
- [[_COMMUNITY_Community 13|Community 13]]
- [[_COMMUNITY_Community 14|Community 14]]
- [[_COMMUNITY_Community 15|Community 15]]
- [[_COMMUNITY_Community 16|Community 16]]
- [[_COMMUNITY_Community 17|Community 17]]
- [[_COMMUNITY_Community 18|Community 18]]
- [[_COMMUNITY_Community 19|Community 19]]
- [[_COMMUNITY_Community 20|Community 20]]
- [[_COMMUNITY_Community 21|Community 21]]
- [[_COMMUNITY_Community 22|Community 22]]
- [[_COMMUNITY_Community 23|Community 23]]
- [[_COMMUNITY_Community 24|Community 24]]
- [[_COMMUNITY_Community 25|Community 25]]
- [[_COMMUNITY_Community 26|Community 26]]
- [[_COMMUNITY_Community 27|Community 27]]
- [[_COMMUNITY_Community 28|Community 28]]
- [[_COMMUNITY_Community 29|Community 29]]
- [[_COMMUNITY_Community 30|Community 30]]
- [[_COMMUNITY_Community 31|Community 31]]
- [[_COMMUNITY_Community 32|Community 32]]
- [[_COMMUNITY_Community 33|Community 33]]
- [[_COMMUNITY_Community 34|Community 34]]
- [[_COMMUNITY_Community 35|Community 35]]
- [[_COMMUNITY_Community 36|Community 36]]
- [[_COMMUNITY_Community 37|Community 37]]
- [[_COMMUNITY_Community 38|Community 38]]
- [[_COMMUNITY_Community 39|Community 39]]
- [[_COMMUNITY_Community 40|Community 40]]
- [[_COMMUNITY_Community 41|Community 41]]
- [[_COMMUNITY_Community 42|Community 42]]
- [[_COMMUNITY_Community 43|Community 43]]
- [[_COMMUNITY_Community 44|Community 44]]

## God Nodes (most connected - your core abstractions)
1. `for_org()` - 66 edges
2. `RBACMixin` - 46 edges
3. `add()` - 30 edges
4. `_oid()` - 27 edges
5. `P` - 23 edges
6. `_oid()` - 22 edges
7. `OrgScoped` - 16 edges
8. `_oid()` - 15 edges
9. `notify_status_change()` - 12 edges
10. `main()` - 11 edges

## Surprising Connections (you probably didn't know these)
- `Dynamic role-permission mapping — the DB backing for RBAC.      Seeded from ``ap` --uses--> `RBACMixin`  [INFERRED]
  app\models\__init__.py → app\rbac.py
- `create_app()` --calls--> `init_audit_hooks()`  [INFERRED]
  app\__init__.py → app\services\audit.py
- `app()` --calls--> `create_app()`  [INFERRED]
  tests\test_app.py → app\__init__.py
- `notifications()` --calls--> `for_org()`  [INFERRED]
  app\routes\main.py → app\models\__init__.py
- `create_tables()` --calls--> `create_app()`  [INFERRED]
  migrate_to_supabase.py → app\__init__.py

## Communities

### Community 0 - "Database Models & RBAC"
Cohesion: 0.03
Nodes (38): AuditLog, Bill, Equipment, EquipmentBooking, EquipmentMaintenance, Location, NewItemRequest, Organization (+30 more)

### Community 1 - "Requests & Notifications"
Cohesion: 0.08
Nodes (41): FlaskForm, InventoryForm, NewItemRequestForm, ProjectForm, PurchaseOrderForm, WTForms form definitions., InventoryItem, _app_url() (+33 more)

### Community 2 - "Authentication & Supabase"
Cohesion: 0.07
Nodes (32): _CurrentUserProxy, get_current_user(), load_user_from_session(), login(), login_required(), logout(), Authentication blueprint: login, logout — Supabase Auth., Return the current user's Profile object from g, or None.     Populated in the b (+24 more)

### Community 3 - "Permission Management"
Cohesion: 0.07
Nodes (29): Dynamic role-permission mapping — the DB backing for RBAC.      Seeded from ``ap, RolePermission, _ensure_db_seeded(), get_permissions_api(), _load_all_role_permissions(), permission_matrix(), permission_stats(), app/routes/permission_mgmt.py ============================== Admin-only Permissi (+21 more)

### Community 4 - "Inventory & Categories"
Cohesion: 0.08
Nodes (33): _access_denied(), admin_required(), all_permissions_required(), any_permission_required(), lab_manager_required(), owner_or_permission_required(), permission_required(), app/decorators.py ================= Flask route-protection decorators for LABMAT (+25 more)

### Community 5 - "Purchasing & PDF Service"
Cohesion: 0.15
Nodes (34): BillForm, VendorForm, for_org(), Supplier, add_bill(), add_project(), add_vendor(), api_add_vendor() (+26 more)

### Community 6 - "Administration & Audit Logs"
Cohesion: 0.13
Nodes (30): add(), index(), _oid(), view(), CategoryForm, StockMovementForm, Category, add_category() (+22 more)

### Community 7 - "Main App Logic"
Cohesion: 0.08
Nodes (12): app(), auth_client(), Non-destructive smoke tests for the current Supabase-era app., _set_session(), staff_client(), TestAdmin, TestAuth, TestDashboard (+4 more)

### Community 8 - "Static Assets & JS"
Cohesion: 0.15
Nodes (19): check_sqlite_exists(), create_tables(), main(), migrate_categories(), migrate_inventory(), migrate_organizations(), migrate_projects(), migrate_system_settings() (+11 more)

### Community 9 - "Migrations & Versions"
Cohesion: 0.14
Nodes (12): add_user(), edit_user(), Admin blueprint: user management, system settings., system_settings(), UserForm, Membership, SystemSettings, profile() (+4 more)

### Community 10 - "Community 10"
Cohesion: 0.13
Nodes (13): downgrade(), Initial migration to match current models  Revision ID: 6d83587c2fc6 Revises:, upgrade(), date(), about(), feedback(), help_support(), index() (+5 more)

### Community 11 - "Community 11"
Cohesion: 0.36
Nodes (9): _addr_block(), _draw_page(), _fmt(), _g(), generate_enhanced_po_pdf(), _logo_candidates(), Professional Purchase Order PDF Generator — Modern Corporate Layout.  Fixes appl, Format a number as Indian currency string — no Unicode rupee symbol. (+1 more)

### Community 12 - "Community 12"
Cohesion: 0.36
Nodes (8): _after_delete(), _after_insert(), _after_update(), _get_ip(), _get_user_id(), init_audit_hooks(), log_audit_event(), Audit Logging Service for GxP Compliance. Listens to SQLAlchemy events and relia

### Community 13 - "Community 13"
Cohesion: 0.36
Nodes (5): Config, DevelopmentConfig, ProductionConfig, Configuration — Supabase-era LabMate.  DATABASE_URL points directly to the Supab, TestingConfig

### Community 14 - "Community 14"
Cohesion: 0.39
Nodes (7): get_engine(), get_engine_url(), get_metadata(), Run migrations in 'offline' mode.      This configures the context with just a, Run migrations in 'online' mode.      In this scenario we need to create an En, run_migrations_offline(), run_migrations_online()

### Community 15 - "Community 15"
Cohesion: 0.25
Nodes (7): create_app(), InventoryItem Model, Flask App, Permissions (P), Admin Blueprint, Auth Blueprint, Inventory Blueprint

### Community 16 - "Community 16"
Cohesion: 0.29
Nodes (1): Super-admin panel — accessible only to users with role='super_admin'. Manages o

### Community 17 - "Community 17"
Cohesion: 0.4
Nodes (3): Shared utility helpers used across the application., Save a FileStorage object to *upload_dir* with a UUID-prefixed name.     Return, save_upload()

### Community 18 - "Community 18"
Cohesion: 0.4
Nodes (3): downgrade(), Added QR Code, MSDS, Equipment, and AuditLog features  Revision ID: 8f01a8d931, timestamp()

### Community 19 - "Community 19"
Cohesion: 0.67
Nodes (3): check(), main(), Print check result with color coding.

### Community 20 - "Community 20"
Cohesion: 0.5
Nodes (1): Add ImportLog table  Revision ID: 84a450d51ea9 Revises: 6d83587c2fc6 Create

### Community 21 - "Community 21"
Cohesion: 0.5
Nodes (1): Add company column to inventory  Revision ID: a9b8c7d6e5f4 Revises: f1e2d3c4b

### Community 22 - "Community 22"
Cohesion: 0.5
Nodes (1): Create storage_location table  Revision ID: b1c2d3e4f5a6 Revises: a9b8c7d6e5f

### Community 23 - "Community 23"
Cohesion: 0.5
Nodes (1): add_po_status_to_new_item_request  Revision ID: c69bfceddceb Revises: 8f01a8d

### Community 24 - "Community 24"
Cohesion: 0.5
Nodes (1): Fix existing system_settings columns  Revision ID: f1e2d3c4b5a6 Revises: 84a4

### Community 25 - "Community 25"
Cohesion: 0.5
Nodes (3): Membership Model, Organization Model, Profile Model

### Community 26 - "Community 26"
Cohesion: 1.0
Nodes (1): Root entry point — kept thin so `flask run` and direct `python app.py` both work

### Community 27 - "Community 27"
Cohesion: 1.0
Nodes (1): WSGI entry point for production (Gunicorn / Render / uWSGI).

### Community 28 - "Community 28"
Cohesion: 1.0
Nodes (1): app/extensions.py  — Flask extensions (Supabase-era)  Removed: Flask-Login, Flas

### Community 29 - "Community 29"
Cohesion: 1.0
Nodes (1): Supabase Client

### Community 30 - "Community 30"
Cohesion: 1.0
Nodes (0): 

### Community 31 - "Community 31"
Cohesion: 1.0
Nodes (0): 

### Community 32 - "Community 32"
Cohesion: 1.0
Nodes (0): 

### Community 33 - "Community 33"
Cohesion: 1.0
Nodes (0): 

### Community 34 - "Community 34"
Cohesion: 1.0
Nodes (0): 

### Community 35 - "Community 35"
Cohesion: 1.0
Nodes (0): 

### Community 36 - "Community 36"
Cohesion: 1.0
Nodes (0): 

### Community 37 - "Community 37"
Cohesion: 1.0
Nodes (0): 

### Community 38 - "Community 38"
Cohesion: 1.0
Nodes (0): 

### Community 39 - "Community 39"
Cohesion: 1.0
Nodes (1): current_user

### Community 40 - "Community 40"
Cohesion: 1.0
Nodes (0): 

### Community 41 - "Community 41"
Cohesion: 1.0
Nodes (1): Requirements

### Community 42 - "Community 42"
Cohesion: 1.0
Nodes (1): Default Profile Image

### Community 43 - "Community 43"
Cohesion: 1.0
Nodes (1): Kuruom School Logo

### Community 44 - "Community 44"
Cohesion: 1.0
Nodes (1): Philosophy Cafe Paper

## Knowledge Gaps
- **99 isolated node(s):** `Root entry point — kept thin so `flask run` and direct `python app.py` both work`, `Print check result with color coding.`, `Check if SQLite database exists.`, `Create all tables in PostgreSQL using SQLAlchemy models.`, `Migrate organizations table.` (+94 more)
  These have ≤1 connection - possible missing edges or undocumented components.
- **Thin community `Community 26`** (2 nodes): `app.py`, `Root entry point — kept thin so `flask run` and direct `python app.py` both work`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 27`** (2 nodes): `wsgi.py`, `WSGI entry point for production (Gunicorn / Render / uWSGI).`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 28`** (2 nodes): `extensions.py`, `app/extensions.py  — Flask extensions (Supabase-era)  Removed: Flask-Login, Flas`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 29`** (2 nodes): `sign_in()`, `Supabase Client`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 30`** (1 nodes): `check_schema.py`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 31`** (1 nodes): `init_supabase_db.py`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 32`** (1 nodes): `test_supabase_connection.py`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 33`** (1 nodes): `__init__.py`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 34`** (1 nodes): `__init__.py`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 35`** (1 nodes): `main.js`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 36`** (1 nodes): `__init__.py`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 37`** (1 nodes): `__init__.py`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 38`** (1 nodes): `sign_up()`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 39`** (1 nodes): `current_user`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 40`** (1 nodes): `generate_enhanced_po_pdf()`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 41`** (1 nodes): `Requirements`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 42`** (1 nodes): `Default Profile Image`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 43`** (1 nodes): `Kuruom School Logo`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 44`** (1 nodes): `Philosophy Cafe Paper`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `for_org()` connect `Purchasing & PDF Service` to `Database Models & RBAC`, `Requests & Notifications`, `Inventory & Categories`, `Administration & Audit Logs`, `Main App Logic`, `Community 10`?**
  _High betweenness centrality (0.201) - this node is a cross-community bridge._
- **Why does `add()` connect `Administration & Audit Logs` to `Database Models & RBAC`, `Requests & Notifications`, `Authentication & Supabase`, `Permission Management`, `Inventory & Categories`, `Purchasing & PDF Service`, `Migrations & Versions`, `Community 11`?**
  _High betweenness centrality (0.153) - this node is a cross-community bridge._
- **Why does `_init_db()` connect `Inventory & Categories` to `Database Models & RBAC`, `Permission Management`, `Purchasing & PDF Service`, `Administration & Audit Logs`, `Migrations & Versions`?**
  _High betweenness centrality (0.126) - this node is a cross-community bridge._
- **Are the 65 inferred relationships involving `for_org()` (e.g. with `_init_db()` and `index()`) actually correct?**
  _`for_org()` has 65 INFERRED edges - model-reasoned connections that need verification._
- **Are the 40 inferred relationships involving `RBACMixin` (e.g. with `OrgScoped` and `Organization`) actually correct?**
  _`RBACMixin` has 40 INFERRED edges - model-reasoned connections that need verification._
- **Are the 28 inferred relationships involving `add()` (e.g. with `_ensure_perm_cache()` and `seed_permissions_to_db()`) actually correct?**
  _`add()` has 28 INFERRED edges - model-reasoned connections that need verification._
- **Are the 21 inferred relationships involving `P` (e.g. with `app/decorators.py ================= Flask route-protection decorators for LABMAT` and `Flash an error and redirect to the dashboard, or return 403 for AJAX/API     req`) actually correct?**
  _`P` has 21 INFERRED edges - model-reasoned connections that need verification._