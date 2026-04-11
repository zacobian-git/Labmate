"""
Configuration — single source of truth is DATABASE_URL in .env

SQLite  → DATABASE_URL=sqlite:///instance/lab_inventory.db
Postgres → DATABASE_URL=postgresql://user:pass@host:5432/dbname
"""
import os
from datetime import timedelta

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# ── Database URL ──────────────────────────────────────────────────────────────
# Read from environment; fall back to a local SQLite file.
# Render/Heroku sometimes emit postgres:// — fix it for SQLAlchemy 1.4+.
def _db_url() -> str:
    url = os.environ.get('DATABASE_URL', '')
    if not url:
        # Default: absolute path to instance/lab_inventory.db inside the project
        url = f'sqlite:///{os.path.join(_ROOT, "instance", "lab_inventory.db")}'
    elif url.startswith('sqlite:///') and not url.startswith('sqlite:////'):
        # Relative sqlite path — make it absolute from the project root
        relative = url[len('sqlite:///'):]
        url = f'sqlite:///{os.path.join(_ROOT, relative)}'
    if url.startswith('postgres://'):
        url = url.replace('postgres://', 'postgresql://', 1)
    return url

# ── Engine options — auto-tuned per dialect ───────────────────────────────────
def _engine_opts() -> dict:
    url = _db_url()
    if url.startswith('sqlite'):
        return {'pool_pre_ping': True}          # SQLite doesn't support pool_size
    return {                                     # PostgreSQL / MySQL
        'pool_pre_ping': True,
        'pool_recycle':  300,
        'pool_size':     10,
        'max_overflow':  20,
    }


class Config:
    _secret = os.environ.get('SECRET_KEY', '')
    if not _secret:
        import warnings
        warnings.warn(
            'SECRET_KEY is not set. Using an insecure default — '
            'set SECRET_KEY in your environment for production.',
            stacklevel=2,
        )
    SECRET_KEY                    = _secret or 'dev-key-CHANGE-in-production'
    SQLALCHEMY_DATABASE_URI       = _db_url()
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS     = _engine_opts()

    MAX_CONTENT_LENGTH  = int(os.environ.get('MAX_CONTENT_LENGTH', 16 * 1024 * 1024))
    # On read-only filesystems (e.g. Render free tier), fall back to /tmp
    UPLOAD_FOLDER       = os.environ.get('UPLOAD_FOLDER', os.path.join(_ROOT, 'uploads'))
    ALLOWED_EXTENSIONS  = {'pdf', 'png', 'jpg', 'jpeg', 'gif', 'xlsx', 'xls', 'csv'}

    PERMANENT_SESSION_LIFETIME = timedelta(hours=24)
    SESSION_COOKIE_HTTPONLY    = True
    SESSION_COOKIE_SAMESITE    = 'Lax'
    SESSION_COOKIE_SECURE      = os.environ.get('SESSION_COOKIE_SECURE', 'false').lower() == 'true'

    WTF_CSRF_TIME_LIMIT        = 3600   # CSRF tokens expire after 1 hour

    MAIL_SERVER         = os.environ.get('MAIL_SERVER', 'smtp.mailersend.net')
    MAIL_PORT           = int(os.environ.get('MAIL_PORT', 587))
    MAIL_USE_TLS        = os.environ.get('MAIL_USE_TLS', 'true').lower() == 'true'
    MAIL_USE_SSL        = os.environ.get('MAIL_USE_SSL', 'false').lower() == 'true'
    MAIL_USERNAME       = os.environ.get('MAIL_USERNAME')
    MAIL_PASSWORD       = os.environ.get('MAIL_PASSWORD')
    MAIL_DEFAULT_SENDER = os.environ.get('MAIL_DEFAULT_SENDER')

    SEND_FILE_MAX_AGE_DEFAULT = 31_536_000


class DevelopmentConfig(Config):
    DEBUG = True
    SESSION_COOKIE_SECURE = False


class ProductionConfig(Config):
    DEBUG   = False
    TESTING = False
    SESSION_COOKIE_SECURE = True   # enforce HTTPS-only cookies in production


class TestingConfig(Config):
    TESTING                = True
    DEBUG                  = True
    SESSION_COOKIE_SECURE  = False
    SQLALCHEMY_DATABASE_URI = 'sqlite:///:memory:'
    SQLALCHEMY_ENGINE_OPTIONS = {'pool_pre_ping': True}
    WTF_CSRF_ENABLED       = False


config = {
    'development': DevelopmentConfig,
    'production':  ProductionConfig,
    'testing':     TestingConfig,
    'default':     DevelopmentConfig,
}
