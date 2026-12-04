# Deploying LabCore on Render

The included `render.yaml` creates a Python web service with the following
commands:

```text
Build: pip install -r requirements.txt
Start: gunicorn --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 120 --access-logfile - --error-logfile - wsgi:app
```

Before deploying, set these Blueprint values in the Render dashboard:

- `DATABASE_URL` to a PostgreSQL connection URL. Prefer the Render internal
  connection URL when both services are eligible for private networking.
- `SECRET_KEY`, `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, and
  `RAZORPAY_WEBHOOK_SECRET`.
- Mail credentials only if email delivery is enabled.

On an existing database, run `migrations/20260803_razorpay_billing.sql` once
before enabling subscription checkout. `AUTO_INIT_DB` is `false` in `render.yaml`:
the application never changes the schema at startup, so apply each file in
`migrations/` with `psql "$DATABASE_URL" -f …` before deploying the code that
needs it.

To restrict organization memberships to one Admin and standard Users, back up
the database and run `migrations/20261201_organization_admin_user_roles.sql`
once before deploying this role change.

Before deploying super-admin user bans, back up the database and run
`migrations/20261201_superadmin_user_bans.sql` once.

For supplier portal accounts and invoices, apply
`migrations/20261202_supplier_portal.sql` once after the base tables exist.

The December 2026 releases also need, in this order:
`migrations/20261203_member_permissions.sql`,
`migrations/20261203_settings_options.sql`,
`migrations/20261203_performance_indexes.sql` and
`migrations/20261204_subscription_lifecycle.sql`. Each is idempotent, so a file
that was already applied by the old startup bootstrap is safe to run again.

## File uploads

Render's free web service filesystem is ephemeral. The supplied configuration
uses `/tmp/labcore_uploads`, so uploaded files disappear when the service
restarts or redeploys. For production uploads, either use object storage or
move to a paid Render service, attach a disk, and set `UPLOAD_FOLDER` to a
directory below that disk's mount path (for example `/var/data/uploads`).
Supplier invoice PDFs are kept outside the public static directory; set
`PRIVATE_UPLOAD_FOLDER` to a durable directory on the attached disk (for
example `/var/data/private_uploads`) or configure Supabase Storage.

## Razorpay

Subscription billing setup is in `docs/billing/04-operations.md`: the
environment variables, the `20261204_subscription_lifecycle.sql` migration,
`flask billing seed-plans` / `sync-plans`, the webhook URL and the events to
subscribe to, and an optional daily `flask billing reconcile` cron job.

The webhook URL is:

```text
https://<your-render-service>.onrender.com/billing/webhooks/razorpay
```

LabMate grants a paid plan only after Razorpay confirms the payment, through a
signed webhook or a server-side fetch.

## Vendor portal and marketplace

Suppliers register and sign in at `/vendor` (separate cookie, separate accounts).
Once, on deploy:

1. Run `migrations/20261205_vendor_marketplace.sql` (the app also creates the
   tables on startup). Or run `migrations/supabase_schema.sql` instead: one file
   with every table, column and index of the app, safe on an empty or an
   existing database. Regenerate it after model changes with
   `python scripts/export_supabase_schema.py`.
2. `flask billing seed-plans`, then `flask billing sync-plans`: this adds the
   `vendor_monthly` plan and creates its ₹100 Razorpay plan. The same webhook
   URL handles vendor payments.
3. `flask vendors seed-categories` (also done automatically when the table is empty).
4. `flask vendors migrate-portal-accounts --dry-run`, check the numbers, then run
   it without `--dry-run`. It moves invitation-portal suppliers to vendor
   accounts (same email and password) and emails them the new sign-in address.
5. Add a daily cron job: `flask vendors sweep` (renewal reminders, lapse notices,
   request expiry, legacy verification deadline).

Environment: `PLATFORM_LEGAL_NAME`, `PLATFORM_GSTIN` and `PLATFORM_ADDRESS`
(printed on vendor GST invoices); optional `VENDOR_GRACE_DAYS` (3),
`VENDOR_PLAN_GST_PERCENT` (18), `VENDOR_INVOICE_PREFIX` (LCV).
Approve vendors at `/superadmin/vendors` (platform admins only).

Do **not** run `migrations/20261210_vendor_accounts_migrate.sql` yet; it belongs
to the later release that removes the old invitation columns from the code.
