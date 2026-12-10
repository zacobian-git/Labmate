-- Plan feature controls.
--
-- * plans.feature_overrides / organizations.feature_overrides: super admin
--   switches ({"feature_key": true|false}) on top of the tier defaults in
--   app/billing/features.py. An organisation switch wins over its plan's.
-- * purchase_records.recorded_at: when the row was saved, for the free plan's
--   monthly purchase order limit (created_at is the PO date the user picks).
--   Left null on existing rows so they do not count against this month.
--
-- Additive and idempotent.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f migrations/20261213_plan_feature_controls.sql

BEGIN;

ALTER TABLE plans            ADD COLUMN IF NOT EXISTS feature_overrides JSONB;
ALTER TABLE organizations    ADD COLUMN IF NOT EXISTS feature_overrides JSONB;
ALTER TABLE purchase_records ADD COLUMN IF NOT EXISTS recorded_at TIMESTAMPTZ;
ALTER TABLE purchase_records ALTER COLUMN recorded_at SET DEFAULT NOW();
CREATE INDEX IF NOT EXISTS ix_purchase_records_org_recorded_at
    ON purchase_records (organization_id, recorded_at);

COMMIT;
