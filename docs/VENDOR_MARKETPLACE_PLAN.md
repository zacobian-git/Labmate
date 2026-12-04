# Vendor self-registration and marketplace: implementation plan

Status: proposal, not yet started · Last updated: 4 Dec 2026

This plan replaces invitation-based supplier onboarding with:

1. A separate vendor portal where suppliers register themselves with a business ID.
2. A ₹100/month vendor subscription.
3. A marketplace under **Purchasing → Vendors** where labs find subscribed vendors, invite them, and disable them later.

It is written against the current codebase (Flask, Jinja templates, SQLAlchemy, Postgres on Supabase, Razorpay subscriptions, raw SQL files in `migrations/`). File and function names below refer to that code.

---

## Implementation status (2026-12-04)

Phases 1–5 are built (decisions D1–D6 as recommended). Code: `app/vendor/` (portal, billing,
admin review, migration, CLI), `app/routes/marketplace.py` (lab side), templates in
`templates/vendor/`, `templates/vendor_admin/`, `templates/purchasing/marketplace*.html`.
Tests: `tests/test_vendor_marketplace.py`.

Deviations from this plan:

- A PAN with holder type `P` (individual / sole proprietor) is **flagged** for review, not refused.
- Rate limits are in process memory (per worker), not shared across instances.
- The vendor plan is stored with `tax_percent = 0` and `price = 100`, so Razorpay charges exactly ₹100;
  the GST split (18% inclusive) is computed for the invoice only.
- Vendor documents use the existing private `bills` bucket on Supabase (path prefix
  `vendor_documents/`) instead of a new bucket.
- Review history is kept in a new `vendor_events` table (`audit_logs` requires an organisation).
- Marketplace search pages by page number, not a cursor.
- Not done: snapshotting the supplier name/GSTIN on a PO when it is sent. A linked vendor's profile
  edit therefore also changes the name on that lab's older PO PDFs.
- `migrations/20261210_vendor_accounts_migrate.sql` (drop `supplier_invitations` and
  `suppliers.portal_user_id`) must wait for the release that removes those from the code.

## 0. Decisions needed before building

The rest of the plan assumes the recommended answer to each of these. Changing an answer changes the sections noted.

| # | Question | Recommendation | Affects |
|---|----------|----------------|---------|
| D1 | Does the ₹100/month include GST? | **Yes, ₹100 including GST** (Razorpay plan amount 10000 paise; invoice shows ₹84.75 + ₹15.25 GST). It is simpler to advertise. The alternative is ₹100 + 18% = ₹118 charged. | §4, plan seed |
| D2 | Can labs still add vendors by hand (vendors not on the platform)? | **Yes.** Many lab suppliers will never subscribe. Manual vendors stay private to the lab and never appear in the marketplace. | §5, §2.4 |
| D3 | When a vendor's subscription lapses, can a linked lab still raise POs to them? | **Yes.** The lab's purchasing must not depend on a third party paying us. Lapsing removes the vendor from the marketplace and stops them accepting **new** lab requests. Existing links and orders keep working. | §4.5, §5.6 |
| D4 | What happens to suppliers who already have portal accounts from invitations? | **Migrate them.** Their lab links stay. They have 30 days to submit an ID for verification, and they stay out of the marketplace until verified and subscribed. | §1.3 |
| D5 | One vendor account per GSTIN or per PAN? | **Per GSTIN.** A business with several state registrations shares one PAN, so a second account with the same PAN is allowed but flagged for admin review. | §2.3 |
| D6 | Free trial? | **No trial at launch.** A launch offer can be added later as a Razorpay plan with a start offset. | §4 |

---

## 1. Remove invitation onboarding

### 1.1 What goes

| Area | Item | Action |
|------|------|--------|
| Routes | `purchasing.invite_supplier_portal` (`POST /purchasing/vendors/<id>/invite`) | Delete |
| Routes | `supplier_portal.register` (`/supplier/register/<token>`) and `_find_invitation` | Delete; redirect `/supplier/register/*` to `/vendor/register` |
| Mail | `mailer.notify_supplier_invited` and its template | Delete |
| Model | `SupplierInvitation`; table `supplier_invitations` | Drop (after migration §1.3) |
| Model | `suppliers.portal_user_id` and index `uq_suppliers_portal_user` | Drop (after migration §1.3) |
| Auth | Supplier branch in `routes/auth.py::login` (lines ~72–115) | Delete. A vendor's email used on the lab login gets the same "invalid email or password" as any unknown account, so the response doesn't reveal that it's a vendor email. |
| Auth | Supplier check in `auth.py::load_user_from_session` (lines ~359–368) | Delete. This also removes one query from every lab request. |
| Auth | `login_required` supplier redirect (line ~305), `before_request_hooks` supplier 403 (`__init__.py` ~79) | Delete |
| Startup | `uq_suppliers_portal_user` creation in `app/__init__.py` (~640) and the `suppliers.portal_user_id` column spec | Delete |
| RBAC | `"supplier"` role in `ROLE_PERMISSIONS`, `ROLE_LABELS`, `ROLE_DESCRIPTIONS` | Delete. Vendors are no longer lab profiles, so they have no lab role. |
| UI | `auth.html`: `#panel-vendor-login`, `#panel-vendor-register`, `#vendor-section`; vendor handlers in `static/js/auth.js` | Delete |
| UI | "Invite to portal" button and invitation copy in `purchasing/view_vendor.html`, `_vendor_form.html` | Replace with the link status (§5) |
| UI | `templates/supplier/register.html` | Delete |
| Sitemap/help | Invitation mentions in `sitemap.html`, `settings/help.html` | Rewrite |
| Tests | Invitation tests in `tests/test_supplier_portal.py` | Replace with the new flows (§7) |

### 1.2 What stays (moved or renamed)

The data a vendor creates (delivery updates and invoices) stays. The tables `supplier_delivery_updates` and `supplier_invoices` remain, and their `updated_by` / `uploaded_by` columns move to the new vendor identity (§2.2).

### 1.3 Migrating existing data

Run once, inside one transaction, in `migrations/20261210_vendor_accounts_migrate.sql` plus a CLI command `flask vendors migrate-portal-accounts`. Python is needed for the hash and ID normalisation.

