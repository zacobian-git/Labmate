# Deploy LABCORE to Vercel with Supabase

LABCORE runs on Vercel as one Python Function (`wsgi:app`, declared in
`pyproject.toml`; Python 3.12 from `.python-version`). Data lives in Supabase
Postgres, files in Supabase Storage. Work through the steps in order; each one
says how to check it.

## 1. Supabase: database

1. Create a Supabase project and keep its database password safe.
2. **Connect → Transaction pooler**: copy the connection string (port `6543`).
   Serverless functions must use the pooler, not a direct connection. Put your
   password in it (URL-encode special characters) and keep `?sslmode=require`.
   This is `DATABASE_URL`.
3. **SQL Editor**: paste and run `migrations/supabase_schema.sql`.
   It creates every table, column and index, turns on Row Level Security (which
   blocks Supabase's public REST API; the app is not affected), and is safe to run
   again. Check: **Table Editor** lists 52 tables.

> The schema file is generated from the models. After changing a model, run
> `python scripts/export_supabase_schema.py` and commit the result.

## 2. Supabase: storage buckets

**Storage → New bucket**, with these exact names:

| Bucket | Visibility | File size limit | Allowed MIME types | Holds |
|---|---|---|---|---|
| `avatars` | Public | 500 KB | `image/jpeg, image/png, image/gif` | profile pictures |
| `logos` | Public | 500 KB | `image/jpeg, image/png, image/webp, image/gif, image/svg+xml` | organisation and supplier logos |
| `msds` | Private | 500 KB | `application/pdf, image/jpeg, image/png, application/msword, application/vnd.openxmlformats-officedocument.wordprocessingml.document` | safety data sheets |
| `bills` | Private | 500 KB | same as `msds` | bills, supplier invoices, supplier verification documents |
| `task_attachments` | Private | 500 KB | any | task files |

The app enforces the same limits before uploading (`MAX_UPLOAD_BYTES` and
`BUCKET_MIME_TYPES` in `app/services/storage.py`). If you change a bucket's
settings, change those too, or users get an unexplained failed upload.

Private files are only ever served through the app (signed URLs or streamed),
using the server-side service-role key.

## 3. Vercel: project and environment variables

Import the repository in Vercel (**Add New → Project**), keep the root
directory and the detected Python settings, no build command. Then add these in
**Settings → Environment Variables** (Production):

**Required**

| Variable | Value |
|---|---|
| `FLASK_ENV` | `production` |
| `SECRET_KEY` | 48+ random characters: `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Never reuse a local one. |
| `DATABASE_URL` | the pooler URL from step 1 |
| `STORAGE_BACKEND` | `supabase` |
| `SUPABASE_URL` | **Project Settings → API → Project URL** |
| `SUPABASE_SERVICE_ROLE_KEY` | **Project Settings → API → service_role** (server only, never in browser code) |
| `APP_BASE_URL` | your public address, e.g. `https://app.labcore.in`. Every email links here. |
| `CRON_SECRET` | another long random string. Vercel sends it to the daily job (step 6). |
| `AUTO_INIT_DB` | `false`. The schema comes from step 1, never from app startup. |

**Email** (sign-up verification, password resets, supplier notices):
`MAIL_SERVER`, `MAIL_PORT`, `MAIL_USE_TLS`, `MAIL_USE_SSL`, `MAIL_USERNAME`,
`MAIL_PASSWORD`, `MAIL_DEFAULT_SENDER`.

**Payments** (Razorpay **live** keys for production):
`RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`.
Optional: `RAZORPAY_PROXY_URL` (`http://user:pass@host:port`). Razorpay accepts
live-key API calls only from allow-listed IPs, and Vercel functions have no
fixed outbound IP. Point this at a static-IP proxy (for example QuotaGuard
Static or Fixie) and allow-list the proxy's IPs in Razorpay. Only Razorpay API
calls use it; Checkout in the browser and incoming webhooks are not affected.

**Supplier GST invoices**: `PLATFORM_LEGAL_NAME`, `PLATFORM_GSTIN`,
`PLATFORM_ADDRESS`. Optional: `VENDOR_GRACE_DAYS` (3),
`VENDOR_PLAN_GST_PERCENT` (18), `VENDOR_INVOICE_PREFIX` (LCV).

Set automatically on Vercel, no action needed: secure cookies, HTTPS links,
`RATE_LIMIT_STORE=database` (sign-in limits shared by all instances).

The app refuses to start in production with a missing or weak `SECRET_KEY`, a
non-Postgres `DATABASE_URL`, or local file storage, so a misconfiguration fails
loudly in **Deployments → Function logs** instead of losing data.

Deploy. Check: `https://<your-domain>/health` returns `"status":"healthy"` and
`"database":"connected"`.

## 4. One-time setup from your computer

Run these locally with the **production** values in your shell (not in `.env`
files you commit). In PowerShell: `$env:DATABASE_URL = "<pooler URL>"`, plus
`$env:RAZORPAY_KEY_ID` and `$env:RAZORPAY_KEY_SECRET` (live keys).

```bash
flask billing seed-plans          # lab plans + the ₹100 supplier plan
flask billing sync-plans          # creates the matching plans in Razorpay (live)
flask vendors seed-categories     # supplier categories
flask create-superadmin you@yourdomain.com   # prompts for a password (12+ characters)
```

`create-superadmin` is the only way to create the platform owner; there is no
web form for it. After signing in at `/login` you land on `/superadmin`. Turn on
two-factor sign-in under **Security** right away.

## 5. Razorpay webhook

Razorpay Dashboard (live mode) → **Settings → Webhooks → Add**:

- URL: `https://<your-domain>/billing/webhooks/razorpay` (lab and supplier payments share it)
- Secret: the same value as `RAZORPAY_WEBHOOK_SECRET`
- Events: `subscription.authenticated`, `subscription.activated`,
  `subscription.charged`, `subscription.pending`, `subscription.halted`,
  `subscription.cancelled`, `subscription.completed`, `subscription.updated`,
  `subscription.paused`, `subscription.resumed`, `payment.failed`,
  `refund.processed`

A paid plan is granted only after Razorpay confirms the payment (signed webhook
or server-side fetch), never from the browser.

## 6. Daily job (Vercel Cron)

`vercel.json` calls `GET /internal/cron/daily` every day at 00:30 UTC (06:00
IST). With `CRON_SECRET` set, Vercel sends it as a bearer token; without it the
endpoint does not exist. One run:

- repairs billing from Razorpay (abandoned checkouts, missed webhooks, pending cancellations);
- sends supplier renewal reminders and lapse notices, expires old lab requests;
- deletes rate-limit records older than a day.

Check: **Settings → Cron Jobs** lists it; after a run, the function log shows
`Daily cron: {...}`. You can trigger it by hand with
`curl -H "Authorization: Bearer $CRON_SECRET" https://<your-domain>/internal/cron/daily`.

## 7. Smoke test

1. Register a lab at `/login` → Register; verify the email; add an inventory item.
2. Upload a file (item MSDS or a bill) and open it again.
3. Register a supplier at `/vendor/register`, verify, submit the business details;
   approve it in `/superadmin` → **Vendor approvals**.
4. Pay once in live mode with a small plan, then refund it with
   `flask billing refund <payment_id>` from your computer.
5. Open `/superadmin`: the payment and the audit entries are there.

## Updating an existing database

Back up first (**Database → Backups**). Then run `migrations/supabase_schema.sql`
again: it adds what is missing, upgrades data from older versions in place
(legacy roles, plans and subscriptions), and never drops a table, column or row.
If it prints a NOTICE about organisations with more than one live subscription,
cancel the duplicates in Razorpay, mark the local rows `replaced`, and run it again.

## How it behaves on serverless

- Instances start and stop on demand; nothing is kept on local disk. Uploads go to
  Supabase Storage, sessions are signed cookies, rate limits are in the database.
- Live notifications (Server-Sent Events) are off on Vercel; the notification
  list still loads when opened.
- Requests time out after 60 seconds (`vercel.json`). The daily job processes at
  most 50 subscriptions per pass (`CRON_BATCH_LIMIT`), so it stays inside that.
- Maintenance mode (super admin → **Settings**) keeps `/health`, sign-in, the
  Razorpay webhook and the daily job working.
