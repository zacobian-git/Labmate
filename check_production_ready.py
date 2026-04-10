#!/usr/bin/env python3
"""
Production Readiness Check Script
Run this before deploying to production to verify configuration.

Usage: python check_production_ready.py
"""
import os
import sys
from pathlib import Path

# Color codes for terminal output
GREEN = '\033[92m'
RED = '\033[91m'
YELLOW = '\033[93m'
BLUE = '\033[94m'
RESET = '\033[0m'

def check(condition, message, critical=True):
    """Print check result with color coding."""
    if condition:
        print(f"{GREEN}✓{RESET} {message}")
        return True
    else:
        symbol = f"{RED}✗{RESET}" if critical else f"{YELLOW}⚠{RESET}"
        print(f"{symbol} {message}")
        return False

def main():
    print(f"\n{BLUE}{'='*60}{RESET}")
    print(f"{BLUE}LABMATE Production Readiness Check{RESET}")
    print(f"{BLUE}{'='*60}{RESET}\n")
    
    passed = 0
    failed = 0
    warnings = 0
    
    # Check 1: Required files exist
    print(f"{BLUE}[1] Checking Required Files...{RESET}")
    files = ['app.py', 'requirements.txt', 'Procfile', 'build.sh', 'render.yaml', 'runtime.txt']
    for file in files:
        if check(Path(file).exists(), f"File exists: {file}"):
            passed += 1
        else:
            failed += 1
    
    # Check 2: build.sh is executable
    print(f"\n{BLUE}[2] Checking File Permissions...{RESET}")
    build_sh = Path('build.sh')
    if build_sh.exists():
        is_executable = os.access(build_sh, os.X_OK)
        if check(is_executable, "build.sh is executable"):
            passed += 1
        else:
            print(f"   {YELLOW}→ Run: chmod +x build.sh{RESET}")
            failed += 1
    
    # Check 3: app.py exports correct variable
    print(f"\n{BLUE}[3] Checking app.py Entry Point...{RESET}")
    try:
        with open('app.py', 'r') as f:
            content = f.read()
            if check('app = create_app' in content, "app.py exports 'app' variable"):
                passed += 1
            else:
                failed += 1
    except Exception as e:
        check(False, f"Could not read app.py: {e}")
        failed += 1
    
    # Check 4: .env is in .gitignore
    print(f"\n{BLUE}[4] Checking .gitignore...{RESET}")
    try:
        with open('.gitignore', 'r') as f:
            gitignore = f.read()
            if check('.env' in gitignore, ".env is in .gitignore"):
                passed += 1
            else:
                failed += 1
    except Exception as e:
        check(False, f"Could not read .gitignore: {e}")
        failed += 1
    
    # Check 5: No sensitive data in .env
    print(f"\n{BLUE}[5] Checking .env for Exposed Secrets...{RESET}")
    if Path('.env').exists():
        with open('.env', 'r') as f:
            env_content = f.read()
            
            # Check for placeholder values
            has_placeholder_secret = 'your-secret-key-here' in env_content.lower()
            has_placeholder_mail = 'your-resend-api-key' in env_content.lower() or 'your-mail-password' in env_content.lower()
            
            # Check for real API keys (basic pattern matching)
            has_real_key = 're_' in env_content and len([line for line in env_content.split('\n') if 're_' in line and '=' in line and not line.strip().startswith('#')]) > 0
            
            if check(has_placeholder_secret or not has_real_key, "No exposed API keys in .env"):
                passed += 1
            else:
                print(f"   {RED}→ Found potential API keys in .env - ensure this file is NOT committed{RESET}")
                failed += 1
            
            if not check(has_placeholder_mail, ".env uses placeholder mail credentials", critical=False):
                warnings += 1
                print(f"   {YELLOW}→ Ensure mail credentials are set via Render environment variables{RESET}")
    else:
        check(True, ".env file not found (good - use Render env vars)")
        passed += 1
    
    # Check 6: Requirements.txt has production dependencies
    print(f"\n{BLUE}[6] Checking Production Dependencies...{RESET}")
    try:
        with open('requirements.txt', 'r') as f:
            reqs = f.read()
            deps = ['gunicorn', 'psycopg2-binary', 'Flask-Limiter', 'Flask-WTF']
            for dep in deps:
                if check(dep.lower() in reqs.lower(), f"Dependency present: {dep}"):
                    passed += 1
                else:
                    failed += 1
    except Exception as e:
        check(False, f"Could not read requirements.txt: {e}")
        failed += 1
    
    # Check 7: Config has production settings
    print(f"\n{BLUE}[7] Checking Production Configuration...{RESET}")
    try:
        with open('app/config.py', 'r') as f:
            config = f.read()
            checks = [
                ('SESSION_COOKIE_SECURE' in config, "SESSION_COOKIE_SECURE configured"),
                ('SESSION_COOKIE_HTTPONLY' in config, "SESSION_COOKIE_HTTPONLY configured"),
                ('WTF_CSRF' in config or 'csrf' in config.lower(), "CSRF protection configured"),
                ('ProductionConfig' in config, "ProductionConfig class exists"),
            ]
            for condition, message in checks:
                if check(condition, message):
                    passed += 1
                else:
                    failed += 1
    except Exception as e:
        check(False, f"Could not read app/config.py: {e}")
        failed += 1
    
    # Check 8: Security headers in app/__init__.py
    print(f"\n{BLUE}[8] Checking Security Headers...{RESET}")
    try:
        with open('app/__init__.py', 'r') as f:
            init_content = f.read()
            headers = ['X-Content-Type-Options', 'X-Frame-Options', 'X-XSS-Protection']
            for header in headers:
                if check(header in init_content, f"Security header configured: {header}"):
                    passed += 1
                else:
                    failed += 1
    except Exception as e:
        check(False, f"Could not read app/__init__.py: {e}")
        failed += 1
    
    # Check 9: Health check endpoint exists
    print(f"\n{BLUE}[9] Checking Health Check Endpoint...{RESET}")
    try:
        with open('app/routes/main.py', 'r') as f:
            main_routes = f.read()
            if check('/health' in main_routes, "Health check endpoint exists"):
                passed += 1
            else:
                failed += 1
    except Exception as e:
        check(False, f"Could not read app/routes/main.py: {e}")
        failed += 1
    
    # Check 10: Migrations directory exists
    print(f"\n{BLUE}[10] Checking Database Migrations...{RESET}")
    migrations_dir = Path('migrations')
    if check(migrations_dir.exists() and migrations_dir.is_dir(), "Migrations directory exists"):
        passed += 1
        versions_dir = migrations_dir / 'versions'
        if check(versions_dir.exists() and any(versions_dir.iterdir()), "Migration files exist", critical=False):
            passed += 1
        else:
            warnings += 1
            print(f"   {YELLOW}→ Run: flask db init && flask db migrate{RESET}")
    else:
        failed += 1
    
    # Summary
    print(f"\n{BLUE}{'='*60}{RESET}")
    print(f"{BLUE}Summary{RESET}")
    print(f"{BLUE}{'='*60}{RESET}")
    print(f"{GREEN}Passed:{RESET} {passed}")
    print(f"{RED}Failed:{RESET} {failed}")
    print(f"{YELLOW}Warnings:{RESET} {warnings}")
    
    if failed == 0:
        print(f"\n{GREEN}✓ Your application is ready for production deployment!{RESET}")
        print(f"\n{BLUE}Next Steps:{RESET}")
        print("1. Commit and push your code to Git")
        print("2. Create PostgreSQL database on Render")
        print("3. Create Web Service on Render")
        print("4. Set environment variables in Render dashboard")
        print("5. Deploy and monitor logs")
        print(f"\n{BLUE}See docs/PRODUCTION_DEPLOYMENT_CHECKLIST.md for detailed steps.{RESET}\n")
        return 0
    else:
        print(f"\n{RED}✗ Please fix the failed checks before deploying to production.{RESET}\n")
        return 1

if __name__ == '__main__':
    sys.exit(main())
