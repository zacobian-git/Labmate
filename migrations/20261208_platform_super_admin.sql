-- Platform super admin: bans, organisation suspension/soft delete,
-- super-admin access grants, TOTP and platform-level audit entries.
--
-- Additive and idempotent: every new column has a safe default, so existing
-- users and organisations keep working unchanged. Run once after a backup:
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f migrations/20261208_platform_super_admin.sql

BEGIN;

-- ── profiles ──────────────────────────────────────────────────────────────────
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS is_super_admin BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS is_banned BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS banned_reason TEXT;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS banned_at TIMESTAMPTZ;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS last_login_at TIMESTAMPTZ;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS must_reset_password BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS totp_secret TEXT;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS totp_enabled BOOLEAN NOT NULL DEFAULT FALSE;
CREATE INDEX IF NOT EXISTS ix_profiles_is_super_admin ON profiles (is_super_admin) WHERE is_super_admin;

-- ── organizations ─────────────────────────────────────────────────────────────
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS suspended_reason TEXT;
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ;
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS access_until DATE;
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS access_plan_id UUID REFERENCES plans(id);
ALTER TABLE organizations ALTER COLUMN created_at SET DEFAULT NOW();

-- ── audit_logs: platform actions may concern no organisation ─────────────────
ALTER TABLE audit_logs ALTER COLUMN organization_id DROP NOT NULL;
CREATE INDEX IF NOT EXISTS ix_audit_logs_action_created ON audit_logs (action, created_at);
CREATE INDEX IF NOT EXISTS ix_audit_logs_user_created ON audit_logs (user_id, created_at);

-- ── Legacy 'super_admin' memberships ──────────────────────────────────────────
-- Super admin used to be a per-organisation membership role. There is now one
-- platform owner, created only with `flask create-superadmin`. Nobody is
-- promoted here: an old 'super_admin' membership becomes a plain 'user'
-- membership in its organisation and grants no platform access.
DO $$
DECLARE r RECORD;
BEGIN
    FOR r IN SELECT m.id, p.email, o.name AS org
               FROM memberships m
               JOIN profiles p ON p.id = m.user_id
               JOIN organizations o ON o.id = m.organization_id
              WHERE m.role = 'super_admin'
    LOOP
        RAISE NOTICE 'Legacy super_admin membership removed: % in "%" is now a user (no platform access)',
                     r.email, r.org;
    END LOOP;
END $$;

UPDATE memberships SET role = 'user' WHERE role = 'super_admin';

COMMIT;
