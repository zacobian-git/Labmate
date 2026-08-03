-- Additive PostgreSQL migration for the existing billing tables. Run once
-- after taking a backup. It creates no plans, subscriptions, or payments table.
ALTER TABLE plans ADD COLUMN IF NOT EXISTS razorpay_plan_id TEXT;
ALTER TABLE plans ADD COLUMN IF NOT EXISTS features JSONB;
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS organization_id UUID REFERENCES organizations(id);
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS pending_plan_id UUID REFERENCES plans(id);
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ DEFAULT NOW();
CREATE UNIQUE INDEX IF NOT EXISTS uq_plans_razorpay_plan_id ON plans (razorpay_plan_id) WHERE razorpay_plan_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_subscription_gateway_id ON subscription (subscription_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_payments_gateway_id ON payments (payment_id);
CREATE INDEX IF NOT EXISTS ix_subscription_org_status_created
    ON subscription (organization_id, status, created_at);
CREATE INDEX IF NOT EXISTS ix_payments_subscription_date
    ON payments (subscription_id, payment_date);

-- NOT VALID checks protect all new writes without rejecting historical rows
-- before they have been reviewed and repaired. Validate them after the
-- backfill below has completed successfully.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_plans_nonnegative_price') THEN
        ALTER TABLE plans ADD CONSTRAINT ck_plans_nonnegative_price CHECK (price >= 0) NOT VALID;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_plans_positive_max_user') THEN
        ALTER TABLE plans ADD CONSTRAINT ck_plans_positive_max_user CHECK (max_user > 0) NOT VALID;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_plans_nonnegative_storage_limit') THEN
        ALTER TABLE plans ADD CONSTRAINT ck_plans_nonnegative_storage_limit CHECK (storage_limit >= 0) NOT VALID;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_subscription_organization_required') THEN
        ALTER TABLE subscription ADD CONSTRAINT ck_subscription_organization_required CHECK (organization_id IS NOT NULL) NOT VALID;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_subscription_valid_date_range') THEN
        ALTER TABLE subscription ADD CONSTRAINT ck_subscription_valid_date_range CHECK (end_date >= start_date) NOT VALID;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_payments_nonnegative_amount') THEN
        ALTER TABLE payments ADD CONSTRAINT ck_payments_nonnegative_amount CHECK (amount >= 0) NOT VALID;
    END IF;
END $$;

-- Backfill only after reviewing historical ownership. A safe default when the
-- purchaser's profiles.org_id is authoritative is:
-- UPDATE subscription s SET organization_id = p.org_id FROM profiles p
-- WHERE s.user_id = p.id AND s.organization_id IS NULL;
--
-- Once that query leaves no rows with organization_id IS NULL, validate the
-- constraints and make organization_id physically NOT NULL:
-- ALTER TABLE subscription VALIDATE CONSTRAINT ck_subscription_organization_required;
-- ALTER TABLE subscription ALTER COLUMN organization_id SET NOT NULL;
