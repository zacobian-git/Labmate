#!/usr/bin/env bash
# Exit on error
set -o errexit

# Install dependencies
pip install -r requirements.txt

# Database initialization (if needed)
# We don't run migrations here because we use Supabase shared schema
# python init_db.py 
