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
before enabling subscription checkout. The application bootstrap creates only
missing tables and compatibility columns; it does not replace a reviewed
database migration.

To restrict organization memberships to one Admin and standard Users, back up
the database and run `migrations/20261201_organization_admin_user_roles.sql`
once before deploying this role change.

Before deploying super-admin user bans, back up the database and run
`migrations/20261201_superadmin_user_bans.sql` once.

For supplier portal accounts and invoices, apply
`migrations/20261202_supplier_portal.sql` once after the base tables exist.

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

Set the Razorpay webhook URL to:

```text
https://<your-render-service>.onrender.com/billing/webhooks/razorpay
```

Subscribe to `subscription.activated` at minimum. LabCore intentionally does
not grant paid access until it receives this signed event.
