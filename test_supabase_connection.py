#!/usr/bin/env python3
"""
Test Supabase database connection.

This script verifies that:
1. DATABASE_URL is configured correctly
2. Connection to Supabase PostgreSQL works
3. Basic queries can be executed

Usage:
    python test_supabase_connection.py
"""
import os
import sys
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

# Load environment variables
load_dotenv()

print("=" * 70)
print("LABMATE Supabase Connection Test")
print("=" * 70)

# Check if DATABASE_URL is set
DATABASE_URL = os.environ.get('DATABASE_URL', '')
if not DATABASE_URL:
    print("\n✗ ERROR: DATABASE_URL not found in .env file")
    print("\nPlease add your Supabase connection string to .env:")
    print("DATABASE_URL=postgresql://postgres:password@db.xxxxx.supabase.co:5432/postgres")
    sys.exit(1)

# Ensure postgres:// is converted to postgresql://
if DATABASE_URL.startswith('postgres://'):
    DATABASE_URL = DATABASE_URL.replace('postgres://', 'postgresql://', 1)

print(f"\n✓ DATABASE_URL found")
print(f"  Connection: {DATABASE_URL[:50]}...")

# Test connection
print("\n=== Testing Database Connection ===")
try:
    engine = create_engine(DATABASE_URL)
    with engine.connect() as conn:
        # Test basic query
        result = conn.execute(text("SELECT version()"))
        version = result.fetchone()[0]
        print(f"✓ Connected successfully!")
        print(f"  PostgreSQL version: {version.split(',')[0]}")
        
        # Test if we can create a test table
        print("\n=== Testing Table Operations ===")
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS _connection_test (
                id SERIAL PRIMARY KEY,
                test_value TEXT
            )
        """))
        conn.execute(text("INSERT INTO _connection_test (test_value) VALUES ('test')"))
        result = conn.execute(text("SELECT COUNT(*) FROM _connection_test"))
        count = result.fetchone()[0]
        print(f"✓ Can create tables and insert data")
        print(f"  Test records: {count}")
        
        # Clean up
        conn.execute(text("DROP TABLE _connection_test"))
        conn.commit()
        print(f"✓ Can drop tables")
        
        # Check if our tables exist
        print("\n=== Checking LABMATE Tables ===")
        result = conn.execute(text("""
            SELECT table_name 
            FROM information_schema.tables 
            WHERE table_schema = 'public' 
            AND table_type = 'BASE TABLE'
            ORDER BY table_name
        """))
        tables = [row[0] for row in result.fetchall()]
        
        if tables:
            print(f"✓ Found {len(tables)} existing tables:")
            for table in tables:
                print(f"  • {table}")
        else:
            print("⚠ No tables found (database is empty)")
            print("  Run: python init_supabase_db.py")
        
        # Check Supabase-specific features
        print("\n=== Checking Supabase Features ===")
        
        # Check if UUID extension is available
        result = conn.execute(text("""
            SELECT EXISTS (
                SELECT 1 FROM pg_extension WHERE extname = 'uuid-ossp'
            )
        """))
        has_uuid = result.fetchone()[0]
        if has_uuid:
            print("✓ UUID extension available")
        else:
            print("⚠ UUID extension not found (will use Python uuid generation)")
        
        # Check connection pool settings
        result = conn.execute(text("SHOW max_connections"))
        max_conn = result.fetchone()[0]
        print(f"✓ Max connections: {max_conn}")
        
        # Check current database
        result = conn.execute(text("SELECT current_database()"))
        db_name = result.fetchone()[0]
        print(f"✓ Current database: {db_name}")
        
        print("\n" + "=" * 70)
        print("✓ All connection tests passed!")
        print("=" * 70)
        
        if not tables:
            print("\nNext Steps:")
            print("1. Initialize database: python init_supabase_db.py")
            print("2. Or migrate from SQLite: python migrate_to_supabase.py")
        else:
            print("\nYour database is ready!")
            print("Start the application: python app.py")
        
except Exception as e:
    print(f"\n✗ Connection test failed!")
    print(f"  Error: {e}")
    print("\nTroubleshooting:")
    print("1. Verify DATABASE_URL in .env is correct")
    print("2. Check Supabase project is active")
    print("3. Verify password is correct")
    print("4. Check network connectivity")
    sys.exit(1)
