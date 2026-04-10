#!/usr/bin/env bash
# Render.com build script
# exit on error
set -o errexit

echo "==> Installing Python dependencies..."
pip install --upgrade pip
pip install -r requirements.txt

echo "==> Running database migrations..."
flask db upgrade

echo "==> Build complete!"
