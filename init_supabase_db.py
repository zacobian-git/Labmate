#!/usr/bin/env python3
"""
Initialize Supabase database with tables and seed data.

This script:
1. Creates all tables in Supabase
2. Seeds default organization
3. Seeds default categories
4. Seeds role permissions
5. Creates default admin user (optional)

Usage:
    python init_supabase_db.py
"""
import os
import sys
from getpass import getpass
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# Check if DATABASE_URL is set
if not os.environ.get('DATABASE_URL'):
    print("ERROR: DATABASE_URL not found in .env file")
    print("Please configure your Supabase credentials in .env")
    sys.exit(1)

print("=" * 70)
print("LABMATE Supabase Database Initialization")
print("=" * 70)

# Import Flask app
from app import create_app
from app.extensions import db

# Create app context
app = create_app('development')

with app.app_context():
    print("\n=== Step 1: Creating Database Tables ===")
    
    # Ask for confirmation
    response = input("This will create all tables in Supabase. Continue? (yes/no): ")
    if response.lower() != 'yes':
        print("Initialization cancelled.")
        sys.exit(0)
    
    try:
        # Create all tables
        db.create_all()
        print("✓ All tables created successfully")
        
        # Import models
        from app.models import (
            Organization, Profile, Membership, Category,
            SystemSettings, RolePermission
        )
        
        print("\n=== Step 2: Creating Default Organization ===")
        
        # Check if default org exists
        org = Organization.query.filter_by(slug='default').first()
        if not org:
            org = Organization(
                name='Lab Inventory System',
                slug='default',
                is_active=True
            )
            db.session.add(org)
            db.session.flush()
            print(f"✓ Created organization: {org.name} (ID: {org.id})")
        else:
            print(f"✓ Organization already exists: {org.name}")
        
        print("\n=== Step 3: Creating System Settings ===")
        
        # Check if settings exist
        settings = SystemSettings.query.filter_by(organization_id=org.id).first()
        if not settings:
            settings = SystemSettings(
                organization_id=org.id,
                organization_slug=org.slug,
                require_new_item_approval=True,
                notify_admins_on_new_request=True,
                notify_requesters_on_status_change=True
            )
            db.session.add(settings)
            print("✓ Created system settings")
        else:
            print("✓ System settings already exist")
        
        print("\n=== Step 4: Seeding Default Categories ===")
        
        # Check if categories exist
        if Category.for_org(org.id).count() == 0:
            categories = [
                Category(
                    organization_id=org.id,
                    name='Chemicals',
                    description='Laboratory chemicals and reagents',
                    color='#FF6B6B',
                    icon='flask'
                ),
                Category(
                    organization_id=org.id,
                    name='Glassware',
                    description='Laboratory glassware and containers',
                    color='#4ECDC4',
                    icon='wine-glass'
                ),
                Category(
                    organization_id=org.id,
                    name='Instruments',
                    description='Laboratory instruments and equipment',
                    color='#45B7D1',
                    icon='microscope'
                ),
                Category(
                    organization_id=org.id,
                    name='Consumables',
                    description='Consumable laboratory supplies',
                    color='#FFA07A',
                    icon='box'
                ),
                Category(
                    organization_id=org.id,
                    name='Safety Equipment',
                    description='Safety equipment and protective gear',
                    color='#98D8C8',
                    icon='shield-alt'
                ),
            ]
            db.session.add_all(categories)
            print(f"✓ Created {len(categories)} default categories")
        else:
            print("✓ Categories already exist")
        
        print("\n=== Step 5: Seeding Role Permissions ===")
        
        # Seed permissions
        from app.rbac import seed_permissions_to_db
        count = seed_permissions_to_db()
        if count > 0:
            print(f"✓ Seeded {count} role-permission mappings")
        else:
            print("✓ Role permissions already seeded")
        
        # Commit all changes
        db.session.commit()
        
        print("\n=== Step 6: Create Admin User (Optional) ===")
        
        create_admin = input("Do you want to create an admin user? (yes/no): ")
        if create_admin.lower() == 'yes':
            import uuid
            from datetime import datetime
            
            print("\nEnter admin user details:")
            email = input("Email: ").strip()
            name = input("Full Name: ").strip()
            password = getpass("Password: ")
            
            # Check if user exists
            existing = Profile.query.filter_by(email=email).first()
            if existing:
                print(f"✗ User with email {email} already exists")
            else:
                # Create profile
                admin_id = uuid.uuid4()
                admin = Profile(
                    id=admin_id,
                    email=email,
                    full_name=name,
                    org_id=org.id,
                    created_at=datetime.utcnow()
                )
                db.session.add(admin)
                
                # Create membership
                membership = Membership(
                    user_id=admin_id,
                    organization_id=org.id,
                    role='admin',
                    joined_at=datetime.utcnow()
                )
                db.session.add(membership)
                
                db.session.commit()
                
                print(f"✓ Created admin user: {email}")
                print("\n⚠️  IMPORTANT: This user is created in the database only.")
                print("   For authentication, you need to:")
                print("   1. Create the user in Supabase Auth dashboard")
                print("   2. Use the same UUID and email")
                print(f"   3. User UUID: {admin_id}")
        
        print("\n" + "=" * 70)
        print("✓ Database initialization completed successfully!")
        print("=" * 70)
        
        print("\nDatabase Summary:")
        print(f"  • Organization: {org.name}")
        print(f"  • Categories: {Category.for_org(org.id).count()}")
        print(f"  • Users: {Profile.query.count()}")
        print(f"  • Role Permissions: {RolePermission.query.count()}")
        
        print("\nNext Steps:")
        print("1. Start the application: python app.py")
        print("2. Visit http://localhost:5000")
        print("3. Register a new user or login")
        print("4. Configure system settings in admin panel")
        
        print("\nSupabase Dashboard:")
        print(f"  • URL: {os.environ.get('SUPABASE_URL')}")
        print("  • Go to Table Editor to view your data")
        
    except Exception as e:
        print(f"\n✗ Initialization failed: {e}")
        import traceback
        traceback.print_exc()
        db.session.rollback()
        sys.exit(1)