1. **Accepted invitations** (`suppliers.portal_user_id IS NOT NULL`):
   - Create a `vendor_accounts` row. Copy `name`, `contact_person`, `phone`, `address` and `gst_no` from the supplier. Set `status = 'pending'` and `verification_due_at = now() + 30 days`. Set `legacy = true` so admins can see where it came from.
   - Create a `vendor_users` row with the profile's email, `password_hash` and `full_name`. The hash format is the same (Werkzeug), so **no password reset is needed**.
   - Create an `accepted` `lab_vendor_links` row for the supplier's lab, and set `suppliers.vendor_id`.
   - Backfill `supplier_delivery_updates.vendor_user_id` and `supplier_invoices.vendor_user_id` from `updated_by` / `uploaded_by`.
   - Email the vendor: the new sign-in address `/vendor/login`, the 30-day verification deadline, and that the subscription is optional for existing links (D3).
   - Delete the old `profiles` row only after the backfill, and only if nothing else references it. Otherwise set `is_verified = false` and scramble its password hash so it can no longer sign in to the lab app.
2. **Two supplier rows with the same portal email across labs** (impossible today, but guard anyway): merge them into one vendor account with two links.
3. **Pending, unaccepted invitations:** these are discarded. Each lab admin who had one gets a one-time in-app notice: "Invitations have been replaced by the vendor marketplace. Ask *Supplier X* to register at /vendor, then send them a request."
4. Drop `supplier_invitations`, then `suppliers.portal_user_id`, in a **later** release (§8, phase 4) once the migration has been checked in production.

Rollback: the migration only adds rows and columns until step 4, so rolling back means deploying the old code. The old columns are still intact.

---

## 2. Vendor accounts, registration and verification

### 2.1 Separate authentication

"Fully separate" is enforced at three layers:

1. **Separate identity tables.** Vendors live in `vendor_accounts` / `vendor_users` and never in `profiles` or `memberships`. A lab user and a vendor can use the same email address without colliding.
2. **Separate session cookie.** Add a small `SessionInterface` subclass (`app/vendor/session.py`). It uses cookie `labcore_vendor` (path `/vendor`) for requests under `/vendor/` and the existing cookie for everything else. A lab session cookie is never sent to vendor routes, and a vendor cookie is never sent to lab routes. CSRF tokens follow the cookie automatically, because Flask-WTF keeps them in the session.
3. **Separate loaders and guards.** `load_user_from_session` returns early for `/vendor/` paths. A new `load_vendor_from_session` sets `g.vendor_user` / `g.vendor` there, and `@vendor_login_required` guards the vendor blueprint. Lab decorators never see a vendor, and vendor decorators never see a lab user.

Shared pieces that are reused, not duplicated: password hashing (`werkzeug.security`), the rate limiter (separate buckets: `vendor-login`, `vendor-register`), the mailer's signed-token helpers (with a different salt per purpose), and `StorageService`.

### 2.2 Data model

New migration `migrations/20261205_vendor_marketplace.sql`. Add matching models in `app/models/__init__.py` and the columns to the startup compatibility list in `app/__init__.py`.

