-- Subscription lifecycle, verified activation and billing audit log.
--
-- Additive and idempotent: run it once after a backup, before deploying the
-- billing code from 2026-12-04. It deletes nothing and changes no prices.
-- Requires 20260803_razorpay_billing.sql to have been applied.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f migrations/20261204_subscription_lifecycle.sql

BEGIN;

-- ── plans: configurable limits, tax and catalogue grouping ────────────────────
ALTER TABLE plans ADD COLUMN IF NOT EXISTS code TEXT;
ALTER TABLE plans ADD COLUMN IF NOT EXISTS tier TEXT;
ALTER TABLE plans ADD COLUMN IF NOT EXISTS description TEXT;
ALTER TABLE plans ADD COLUMN IF NOT EXISTS tax_percent NUMERIC(5,2) NOT NULL DEFAULT 0;
ALTER TABLE plans ADD COLUMN IF NOT EXISTS max_items INTEGER;
ALTER TABLE plans ADD COLUMN IF NOT EXISTS is_public BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE plans ADD COLUMN IF NOT EXISTS sort_order INTEGER NOT NULL DEFAULT 0;
ALTER TABLE plans ADD COLUMN IF NOT EXISTS razorpay_amount INTEGER;
CREATE UNIQUE INDEX IF NOT EXISTS uq_plans_code ON plans (code) WHERE code IS NOT NULL;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_plans_tax_percent') THEN
        ALTER TABLE plans ADD CONSTRAINT ck_plans_tax_percent CHECK (tax_percent >= 0 AND tax_percent <= 100);
    END IF;
END $$;

-- Legacy plans: item limits used to be derived from the plan name in code.
-- Store the same limits as data so behaviour is unchanged. Legacy prices were
-- charged as-is, so their tax_percent stays 0 (price = total charged).
UPDATE plans SET max_items = 25  WHERE code IS NULL AND max_items IS NULL
    AND (lower(name) LIKE '%starter%' OR lower(name) LIKE '%free%');
UPDATE plans SET max_items = 200 WHERE code IS NULL AND max_items IS NULL AND lower(name) LIKE '%basic%';
UPDATE plans SET tier = CASE
        WHEN lower(name) LIKE '%starter%' OR lower(name) LIKE '%free%' THEN 'legacy_free'
        WHEN lower(name) LIKE '%basic%' THEN 'legacy_basic'
        WHEN lower(name) LIKE '%pro%' THEN 'legacy_pro'
        ELSE 'legacy_' || regexp_replace(lower(name), '[^a-z0-9]+', '_', 'g') END
    WHERE code IS NULL AND tier IS NULL;
UPDATE plans SET sort_order = CASE tier WHEN 'legacy_free' THEN 100 WHEN 'legacy_basic' THEN 110
        WHEN 'legacy_pro' THEN 120 ELSE 130 END
    WHERE code IS NULL AND sort_order = 0;

-- ── subscription: lifecycle detail ────────────────────────────────────────────
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS paid_through DATE;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS paid_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS amount NUMERIC(12,2);
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS payment_method TEXT;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS razorpay_customer_id TEXT;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS razorpay_plan_id TEXT;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS cancel_at_period_end BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS remote_cancel_pending BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS replaces_id UUID REFERENCES subscription(id);
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS checkout_expires_at TIMESTAMPTZ;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS activated_at TIMESTAMPTZ;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS ended_at TIMESTAMPTZ;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS last_event_at TIMESTAMPTZ;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS last_synced_at TIMESTAMPTZ;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS failure_reason TEXT;

-- Existing paid subscriptions keep the access they have today: their current
-- end date becomes the paid-through date. `flask billing reconcile` then
-- replaces these values with what Razorpay reports.
UPDATE subscription s
   SET paid_through = s.end_date,
       paid_count   = GREATEST(s.paid_count, (SELECT count(*) FROM payments p
                                              WHERE p.subscription_id = s.id
                                                AND p.status IN ('success', 'captured'))),
       activated_at = COALESCE(s.activated_at, s.created_at)
 WHERE s.paid_through IS NULL
   AND s.subscription_id NOT LIKE 'free\_%'
   AND s.status IN ('active', 'pending', 'halted', 'cancelled', 'completed');
UPDATE subscription s SET amount = p.price, razorpay_plan_id = p.razorpay_plan_id
  FROM plans p
 WHERE s.plan_id = p.id AND s.amount IS NULL AND s.subscription_id NOT LIKE 'free\_%';

CREATE INDEX IF NOT EXISTS ix_subscription_status_paid_through ON subscription (status, paid_through);

-- At most one live (charging or retrying) subscription per organisation.
-- Created only when existing data already satisfies it; otherwise this
-- prints the organisations to review and the index can be added afterwards.
DO $$
DECLARE dupes INTEGER;
BEGIN
    SELECT count(*) INTO dupes FROM (
        SELECT organization_id FROM subscription
         WHERE status IN ('active', 'pending', 'halted')
         GROUP BY organization_id HAVING count(*) > 1) d;
    IF dupes = 0 THEN
        CREATE UNIQUE INDEX IF NOT EXISTS uq_subscription_one_live_per_org
            ON subscription (organization_id) WHERE status IN ('active', 'pending', 'halted');
    ELSE
        RAISE NOTICE '% organisation(s) have more than one live subscription; uq_subscription_one_live_per_org was NOT created. Review with: SELECT organization_id, subscription_id, status, plan_id, created_at FROM subscription WHERE status IN (''active'',''pending'',''halted'') ORDER BY organization_id, created_at;', dupes;
    END IF;
END $$;

-- ── payments: gateway references and refunds ──────────────────────────────────
ALTER TABLE payments ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations(id);
ALTER TABLE payments ADD COLUMN IF NOT EXISTS razorpay_invoice_id TEXT;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS razorpay_order_id TEXT;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS amount_refunded NUMERIC(12,2) NOT NULL DEFAULT 0;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS failure_reason TEXT;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS paid_at TIMESTAMPTZ;
UPDATE payments p SET organization_id = s.organization_id
  FROM subscription s WHERE p.subscription_id = s.id AND p.organization_id IS NULL;
CREATE INDEX IF NOT EXISTS ix_payments_organization_id ON payments (organization_id);

-- ── billing_events: webhook idempotency ledger and billing audit log ──────────
CREATE TABLE IF NOT EXISTS billing_events (
    id                UUID PRIMARY KEY,
    event_id          TEXT NOT NULL UNIQUE,
    source            TEXT NOT NULL,
    event_type        TEXT NOT NULL,
    status            TEXT NOT NULL DEFAULT 'received',
    organization_id   UUID REFERENCES organizations(id),
    subscription_ref  UUID REFERENCES subscription(id),
    gateway_ref       TEXT,
    actor_id          UUID REFERENCES profiles(id),
    message           TEXT,
    payload           JSON,
    event_created_at  TIMESTAMPTZ,
    created_at        TIMESTAMPTZ DEFAULT NOW(),
    processed_at      TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_billing_events_organization_id ON billing_events (organization_id);
CREATE INDEX IF NOT EXISTS ix_billing_events_gateway_ref ON billing_events (gateway_ref);
CREATE INDEX IF NOT EXISTS ix_billing_events_created_at ON billing_events (created_at);

COMMIT;
