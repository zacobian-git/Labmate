# Billing — test report (2026-12-04)

## Summary

| Run | Database | Result |
|---|---|---|
| `tests/test_billing_system.py` | PostgreSQL 18.6 (disposable local cluster) | **39 passed** |
| `tests/test_billing_system.py` | SQLite in-memory | **39 passed** |
| Full suite (`pytest`) | SQLite in-memory | **191 passed, 1 skipped** (all modules) |
| Migration `20261204_subscription_lifecycle.sql` | PostgreSQL 18.6, copy of the pre-change schema with legacy billing rows | Applied twice without error; legacy rows preserved |
| Page smoke test (61 pages × admin and standard user) | SQLite | No server errors |

Razorpay was simulated by a stateful fake of the Plans, Subscriptions,
Payments and Refunds APIs (`FakeRazorpay` in the test file). Webhooks were
signed with HMAC-SHA256 exactly as Razorpay signs them and posted to the real
endpoint. **No request was made to Razorpay**: live test-mode verification
needs your test keys and is listed in `04-operations.md` (13 scenarios).

Run the suite on PostgreSQL yourself with:

```bash
BILLING_TEST_DATABASE_URL=postgresql+psycopg2://user@localhost/labmate_test pytest tests/test_billing_system.py
```

## Required scenarios → tests

| Scenario | Test(s) | Verified |
|---|---|---|
| Successful initial payment | `test_successful_payment_activates_only_after_verified_webhook`, `test_checkout_callback_is_verified_against_razorpay_not_trusted` | Plan active only after a signed webhook or a server fetch; correct amount, method and paid-through |
| Failed payment | `test_failed_renewal_retries_then_halts_then_falls_back`, `test_unsynced_plan_and_gateway_failure_give_clear_errors` | Failed payment stored with reason; no access from a failed checkout |
| Pending payment | `test_checkout_records_subscription_but_grants_nothing_until_paid`, `test_valid_callback_for_an_unpaid_subscription_does_not_activate` | `created` grants nothing |
| Duplicate webhook | `test_duplicate_delivery_is_applied_once` (same event id, plus same payment under another event) | One payment, `paid_count` 1 |
| Invalid signature | `test_invalid_signature_is_rejected_and_nothing_is_stored`, `test_forged_signature_is_rejected` | 400; nothing stored; rejected callback is audited |
| Delayed webhook | `test_delayed_renewal_webhook_keeps_access_through_grace_only`, `test_reconcile_…_repairs_missed_webhooks` | Access through the grace period, then free; reconcile repairs a fully missed activation |
| Out-of-order events | `test_out_of_order_events_do_not_move_state_backwards` | Older `pending` ignored after `charged` |
| Successful renewal | `test_renewal_extends_the_same_subscription` | Same row; `paid_through` +1 cycle; 2 payments |
| Failed renewal | `test_failed_renewal_retries_then_halts_then_falls_back` | pending → halted → free after grace → recovers on a later charge |
| Cancellation | `test_cancel_stops_renewal_and_keeps_access_until_period_end`, `test_moving_to_free_cancels_at_razorpay` | `cancel_at_cycle_end`; access to the paid date, no grace; second cancel refused |
| Expiration | `test_reconcile_expires_abandoned_checkouts…`, `test_resubscribe_after_expiry` | Abandoned checkout → `expired`; expired org falls back to free |
| Upgrade | `test_card_upgrade_applies_only_when_razorpay_confirms`, `test_upi_change_starts_a_replacement_after_the_paid_period` | Card: PATCH `now`, plan switches on `subscription.updated`. UPI: new mandate from the day after paid-through; old cancelled at cycle end; one live subscription |
| Downgrade | `test_card_downgrade_is_scheduled_for_cycle_end` | PATCH `cycle_end`; current plan kept |
| Re-subscription | `test_resubscribe_after_expiry` | New checkout after expiry activates the new plan |
| Unauthorised activation | `test_activation_without_a_paid_cycle_unlocks_nothing`, `test_browser_cannot_choose_price_or_unknown_plans`, `test_price_mismatch_with_razorpay_plan_refuses_checkout`, `test_standard_user_cannot_buy` | `active` without a paid cycle unlocks nothing; body amounts ignored; mismatched Razorpay price refused; non-admins refused |
| Cross-organisation access | `test_another_org_cannot_claim_a_payment` | Valid triple from another org → 404 on confirm and status |
| Duplicate purchase | `test_double_click_reuses_the_open_checkout`, `test_one_live_subscription_per_org_is_enforced_by_the_database` | One Razorpay subscription per double click; database rejects two live rows |
| Webhook failure and retry | `test_processing_error_returns_500_so_razorpay_retries` | 500, event `failed`; redelivery processes it |
| Untracked subscription | `test_unknown_subscription_is_adopted_only_with_valid_ownership` | Adopted only when its notes name a real organisation and member and its plan is ours |
| Refund | `test_refund_processed_updates_the_payment` | Partial refund recorded once |
| Pricing | `test_quote_adds_gst_and_rounds_to_paisa`, `test_sync_plans_…`, `test_seed_is_insert_only_…` | ₹299 + 18% = ₹352.82 = 35,282 paise at Razorpay; seeding never overwrites |
| Pages | `test_pricing_page_renders…`, `test_dashboard_and_history_show_verified_data` | Secret never rendered; dashboard shows verified amount, payment and dates |

## Defects found by testing and fixed

| Defect | Found by |
|---|---|
| Audit rows could be inserted before their subscription (foreign-key violation). SQLite did not enforce the key; PostgreSQL did. | PostgreSQL run |
| `reconcile` did not refresh open checkouts, so a payment whose webhooks were all lost stayed unpaid. | `test_reconcile_…` |
| Billing emails reached the real mail provider from tests, because `.env` credentials were loaded. Now blocked in code for test apps and stubbed in the tests. | Test log review |

## Not covered by automated tests

- Real Razorpay behaviour (test mode): see the checklist in `04-operations.md`.
- Concurrent webhook deliveries racing on PostgreSQL. Handled by `SELECT … FOR UPDATE` and the unique `event_id`, but not load-tested.
- Email content and delivery (mail is stubbed in tests).
- Storage quotas: only "can upload at all" is enforced, as before; per-organisation storage usage is not measured.
