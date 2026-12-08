-- Platform-wide settings set from the super admin console: announcement
-- banner, maintenance mode and registration switches.
--
-- Additive and idempotent. Until it runs the app uses the defaults
-- (no announcement, no maintenance, registrations open).
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f migrations/20261209_platform_settings.sql

BEGIN;

CREATE TABLE IF NOT EXISTS platform_settings (
    key         TEXT PRIMARY KEY,
    value       JSON NOT NULL,
    updated_by  UUID REFERENCES profiles(id) ON DELETE SET NULL,
    updated_at  TIMESTAMPTZ DEFAULT NOW()
);

-- Payment lookups for the console's revenue page.
CREATE INDEX IF NOT EXISTS ix_payments_status_date ON payments (status, payment_date);

COMMIT;
