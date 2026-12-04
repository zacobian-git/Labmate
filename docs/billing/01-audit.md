# Subscription & Razorpay billing — audit of the existing system

Audited on 2026-12-04, before any billing code was changed. Files reviewed:
`app/billing/{routes,webhook,access,razorpay_service,seed}.py`, the `plans`,
`subscription` and `payments` models, `migrations/20260803_razorpay_billing.sql`,
`app/__init__.py` (startup bootstrap), `app/config.py`, `render.yaml`,
`templates/billing/*`, and the callers of the plan checks in inventory, admin,
storage and purchasing. Razorpay behaviour was checked against the current
official documentation (Subscriptions states, webhooks, integration guide,
create/update/cancel subscription APIs, plans API, refunds).

Severity: **Critical** = money or paid access can be wrong or abused;
**High** = wrong state for real customers; **Medium** = correctness or
maintainability risk; **Low** = polish.

## What exists

| Part | Implementation |
|---|---|
| Tables | `plans` (price, period, max_user, storage_limit, features JSON, razorpay_plan_id), `subscription` (one row per gateway subscription or local `free_…` row), `payments` |
| Checkout | `POST /billing/create-subscription` creates a Razorpay subscription and returns its id to Checkout.js |
| Activation | `POST /billing/verify-payment` (browser callback) **and** the webhook can both activate |
| Webhook | `POST /billing/webhooks/razorpay`, raw-body HMAC check, payment de-duplication by `payment_id` only |
| Entitlement | `active_subscription()` → the newest row with `status = 'active'`; if none, it **inserts** a free row |
| Limits | users from `plans.max_user`; items and storage partly hard-coded by **plan name** |

## Findings

### Critical

| # | Finding | Root cause | Effect |
|---|---|---|---|
| C1 | **The browser callback activates any plan the browser names.** `/verify-payment` takes `plan_id` from the request body and activates that plan. | The checkout signature only binds `payment_id` to `subscription_id`; the plan was never checked against what Razorpay charged. | Pay for the cheapest paid plan, send the Pro `plan_id`, get Pro. If `plan_id` is missing it falls back to *any* paid plan. |
| C2 | **A paid subscription can be claimed by another organisation.** `/verify-payment` signs with the `razorpay_subscription_id` sent by the browser and never checks which organisation created it. | Razorpay requires the server-stored subscription id; there was no local record of the checkout to compare with. | A valid (payment, subscription, signature) triple from org A, replayed by an admin of org B before A's webhook arrives, activates B. |
| C3 | **Choosing the free plan leaves the customer being charged.** Selecting Starter through `/create-subscription` marks every active row (including paid) as `replaced` without cancelling the Razorpay subscription. | Free-plan shortcut bypassed cancellation. | Razorpay keeps charging every cycle while LabCore shows the free plan. |
| C4 | **Activation dates and amounts are invented locally.** `/verify-payment` sets the period to 30/365 days from today and records the plan's list price as the amount paid. | No use of Razorpay's `current_start/current_end` or the real payment amount. | Wrong renewal dates (monthly cycles are not 30 days), payment history that may not match money received. |
| C5 | **Fake Razorpay plan ids.** `_ensure_razorpay_plan_id` creates a Razorpay plan at checkout time when the id is missing and, if that fails, returns a made-up `plan_<hex>` id. | Plans were created lazily during a customer request. | Concurrent checkouts can create duplicate Razorpay plans; failures produce checkouts against non-existent plans. |
| C6 | **Displayed price can differ from the price charged.** Razorpay plans cannot be edited after creation, but the DB price can be (and the startup seed overwrites it). | No record of the amount the Razorpay plan was created with; no comparison before checkout. | Customers are shown one price and charged another. |

| C7 | **Plan changes through the API could never work.** `update_subscription` called `client.subscription.update`, which the Razorpay Python SDK does not have (the method is `edit`, a PATCH). Found while implementing. | Untested code path. | Every in-place upgrade or downgrade would have raised an error. |

