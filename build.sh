#!/usr/bin/env bash
# Render.com build script
# exit on error
set -o errexit

echo "==> Installing Python dependencies..."
pip install --upgrade pip
pip install -r requirements.txt

echo "==> Running lightweight verification..."
python -m compileall app

echo "==> Build complete (no Flask-Migrate step configured)."
