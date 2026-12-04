# Plans and INR pricing — recommendation

This is a recommendation to decide on, not a finished commercial decision. I
had no data on LabMate's costs, conversion or customers, and no competitor
prices are assumed. The numbers below are seeded only when you run
`flask billing seed-plans`, and every value is editable in the `plans` table.

## Existing pricing (before)

| Plan | Price | Users | Items | Storage |
|---|---|---|---|---|
| Starter | ₹0 | 2 | 25 | 50 MB |
| Basic | ₹399/mo · ₹3,591/yr (25% off) | 3 | 200 | 250 MB |
| Pro | ₹999/mo · ₹8,991/yr (25% off) | 10 | unlimited | 10 GB |
| Enterprise | ₹4,999/mo | 100 | unlimited | 100 GB |

Issues: six cards for four products; GST not mentioned (if you are
GST-registered, these prices either understate the cost or silently absorb
18%); the free tier (25 items) is too small to evaluate the product on a real
lab; Enterprise promises SLA and phone support through self-serve checkout.

## Recommended structure

Three tiers, each sold monthly or annually, plus "contact us" for
institutions. All modules are on every plan; plans differ by users, items,
storage and support. This matches what the code actually enforces: the app
does not gate modules by plan, so promising otherwise would mislead customers.

| | Free | Lab | Pro |
|---|---|---|---|
| Monthly (before GST) | ₹0 | **₹299** | **₹799** |
| Monthly incl. 18% GST | — | ₹352.82 | ₹942.82 |
| Annual (before GST) | — | **₹2,990** | **₹7,990** |
| Annual incl. GST | — | ₹3,528.20 (₹294.02/mo) | ₹9,428.20 (₹785.68/mo) |
| Annual saving | — | ₹705.64 (17%) | ₹1,885.64 (17%) |
| Users | 2 | 5 | 15 |
| Inventory items | 100 | 1,000 | unlimited |
| File storage | 100 MB | 1 GB | 10 GB |
| Support | help centre | email | priority email |

## Reasoning

- **Lowest entry price.** ₹299 is 25% below the current ₹399 entry, for more capacity (5 users and 1,000 items instead of 3 and 200). That makes the paid plan easier to approve for a small lab group. Whether it is *sustainable* depends on your per-organisation cost, which only you can measure. A floor to check against:
  `minimum monthly price ≥ (hosting + database + storage + email cost per paying org) ÷ (1 − Razorpay fee rate × 1.18)`.
  Take the Razorpay fee rate for subscriptions from your own Razorpay pricing page or contract. If the result is above ₹299, raise Lab first, since Free costs you only infrastructure.
- **Two paid tiers, not three.** Basic and Pro differed mostly in user count. Fewer, wider tiers reduce confusion, and the jump from Lab to Pro (×2.7 in price, ×3 in users, unlimited items) is easy to explain.
- **Annual = 10 × monthly** ("two months free", 17%). It is easier to explain than 25%, and it keeps more of the annual revenue. Annual billing also pays the Razorpay fee once instead of twelve times.
- **GST shown separately.** The base price is the headline and the total is printed under it. Checkout, Razorpay and the payment history all use the same GST-inclusive total, because a Razorpay plan charges one fixed amount.
- **Larger free tier** (100 items, 100 MB), so a lab can evaluate the product with real data; the user limit (2) is what drives upgrades.
- **Enterprise is "contact us"**: SLAs, institutional purchase orders and custom limits are negotiated, not sold through card checkout.

## If you are not GST-registered

Set `tax_percent = 0` on the plans (or before seeding, in `app/billing/seed.py`
`GST_PERCENT`). The pricing page then stops mentioning GST automatically. Run
`flask billing sync-plans` before any checkout (see 04-operations.md).

## Changing a price later

Razorpay plans cannot be edited. To change a price:
1. Insert a new plan row (new `code`, e.g. `lab_monthly_2027`), or update `price` and set `razorpay_plan_id = NULL` on the existing row.
2. Run `flask billing sync-plans` to create the matching Razorpay plan.
3. Set `is_active = false` on rows that should no longer be sold.

Existing subscribers keep their Razorpay plan and price until they change
plans. If a database price no longer matches its Razorpay plan, checkout
refuses to start (HTTP 409) rather than charge a different amount than shown.
`sync-plans` reports any mismatch.
