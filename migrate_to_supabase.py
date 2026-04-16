#!/usr/bin/env python3
"""
Migration script to transfer data from SQLite to Supabase PostgreSQL.

This script:
1. Connects to both SQLite (source) and PostgreSQL (destination)
2. Migrates all data while preserving relationships
3. Handles UUID conversion for PostgreSQL
4. Creates necessary tables in Supabase

Usage:
    python migrate_to_supabase.py

Prerequisites:
    - .env file configured with Supabase DATABASE_URL
    - SQLite database at instance/lab_inventory.db
    - All dependencies installed (pip install -r requirements.txt)
"""
import os
import sys
import uuid
from datetime import datetime
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

# Load environment variables
load_dotenv()

# Database URLs
SQLITE_URL = 'sqlite:///instance/lab_inventory.db'
POSTGRES_URL = os.environ.get('DATABASE_URL', '')

if not POSTGRES_URL:
    print("ERROR: DATABASE_URL not found in .env file")
    sys.exit(1)

# Ensure postgres:// is converted to postgresql://
if POSTGRES_URL.startswith('postgres://'):
    POSTGRES_URL = POSTGRES_URL.replace('postgres://', 'postgresql://', 1)

print(f"Source (SQLite): {SQLITE_URL}")
print(f"Destination (PostgreSQL): {POSTGRES_URL[:50]}...")

# Create engines
sqlite_engine = create_engine(SQLITE_URL)
postgres_engine = create_engine(POSTGRES_URL)

# Create sessions
SqliteSession = sessionmaker(bind=sqlite_engine)
PostgresSession = sessionmaker(bind=postgres_engine)

sqlite_session = SqliteSession()
postgres_session = PostgresSession()


def check_sqlite_exists():
    """Check if SQLite database exists."""
    if not os.path.exists('instance/lab_inventory.db'):
        print("ERROR: SQLite database not found at instance/lab_inventory.db")
        return False
    return True


def create_tables():
    """Create all tables in PostgreSQL using SQLAlchemy models."""
    print("\n=== Creating tables in PostgreSQL ===")
    from app import create_app
    from app.extensions import db
    
    app = create_app('production')
    with app.app_context():
        # Drop all tables (WARNING: This will delete existing data!)
        response = input("WARNING: This will drop all existing tables in Supabase. Continue? (yes/no): ")
        if response.lower() != 'yes':
            print("Migration cancelled.")
            sys.exit(0)
        
        db.drop_all()
        db.create_all()
        print("✓ Tables created successfully")


def migrate_organizations():
    """Migrate organizations table."""
    print("\n=== Migrating Organizations ===")
    
    # Check if organisations table exists in SQLite
    result = sqlite_session.execute(text(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='organisations'"
    ))
    if not result.fetchone():
        print("⚠ organisations table not found in SQLite, creating default organization")
        # Create default organization in PostgreSQL
        org_id = uuid.uuid4()
        postgres_session.execute(text("""
            INSERT INTO organizations (id, name, slug, is_active, created_at)
            VALUES (:id, :name, :slug, :is_active, :created_at)
        """), {
            'id': org_id,
            'name': 'Lab Inventory System',
            'slug': 'default',
            'is_active': True,
            'created_at': datetime.utcnow()
        })
        postgres_session.commit()
        return {'default': org_id}
    
    # Migrate existing organizations
    orgs = sqlite_session.execute(text("SELECT * FROM organisations")).fetchall()
    org_map = {}
    
    for org in orgs:
        new_id = uuid.uuid4()
        org_map[org.id] = new_id
        
        postgres_session.execute(text("""
            INSERT INTO organizations (id, name, slug, logo_url, is_active, created_at)
            VALUES (:id, :name, :slug, :logo_url, :is_active, :created_at)
        """), {
            'id': new_id,
            'name': org.name,
            'slug': org.slug or 'default',
            'logo_url': org.logo_url if hasattr(org, 'logo_url') else None,
            'is_active': org.is_active if hasattr(org, 'is_active') else True,
            'created_at': org.created_at if hasattr(org, 'created_at') else datetime.utcnow()
        })
    
    postgres_session.commit()
    print(f"✓ Migrated {len(orgs)} organizations")
    return org_map