### High

| # | Finding | Root cause | Effect |
|---|---|---|---|
| H1 | **Duplicate subscriptions.** Every click on Subscribe creates a new Razorpay subscription; nothing is recorded until activation. | No local "checkout started" row, no lock, no reuse. | Double-clicks or retries create several subscriptions; abandoned checkouts are invisible. |
| H2 | **Upgrades double-bill.** A paid→paid change creates a second subscription. Only the browser path cancels the old one; the webhook path never does. | No plan-change model. | Two live subscriptions charging the same organisation. |
| H3 | **Paid access is removed the moment a renewal retry starts.** Access requires `status == 'active'`; Razorpay's `pending` (retrying) immediately drops the org to the free plan. | No grace period. | Customers lose features during normal card retries. |
| H4 | **Paid access never expires if a webhook is missed.** The end date is ignored; a row stays `active` until an event changes it. | Entitlement ignored dates. | A missed `halted`/`cancelled` event gives free paid access indefinitely. |
| H5 | **Out-of-order or replayed events move state backwards.** Each event overwrites status and dates; a late `pending` after `charged` re-marks the subscription unpaid. | No event ordering; idempotency only by payment id. | Wrong status and dates after normal at-least-once delivery. |
| H6 | **Events for a subscription the app has not stored are dropped.** If `subscription.charged` arrives before `activated`, it returns 200 `untracked`, so Razorpay never retries it. | Only `activated` could create the local row. | Lost payment records. |
| H7 | **Real database errors are reported as duplicates.** Any `IntegrityError` in the webhook returns 200 `duplicate`. | Over-broad exception handling. | Genuine failures are acknowledged and never retried. |
| H8 | **Reading a page writes to the database.** `active_subscription()` inserts and commits a free subscription on read, attributed to an arbitrary member. | Lazy provisioning inside a getter. | Side effects on GET requests; misleading purchaser records. |

### Medium

| # | Finding |
|---|---|
| M1 | Plan limits are derived from plan **names** (`'starter'`, `'basic'` → 25/200 items). Renaming a plan changes its limits; item limits are not configurable. |
| M2 | The startup seed (`_init_db` and `_ensure_schema_compat_columns`) overwrites plan prices, features and Razorpay ids on every boot, so pricing cannot be configured without code changes. The hard-coded Razorpay ids belong to one Razorpay account and mode. |
| M3 | `render.yaml` sets `AUTO_INIT_DB=true` and the config defaults it to `true` outside production, so schema changes and plan overwrites run at startup. |
| M4 | No webhook event log: no record of what Razorpay sent, no use of the `x-razorpay-event-id` header, and no billing audit trail. |
| M5 | No GST handling; the price is shown without a tax breakdown, and "Save 25%" is stored as a feature string. |
| M6 | No refund handling (no API wrapper, no `refund.*` events). |
| M7 | Cancellation is not recorded locally, so the UI cannot show "cancels on …". |
| M8 | Raw exception text is returned to the browser (`Could not initiate checkout: {e}`). |
| M9 | The schema allows several `active` rows per organisation; nothing in the database prevents it. |

### Low

| # | Finding |
|---|---|
| L1 | The pricing page shows six cards mixing monthly and annual variants, with its own colour palette. |
| L2 | After a failed verification the page says "Payment received", even though nothing was confirmed. |
| L3 | Browser `alert()`/`confirm()` dialogs on the billing page. |
| L4 | The Enterprise card promises "24/7 SLA & phone support" and "Unlimited users" while the plan caps users at 100 and is sold by self-serve checkout. |

## What is sound and kept

- Webhook HMAC is computed on the raw request body with the webhook secret and compared in constant time.
- Secrets are read from environment variables; only the key id reaches the browser.
- Unique indexes on gateway subscription and payment ids.
- `total_count` is bounded to Razorpay's limits.
- The `subscription`/`payments` tables and their history are preserved; the fix extends them rather than replacing them.
