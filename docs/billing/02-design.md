# Subscription billing — design

## Principle

Paid access follows **money Razorpay has confirmed**, nothing else. The browser
only sends a plan id. Prices, plans and organisations are resolved on the
server; activation, renewal and expiry are driven by signed webhooks or by
server-to-server fetches made with the key secret.

## Code map

| Module | Responsibility |
|---|---|
| `app/billing/pricing.py` | GST and totals (`quote`), annual saving. Decimal, rounded half-up to the paisa. |
| `app/billing/razorpay_service.py` | The only code that talks to Razorpay (plans, subscriptions, payments, refunds, checkout signature). |
| `app/billing/service.py` | Customer actions: start checkout, change plan, cancel, confirm checkout. Validates plan and price. Grants nothing. |
| `app/billing/lifecycle.py` | State machine: applies Razorpay state to local rows (ordering, idempotency, retiring superseded subscriptions). |
| `app/billing/webhook.py` | Signature check on the raw body, event ledger, transaction per event. |
| `app/billing/access.py` | Entitlement: which plan's limits apply today. Read-only. |
| `app/billing/effects.py` | After-commit work: Razorpay cancellation of replaced subscriptions, emails. |
| `app/billing/cli.py` | `flask billing seed-plans / sync-plans / reconcile / refund`. |
| `app/billing/routes.py` | Pages and JSON endpoints (thin). |

## Database

```
organizations 1─* subscription *─1 plans            (plan_id, pending_plan_id)
                    │  └─ replaces_id → subscription   (plan change via a new mandate)
                    1─* payments                        (payment_id unique)
organizations 1─* billing_events *─0..1 subscription  (event_id unique)
```

| Table | Key additions (migration `20261204_subscription_lifecycle.sql`) |
|---|---|
| `plans` | `code` (unique), `tier`, `description`, `tax_percent`, `max_items`, `is_public`, `sort_order`, `razorpay_amount` (paise the Razorpay plan charges) |
| `subscription` | `paid_through`, `paid_count`, `amount`, `payment_method`, `razorpay_customer_id`, `razorpay_plan_id`, `cancel_at_period_end`, `remote_cancel_pending`, `replaces_id`, `checkout_expires_at`, `activated_at`, `ended_at`, `last_event_at`, `last_synced_at`, `failure_reason`; partial unique index **one live subscription per organisation** |
| `payments` | `organization_id`, `razorpay_invoice_id`, `razorpay_order_id`, `amount_refunded`, `failure_reason`, `paid_at` |
| `billing_events` (new) | Webhook idempotency ledger (`x-razorpay-event-id`) and audit log of user/system billing actions, with the raw payload |

Razorpay customers: Razorpay's create-subscription API does not take a
customer id; it attaches the customer when the mandate is authorised. LABCORE
stores that `customer_id` from the subscription entity, so no separate
customer-creation call is needed.

## States

| State | Meaning | Paid access |
|---|---|---|
| `created` | Checkout started, not paid | No |
| `authenticated` | Mandate authorised; first charge not yet (future start) | No |
| `active` | Billing; access follows `paid_through` | Until `paid_through` + grace |
| `pending` | Renewal failed, Razorpay retrying ("payment failed") | Until `paid_through` + grace |
| `halted` | Retries exhausted ("past due") | Until `paid_through` + grace |
| `paused` | Paused at Razorpay | Until `paid_through` |
| `cancelled` / `completed` | Ended | Until `paid_through`, no grace |
| `expired` | Checkout never paid | No |
| `replaced` | Superseded by the organisation's newer subscription | Until its successor is live |
| Refunded | Payment-level: `payments.status` = `refunded` / `partially_refunded`. `flask billing refund --end-access` also ends access. | — |

Transitions only come from Razorpay entities. Terminal: `cancelled`,
`completed`, `replaced`. Everyone else falls back to the free plan.

`paid_through` only advances when Razorpay's `paid_count` increases, i.e. when
a cycle was actually charged. A subscription that is `active` but has never
been charged unlocks nothing.

## Flows

**New subscription**
1. `POST /billing/subscribe {plan_id}` → plan active? Razorpay plan exists and charges exactly `quote(plan).total_paise`? Organisation row locked; an open checkout for the same plan is reused (double clicks).
2. Razorpay subscription created with `notes` = org, plan, user and `expire_by` (24 h). Local row `created`.
3. Checkout.js collects the payment. Its callback goes to `POST /billing/checkout/confirm`: the signature is checked against **the server's** subscription id and organisation, then the subscription is fetched from Razorpay and applied. The page polls `GET /billing/status`.
4. Webhooks `subscription.activated` / `subscription.charged` apply the same state independently. Whichever arrives first wins; the other is a no-op.

**Renewal**: `subscription.charged` → `paid_count` up → `paid_through` = new `current_end`, payment row added.
**Failed renewal**: `subscription.pending` → failed payment stored, email; `subscription.halted` after retries. Access continues for `BILLING_GRACE_DAYS` past `paid_through`, then free.
**Delayed webhook**: the grace period covers it; `flask billing reconcile` fetches anything overdue.
**Upgrade / downgrade, card mandate**: `PATCH` the subscription (`schedule_change_at` = `now` for upgrades, which Razorpay prorates; `cycle_end` for downgrades). `pending_plan_id` shows the request; the plan switches on `subscription.updated`.
**Change, UPI / e-mandate** (Razorpay cannot edit these): new subscription with `start_at` = day after `paid_through`, `replaces_id` = old. On its `authenticated` event the old one is cancelled at cycle end; on activation the old row becomes `replaced`. No overlapping charges.
**Cancel**: `cancel_at_cycle_end`; access until `paid_through`; move to free afterwards.
**Re-subscribe**: an ordinary new checkout.
**Refund**: `flask billing refund PAYMENT_ID [--amount] [--end-access]`; `refund.processed` updates the payment.

## Webhook processing

1. HMAC-SHA256 of the raw body with `RAZORPAY_WEBHOOK_SECRET`, constant-time compare. Invalid → 400, nothing stored.
2. Look up `billing_events.event_id` (`x-razorpay-event-id`). Already processed → 200 `duplicate`.
3. One transaction: lock the subscription row (`SELECT … FOR UPDATE`), apply, record payment, mark the event processed, commit.
4. Error → rollback, event marked `failed`, **500** so Razorpay retries (it retries for 24 h).
5. After commit, in a background thread: cancel replaced subscriptions at Razorpay, send emails. The response does not wait for them (Razorpay's timeout is 5 s).

Ordering: an event older than the newest applied (`created_at` vs `last_event_at`) cannot change status, plan or schedule; billing dates and `paid_count` only move forward; payments are unique by id.

## Security checklist

| Requirement | How |
|---|---|
| Webhook authenticity | Raw-body HMAC; secret only in env |
| No frontend activation | Callback is verified, then state is fetched from Razorpay; access needs `paid_count` |
| No client prices | Body may only carry `plan_id`; amount from DB, checked against the Razorpay plan's amount |
| Organisation isolation | Every lookup filters by `g.org`; callback and status 404 for other organisations |
| Admin only | All billing actions require the organisation admin |
| Idempotency | Unique `event_id`, `payment_id`, `subscription_id`; one-live-per-org index |
| Duplicate purchases | Org row lock + reuse of the open checkout |
| Audit | `billing_events` for every webhook, user action and system change |
| Secrets | Only `RAZORPAY_KEY_ID` reaches the browser; errors shown to users never include gateway messages |