def migrate_users(org_map):
    """Migrate users to profiles table."""
    print("\n=== Migrating Users to Profiles ===")
    
    users = sqlite_session.execute(text("SELECT * FROM user")).fetchall()
    user_map = {}
    
    for user in users:
        new_id = uuid.uuid4()
        user_map[user.id] = new_id
        
        # Get org_id from map
        org_id = org_map.get(user.org_id if hasattr(user, 'org_id') else 1)
        if not org_id:
            org_id = list(org_map.values())[0]  # Use first org as fallback
        
        postgres_session.execute(text("""
            INSERT INTO profiles (id, full_name, email, avatar_url, phone, department, 
                                  designation, org_id, created_at, updated_at)
            VALUES (:id, :full_name, :email, :avatar_url, :phone, :department,
                    :designation, :org_id, :created_at, :updated_at)
        """), {
            'id': new_id,
            'full_name': user.name if hasattr(user, 'name') else user.email,
            'email': user.email,
            'avatar_url': user.profile_picture if hasattr(user, 'profile_picture') else None,
            'phone': user.phone if hasattr(user, 'phone') else None,
            'department': user.department if hasattr(user, 'department') else None,
            'designation': user.designation if hasattr(user, 'designation') else None,
            'org_id': org_id,
            'created_at': user.created_at if hasattr(user, 'created_at') else datetime.utcnow(),
            'updated_at': datetime.utcnow()
        })
        
        # Create membership
        postgres_session.execute(text("""
            INSERT INTO memberships (id, user_id, organization_id, role, joined_at)
            VALUES (:id, :user_id, :organization_id, :role, :joined_at)
        """), {
            'id': uuid.uuid4(),
            'user_id': new_id,
            'organization_id': org_id,
            'role': user.role if hasattr(user, 'role') else 'member',
            'joined_at': user.created_at if hasattr(user, 'created_at') else datetime.utcnow()
        })
    
    postgres_session.commit()
    print(f"✓ Migrated {len(users)} users")
    return user_map


def migrate_categories(org_map):
    """Migrate categories."""
    print("\n=== Migrating Categories ===")
    
    categories = sqlite_session.execute(text("SELECT * FROM category")).fetchall()
    category_map = {}
    
    for cat in categories:
        new_id = uuid.uuid4()
        category_map[cat.id] = new_id
        
        org_id = org_map.get(cat.org_id if hasattr(cat, 'org_id') else 1)
        if not org_id:
            org_id = list(org_map.values())[0]
        
        postgres_session.execute(text("""
            INSERT INTO categories (id, organization_id, name, description, color, icon, created_at)
            VALUES (:id, :organization_id, :name, :description, :color, :icon, :created_at)
        """), {
            'id': new_id,
            'organization_id': org_id,
            'name': cat.name,
            'description': cat.description if hasattr(cat, 'description') else None,
            'color': cat.color if hasattr(cat, 'color') else None,
            'icon': cat.icon if hasattr(cat, 'icon') else None,
            'created_at': cat.created_at if hasattr(cat, 'created_at') else datetime.utcnow()
        })
    
    postgres_session.commit()
    print(f"✓ Migrated {len(categories)} categories")
    return category_map


def migrate_vendors(org_map):
    """Migrate vendors to suppliers."""
    print("\n=== Migrating Vendors to Suppliers ===")
    
    vendors = sqlite_session.execute(text("SELECT * FROM vendor")).fetchall()
    vendor_map = {}
    
    for vendor in vendors:
        new_id = uuid.uuid4()
        vendor_map[vendor.id] = new_id
        
        org_id = org_map.get(vendor.org_id if hasattr(vendor, 'org_id') else 1)
        if not org_id:
            org_id = list(org_map.values())[0]
        
        postgres_session.execute(text("""
            INSERT INTO suppliers (id, organization_id, name, contact_person, email, 
                                   phone, address, gst_no, created_at)
            VALUES (:id, :organization_id, :name, :contact_person, :email,
                    :phone, :address, :gst_no, :created_at)
        """), {
            'id': new_id,
            'organization_id': org_id,
            'name': vendor.name,
            'contact_person': vendor.contact_person if hasattr(vendor, 'contact_person') else None,
            'email': vendor.email if hasattr(vendor, 'email') else None,
            'phone': vendor.phone if hasattr(vendor, 'phone') else None,
            'address': vendor.address if hasattr(vendor, 'address') else None,
            'gst_no': vendor.gst_no if hasattr(vendor, 'gst_no') else None,
            'created_at': vendor.created_at if hasattr(vendor, 'created_at') else datetime.utcnow()
        })
    
    postgres_session.commit()
    print(f"✓ Migrated {len(vendors)} vendors")
    return vendor_map


