-- Hot-path indexes for per-request session loading, the dashboard and
-- notifications. Safe to run repeatedly; no data changes.
CREATE INDEX IF NOT EXISTS ix_memberships_user_id ON memberships (user_id);
CREATE INDEX IF NOT EXISTS ix_inventory_items_org_expiry ON inventory_items (organization_id, expiry_date);
CREATE INDEX IF NOT EXISTS ix_new_item_requests_org_requester_status ON new_item_requests (organization_id, requester_id, status);
CREATE INDEX IF NOT EXISTS ix_bills_org_date ON bills (organization_id, date);
CREATE INDEX IF NOT EXISTS ix_stock_transactions_org_created ON stock_transactions (organization_id, created_at);
