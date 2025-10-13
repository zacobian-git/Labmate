#!/usr/bin/env python3
"""
Generate a secure SECRET_KEY for Flask application
Run this script and copy the output to your Render environment variables
"""

import secrets

if __name__ == "__main__":
    secret_key = secrets.token_hex(32)
    print("\n" + "="*60)
    print("🔐 SECURE SECRET KEY GENERATED")
    print("="*60)
    print("\nYour SECRET_KEY:")
    print(f"\n{secret_key}\n")
    print("="*60)
    print("\n📋 Instructions:")
    print("1. Copy the key above")
    print("2. Go to Render.com dashboard")
    print("3. Select your web service")
    print("4. Go to 'Environment' tab")
    print("5. Add environment variable:")
    print("   Key: SECRET_KEY")
    print(f"   Value: {secret_key}")
    print("6. Save changes")
    print("\n⚠️  IMPORTANT: Keep this key secret!")
    print("   Never commit it to version control")
    print("="*60 + "\n")