def migrate_inventory(org_map, category_map, vendor_map):
    """Migrate inventory items."""
    print("\n=== Migrating Inventory Items ===")
    
    items = sqlite_session.execute(text("SELECT * FROM inventory")).fetchall()
    item_map = {}
    
    for item in items:
        new_id = uuid.uuid4()
        item_map[item.id] = new_id
        
        org_id = org_map.get(item.org_id if hasattr(item, 'org_id') else 1)
        if not org_id:
            org_id = list(org_map.values())[0]
        
        category_id = category_map.get(item.category_id) if hasattr(item, 'category_id') and item.category_id else None
        vendor_id = vendor_map.get(item.vendor_id) if hasattr(item, 'vendor_id') and item.vendor_id else None
        
        postgres_session.execute(text("""
            INSERT INTO inventory_items (id, organization_id, name, catalog_number, category_id,
                                         supplier_id, quantity, pack_size, unit_price, expiry_date,
                                         min_stock_level, company, created_at, updated_at)
            VALUES (:id, :organization_id, :name, :catalog_number, :category_id,
                    :supplier_id, :quantity, :pack_size, :unit_price, :expiry_date,
                    :min_stock_level, :company, :created_at, :updated_at)
        """), {
            'id': new_id,
            'organization_id': org_id,
            'name': item.item_name if hasattr(item, 'item_name') else item.name,
            'catalog_number': item.catalog_number if hasattr(item, 'catalog_number') else None,
            'category_id': category_id,
            'supplier_id': vendor_id,
            'quantity': item.quantity_in_stock if hasattr(item, 'quantity_in_stock') else 0,
            'pack_size': item.pack_size if hasattr(item, 'pack_size') else None,
            'unit_price': item.unit_price if hasattr(item, 'unit_price') else None,
            'expiry_date': item.expiry_date if hasattr(item, 'expiry_date') else None,
            'min_stock_level': item.min_stock_alert if hasattr(item, 'min_stock_alert') else 5,
            'company': item.company if hasattr(item, 'company') else None,
            'created_at': item.created_at if hasattr(item, 'created_at') else datetime.utcnow(),
            'updated_at': datetime.utcnow()
        })
    
    postgres_session.commit()
    print(f"✓ Migrated {len(items)} inventory items")
    return item_map


def migrate_projects(org_map):
    """Migrate projects."""
    print("\n=== Migrating Projects ===")
    
    # Check if projects table exists
    result = sqlite_session.execute(text(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='project'"
    ))
    if not result.fetchone():
        print("⚠ projects table not found in SQLite, skipping")
        return {}
    
    projects = sqlite_session.execute(text("SELECT * FROM project")).fetchall()
    project_map = {}
    
    for proj in projects:
        new_id = uuid.uuid4()
        project_map[proj.id] = new_id
        
        org_id = org_map.get(proj.org_id if hasattr(proj, 'org_id') else 1)
        if not org_id:
            org_id = list(org_map.values())[0]
        
        postgres_session.execute(text("""
            INSERT INTO projects (id, organization_id, name, description, created_at)
            VALUES (:id, :organization_id, :name, :description, :created_at)
        """), {
            'id': new_id,
            'organization_id': org_id,
            'name': proj.name,
            'description': proj.description if hasattr(proj, 'description') else None,
            'created_at': proj.created_at if hasattr(proj, 'created_at') else datetime.utcnow()
        })
    
    postgres_session.commit()
    print(f"✓ Migrated {len(projects)} projects")
    return project_map