```sql
-- Platform-wide vendor business (not tied to any lab).
CREATE TABLE vendor_accounts (
    id                  UUID PRIMARY KEY,
    business_name       TEXT NOT NULL,
    legal_name          TEXT,
    slug                TEXT NOT NULL UNIQUE,            -- public profile URL
    id_type             TEXT NOT NULL,                   -- gstin | pan | udyam | other
    id_number           TEXT NOT NULL,                   -- normalised (upper-case, no spaces)
    gstin               TEXT,                            -- set when id_type = gstin or given additionally
    pan                 TEXT,                            -- derived from GSTIN chars 3-12 when available
    contact_person      TEXT NOT NULL,
    email               TEXT NOT NULL,                   -- business contact email (public on profile)
    phone               TEXT NOT NULL,
    address_line        TEXT NOT NULL,
    city                TEXT NOT NULL,
    state_code          TEXT NOT NULL,                   -- GST state code, e.g. '36'
    pincode             TEXT NOT NULL,
    website             TEXT,
    description         TEXT,
    logo_path           TEXT,
    status              TEXT NOT NULL DEFAULT 'pending', -- pending | verified | rejected | suspended
    status_reason       TEXT,                            -- shown to the vendor on reject/suspend
    submitted_at        TIMESTAMPTZ,                     -- when the ID + documents were submitted
    verified_at         TIMESTAMPTZ,
    verified_by         UUID REFERENCES profiles(id),    -- platform admin
    verification_due_at TIMESTAMPTZ,                     -- legacy accounts only
    listed              BOOLEAN NOT NULL DEFAULT TRUE,   -- vendor can hide themselves
    legacy              BOOLEAN NOT NULL DEFAULT FALSE,
    rating_avg          NUMERIC(3,2),                    -- denormalised from vendor_ratings
    rating_count        INTEGER NOT NULL DEFAULT 0,
    deleted_at          TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_vendor_status CHECK (status IN ('pending','verified','rejected','suspended'))
);
-- One account per business ID, ignoring rejected/deleted attempts (D5).
CREATE UNIQUE INDEX uq_vendor_id_number ON vendor_accounts (id_type, id_number)
    WHERE status <> 'rejected' AND deleted_at IS NULL;
CREATE INDEX ix_vendor_pan ON vendor_accounts (pan);
CREATE INDEX ix_vendor_listing ON vendor_accounts (status, listed, state_code);

-- Sign-in identities for a vendor (one per vendor at launch; the table allows staff logins later).
CREATE TABLE vendor_users (
    id                UUID PRIMARY KEY,
    vendor_id         UUID NOT NULL REFERENCES vendor_accounts(id) ON DELETE CASCADE,
    email             TEXT NOT NULL,
    full_name         TEXT NOT NULL,
    password_hash     TEXT NOT NULL,
    email_verified_at TIMESTAMPTZ,
    is_owner          BOOLEAN NOT NULL DEFAULT TRUE,
    is_active         BOOLEAN NOT NULL DEFAULT TRUE,
    last_login_at     TIMESTAMPTZ,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX uq_vendor_users_email ON vendor_users (lower(email));

-- KYC documents (private bucket, admin-only).
CREATE TABLE vendor_documents (
    id           UUID PRIMARY KEY,
    vendor_id    UUID NOT NULL REFERENCES vendor_accounts(id) ON DELETE CASCADE,
    kind         TEXT NOT NULL,          -- gst_certificate | pan_card | udyam_certificate | trade_license | other
    file_path    TEXT NOT NULL,
    sha256       TEXT NOT NULL,
    size_bytes   INTEGER NOT NULL,
    review_state TEXT NOT NULL DEFAULT 'submitted',  -- submitted | accepted | rejected
    uploaded_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Platform-level product categories (not the labs' inventory categories, which are per-lab).
CREATE TABLE vendor_categories (
    id   UUID PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL
);
CREATE TABLE vendor_category_map (
    vendor_id   UUID NOT NULL REFERENCES vendor_accounts(id) ON DELETE CASCADE,
    category_id UUID NOT NULL REFERENCES vendor_categories(id) ON DELETE CASCADE,
    PRIMARY KEY (vendor_id, category_id)
);

-- Vendor subscription (kept apart from the lab `subscription` table: that table
-- requires organization_id and allows one live row per organisation).
CREATE TABLE vendor_subscriptions (
    id                   UUID PRIMARY KEY,
    vendor_id            UUID NOT NULL REFERENCES vendor_accounts(id),
    plan_id              UUID NOT NULL REFERENCES plans(id),
    gateway_id           TEXT NOT NULL UNIQUE,             -- Razorpay sub_…
    status               TEXT NOT NULL,                    -- same states as `subscription`
    current_start        DATE,
    current_end          DATE,
    paid_through         DATE,
    paid_count           INTEGER NOT NULL DEFAULT 0,
    cancel_at_period_end BOOLEAN NOT NULL DEFAULT FALSE,
    failure_reason       TEXT,
    last_event_at        TIMESTAMPTZ,
    activated_at         TIMESTAMPTZ,
    ended_at             TIMESTAMPTZ,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX uq_vendor_sub_one_live ON vendor_subscriptions (vendor_id)
    WHERE status IN ('active','pending','halted');

CREATE TABLE vendor_payments (
    id                  UUID PRIMARY KEY,
    vendor_id           UUID NOT NULL REFERENCES vendor_accounts(id),
    subscription_id     UUID NOT NULL REFERENCES vendor_subscriptions(id),
    gateway_payment_id  TEXT NOT NULL UNIQUE,
    razorpay_invoice_id TEXT,
    amount              NUMERIC(12,2) NOT NULL,
    currency            TEXT NOT NULL DEFAULT 'INR',
    status              TEXT NOT NULL,                     -- captured | failed | refunded
    method              TEXT,
    failure_reason      TEXT,
    paid_at             TIMESTAMPTZ,
    invoice_number      TEXT UNIQUE,                       -- our GST invoice number, e.g. LCV/2026-27/000123
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- A lab's relationship with a marketplace vendor.
CREATE TABLE lab_vendor_links (
    id              UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    vendor_id       UUID NOT NULL REFERENCES vendor_accounts(id) ON DELETE CASCADE,
    supplier_id     UUID REFERENCES suppliers(id) ON DELETE SET NULL,  -- the lab's own supplier record
    status          TEXT NOT NULL,   -- requested | accepted | declined | withdrawn | expired | removed
    message         TEXT,            -- note from the lab with the request
    requested_by    UUID NOT NULL REFERENCES profiles(id),
    requested_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    responded_by    UUID REFERENCES vendor_users(id),
    responded_at    TIMESTAMPTZ,
    decline_reason  TEXT,
    removed_by      UUID REFERENCES profiles(id),
    removed_at      TIMESTAMPTZ,
    expires_at      TIMESTAMPTZ NOT NULL,                  -- requested_at + 14 days
    CONSTRAINT ck_link_status CHECK (status IN ('requested','accepted','declined','withdrawn','expired','removed'))
);
-- At most one open or active relationship per lab/vendor pair.
CREATE UNIQUE INDEX uq_lab_vendor_open ON lab_vendor_links (organization_id, vendor_id)
    WHERE status IN ('requested','accepted');
CREATE INDEX ix_links_vendor_status ON lab_vendor_links (vendor_id, status);

-- Ratings: one per lab per vendor, only after a received PO.
CREATE TABLE vendor_ratings (
    id              UUID PRIMARY KEY,
    vendor_id       UUID NOT NULL REFERENCES vendor_accounts(id) ON DELETE CASCADE,
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    rated_by        UUID NOT NULL REFERENCES profiles(id),
    score           SMALLINT NOT NULL CHECK (score BETWEEN 1 AND 5),
    comment         TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (vendor_id, organization_id)
);

-- Existing tables.
ALTER TABLE suppliers ADD COLUMN vendor_id UUID REFERENCES vendor_accounts(id) ON DELETE SET NULL;
ALTER TABLE suppliers ADD COLUMN is_active BOOLEAN NOT NULL DEFAULT TRUE;   -- lab "disable"
ALTER TABLE suppliers ADD COLUMN disabled_at TIMESTAMPTZ;
ALTER TABLE suppliers ADD COLUMN disabled_by UUID REFERENCES profiles(id);
CREATE UNIQUE INDEX uq_suppliers_org_vendor ON suppliers (organization_id, vendor_id) WHERE vendor_id IS NOT NULL;

ALTER TABLE supplier_delivery_updates ADD COLUMN vendor_user_id UUID REFERENCES vendor_users(id);
ALTER TABLE supplier_invoices         ADD COLUMN vendor_user_id UUID REFERENCES vendor_users(id);

ALTER TABLE plans ADD COLUMN audience TEXT NOT NULL DEFAULT 'lab';   -- lab | vendor
```

Relationships in plain terms:

- **`vendor_accounts`** is one business. It has many `vendor_users`, `vendor_documents`, `vendor_subscriptions` and `vendor_payments`.
- **`lab_vendor_links`** is the many-to-many between labs (`organizations`) and vendors, with its own history.
- **`suppliers`** stays the lab's own record that POs, bills and inventory point at. A marketplace vendor gets one `suppliers` row per linked lab (`suppliers.vendor_id`), so none of the existing purchasing code changes shape.

### 2.3 Registration fields and validation

**Step 1: account** (`/vendor/register`)

| Field | Rule |
|-------|------|
| Business name | 2–150 chars |
| Contact person | 2–100 chars |
| Email | Valid format, unique among `vendor_users` (case-insensitive). Verified by an emailed link before step 2 is reviewed. |
| Mobile | Indian mobile `^(\+91[\s-]?)?[6-9]\d{9}$`, stored as E.164 |
| Password | 10–128 chars; reject the 10k most common passwords |
| Accept terms | Required checkbox; store the version and timestamp |

**Step 2: business identity** (`/vendor/onboarding/identity`)

