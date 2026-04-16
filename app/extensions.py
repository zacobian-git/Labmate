"""
app/extensions.py  — Flask extensions (Supabase-era)

Removed: Flask-Login, Flask-Migrate (auth is now handled by Supabase Auth)
Kept: SQLAlchemy (for ORM model definitions mapped to Supabase Postgres),
      CSRF, Limiter, Mail, Cache
"""
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_mail import Mail
from flask_caching import Cache

db            = SQLAlchemy()
csrf          = CSRFProtect()
mail          = Mail()
cache         = Cache()

# Rate limiter: key by IP address.  Storage can be upgraded to Redis in prod.
limiter = Limiter(
    key_func=get_remote_address,
    default_limits=["200 per minute", "2000 per hour"],
    storage_uri="memory://",
)
