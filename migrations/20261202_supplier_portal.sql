-- Supplier portal identity, delivery updates, and private invoice metadata.
-- Back up the database before applying this migration.
BEGIN;

ALTER TABLE suppliers
    ADD COLUMN IF NOT EXISTS portal_user_id UUID
    REFERENCES profiles(id) ON DELETE SET NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_suppliers_portal_user
    ON suppliers (portal_user_id)
    WHERE portal_user_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS supplier_invitations (
    id UUID PRIMARY KEY,
    supplier_id UUID NOT NULL REFERENCES suppliers(id) ON DELETE CASCADE,
    email TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    expires_at TIMESTAMPTZ NOT NULL,
    accepted_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_supplier_invitations_supplier_id
    ON supplier_invitations (supplier_id);

CREATE TABLE IF NOT EXISTS supplier_delivery_updates (
    id UUID PRIMARY KEY,
    purchase_record_id UUID NOT NULL REFERENCES purchase_records(id) ON DELETE CASCADE,
    supplier_id UUID NOT NULL REFERENCES suppliers(id) ON DELETE CASCADE,
    status TEXT NOT NULL,
    tracking_number TEXT,
    expected_date DATE,
    note TEXT,
    updated_by UUID REFERENCES profiles(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_supplier_delivery_updates_purchase_record_id
    ON supplier_delivery_updates (purchase_record_id);
CREATE INDEX IF NOT EXISTS ix_supplier_delivery_updates_supplier_id
    ON supplier_delivery_updates (supplier_id);

CREATE TABLE IF NOT EXISTS supplier_invoices (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id),
    supplier_id UUID NOT NULL REFERENCES suppliers(id) ON DELETE CASCADE,
    purchase_record_id UUID REFERENCES purchase_records(id) ON DELETE SET NULL,
    invoice_number TEXT NOT NULL,
    invoice_date DATE NOT NULL,
    amount NUMERIC NOT NULL,
    file_path TEXT NOT NULL,
    uploaded_by UUID REFERENCES profiles(id),
    status TEXT NOT NULL DEFAULT 'submitted',
    uploaded_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_supplier_invoices_supplier_id
    ON supplier_invoices (supplier_id);

COMMIT;
