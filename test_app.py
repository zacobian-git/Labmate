#!/usr/bin/env python3
"""
Local Testing Script for NLIMS-WEB
Run this before deploying to production
"""

import os
import sys
from datetime import datetime

def print_header(text):
    """Print a formatted header"""
    print("\n" + "="*60)
    print(f"  {text}")
    print("="*60)

def print_success(text):
    """Print success message"""
    print(f"✅ {text}")

def print_error(text):
    """Print error message"""
    print(f"❌ {text}")

def print_info(text):
    """Print info message"""
    print(f"ℹ️  {text}")

def test_imports():
    """Test if all required packages are installed"""
    print_header("Testing Package Imports")
    
    required_packages = [
        ('flask', 'Flask'),
        ('flask_sqlalchemy', 'Flask-SQLAlchemy'),
        ('flask_login', 'Flask-Login'),
        ('flask_wtf', 'Flask-WTF'),
        ('flask_migrate', 'Flask-Migrate'),
        ('wtforms', 'WTForms'),
        ('werkzeug', 'Werkzeug'),
        ('reportlab', 'ReportLab'),
        ('pandas', 'Pandas'),
        ('openpyxl', 'OpenPyXL'),
    ]
    
    all_passed = True
    for package, name in required_packages:
        try:
            __import__(package)
            print_success(f"{name} installed")
        except ImportError:
            print_error(f"{name} NOT installed")
            all_passed = False
    
    return all_passed

def test_config():
    """Test configuration"""
    print_header("Testing Configuration")
    
    # Check .env file
    if os.path.exists('.env'):
        print_success(".env file exists")
    else:
        print_error(".env file NOT found")
        return False
    
    # Check required environment variables
    required_vars = ['FLASK_ENV', 'SECRET_KEY']
    all_passed = True
    
    for var in required_vars:
        if os.getenv(var):
            print_success(f"{var} is set")
        else:
            print_error(f"{var} is NOT set")
            all_passed = False
    
    return all_passed

def test_database():
    """Test database connection"""
    print_header("Testing Database")
    
    try:
        from app import app, db
        
        with app.app_context():
            # Try to connect to database
            from sqlalchemy import text
            db.session.execute(text('SELECT 1'))
            print_success("Database connection successful")
            
            # Check if tables exist
            from sqlalchemy import inspect
            inspector = inspect(db.engine)
            tables = inspector.get_table_names()
            
            if tables:
                print_success(f"Found {len(tables)} database tables")
                print_info(f"Tables: {', '.join(tables[:5])}{'...' if len(tables) > 5 else ''}")
            else:
                print_error("No tables found - database needs initialization")
                return False
            
            return True
            
    except Exception as e:
        print_error(f"Database test failed: {str(e)}")
        return False

def test_models():
    """Test database models"""
    print_header("Testing Database Models")
    
    try:
        from app import app, db, User, Category, Vendor, Inventory
        
        with app.app_context():
            # Test User model
            user_count = User.query.count()
            print_success(f"User model OK - {user_count} users found")
            
            # Test Category model
            category_count = Category.query.count()
            print_success(f"Category model OK - {category_count} categories found")
            
            # Test Vendor model
            vendor_count = Vendor.query.count()
            print_success(f"Vendor model OK - {vendor_count} vendors found")
            
            # Test Inventory model
            inventory_count = Inventory.query.count()
            print_success(f"Inventory model OK - {inventory_count} items found")
            
            return True
            
    except Exception as e:
        print_error(f"Model test failed: {str(e)}")
        return False

def test_routes():
    """Test if main routes are accessible"""
    print_header("Testing Routes")
    
    try:
        from app import app
        
        test_routes = [
            ('/', 'Home/Dashboard'),
            ('/login', 'Login'),
            ('/health', 'Health Check'),
        ]
        
        with app.test_client() as client:
            for route, name in test_routes:
                response = client.get(route, follow_redirects=True)
                if response.status_code in [200, 302]:
                    print_success(f"{name} route OK ({route})")
                else:
                    print_error(f"{name} route failed ({route}) - Status: {response.status_code}")
            
            return True
            
    except Exception as e:
        print_error(f"Route test failed: {str(e)}")
        return False