| Field | Rule |
|-------|------|
| ID type | `gstin` (default), `pan`, `udyam`, `other` (trade licence; admin review only) |
| GSTIN | `^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$`, **plus the GSTIN check digit** (mod-36 checksum over the first 14 characters). The state code must exist in the GST state list already in `app/services/pdf.py` (`_GST_STATES`), and the PAN is derived from characters 3–12. |
| PAN | `^[A-Z]{3}[ABCFGHLJPT][A-Z]\d{4}[A-Z]$`. The 4th character is the holder type; reject `P` (individual) unless the admin allows sole proprietors. |
| Udyam | `^UDYAM-[A-Z]{2}-\d{2}-\d{7}$` |
| Legal name | Required for review; compared with the certificate |
| Address, city, state, PIN | PIN `^[1-9]\d{5}$`. The state must match the GSTIN state code when a GSTIN is given. |
| Categories | 1–5 from `vendor_categories` |
| Documents | At least one, matching the ID type (GST certificate, PAN card or Udyam certificate). PDF/JPG/PNG, max 5 MB each, max 4 files. Type is checked from the file's magic bytes, not its extension. Stored in a new **private** `vendor_documents` bucket in `StorageService.BUCKETS`. |

Duplicate handling (D5): if an active account already has the same `(id_type, id_number)`, the form refuses with "This GSTIN is already registered. If it's yours, contact support." It never says which email owns it. If the PAN matches another account, the new account is accepted but flagged for review.

**Step 3: submit for review.** `status` stays `pending` and `submitted_at` is set. The vendor sees "Under review, usually within 2 working days" and can edit and resubmit until a decision.

### 2.4 Verification and account statuses

Phase 1 is manual review by platform admins (super_admin) in a new `/superadmin/vendors` queue. Automated GST lookup through a GST data provider (GSP) is a later option. Its result would be a hint shown to the reviewer, never an automatic approval.

```
             submit                approve
 (new) ──► pending ───────────────► verified ◄──────┐
              │  ▲                    │             │ reinstate
       reject │  │ resubmit           │ suspend     │
              ▼  │                    ▼             │
           rejected                suspended ───────┘
```

| Status | Can sign in | Portal | Marketplace | New lab requests | Existing links |
|--------|-------------|--------|-------------|------------------|----------------|
| pending | Yes | Profile, documents, subscription (they can pay early) | Hidden | Can't receive | Legacy accounts: work normally |
| verified | Yes | Full | Listed if subscription active and `listed` | Can accept if subscription active | Work |
| rejected | Yes | Sees reason; can fix and resubmit (returns to pending) | Hidden | — | — |
| suspended | **No** (sessions cut on the next request) | — | Hidden | Auto-declined | Labs see a "Vendor suspended" badge; their records and POs remain |

Legacy accounts that don't verify by `verification_due_at` move to `rejected`. Their existing lab links stay usable by the lab as offline vendor records.

---

## 3. Vendor portal

### 3.1 Landing page entry

- `landing.html`: add **For suppliers** to `.nav-links` (desktop, line ~1219), the mobile drawer (~1240) and the footer (~1481). It links to `/vendor`.
- New `/vendor` page explains the value for suppliers (labs find you, receive POs, track deliveries, send invoices), states the ₹100/month price, and has **Register** and **Sign in** buttons. It uses the landing page styles.

### 3.2 Screens and components

All templates go in `app/templates/vendor/` and extend a new `vendor/base.html`. It reuses `static/css` tokens and `_ui.html` macros (`ui.metric`, `ui.empty`), so the portal matches the lab app. It needs its own top bar, because the lab sidebar must not render here.

| Screen | Route | Components |
|--------|-------|------------|
| Supplier landing | `/vendor` | Hero, how-it-works (3 steps), price card, FAQ, CTA |
| Register | `/vendor/register` | Step 1 form, password meter, terms checkbox |
| Verify email | `/vendor/verify/<token>` | Result state, resend button |
| Sign in / forgot / reset | `/vendor/login`, `/vendor/forgot`, `/vendor/reset/<token>` | Same visual pattern as the lab `auth.html`, separate templates |
| Onboarding checklist | `/vendor/onboarding` | 4-step progress: email verified → identity submitted → verified → subscribed. Each step links to its form. |
| Identity and documents | `/vendor/onboarding/identity` | ID type switch, live format validation, drag-and-drop uploads with per-file status, review status banner |
| Dashboard | `/vendor/dashboard` | Status banner (pending, rejected with reason, subscription due or lapsed); metric tiles (open lab requests, linked labs, open POs, unpaid invoices); "Needs action" list (requests awaiting reply, POs without a delivery update in 3 days); recent activity |
| Lab requests | `/vendor/requests` | Tabs Pending / History; card per request: lab name, city, requesting user, message, date, expiry; Accept / Decline (with optional reason) |
| Labs | `/vendor/labs` | Table of linked labs: since, status (active / disabled by lab), open POs, last order; row → lab detail with that lab's POs |
| Orders | `/vendor/orders`, `/vendor/orders/<po_id>` | Today's `supplier/order.html`, extended across all linked labs; filter by lab and status; delivery update form; PO PDF download |
| Invoices to labs | `/vendor/invoices` | Today's invoice upload, with a lab picker (only linked labs) and a PO picker filtered to that lab |
| Public profile | `/vendor/profile` | Business details, logo, description, categories, service areas (states), "show me in the marketplace" toggle, preview as labs see it |
| Subscription | `/vendor/subscription` | Plan card, status, next charge date, paid-through date, payment method, Cancel / Resume, Retry payment (when halted) |
| Billing history | `/vendor/billing` | Payments table (date, amount, status, method) with **Download invoice** (our GST invoice PDF) |
| Account | `/vendor/account` | Contact email/password change, sign out of other sessions, delete account |

Responsive rules: tables collapse to cards under 768 px (the pattern already used in `purchasing/vendors.html`); the top bar becomes a drawer; action buttons are full width on mobile.

---

## 4. Vendor subscription (₹100/month)

### 4.1 Plan

Seed one row in `plans` through `app/billing/seed.py`: `code = 'vendor_monthly'`, `audience = 'vendor'`, `tier = 'vendor'`, `price = 100.00`, `tax_percent` per D1, `billing_period = 'monthly'`, `max_user = 1`, `storage_limit = 0`, `razorpay_plan_id` from a Razorpay plan created for ₹100. Every lab pricing query (`billing/pricing.py`, `billing/routes.py`, `templates/billing/pricing.html`) must filter `audience = 'lab'`. **This filter is a release blocker**: without it labs would see a ₹100 plan.

### 4.2 Checkout

