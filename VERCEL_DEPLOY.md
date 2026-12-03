# Deploy LabCore to Vercel with Supabase

This repository is a Flask application deployed as one Vercel Python Function.
Vercel loads `wsgi:app` (also declared in `pyproject.toml`); Python 3.12 is
selected by `.python-version`. No Gunicorn start command or custom build
command is needed.

## 1. Create the Supabase project and database

1. Create a Supabase project and save its database password somewhere secure.
2. In the project dashboard, open **Connect** and choose **Transaction pooler**.
   Copy the connection string shown there. Vercel Functions are serverless, so
   use the transaction pooler (normally port `6543`), not a direct connection.
3. Replace the password placeholder with your database password. URL-encode
   reserved characters in the password. Keep the Supabase-provided pooler host
   and username exactly as shown; the username differs from a direct connection.
4. Ensure the URL uses `postgresql://` and TLS, for example by retaining or
   adding `?sslmode=require` as appropriate for the copied URL. The app maps
   this scheme to its installed `psycopg2` driver. Do not commit the URL.

Supabase's SQL editor is where you can run SQL steps below. The application
stores its own users and data in PostgreSQL; Supabase Auth is not used for
application login.

## 2. Create Supabase Storage buckets

In **Storage**, create these buckets with the exact names:

| Bucket | Visibility |
| --- | --- |
| `avatars` | Public |
| `logos` | Public |
| `msds` | Private |
| `bills` | Private |
| `task_attachments` | Private |

The app's server uses the service-role credential for storage operations. Never
put that credential in browser JavaScript or a variable prefixed with
`NEXT_PUBLIC_`. Private files are served using signed URLs. Public visibility
is needed only for avatars and logos.

## 3. Import the repository into Vercel

1. Push the project to GitHub if it is not already there.
2. In Vercel, choose **Add New → Project**, import the repository, and leave the
   **Root Directory** at the repository root.
3. Keep the detected Python settings. Do not set a Node.js build command,
   Gunicorn start command, or `build.sh` as Vercel's Build Command.
4. Add the environment variables below in **Project → Settings → Environment
   Variables**. Start with **Production**; add **Preview** separately if
   previews should use a separate database and storage project.

| Variable | Value |
| --- | --- |
| `FLASK_ENV` | `production` |
| `SECRET_KEY` | A new, long random secret; generate one with `node -e "console.log(require('crypto').randomBytes(48).toString('base64url'))"` and do not reuse a local or Render value. |
| `DATABASE_URL` | Supabase **Transaction pooler** PostgreSQL URL from Step 1, with TLS enabled. |
| `SESSION_COOKIE_SECURE` | `true` |
| `STORAGE_BACKEND` | `supabase` |
| `SUPABASE_URL` | Project URL from **Project Settings → API**. |
| `SUPABASE_SERVICE_ROLE_KEY` | Server-only service-role key from **Project Settings → API**. |
| `AUTO_INIT_DB` | `true` for the first deployment only; change it to `false` after the initial schema is created. |

Add these only if using the corresponding features:

| Feature | Variables |
| --- | --- |
| Email | `MAIL_SERVER`, `MAIL_PORT`, `MAIL_USE_TLS`, `MAIL_USE_SSL`, `MAIL_USERNAME`, `MAIL_PASSWORD`, `MAIL_DEFAULT_SENDER` |
| Razorpay billing | `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET` |

Vercel's environment variables are applied to new deployments. Redeploy after
adding or changing them. Do not add a `VERCEL_` prefix to the names above.

## 4. Initialize the database once

The app currently bootstraps its initial tables, compatibility columns, and
seed data through `AUTO_INIT_DB`. Keep `AUTO_INIT_DB=true` only while creating
the initial schema:

1. Deploy once with all required variables set.
2. Open `https://<your-deployment-domain>/health`. It must return HTTP 200 with
   `"status":"healthy"` and `"database":"connected"`.
3. In Vercel Project Settings, change `AUTO_INIT_DB` to `false` and redeploy.

Do not leave schema bootstrap enabled for normal production traffic: Vercel
instances start independently, and schema changes should be applied as a
controlled deployment operation. Back up an existing database before deploying
schema changes. For an existing installation, review and apply the applicable
SQL migrations rather than assuming `db.create_all()` updates existing tables.

Before enabling Razorpay subscriptions, run
`migrations/20260803_razorpay_billing.sql` in the Supabase SQL editor after the
base application tables exist. Review/backfill its subscription organization
ownership before validating the optional constraint described in that file.

Before deploying the two-role organization access model, back up the database
and run `migrations/20261201_organization_admin_user_roles.sql` in the Supabase
SQL editor. It keeps the oldest current Admin in each organization and converts
other legacy roles and duplicate Admin memberships to User.

For supplier portal accounts and invoices on an existing database, run
`migrations/20261202_supplier_portal.sql` in the Supabase SQL editor after the
base application tables exist. Supplier invoice files use the existing private
`bills` Storage bucket.

## 5. Deploy and verify

You can deploy from the Vercel dashboard on each push, or install/use the CLI
from the repository root:

```powershell
npx vercel
npx vercel --prod
```

Verify `/health`, then test registration/login, a database write, and a file
upload plus retrieval. If a deployment fails, inspect **Vercel → Deployments →
Function Logs** and verify the environment variables and Supabase pooler URL.
If logs report `No module named 'psycopg'`, redeploy the latest code: it selects
the declared `psycopg2-binary` driver explicitly.

## Production and serverless notes

- Production startup rejects a missing/default secret, a non-PostgreSQL
  database URL, or missing Supabase Storage credentials on Vercel. This avoids
  silently deploying with the development secret or ephemeral local storage.
- The database engine uses a small per-instance connection pool. Supabase's
  transaction pooler is still required to handle connections across serverless
  instances.
- Vercel instances and their local files are temporary. Uploads use Supabase
  Storage; `/tmp` and the deployment filesystem are not durable storage.
  Existing `app/static` assets remain bundled with the Flask app, but user
  uploads and profile pictures are excluded from the function bundle.
- The in-memory notification broker and endless Server-Sent Events stream
  cannot work reliably across independent Vercel instances. The SSE connection
  is disabled on Vercel; the notifications list still loads when opened.
- A Vercel Function handles requests, not a persistent Flask server. Background
  jobs and scheduled work need an external worker/queue or a Vercel Cron Job.
- `vercel.json` caps the function at 60 seconds and excludes tests, logs,
  uploads, bytecode, and environment files from the function bundle.
