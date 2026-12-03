-- Per-member permission overrides (grant / revoke on top of the role default).
-- The app also creates this table on start-up via db.create_all().
CREATE TABLE IF NOT EXISTS member_permissions (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    user_id         UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    permission      TEXT NOT NULL,
    granted         BOOLEAN NOT NULL,
    updated_by      UUID,
    updated_at      TIMESTAMPTZ DEFAULT now(),
    CONSTRAINT uq_member_permission UNIQUE (organization_id, user_id, permission)
);
CREATE INDEX IF NOT EXISTS ix_member_permissions_member
    ON member_permissions (organization_id, user_id);