1. `POST /vendor/subscription/checkout` creates a Razorpay subscription with `plan_id`, `total_count = 120` (10 years, auto-renewing), `customer_notify = 1`, and `notes = {"owner": "vendor", "vendor_id": "<uuid>"}`. It inserts `vendor_subscriptions(status='created')` and returns the Razorpay Checkout options.
2. Browser Checkout runs, and the callback posts `razorpay_payment_id`, `razorpay_subscription_id` and `razorpay_signature` to `POST /vendor/subscription/verify`. The server checks the signature and then **fetches the subscription from Razorpay** before changing any state. This is the rule the lab billing already follows (`billing/lifecycle.py` header).
3. Allowed only when no live subscription exists (the unique index enforces it) and the account is not suspended. Pending accounts may pay; they won't be listed until verified.

### 4.3 Webhook routing

Keep the single endpoint `billing.razorpay_webhook` and its signature check and `billing_events` idempotency. In `webhook.process_event`, after reading `gateway_id`:

```python
local = lifecycle.lock_subscription(gateway_id)            # lab subscription?
if not local:
    vsub = vendor_lifecycle.lock(gateway_id)               # vendor subscription?
    if vsub:
        return vendor_lifecycle.apply(vsub, sub_entity, pay_entity, event, event_time)
```

`app/billing/vendor_lifecycle.py` reuses `GATEWAY_STATES`, `EVENT_STATUS`, `from_unix` and the ordering rules (ignore older events; dates only move forward; de-duplicate payments by gateway id). Route by gateway id, **not** by `notes`: notes come from our own request and are useful for adopting a subscription we lost track of, but they are not proof.

### 4.4 Entitlement, renewal, grace and failure

```
listed_in_marketplace(v) =
       v.status == 'verified' and v.listed and v.deleted_at is null
   and exists live/ended subscription s with today <= s.paid_through + VENDOR_GRACE_DAYS
```

- **VENDOR_GRACE_DAYS = 3**, configured separately from `BILLING_GRACE_DAYS`. It covers a late renewal webhook and Razorpay's retry window.
- **Auto-renewal:** Razorpay charges each cycle (card, UPI Autopay or e-mandate). `subscription.charged` moves `paid_through` to `current_end`.
- **Failed payment:** Razorpay retries on its own schedule. `subscription.pending` → banner "Payment failed, retrying" plus email. `subscription.halted` → banner "Subscription halted" with **Update payment method**, which creates a fresh checkout and retires the halted subscription the same way lab plan changes do.
- **Expiry:** when `today > paid_through + grace`, the vendor drops out of marketplace queries. Nothing is deleted. A daily job (`flask vendors sweep`, run from the existing scheduler or cron) emails "Your listing is hidden" once and logs a `billing_events` row.
- **Cancellation:** `cancel_at_period_end` (Razorpay `cancel_at_cycle_end=1`). The vendor stays listed until `paid_through`.
- **Reminders:** 3 days before renewal ("₹100 will be charged on …"), on success (with the invoice), on failure, on halt, and on lapse.

### 4.5 Invoices

Each captured payment gets a GST tax invoice from the platform. Add `app/billing/vendor_invoice.py`, reusing the ReportLab helpers in `app/services/pdf.py` (`_group`, `amount_in_words`, GST split by state). Numbering uses a gap-free, per-financial-year sequence (`LCV/2026-27/000123`) taken with `SELECT … FOR UPDATE` on a counter row. Invoice PDFs are rendered on request from the stored payment, not stored as files. The platform's GSTIN, legal name and address come from new config keys (`PLATFORM_LEGAL_NAME`, `PLATFORM_GSTIN`, `PLATFORM_ADDRESS`). A refund (`refund.processed`) produces a credit note that refers to the invoice number.

### 4.6 What a lapse does (D3)

| Feature | Active | Lapsed |
|---------|--------|--------|
| Marketplace listing and public profile | Yes | Hidden; the profile URL returns "not available" to labs |
| Receive new lab requests | Yes | Labs can't send (vendor not visible). Requests sent before the lapse stay open but **Accept** is disabled with "Renew to accept". |
| Existing linked labs, POs, delivery updates, invoices | Yes | Yes, unchanged |
| Labs raising POs to the vendor | Yes | Yes; the lab sees a "Not currently subscribed" badge on the vendor |

---

## 5. Marketplace (Purchasing → Vendors)

### 5.1 Navigation

`purchasing/vendors.html` gets two tabs:

- **My vendors**: today's list. It shows manual and linked vendors, a status badge (Linked · Manual · Disabled · Vendor suspended · Not subscribed), and a filter for Active / Disabled / All (default Active).
- **Marketplace**: the new search over listed vendors.

### 5.2 Marketplace search

`GET /purchasing/marketplace` (HTML) and `GET /purchasing/marketplace/search` (JSON, used for filtering without a page reload).

- Search: business name, description and category name (`ILIKE` at launch; switch to a Postgres `tsvector` + GIN index above ~5k vendors).
- Filters: category (multi), state (from `state_code`), city, minimum rating (1–5), and "Already linked" / "Not linked".
- Sort: relevance (default), rating, newest, name.
- Paging: 24 per page, keyset on `(sort_key, id)`.
- Each card shows: logo, name, verified badge, city/state, top 3 categories, rating (★ 4.6 · 12 labs), and the link state for **this** lab (Request access / Request sent · expires in 9 days / Linked / Declined · can request again on …).
- Profile preview opens in a side panel (`GET /purchasing/marketplace/<slug>`) with description, categories, service states, GSTIN (masked to state + last 4), member since, rating breakdown, and **Request to add**.

Only public profile fields leave the server. ID documents, PAN, full ID numbers, vendor user emails, subscription data and other labs' relationships are never sent.

### 5.3 Request → accept flow

1. Lab user (needs `vendor:request`) clicks **Request to add**. A dialog has an optional message and a choice: **Create a new supplier record** or **Link to an existing supplier record**. The second option lists the lab's suppliers that aren't linked yet, with likely matches (same GSTIN, else same email domain, else similar name) at the top, so past POs and bills carry over.
2. The server checks that the vendor is listed, no open link exists, the cooldown is respected, and the rate limit holds. It creates `lab_vendor_links(status='requested', expires_at = +14 days)` and notifies the vendor by email and in the portal.
3. The vendor accepts (needs an active subscription and `verified` status) or declines with an optional reason.
   - **Accept:** inside one transaction, create or update the lab's `suppliers` row from the vendor's public profile, set `suppliers.vendor_id` and `link.supplier_id`, and set the link to `accepted`. Notify the requesting user and the lab admins.
   - **Decline:** the link becomes `declined` and the lab is notified. The lab can request again after a **30-day cooldown**.
