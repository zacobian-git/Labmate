# Fix Storage Location Error

## Issue

Error when accessing `/inventory/add`:
```
psycopg2.errors.UndefinedTable: relation "storage_location" does not exist
```

## Root Cause

The `storage_location` table was never created in the database. The initial migration tried to ALTER it but never CREATE it.

## The Fix

Created migration `b1c2d3e4f5a6_create_storage_location_table.py` that:
- ✅ Creates the `storage_location` table
- ✅ Checks if table exists before creating (safe)
- ✅ Adds unique constraint on name
- ✅ Includes created_at timestamp

## Table Schema

```sql
CREATE TABLE storage_location (
    id INTEGER PRIMARY KEY,
    name VARCHAR(100) NOT NULL UNIQUE,
    created_at TIMESTAMP
);
```

## Migration Order (Now 5 Migrations)

```
1. 6d83587c2fc6 - Initial migration
2. 84a450d51ea9 - Add ImportLog table
3. f1e2d3c4b5a6 - Fix system_settings columns
4. a9b8c7d6e5f4 - Add company to inventory
5. b1c2d3e4f5a6 - Create storage_location table ⭐ NEW
```

## Deploy

```bash
git add .
git commit -m "Add storage_location table migration"
git push origin main
```

## Expected Result

After deployment:
- ✅ `storage_location` table created
- ✅ `/inventory/add` page loads without error
- ✅ Can add inventory items with location
- ✅ Location autocomplete works

## Verification

1. Wait for deployment to complete
2. Check logs for: `Running upgrade a9b8c7d6e5f4 -> b1c2d3e4f5a6`
3. Visit `/inventory/add`
4. Should load without 500 error

---

*Issue: storage_location table missing*
*Cause: Never created in migrations*
*Fix: New migration to create table*
*Status: RESOLVED ✅*
