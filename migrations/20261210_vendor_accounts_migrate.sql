-- Phase 4 clean-up for the vendor marketplace: run only AFTER
--   flask vendors migrate-portal-accounts
-- has run in production and its result has been checked (no supplier still has
-- portal_user_id set). It removes the invitation-portal leftovers.
--
-- NOT YET: the current code still maps suppliers.portal_user_id and
-- supplier_invitations (for the migration command). Apply this file only with the
-- later release that deletes Supplier.portal_user_id, SupplierInvitation and
-- app/vendor/migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f migrations/20261210_vendor_accounts_migrate.sql

BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM suppliers WHERE portal_user_id IS NOT NULL) THEN
        RAISE EXCEPTION 'Some suppliers still have portal_user_id. Run flask vendors migrate-portal-accounts first.';
    END IF;
END $$;

DROP TABLE IF EXISTS supplier_invitations;
DROP INDEX IF EXISTS uq_suppliers_portal_user;
ALTER TABLE suppliers DROP COLUMN IF EXISTS portal_user_id;

COMMIT;
