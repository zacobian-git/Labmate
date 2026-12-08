# LABCORE

Multi-tenant lab inventory management built with Flask. Deployment guides:
[VERCEL_DEPLOY.md](VERCEL_DEPLOY.md) (production: Vercel + Supabase). Billing: [docs/billing/](docs/billing/).

## Database schema

`migrations/supabase_schema.sql` is the whole schema in one idempotent file,
generated from the models: run it on an empty or an existing database (after a
backup). Regenerate it after any model change:

```bash
python scripts/export_supabase_schema.py
```

It is the only SQL file: it also upgrades data from older versions of the app in
place (for example legacy roles and plans), so there is no chain of dated
migrations to apply in order.

## Scheduled work

One daily pass repairs billing from Razorpay, sends supplier renewal and lapse
notices, and clears old rate-limit records. On Vercel it runs through Vercel Cron
(`GET /internal/cron/daily`, protected by `CRON_SECRET`). To run it by hand:
`flask billing reconcile` and `flask vendors sweep`.

## Super admin (platform console)

A super admin runs the whole platform. They belong to **no organisation**: the
account is a profile with `is_super_admin = true` and no membership. Organisation
roles (`admin`, `user`) never grant super admin access.

### Create one

Super admins can only be created from the command line, never through
registration or any web form:

```bash
flask create-superadmin owner@example.com            # prompts for a password (12+ characters)
flask create-superadmin owner@example.com --promote  # existing account that belongs to no organisation
```

The columns it needs are in `migrations/supabase_schema.sql`. Running that file
does not make anyone a super admin: any legacy `super_admin` organisation
membership becomes a plain `user` membership with no platform access.

### Use it

Sign in at `/login`. You land on `/superadmin`. Anyone else who opens a
`/superadmin` page gets a 404.

| Section | Page | What you can do |
|---|---|---|
| Overview | Dashboard | KPIs (organisations, users, active and cancelled subscriptions, monthly recurring revenue, 30-day revenue, vendor approvals, failed payments), a **Needs attention** list, weekly sign-ups chart, recent actions |
| | Search | One box for organisations, users and vendors. Press `/` anywhere |
| Tenants | Organisations | Search and filter, **bulk suspend / reactivate**, CSV export. Open one to suspend, **enable (extend / change plan)** or **disable (cancel)** its subscription, or delete it (soft) |
| | Users | Search and filter, **bulk ban / unban / force reset**, CSV export. Open one to ban, force a reset, mark the email verified, or sign in as the user |
| Revenue | Payments & subscriptions | Every payment and subscription across organisations, with filters |
| | Plans | Subscribers per plan. Hide a plan from the pricing page or retire it (existing subscribers keep it) |
| Marketplace | Vendor approvals, billing, categories | Approve, reject or suspend suppliers |
| Platform | Settings | **Announcement banner** for every user, **maintenance mode** (only super admins can use the app), open or close **lab / vendor sign-ups** |
| | Audit log | Every console action, filterable, with CSV export |
| | Security | Turn on two-factor sign-in (TOTP). Recommended |

The platform settings table is in `migrations/supabase_schema.sql`.

Every action is a POST with CSRF protection and a confirmation dialog, and is
written to `audit_logs` (action prefixed `platform.`) with your id and IP address.

### What the actions do

- **Ban** and **suspend** take effect on the user's next request: open sessions
  are signed out and sign-in shows the reason. Deleting an organisation works the
  same way, and no data is removed.
- **Force password reset** signs the user out and emails a reset link. They
  cannot sign in until they set a new password.
- **Cancel subscription** cancels renewal **at Razorpay** (at the end of the paid
  period, like a customer cancellation) and ends any access you granted. When the
  paid period ends, the organisation keeps its data but is limited to the free
  plan's limits.
- **Extend** and **change plan** grant a plan without payment until a date
  (`organizations.access_until`). The grant applies only when no paid subscription
  does. Customers paying through Razorpay change plan from their own billing page.
- **Sign in as user** shows a purple banner with **Return to super admin**. The
  start and end are audited, and actions taken meanwhile are recorded as that user.
- Super admins cannot ban, reset or impersonate themselves or each other.

### Safeguards

- `/login` is rate-limited: 10 attempts per IP and email, and 50 per IP, every 15
  minutes. On Vercel the counts are kept in the database (`rate_limit_hits`), so
  they hold across instances. Set `RATE_LIMITS=false` to turn this off (tests only).
- Subscription status is never stored twice. It is derived from the billing
  tables (`app/billing/access.py`).

Code: [app/superadmin/](app/superadmin/). Tests: `pytest tests/test_superadmin.py`.
