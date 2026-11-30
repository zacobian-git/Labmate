# Deploying LabCore on Vercel

Vercel loads `wsgi:app` as a Python Function, as configured in `pyproject.toml`.
This avoids a name collision between the root `app.py` file and the `app/`
Python package. Runtime dependencies are declared in `pyproject.toml`; the
existing `requirements.txt` remains available for Render and local installs.
The `.python-version` selects the Python 3.12 release series. No Gunicorn start
command or custom build command is needed.

## Configure the Vercel project

Import the repository into Vercel with the repository root as the project root.
Use the default Python framework settings, then add these environment variables
for Production (and Preview if those deployments need the same services):

| Variable | Required | Notes |
| --- | --- | --- |
| `FLASK_ENV` | Yes | Set to `production`. |
| `SECRET_KEY` | Yes | Use a long, random value; do not reuse a local or Render secret. |
| `DATABASE_URL` | Yes | PostgreSQL connection URL for a managed, externally reachable database. |
| `SESSION_COOKIE_SECURE` | Yes | Set to `true` so session cookies are sent only over HTTPS. |
| `AUTO_INIT_DB` | Recommended | Set to `true` for the app's existing startup table/bootstrap behavior. |
| `STORAGE_BACKEND` | For durable uploads | Set to `supabase` and configure the two Supabase variables below. |
| `SUPABASE_URL` | For durable uploads | Supabase project URL. |
| `SUPABASE_SERVICE_ROLE_KEY` | For durable uploads | Server-only service-role key; never expose it to browser code. |
| `MAIL_SERVER`, `MAIL_PORT`, `MAIL_USE_TLS`, `MAIL_USE_SSL`, `MAIL_USERNAME`, `MAIL_PASSWORD`, `MAIL_DEFAULT_SENDER` | If using email | Configure the mail provider credentials and sender. |
| `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET` | If using billing | Configure the Razorpay API and webhook credentials. |

Set secrets in Vercel Project Settings rather than committing them to the
repository. Run the existing SQL migration
`migrations/20260803_razorpay_billing.sql` against the database before enabling
subscription checkout.

## Deploy and check

Deploy by connecting the Git repository in Vercel, or use the Vercel CLI from
the repository root:

```text
npx vercel
npx vercel --prod
```

After deployment, check `/health`. It should return a healthy status and
confirm the database connection.

## Serverless considerations

- Function instances are temporary and can be recreated at any time. The local
  filesystem (including `/tmp`) is not durable or shared between instances.
  Configure Supabase Storage for uploaded files; do not rely on local uploads
  or profile-image writes persisting between requests.
- Use a managed PostgreSQL database reachable from Vercel. A local SQLite
  database is not suitable for production serverless instances.
- Vercel's Python Function serves Flask requests, including the app's existing
  static-file routes. Keep generated or user-uploaded files out of the
  deployment bundle and use durable object storage for them.
- `vercel.json` excludes tests, logs, local uploads, bytecode caches, and
  environment files from the function bundle.
