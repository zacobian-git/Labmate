-- Sample & freezer storage (Pro plan feature "samples").
--
-- storage_units  freezers, fridges, liquid-nitrogen tanks …
-- sample_racks   racks or shelves inside a unit
-- sample_boxes   boxes (a grid of rows × columns), in a rack or straight in a unit
-- samples        one tube / vial; while it is stored it occupies one box position
-- sample_events  each sample's history: added, moved, thawed, taken out, used up …
--
-- Also grants the User role the new sample:view and sample:edit permissions
-- (admins hold every permission; storage layout is sample:storage, admin only).
--
-- Additive and idempotent.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f migrations/20261215_sample_storage.sql

BEGIN;

CREATE TABLE IF NOT EXISTS storage_units (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id),
    name            TEXT NOT NULL,
    kind            TEXT NOT NULL DEFAULT 'freezer_80',
    temperature     TEXT,
    location_id     UUID REFERENCES locations(id) ON DELETE SET NULL,
    notes           TEXT,
    created_at      TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_storage_units_organization_id ON storage_units (organization_id);

CREATE TABLE IF NOT EXISTS sample_racks (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id),
    unit_id         UUID NOT NULL REFERENCES storage_units(id) ON DELETE CASCADE,
    name            TEXT NOT NULL,
    sort_order      INTEGER NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_sample_racks_unit_id ON sample_racks (unit_id);

CREATE TABLE IF NOT EXISTS sample_boxes (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id),
    unit_id         UUID NOT NULL REFERENCES storage_units(id) ON DELETE CASCADE,
    rack_id         UUID REFERENCES sample_racks(id) ON DELETE SET NULL,
    name            TEXT NOT NULL,
    rows            INTEGER NOT NULL DEFAULT 9 CHECK (rows BETWEEN 1 AND 26),
    cols            INTEGER NOT NULL DEFAULT 9 CHECK (cols BETWEEN 1 AND 26),
    notes           TEXT,
    created_at      TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_sample_boxes_unit_id ON sample_boxes (unit_id);
CREATE INDEX IF NOT EXISTS ix_sample_boxes_rack_id ON sample_boxes (rack_id);

CREATE TABLE IF NOT EXISTS samples (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id),
    name            TEXT NOT NULL,
    sample_type     TEXT NOT NULL DEFAULT 'other',
    status          TEXT NOT NULL DEFAULT 'stored',
    box_id          UUID REFERENCES sample_boxes(id) ON DELETE RESTRICT,
    pos_row         INTEGER,
    pos_col         INTEGER,
    source          TEXT,
    collected_on    DATE,
    owner_id        UUID REFERENCES profiles(id) ON DELETE SET NULL,
    project_id      UUID REFERENCES projects(id) ON DELETE SET NULL,
    amount          TEXT,
    concentration   TEXT,
    thaw_count      INTEGER NOT NULL DEFAULT 0,
    notes           TEXT,
    created_by      UUID,
    created_at      TIMESTAMPTZ DEFAULT NOW(),
    updated_at      TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT ck_samples_position CHECK ((box_id IS NULL) = (pos_row IS NULL) AND (box_id IS NULL) = (pos_col IS NULL))
);
CREATE INDEX IF NOT EXISTS ix_samples_organization_id ON samples (organization_id);
CREATE INDEX IF NOT EXISTS ix_samples_project_id ON samples (project_id);
-- One sample per box position.
CREATE UNIQUE INDEX IF NOT EXISTS uq_samples_box_position
    ON samples (box_id, pos_row, pos_col) WHERE box_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS sample_events (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id UUID NOT NULL REFERENCES organizations(id),
    sample_id       UUID NOT NULL REFERENCES samples(id) ON DELETE CASCADE,
    kind            TEXT NOT NULL,
    detail          TEXT,
    user_id         UUID,
    created_at      TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_sample_events_sample_id ON sample_events (sample_id, created_at);

-- Only when the User role is already seeded: on a fresh database the app seeds
-- all its defaults (including these) the first time the role has no rows.
INSERT INTO role_permissions (id, role, permission)
SELECT gen_random_uuid(), 'user', p
FROM unnest(ARRAY['sample:view', 'sample:edit']) AS p
WHERE EXISTS (SELECT 1 FROM role_permissions r WHERE r.role = 'user')
  AND NOT EXISTS (SELECT 1 FROM role_permissions r WHERE r.role = 'user' AND r.permission = p);

-- Block the public REST API, like every other table (the app is unaffected).
ALTER TABLE storage_units ENABLE ROW LEVEL SECURITY;
ALTER TABLE sample_racks ENABLE ROW LEVEL SECURITY;
ALTER TABLE sample_boxes ENABLE ROW LEVEL SECURITY;
ALTER TABLE samples ENABLE ROW LEVEL SECURITY;
ALTER TABLE sample_events ENABLE ROW LEVEL SECURITY;

COMMIT;
