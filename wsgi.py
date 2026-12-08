"""Production WSGI entry point (Vercel: `[tool.vercel] entrypoint = "wsgi:app"` in pyproject.toml)."""
import os

from app import create_app


app = create_app(os.environ.get('FLASK_ENV', 'production'))