def migrate_system_settings(org_map):
    """Migrate system settings."""
    print("\n=== Migrating System Settings ===")
    
    # Check if system_settings table exists
    result = sqlite_session.execute(text(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='system_settings'"
    ))
    if not result.fetchone():
        print("⚠ system_settings table not found in SQLite, creating defaults")
        for org_id in org_map.values():
            postgres_session.execute(text("""
                INSERT INTO system_settings (id, organization_id)
                VALUES (:id, :organization_id)
            """), {
                'id': uuid.uuid4(),
                'organization_id': org_id
            })
        postgres_session.commit()
        return
    
    settings = sqlite_session.execute(text("SELECT * FROM system_settings")).fetchall()
    
    for setting in settings:
        org_id = org_map.get(setting.org_id if hasattr(setting, 'org_id') else 1)
        if not org_id:
            org_id = list(org_map.values())[0]
        
        postgres_session.execute(text("""
            INSERT INTO system_settings (id, organization_id, require_new_item_approval,
                                         notify_admins_on_new_request, notify_requesters_on_status_change,
                                         organization_slug, organization_logo, shipping_name, shipping_address,
                                         shipping_gst, shipping_phone, shipping_contact, billing_name,
                                         billing_address, billing_gst, terms_and_conditions, payment_terms,
                                         delivery_terms, quality_terms, created_at, updated_at)
            VALUES (:id, :organization_id, :require_new_item_approval,
                    :notify_admins_on_new_request, :notify_requesters_on_status_change,
                    :organization_slug, :organization_logo, :shipping_name, :shipping_address,
                    :shipping_gst, :shipping_phone, :shipping_contact, :billing_name,
                    :billing_address, :billing_gst, :terms_and_conditions, :payment_terms,
                    :delivery_terms, :quality_terms, :created_at, :updated_at)
        """), {
            'id': uuid.uuid4(),
            'organization_id': org_id,
            'require_new_item_approval': getattr(setting, 'require_new_item_approval', True),
            'notify_admins_on_new_request': getattr(setting, 'notify_admins_on_new_request', True),
            'notify_requesters_on_status_change': getattr(setting, 'notify_requesters_on_status_change', True),
            'organization_slug': getattr(setting, 'organization_slug', None),
            'organization_logo': getattr(setting, 'organization_logo', None),
            'shipping_name': getattr(setting, 'shipping_name', None),
            'shipping_address': getattr(setting, 'shipping_address', None),
            'shipping_gst': getattr(setting, 'shipping_gst', None),
            'shipping_phone': getattr(setting, 'shipping_phone', None),
            'shipping_contact': getattr(setting, 'shipping_contact', None),
            'billing_name': getattr(setting, 'billing_name', None),
            'billing_address': getattr(setting, 'billing_address', None),
            'billing_gst': getattr(setting, 'billing_gst', None),
            'terms_and_conditions': getattr(setting, 'terms_and_conditions', None),
            'payment_terms': getattr(setting, 'payment_terms', '50% advance and 50% upon delivery'),
            'delivery_terms': getattr(setting, 'delivery_terms', 'The vendor is responsible for ensuring timely delivery'),
            'quality_terms': getattr(setting, 'quality_terms', 'Products must meet acceptable quality standards'),
            'created_at': getattr(setting, 'created_at', datetime.utcnow()),
            'updated_at': datetime.utcnow()
        })
    
    postgres_session.commit()
    print(f"✓ Migrated {len(settings)} system settings")


def main():
    """Main migration function."""
    print("=" * 70)
    print("LABMATE SQLite to Supabase PostgreSQL Migration")
    print("=" * 70)
    
    if not check_sqlite_exists():
        sys.exit(1)
    
    try:
        # Create tables
        create_tables()
        
        # Migrate data in order (respecting foreign keys)
        org_map = migrate_organizations()
        user_map = migrate_users(org_map)
        category_map = migrate_categories(org_map)
        vendor_map = migrate_vendors(org_map)
        item_map = migrate_inventory(org_map, category_map, vendor_map)
        project_map = migrate_projects(org_map)
        migrate_system_settings(org_map)
        
        # TODO: Add more migrations as needed:
        # - purchase_orders -> purchase_records
        # - new_item_requests
        # - stock_movements -> stock_transactions
        # - bills
        # - audit_logs
        
        print("\n" + "=" * 70)
        print("✓ Migration completed successfully!")
        print("=" * 70)
        print("\nNext steps:")
        print("1. Verify data in Supabase dashboard")
        print("2. Test the application with: python app.py")
        print("3. Update any remaining references to old table names")
        
    except Exception as e:
        print(f"\n✗ Migration failed: {e}")
        import traceback
        traceback.print_exc()
        postgres_session.rollback()
        sys.exit(1)
    finally:
        sqlite_session.close()
        postgres_session.close()


if __name__ == '__main__':
    main()