def test_health_check():
    """Test health check endpoint"""
    print_header("Testing Health Check Endpoint")
    
    try:
        from app import app
        import json
        
        with app.test_client() as client:
            response = client.get('/health')
            
            if response.status_code == 200:
                data = json.loads(response.data)
                if data.get('status') == 'healthy':
                    print_success("Health check endpoint working")
                    print_info(f"Database: {data.get('database')}")
                    print_info(f"Timestamp: {data.get('timestamp')}")
                    return True
                else:
                    print_error(f"Health check returned unhealthy: {data}")
                    return False
            else:
                print_error(f"Health check failed with status {response.status_code}")
                return False
                
    except Exception as e:
        print_error(f"Health check test failed: {str(e)}")
        return False

def test_admin_user():
    """Test if admin user exists"""
    print_header("Testing Admin User")
    
    try:
        from app import app, User
        
        with app.app_context():
            admin = User.query.filter_by(email='admin@example.com').first()
            
            if admin:
                print_success("Admin user exists")
                print_info(f"Name: {admin.name}")
                print_info(f"Email: {admin.email}")
                print_info(f"Role: {admin.role}")
                
                # Test password
                if admin.check_password('admin123'):
                    print_success("Admin password is correct")
                else:
                    print_error("Admin password is incorrect")
                    return False
                
                return True
            else:
                print_error("Admin user NOT found")
                return False
                
    except Exception as e:
        print_error(f"Admin user test failed: {str(e)}")
        return False

def test_directories():
    """Test if required directories exist"""
    print_header("Testing Directories")
    
    required_dirs = [
        'uploads',
        'uploads/bills',
        'uploads/logos',
        'static/profile_pics',
        'templates',
        'templates/errors',
    ]
    
    all_passed = True
    for directory in required_dirs:
        if os.path.exists(directory):
            print_success(f"{directory}/ exists")
        else:
            print_error(f"{directory}/ NOT found")
            all_passed = False
    
    return all_passed

def test_files():
    """Test if required files exist"""
    print_header("Testing Required Files")
    
    required_files = [
        ('app.py', 'Main application'),
        ('config.py', 'Configuration'),
        ('requirements.txt', 'Dependencies'),
        ('Procfile', 'Process file'),
        ('build.sh', 'Build script'),
        ('runtime.txt', 'Python version'),
        ('wsgi.py', 'WSGI entry point'),
    ]
    
    all_passed = True
    for filename, description in required_files:
        if os.path.exists(filename):
            print_success(f"{filename} exists ({description})")
        else:
            print_error(f"{filename} NOT found ({description})")
            all_passed = False
    
    return all_passed

def run_all_tests():
    """Run all tests"""
    print("\n" + "🧪 NLIMS-WEB LOCAL TESTING SUITE".center(60))
    print(f"Started at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
    
    tests = [
        ("Package Imports", test_imports),
        ("Configuration", test_config),
        ("Required Files", test_files),
        ("Required Directories", test_directories),
        ("Database Connection", test_database),
        ("Database Models", test_models),
        ("Admin User", test_admin_user),
        ("Routes", test_routes),
        ("Health Check", test_health_check),
    ]
    
    results = []
    for test_name, test_func in tests:
        try:
            result = test_func()
            results.append((test_name, result))
        except Exception as e:
            print_error(f"Test '{test_name}' crashed: {str(e)}")
            results.append((test_name, False))
    
    # Print summary
    print_header("TEST SUMMARY")
    
    passed = sum(1 for _, result in results if result)
    total = len(results)
    
    for test_name, result in results:
        status = "✅ PASS" if result else "❌ FAIL"
        print(f"{status} - {test_name}")
    
    print("\n" + "-"*60)
    print(f"Results: {passed}/{total} tests passed")
    
    if passed == total:
        print("\n🎉 ALL TESTS PASSED! Your application is ready for deployment!")
        return True
    else:
        print(f"\n⚠️  {total - passed} test(s) failed. Please fix issues before deploying.")
        return False

if __name__ == "__main__":
    # Load environment variables
    from dotenv import load_dotenv
    load_dotenv()
    
    success = run_all_tests()
    sys.exit(0 if success else 1)
