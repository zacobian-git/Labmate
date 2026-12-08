-- Shared rate-limit counters (sign-in, registration, vendor forms) for hosts that
-- run many app instances, such as Vercel (RATE_LIMIT_STORE=database, the default
-- there). Rows older than a day are deleted by the daily cron job
-- (/internal/cron/daily).
--
-- Also adds indexes used by the billing reconcile job and the super admin console,
-- so a database created from older migrations matches migrations/supabase_schema.sql.
--
-- Additive and idempotent.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f migrations/20261212_rate_limit_hits.sql

BEGIN;

CREATE TABLE IF NOT EXISTS rate_limit_hits (
    id      BIGSERIAL PRIMARY KEY,
    key     TEXT NOT NULL,
    hit_at  TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_rate_limit_hits_key_at ON rate_limit_hits (key, hit_at);
CREATE INDEX IF NOT EXISTS ix_rate_limit_hits_hit_at ON rate_limit_hits (hit_at);
ALTER TABLE rate_limit_hits ENABLE ROW LEVEL SECURITY;

CREATE UNIQUE INDEX IF NOT EXISTS uq_plans_code ON plans (code) WHERE code IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_subscription_status_paid_through ON subscription (status, paid_through);
CREATE INDEX IF NOT EXISTS ix_payments_status_date ON payments (status, payment_date);

COMMIT;