4. The lab can **withdraw** an unanswered request. A daily sweep moves unanswered requests past `expires_at` to `expired`.

While a link is `accepted`, the identity fields on the lab's supplier record (name, GSTIN, address, contact email/phone) come from the vendor account: they are **read-only in the lab's edit form** and updated when the vendor edits their profile. Lab-only fields (internal notes, preferred flag, items) stay editable.

### 5.4 Disable / enable

- **Disable** (`vendor:edit`) works on **any** supplier, linked or manual. It sets `suppliers.is_active = false` plus `disabled_at` / `disabled_by`. **Enable** reverses it, with no vendor approval needed.
- Disabled suppliers are excluded from:
  - the supplier dropdown in `create_purchase_order` (`routes/purchasing.py` ~291) and `edit_purchase_order`
  - the supplier pickers in item requests (`item_requests/*`) and the inventory item form (`inventory/_item_form.html`)
  - "default supplier" suggestions anywhere.

  Add one helper, `Supplier.selectable_for(org_id)`, and use it everywhere so no picker is missed. Grep for `Supplier.for_org(` while doing it.
- **Editing an existing PO whose supplier is now disabled** keeps that supplier in the dropdown (marked "(disabled)"), so saving the PO doesn't silently change its vendor.
- The vendor's portal shows the lab as "Disabled by lab". The vendor can still see and complete that lab's **open** POs (delivery updates, invoices); the lab simply sends no new ones.

### 5.5 Remove (unlink)

A separate, stronger action from the vendor detail page: **Remove from marketplace link**. The link becomes `removed` and the vendor loses all access to that lab's data immediately. The lab's `suppliers` row stays as a disabled manual vendor, keeping its POs, bills and inventory references. To work together again the lab sends a new request, which can relink the same supplier record.

### 5.6 What happens to data

| Event | Lab's supplier record | Lab's POs / bills / inventory | Vendor's access to that lab | Marketplace |
|-------|----------------------|-------------------------------|-----------------------------|-------------|
| Lab disables | Kept, `is_active=false`, hidden from pickers | Unchanged | Open POs still visible and actionable | Unchanged |
| Lab removes link | Kept as manual + disabled | Unchanged | Revoked immediately | Unchanged; lab can request again |
| Vendor subscription lapses | Kept, "Not subscribed" badge | Unchanged; new POs allowed (D3) | Unchanged | Hidden |
| Vendor suspended by platform | Kept, "Vendor suspended" badge | Unchanged | Cannot sign in | Hidden; pending requests auto-declined |
| Vendor deletes account | Kept as manual vendor; `vendor_id` set null by FK | Unchanged | Gone | Gone. Vendor personal data is erased after 30 days, but payments and invoices are kept for the statutory period (8 years for GST records). |
| Lab deletes its supplier record | Only allowed when unused (existing rule in `delete_vendor`); also sets the link to `removed` | — | Revoked | Unchanged |

---

## 6. Routes and API

Server-rendered Flask routes. "JSON" rows also serve the AJAX UI; every POST needs the CSRF token (`X-CSRFToken` header for JSON). Errors use `{"error": "<message>"}` with 400/403/404/409/429.

### 6.1 Vendor (blueprint `vendor`, prefix `/vendor`, cookie `labcore_vendor`)

| Method | Path | Auth | Purpose |
|--------|------|------|---------|
| GET | `/vendor` | public | Supplier landing page |
| GET/POST | `/vendor/register` | public, rate limit 5/hour/IP | Create account (step 1) |
| GET | `/vendor/verify/<token>` | public | Verify email |
| GET/POST | `/vendor/login` · `/vendor/logout` | public · vendor | Sign in / out |
| GET/POST | `/vendor/forgot` · `/vendor/reset/<token>` | public | Password reset |
| GET | `/vendor/onboarding` | vendor | Checklist |
| GET/POST | `/vendor/onboarding/identity` | vendor | Submit ID and details |
| POST | `/vendor/documents` | vendor | Upload one document (multipart) |
| DELETE | `/vendor/documents/<id>` | vendor (pending/rejected only) | Remove a document |
| GET | `/vendor/dashboard` | vendor | Dashboard |
| GET | `/vendor/requests` | vendor | Lab requests |
| POST | `/vendor/requests/<link_id>/accept` | vendor, verified, subscribed | Accept (JSON) |
| POST | `/vendor/requests/<link_id>/decline` | vendor | Decline (JSON) |
| GET | `/vendor/labs` · `/vendor/labs/<org_id>` | vendor | Linked labs |
| GET | `/vendor/orders` · `/vendor/orders/<po_id>` | vendor + link check | Orders across labs |
| POST | `/vendor/orders/<po_id>/delivery` | vendor + link check | Delivery update |
| GET | `/vendor/orders/<po_id>/pdf` | vendor + link check | PO PDF (`generate_enhanced_po_pdf`) |
| GET/POST | `/vendor/invoices` | vendor + link check | List / upload invoice to a lab |
| GET/POST | `/vendor/profile` | vendor | Public profile |
| GET | `/vendor/subscription` | vendor | Status |
| POST | `/vendor/subscription/checkout` | vendor, not suspended | Start Razorpay checkout (JSON) |
| POST | `/vendor/subscription/verify` | vendor | Checkout callback (JSON) |
| POST | `/vendor/subscription/cancel` · `/resume` | vendor | Cancel at period end / undo |
| GET | `/vendor/billing` · `/vendor/billing/<payment_id>/invoice.pdf` | vendor | Payments, GST invoice |

Accept, request and response:

```http
POST /vendor/requests/7f0c…/accept
X-CSRFToken: …

200 {"status": "accepted", "lab": {"name": "CMCB Research Labs", "city": "Hyderabad"},
     "linked_at": "2026-12-12T10:04:11Z"}
409 {"error": "This request was withdrawn by the lab."}
403 {"error": "Renew your subscription to accept new labs.", "code": "subscription_inactive"}
```

Checkout:

```http
POST /vendor/subscription/checkout
200 {"key": "rzp_live_…", "subscription_id": "sub_N…", "name": "LABCORE Supplier",
     "description": "Supplier listing, ₹100/month", "prefill": {"email": "…", "contact": "…"}}
409 {"error": "You already have an active subscription."}
```

### 6.2 Lab (blueprint `purchasing`, existing lab session)

