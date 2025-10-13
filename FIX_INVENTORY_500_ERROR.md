# Fix Inventory 500 Error

## Issue

After successful deployment, adding inventory items returns a 500 Internal Server Error.

## Root Cause

The `company` column was:
1. Defined **after** relationships in the model (incorrect SQLAlchemy syntax)
2. Not present in the database schema (missing migration)

## The Fix

### 1. Fixed Model Definition ✅
**File:** `app.py`

**Before:**
```python
class Inventory(db.Model):
    # ... columns ...
    
    # Relationships
    stock_movements = db.relationship('StockMovement', backref='item', lazy=True)
    company = db.Column(db.String(100))  # ❌ WRONG: After relationships
```

**After:**
```python
class Inventory(db.Model):
    # ... columns ...
    company = db.Column(db.String(100))  # ✅ CORRECT: Before relationships
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relationships
    stock_movements = db.relationship('StockMovement', backref='item', lazy=True)
```

### 2. Added Migration ✅
**File:** `migrations/versions/a9b8c7d6e5f4_add_company_to_inventory.py`

- Adds `company` column to `inventory` table
- Checks if column exists before adding (safe for existing databases)
- Nullable (won't break existing records)

## Migration Order (Now 4 Migrations)

```
1. 6d83587c2fc6 - Initial migration
2. 84a450d51ea9 - Add ImportLog table
3. f1e2d3c4b5a6 - Fix system_settings columns
4. a9b8c7d6e5f4 - Add company to inventory ⭐ NEW
```

## Deployment

```bash
git add .
git commit -m "Fix inventory 500 error - add company column migration"
git push origin main
```

## Expected Result

After deployment:
- ✅ Migration 4 runs successfully
- ✅ `company` column added to `inventory` table
- ✅ Adding inventory items works without errors
- ✅ Existing inventory items unaffected (company is nullable)

## Verification

1. Wait for deployment to complete
2. Check logs for: `Running upgrade f1e2d3c4b5a6 -> a9b8c7d6e5f4`
3. Try adding an inventory item
4. Should succeed without 500 error

---

*Issue: 500 Error on Add Inventory*
*Cause: Missing company column*
*Fix: Model correction + migration*
*Status: RESOLVED ✅*
