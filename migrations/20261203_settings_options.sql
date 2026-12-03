-- Organisation settings options (currency, inventory defaults, PO prefix, security).
-- The app adds these on start-up too (_ensure_schema_compat_columns); all are nullable.
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS contact_email           TEXT;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS contact_phone           TEXT;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS website                 TEXT;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS currency_code           TEXT;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS expiry_warning_days     INTEGER;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS default_reorder_level   NUMERIC;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS low_stock_alerts        BOOLEAN DEFAULT TRUE;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS po_prefix               TEXT;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS session_timeout_minutes INTEGER;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS allowed_email_domains   TEXT;
ALTER TABLE system_settings ADD COLUMN IF NOT EXISTS updated_by              UUID;