| Method | Path | Permission | Purpose |
|--------|------|------------|---------|
| GET | `/purchasing/marketplace` | `vendor:marketplace` | Marketplace page |
| GET | `/purchasing/marketplace/search` | `vendor:marketplace` | JSON search |
| GET | `/purchasing/marketplace/<slug>` | `vendor:marketplace` | Profile preview (HTML fragment) |
| POST | `/purchasing/marketplace/<slug>/request` | `vendor:request` | Send request (JSON) |
| POST | `/purchasing/vendor-links/<link_id>/withdraw` | `vendor:request` | Withdraw request |
| POST | `/purchasing/vendors/<supplier_id>/disable` · `/enable` | `vendor:edit` | Disable / enable |
| POST | `/purchasing/vendors/<supplier_id>/unlink` | `vendor:delete` | Remove link |
| POST | `/purchasing/vendors/<supplier_id>/rating` | `po:receive` and a received PO from this vendor | Rate 1–5 |

Search:

```http
GET /purchasing/marketplace/search?q=antibodies&category=reagents&state=36&min_rating=4&page=1

200 {"results": [{"slug": "acme-scientific", "name": "Acme Scientific Pvt. Ltd.",
                  "city": "Hyderabad", "state": "Telangana", "categories": ["Reagents", "Antibodies"],
                  "rating": 4.6, "rating_count": 12, "verified": true, "logo_url": "…",
                  "link": {"status": "requested", "expires_at": "2026-12-26"}}],
     "next_cursor": "eyJr…", "total_estimate": 37}
```

Request:

```http
POST /purchasing/marketplace/acme-scientific/request
{"message": "We order cell-culture media monthly.", "link_supplier_id": "3b1e…"}   // or null for a new record

201 {"status": "requested", "link_id": "7f0c…", "expires_at": "2026-12-26"}
409 {"error": "You already have a pending request to this vendor."}
429 {"error": "You can request this vendor again on 11 Jan 2027."}
```

