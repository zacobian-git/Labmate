-- Per-item delivery updates: a supplier can post a status for some line items
-- of a purchase order instead of the whole order.
--
-- Additive and idempotent. Existing updates keep line_items NULL, which means
-- "the whole order", so nothing changes for them.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f migrations/20261211_delivery_update_items.sql

BEGIN;

ALTER TABLE supplier_delivery_updates ADD COLUMN IF NOT EXISTS line_items JSON;

COMMIT;
