-- Lot / batch tracking (Pro plan feature "lots").
--
-- * inventory_items.track_lots: the item's stock is held in lots. Off by
--   default, so existing items keep their single stock count unchanged.
-- * inventory_lots: one row per lot (batch) of an item, with its own quantity,
--   expiry date and certificate of analysis. For a tracked item the item's
--   quantity always equals the sum of its lots' quantities, and its
--   expiry_date is the earliest expiry among lots that still hold stock.
-- * stock_transactions.lot_id: which lot a movement touched, so "which lot did
--   this experiment use?" can be answered from the ledger.
--
-- Additive and idempotent.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f migrations/20261214_inventory_lots.sql

BEGIN;

ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS track_lots BOOLEAN NOT NULL DEFAULT FALSE;

CREATE TABLE IF NOT EXISTS inventory_lots (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    organization_id   UUID NOT NULL REFERENCES organizations(id),
    inventory_item_id UUID NOT NULL REFERENCES inventory_items(id) ON DELETE CASCADE,
    lot_number        TEXT NOT NULL,
    quantity          NUMERIC NOT NULL DEFAULT 0 CHECK (quantity >= 0),
    expiry_date       DATE,
    received_on       DATE,
    coa_file_path     TEXT,
    notes             TEXT,
    created_by        UUID,
    created_at        TIMESTAMPTZ DEFAULT NOW(),
    updated_at        TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT uq_inventory_lots_item_lot UNIQUE (inventory_item_id, lot_number)
);
CREATE INDEX IF NOT EXISTS ix_inventory_lots_organization_id ON inventory_lots (organization_id);
CREATE INDEX IF NOT EXISTS ix_inventory_lots_item_expiry ON inventory_lots (inventory_item_id, expiry_date);

ALTER TABLE stock_transactions
    ADD COLUMN IF NOT EXISTS lot_id UUID REFERENCES inventory_lots(id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS ix_stock_transactions_lot_id
    ON stock_transactions (lot_id) WHERE lot_id IS NOT NULL;

-- Block the public REST API, like every other table (the app is unaffected).
ALTER TABLE inventory_lots ENABLE ROW LEVEL SECURITY;

COMMIT;
