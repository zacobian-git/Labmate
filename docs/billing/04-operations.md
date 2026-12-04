# Billing — configuration, migration and Render deployment

## Environment variables

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `DATABASE_URL` | yes | — | PostgreSQL URL. The only database setting; there is no fallback. |
| `RAZORPAY_KEY_ID` | yes | — | `rzp_test_…` in test mode, `rzp_live_…` in live mode. The only Razorpay value sent to browsers. |
| `RAZORPAY_KEY_SECRET` | yes | — | Server-only. Signs API calls and verifies Checkout callbacks. |
| `RAZORPAY_WEBHOOK_SECRET` | yes | — | Server-only. The secret entered when creating the webhook in the Razorpay dashboard. |
| `BILLING_GRACE_DAYS` | no | `5` | Days a paid plan stays in force past its paid period while a renewal is retried or its webhook is late. |
| `BILLING_CHECKOUT_TTL_HOURS` | no | `24` | How long a started checkout can be paid before it expires. |
| `RAZORPAY_SUBSCRIPTION_TOTAL_COUNT` | no | `60` | Monthly cycles per subscription (max 100). |
| `RAZORPAY_SUBSCRIPTION_YEARLY_TOTAL_COUNT` | no | `10` | Annual cycles per subscription (max 10). |
| `BILLING_ASYNC_SIDE_EFFECTS` | no | `true` | Run post-webhook emails and Razorpay cancellations in a background thread. |
| `AUTO_INIT_DB` | no | `false` | Leave off. Schema changes go through `migrations/`. |
| `MAIL_*` | no | — | Billing emails (activated, payment failed, past due, cancelled) are sent only if mail is configured. |

Test and live keys belong to separate Razorpay modes with separate plans,
subscriptions and webhooks. Never mix a test key with live plan ids.

## First deployment of this billing version

1. **Back up the database** (Render dashboard → PostgreSQL → Backups, or `pg_dump`).
2. **Apply the migration** from your machine or a Render shell:
   ```bash
   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f migrations/20261204_subscription_lifecycle.sql
   ```
   It is additive and idempotent, and it deletes nothing. If it prints a NOTICE about
   organisations with more than one live subscription, review the listed rows
   (cancel duplicates in the Razorpay dashboard and set the local row to
   `replaced`), then run the file again to add the index.
3. **Deploy the code.**
4. **Create the plans** (Render shell, or locally with the production `DATABASE_URL`):
   ```bash
   flask billing seed-plans                 # adds Free / Lab / Pro; never edits existing rows
   flask billing seed-plans --retire-legacy # optional: stop selling the old plans
   flask billing sync-plans                 # creates the Razorpay plans for the keys in this environment
   ```
   Existing subscribers on retired plans keep them and keep renewing.
5. **Configure the Razorpay webhook** (Dashboard → Account & Settings → Webhooks):
   - URL: `https://<your-service>.onrender.com/billing/webhooks/razorpay`
   - Secret: the value of `RAZORPAY_WEBHOOK_SECRET`
   - Events: `subscription.authenticated`, `subscription.activated`, `subscription.charged`,
     `subscription.pending`, `subscription.halted`, `subscription.cancelled`, `subscription.completed`,
     `subscription.updated`, `subscription.paused`, `subscription.resumed`, `payment.failed`,
     `refund.processed`
6. **Reconcile existing subscriptions** once, to replace the migrated dates with Razorpay's:
   ```bash
   flask billing reconcile
   ```

## Daily reconciliation (recommended)

`flask billing reconcile` expires abandoned checkouts, fetches subscriptions
whose renewal is due or overdue (repairing any missed webhook), and retries
failed cancellations of replaced subscriptions. Entitlements are date-based,
so access is correct without it; it repairs status and payment history.

On Render, add a **Cron Job** service with the same repository, environment
variables and build command:

```text
Schedule: 30 0 * * *          (daily, 06:00 IST)
Command:  flask --app wsgi billing reconcile
```

Render cron jobs are a paid service type. Without one, run the command
manually after any webhook outage.

## Refunds

```bash
flask billing refund pay_XXXXXXXX                 # full refund; plan stays until the paid date
flask billing refund pay_XXXXXXXX --amount 100    # partial refund in rupees
flask billing refund pay_XXXXXXXX --end-access    # refund, cancel at Razorpay, end paid access today
```

The payment row is updated when Razorpay sends `refund.processed`.

## Test-mode checklist before going live

Run these against the deployed service with **test keys**. Use Razorpay's test
cards and UPI ids from its documentation. After each step, check the billing page
and the `billing_events` table.

| # | Scenario | Expected |
|---|---|---|
| 1 | Subscribe to Lab monthly with a test card | Checkout shows ₹352.82; plan becomes Lab only after the success message; payment listed as Paid |
| 2 | Close Checkout without paying | "You have not been charged"; still Free; billing page offers "Complete payment" |
| 3 | Use a failing test card | Error shown; still Free |
| 4 | Resend a delivered webhook (Dashboard → Webhooks → event → Resend) | `billing_events` shows one row; no second payment |
| 5 | Edit a byte of a webhook body with curl, same signature | HTTP 400 |
| 6 | Temporarily set a wrong webhook secret, pay, restore it, run `flask billing reconcile` | Plan activates after reconcile |
| 7 | Upgrade Lab → Pro on the card subscription | Prorated charge at Razorpay; plan switches after `subscription.updated` |
| 8 | Downgrade Pro → Lab | Billing page shows the scheduled change; no immediate charge |
| 9 | Subscribe with UPI, then change plan | New checkout that starts after the paid period; the old one is cancelled at cycle end |
| 10 | Stop renewal | Plan stays until the paid-through date; then Free |
| 11 | In test mode, trigger a renewal charge (short test plan or Razorpay's test tools) | `paid_through` moves forward on the same subscription |
| 12 | `flask billing refund <pay_id> --amount 1` | Payment shows "Partly refunded" after `refund.processed` |
| 13 | Log in as a standard user | Cannot reach /billing or start checkout |

Then switch to live keys, set the live webhook, run `flask billing sync-plans`
against production, and make one real low-value purchase before announcing.
