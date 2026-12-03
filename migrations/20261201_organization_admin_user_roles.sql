-- Normalize organization memberships to one Admin and standard Users.
-- Back up the database before applying this migration.
BEGIN;

WITH ranked_admins AS (
    SELECT
        id,
        ROW_NUMBER() OVER (
            PARTITION BY organization_id
            ORDER BY joined_at ASC NULLS LAST, id ASC
        ) AS admin_rank
    FROM memberships
    WHERE role = 'admin'
)
UPDATE memberships AS m
SET role = 'user'
FROM ranked_admins AS r
WHERE m.id = r.id
  AND r.admin_rank > 1;

UPDATE memberships
SET role = 'user'
WHERE role NOT IN ('admin', 'user', 'super_admin');

ALTER TABLE memberships
    ALTER COLUMN role SET DEFAULT 'user';

DELETE FROM role_permissions
WHERE role NOT IN ('admin', 'user');

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'ck_membership_supported_role'
          AND conrelid = 'memberships'::regclass
    ) THEN
        ALTER TABLE memberships
            ADD CONSTRAINT ck_membership_supported_role
            CHECK (role IN ('admin', 'user', 'super_admin')) NOT VALID;
    END IF;
END $$;

ALTER TABLE memberships
    VALIDATE CONSTRAINT ck_membership_supported_role;

CREATE UNIQUE INDEX IF NOT EXISTS uq_membership_single_admin_per_org
    ON memberships (organization_id)
    WHERE role = 'admin';

COMMIT;