### 6.3 Platform admin (blueprint `superadmin`)

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/superadmin/vendors?status=pending` | Review queue, oldest first, with flags (PAN reuse, legacy, GSTIN/state mismatch) |
| GET | `/superadmin/vendors/<id>` | Details, documents (streamed through the server, never public URLs), history |
| POST | `/superadmin/vendors/<id>/approve` | → verified |
| POST | `/superadmin/vendors/<id>/reject` | → rejected, `reason` required |
| POST | `/superadmin/vendors/<id>/suspend` · `/reinstate` | Suspend with reason / reinstate |
| GET | `/superadmin/vendor-billing` | Subscriptions, failed payments, revenue by month |
| CRUD | `/superadmin/vendor-categories` | Category list |

Every admin action writes an `audit_logs` row (actor, vendor, old → new status, reason).

---

## 7. Roles, permissions, security, edge cases

### 7.1 Permission matrix

New lab permissions in `app/rbac.py` (`P` class, `PERMISSION_META`, permission matrix UI):

| Permission | Meaning |
|------------|---------|
| `vendor:marketplace` | Browse the marketplace and profiles |
| `vendor:request` | Send and withdraw link requests |

| Capability | super_admin (platform) | Lab admin | Lab user | Vendor owner | Public |
|------------|:---:|:---:|:---:|:---:|:---:|
| Browse marketplace | ✓ | ✓ | ✓ (`vendor:marketplace`, default on) | — | — |
| Send / withdraw requests | ✓ | ✓ | configurable (`vendor:request`, default **off**) | — | — |
| Add manual vendor | ✓ | ✓ | — (`vendor:create`) | — | — |
| Disable / enable vendor | ✓ | ✓ | — (`vendor:edit`) | — | — |
| Remove link | ✓ | ✓ | — (`vendor:delete`) | — | — |
| Rate vendor | ✓ | ✓ | if `po:receive` | — | — |
| Raise PO to vendor | ✓ | ✓ | ✓ (`po:create`) | — | — |
| Accept / decline lab requests | — | — | — | ✓ | — |
| See a lab's POs | ✓ | own lab | own lab | linked labs only | — |
| Edit public profile, manage subscription | — | — | — | ✓ | — |
| Verify / reject / suspend vendors | ✓ | — | — | — | — |
| View vendor ID documents | ✓ | — | — | own | — |
| Vendor landing, register | — | — | — | — | ✓ |

### 7.2 Security

- **Tenant isolation for vendors.** Every vendor query that touches lab data goes through one helper:

  ```python
  def vendor_scope(vendor_id):
      # Supplier rows of labs where this vendor has an accepted link.
      return Supplier.query.join(LabVendorLink, LabVendorLink.supplier_id == Supplier.id).filter(
          LabVendorLink.vendor_id == vendor_id, LabVendorLink.status == 'accepted')
  ```

  POs are then `PurchaseRecord.supplier_id IN vendor_scope(...)`. No vendor route accepts an `organization_id` from the client without checking it against this scope. Tests must cover cross-lab IDOR on orders, invoices and PDFs.
- **Session separation** (§2.1). A lab cookie can never authorise `/vendor/*`, and vice versa. On every request, check `vendor_users.is_active` and the account status so a suspension takes effect immediately.
- **Account enumeration.** Register, forgot-password and login return the same response whether or not the email exists. Registration emails "you already have an account" instead of telling the browser.
- **Rate limits:** login 10/15 min per IP + email; register 5/hour/IP; document upload 20/hour; lab requests 30/day per lab and 1 open per vendor; accept/decline 60/hour.
- **Uploads:** check type by magic bytes, cap size, store in a private bucket under a generated name, serve only through `send_file` after an authorisation check, and remove EXIF metadata from images.
- **Personal data:** mask PAN and ID numbers in every UI except the admin review (`ABCDE****F`). GSTIN is public information, but the marketplace shows it masked anyway. Log access to documents.
- **Payments:** trust only signed webhooks and server-side fetches (existing rules). Never accept an amount, status or plan from the browser. Route webhooks by gateway id.
- **Marketplace data:** whitelist serializer fields (`VendorPublicSchema`), so adding a column can never leak it.
- **Abuse:** a 30-day cooldown after a decline, 14-day request expiry, and a vendor-side "block this lab" option (auto-declines future requests and is invisible to the lab).

### 7.3 Edge cases

| Case | Handling |
|------|----------|
| Same GSTIN registered twice | Refused by the partial unique index; neutral message |
| Same PAN, different GSTIN | Allowed; flagged in the admin queue |
| GSTIN state ≠ address state | Validation error, unless the vendor ticks "registered office elsewhere" (then flagged for review) |
| Vendor email equals a lab user's email | Allowed: separate identity tables and cookies |
| Lab already has a manual supplier for this vendor | Request dialog offers to link it (matched on GSTIN, then email domain, then name) |
| Two lab users request the same vendor at once | The partial unique index on open links means the second gets 409 "already requested" |
| Vendor accepts a request that was just withdrawn or expired | 409; the vendor's list refreshes |
| Vendor's subscription lapses with requests pending | Requests stay; Accept disabled until renewal; normal expiry applies |
| Payment succeeds but the webhook is late | Verify callback fetches from Razorpay and applies the state; the webhook then de-duplicates |
| Webhook arrives before our `vendor_subscriptions` row commits | Adopt using `notes.vendor_id` only after fetching the subscription from Razorpay and checking the plan id is the vendor plan |
| Card expires | Razorpay retries, then halts → "Update payment method" creates a new subscription; the halted one is cancelled after the new one activates |
| Vendor suspended mid-checkout | Checkout refuses; if a charge still lands, auto-refund and log it |
| Lab org suspended (`organizations.is_active = false`) | The vendor sees the lab as inactive; no new POs arrive |
| PO edited after its supplier is disabled | The supplier stays selectable on that PO only (§5.4) |
| Supplier record deleted by the lab while linked | Deletion only when unused (existing rule); otherwise the lab must disable or unlink |
| Vendor changes business name | Linked labs' supplier records update; **issued POs keep the name they were issued with** (PO PDFs read the supplier at render time today, so snapshot `supplier_name` / `supplier_gstin` into `purchase_records` when a PO is sent) |
| Legacy vendor misses the verification deadline | → rejected; links stay usable by labs as offline records |

---

## 8. Delivery phases

Each phase ships on its own and leaves the app working.

**Phase 0: decisions (D1–D6), Razorpay vendor plan, platform GST details.**

**Phase 1: vendor identity (about 1.5 weeks)**
- Migration (tables, `suppliers.vendor_id` / `is_active`, `plans.audience`); models
- Vendor session interface, loaders, `vendor` blueprint
- Landing nav link and `/vendor` page; register, verify email, login, forgot/reset
- Identity step, document uploads, validation (GSTIN checksum, PAN, Udyam)
- Superadmin review queue (approve / reject / suspend)
- **Lab disable/enable** and `Supplier.selectable_for` in every picker (independent of the rest, useful immediately)

**Phase 2: subscription (about 1 week)**
- Plan seed and the `audience` filter on lab pricing (release blocker)
- Checkout, verify, webhook routing, `vendor_lifecycle`, daily sweep and reminder emails
- Subscription and billing pages; GST invoice PDF and numbering

**Phase 3: marketplace and links (about 1.5 weeks)**
- Categories seed and admin CRUD
- Marketplace page, JSON search, profile preview
- Request / withdraw / accept / decline / expire; notifications; cooldown and rate limits
- Linked supplier sync and read-only identity fields; unlink
- New vendor portal: requests, labs, orders and invoices across labs; dashboard

**Phase 4: migration and removal (about 0.5 week)**
- Migrate legacy portal accounts (§1.3) in staging with a copy of production data, then production
- Remove invitation code, the supplier branches in lab auth, the auth.html vendor panels, and the `supplier` role
- One release later: drop `supplier_invitations` and `suppliers.portal_user_id`

**Phase 5: ratings and polish**
- Ratings after received POs; rating filter; denormalised averages
- Full-text search index if needed

---

## 9. Testing checklist

Add `tests/test_vendor_portal.py`, `tests/test_vendor_billing.py`, `tests/test_marketplace.py`, and rewrite `tests/test_supplier_portal.py`. Use the existing in-memory SQLite + `StaticPool` fixtures from `tests/test_module_pages.py`.

**Authentication separation**
- [ ] A lab session cookie gets a redirect to `/vendor/login` on every `/vendor/*` route
- [ ] A vendor session gets the lab login on every lab route
- [ ] The same email can exist as a lab user and a vendor user; each signs in only to its own side
- [ ] The lab login has no vendor panel, and a vendor's credentials there get the generic error
- [ ] Suspending a vendor ends their next request with a sign-out

**Registration and verification**
- [ ] Valid GSTIN accepted; wrong check digit, unknown state code and bad format rejected
- [ ] PAN derived from GSTIN; PAN holder-type rule enforced
- [ ] Duplicate GSTIN refused; same PAN flagged, not refused
- [ ] Document uploads: wrong magic bytes, more than 5 MB, more than 4 files all refused
- [ ] Unverified email cannot submit for review
- [ ] Approve / reject (reason required) / suspend / reinstate transitions, with illegal transitions refused
- [ ] Every admin action is audit-logged

**Subscription**
- [ ] Lab pricing page and lab checkout never show or accept the vendor plan
- [ ] Checkout refused with a live subscription or when suspended
- [ ] Webhook routes vendor events to vendor subscriptions and lab events to lab subscriptions
- [ ] Redelivered and out-of-order events don't double-count payments or move dates backwards
- [ ] Listed while paid, still listed during grace, hidden after grace; hidden when cancelled after `paid_through`
- [ ] `pending` and `halted` banners; update-payment-method flow retires the halted subscription
- [ ] Invoice numbers are sequential with no gaps under concurrent payments; invoice totals add up

**Marketplace and links**
- [ ] Search returns only verified + listed + entitled vendors; the filters work; no private fields in the JSON
- [ ] Request: one open per pair (409 on a second); cooldown after decline (429); rate limit per lab
- [ ] Accept creates or links exactly one supplier record and syncs its identity fields
- [ ] Accept refused when the vendor isn't subscribed or verified, or the request was withdrawn or expired
- [ ] Expiry sweep moves stale requests to `expired`
- [ ] Disabled supplier missing from every picker (PO create, PO edit, item request, inventory form) but kept on a PO that already uses it
- [ ] Unlink revokes vendor access immediately; the lab keeps its records

**Vendor data isolation**
- [ ] A vendor cannot open another lab's PO, invoice or PDF by changing IDs (404 for each)
- [ ] After unlink, the vendor gets 404 on that lab's orders
- [ ] After disable, the vendor still sees open POs from that lab but no new ones arrive

**Migration**
- [ ] Each legacy portal supplier becomes one vendor account, user (password still works) and accepted link
- [ ] Delivery updates and invoices keep their author through `vendor_user_id`
- [ ] Pending invitations discarded and the lab notice shown once
- [ ] Running the migration twice changes nothing

**Regression**
- [ ] Full existing suite passes (currently 195 tests)
- [ ] PO PDF, bills, receiving and financial reports unchanged for manual vendors
