# Deployment Fix - October 13, 2025

## Issues Identified

The deployment on Render failed due to two critical issues:

### 1. String Data Too Long Error
**Error**: `value too long for type character varying(50)`

**Root Cause**: The `SystemSettings` model had three columns with `String(50)` length constraints, but the default values exceeded 50 characters:
- `payment_terms`: "50% advance and 50% upon delivery" (38 chars - OK)
- `delivery_terms`: "The vendor is responsible for ensuring timely delivery" (55 chars - TOO LONG)
- `quality_terms`: "Products must meet acceptable quality standards" (48 chars - OK)

**Fix**: Increased column length from `String(50)` to `String(200)` for all three terms columns in `app.py`.

### 2. Migration Column Drop Error
**Error**: `column "notes" of relation "inventory" does not exist`

**Root Cause**: Migration `84a450d51ea9_add_importlog_table.py` attempted to drop `notes` and `storage_location` columns from the `inventory` table, but these columns don't exist in the production database (they were likely already removed or never existed).

**Fix**: Modified the migration to check if columns exist before attempting to drop them using SQLAlchemy's inspector.

## Changes Made

### 1. app.py (Line 995-998)
Changed column definitions:
```python
payment_terms = db.Column(db.String(200), default="50% advance and 50% upon delivery")
delivery_terms = db.Column(db.String(200), default="The vendor is responsible for ensuring timely delivery")
quality_terms = db.Column(db.String(200), default="Products must meet acceptable quality standards")
```

### 2. migrations/versions/84a450d51ea9_add_importlog_table.py
Added column existence check before dropping:
```python
# Check if columns exist before trying to drop them
conn = op.get_bind()
inspector = sa.inspect(conn)
inventory_columns = [col['name'] for col in inspector.get_columns('inventory')]

with op.batch_alter_table('inventory', schema=None) as batch_op:
    # ... other operations ...
    if 'notes' in inventory_columns:
        batch_op.drop_column('notes')
    if 'storage_location' in inventory_columns:
        batch_op.drop_column('storage_location')
```

### 3. New Migration Created
Created `migrations/versions/a1b2c3d4e5f6_increase_system_settings_terms_length.py` to update the existing `system_settings` table column lengths from 50 to 200 characters.

## Next Steps

1. Commit these changes to your repository
2. Push to GitHub
3. Render will automatically redeploy with the fixes
4. The migrations will run in order:
   - `6d83587c2fc6` - Initial migration
   - `84a450d51ea9` - Add ImportLog table (now with safe column drops)
   - `a1b2c3d4e5f6` - Increase system_settings terms length

## Testing Recommendations

After successful deployment:
1. Verify system settings can be saved without errors
2. Check that inventory items display correctly
3. Test creating new item requests
4. Verify purchase order creation works

## PostgreSQL 16 Compatibility Updates

### Configuration Enhancements (config.py)
Added PostgreSQL 16 optimized connection settings:
- Connection pooling: `pool_size=10`, `max_overflow=20`
- Connection timeout: 10 seconds
- Timezone set to UTC for consistency
- Pool pre-ping enabled for connection health checks

### Migration Improvements
- Named constraints explicitly (e.g., `fk_new_item_request_project_id`, `uq_storage_location_name`)
- Added inspector-based constraint detection before dropping
- PostgreSQL 16 compatible constraint handling

### Dependencies
- Explicitly added `sqlalchemy==2.0.44` for PostgreSQL 16 compatibility
- Using `psycopg2-binary==2.9.9` which supports PostgreSQL 16

## Prevention

To prevent similar issues in the future:
1. Always test migrations against a production-like database before deploying
2. Use `String(255)` or `Text` for columns that might contain longer text
3. Add existence checks when dropping columns in migrations
4. Use explicit constraint names instead of `None` for better PostgreSQL compatibility
5. Test with the same PostgreSQL version as production (PostgreSQL 16)
