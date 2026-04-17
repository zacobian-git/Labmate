"""
Configuration — Supabase-era LabMate.

DATABASE_URL points directly to the Supabase PostgreSQL instance.
Supabase-specific env vars: SUPABASE_URL, SUPABASE_ANON_KEY, SUPABASE_SERVICE_ROLE_KEY
"""
import os
import warnings
from datetime import timedelta
from dotenv import load_dotenv
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(_ROOT, '.env'))

# ── Database URL ───────────────────────────────────────────────────────────────
def _db_url() -> str:
    # Prefer an explicit pooler URL when provided (better compatibility on
    # platforms that may not have IPv6 connectivity to db.<ref>.supabase.co).
    pooler = (
        os.environ.get('DATABASE_URL_POOLER', '').strip() or
        os.environ.get('SUPABASE_POOLER_URL', '').strip()
    )
    url = pooler or os.environ.get('DATABASE_URL', '').strip()
    if not url:
        raise ValueError("DATABASE_URL environment variable is required. Please set it in your .env file to point to your Supabase PostgreSQL database.")
    
    if url.startswith('postgres://'):
        url = url.replace('postgres://', 'postgresql://', 1)

    # Ensure SSL mode for Supabase/Postgres unless explicitly overridden.
    parts = urlsplit(url)
    params = dict(parse_qsl(parts.query, keep_blank_values=True))
    params.setdefault('sslmode', 'require')
    url = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(params), parts.fragment))

    # Helpful warning for Render + direct Supabase hostname without pooler.
    if (
        os.environ.get('RENDER') and
        not pooler and
        '.supabase.co' in parts.netloc and
        'pooler.supabase.com' not in parts.netloc
    ):
        warnings.warn(
            'Using direct Supabase DB host on Render. If you see IPv6/network '
            'errors, set DATABASE_URL_POOLER to your Supabase pooler connection string.',
            stacklevel=2,
        )

    return url

# ── Engine options — auto-tuned per dialect ────────────────────────────────────
def _engine_opts() -> dict:
    return {
        'pool_pre_ping':  True,
        'pool_recycle':   300,
        'pool_size':      10,
        'max_overflow':   20,
        'pool_timeout':   30,
    }


class Config:
    # ── Core ──
    SECRET_KEY = os.environ.get('SECRET_KEY', 'dev-key-for-labmate-123')
    
    # ── Database ──
    # Default to DATABASE_URL (for Render/PostgreSQL), fallback to SQLite
    SQLALCHEMY_DATABASE_URI = os.environ.get('DATABASE_URL')
    if SQLALCHEMY_DATABASE_URI and SQLALCHEMY_DATABASE_URI.startswith('postgres://'):
        SQLALCHEMY_DATABASE_URI = SQLALCHEMY_DATABASE_URI.replace('postgres://', 'postgresql://', 1)
    
    if not SQLALCHEMY_DATABASE_URI:
        # Development fallback
        instance_path = os.path.join(os.getcwd(), 'instance')
        os.makedirs(instance_path, exist_ok=True)
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{os.path.join(instance_path, 'lab_inventory.db')}"

    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        "pool_pre_ping": True,
        "pool_recycle": 300,
    }

    # ── Supabase ──
    SUPABASE_URL      = os.environ.get('SUPABASE_URL')
    SUPABASE_ANON_KEY = os.environ.get('SUPABASE_ANON_KEY')
    SUPABASE_SERVICE_ROLE_KEY = os.environ.get('SUPABASE_SERVICE_ROLE_KEY')

    # ── Uploads ──
    # Note: Using Supabase Storage now, but kept for legacy local fallbacks if needed
    UPLOAD_FOLDER = os.path.join(os.getcwd(), 'static', 'uploads')
    MAX_CONTENT_LENGTH = 16 * 1024 * 1024  # 16MB limit
    ALLOWED_EXTENSIONS  = {'pdf', 'png', 'jpg', 'jpeg', 'gif', 'xlsx', 'xls', 'csv'}

    # ── Session ───────────────────────────────────────────────────────────────
    PERMANENT_SESSION_LIFETIME  = timedelta(hours=12)
    SESSION_COOKIE_HTTPONLY     = True
    SESSION_COOKIE_SAMESITE     = 'Lax'
    SESSION_COOKIE_SECURE       = os.environ.get('SESSION_COOKIE_SECURE', 'false').lower() == 'true'
    SESSION_COOKIE_NAME         = '__labmate_session'

    # ── Caching ───────────────────────────────────────────────────────────────
    CACHE_TYPE          = 'SimpleCache'
    CACHE_DEFAULT_TIMEOUT = 300          # 5 minutes

    # ── Mail ──
    MAIL_SERVER = os.environ.get('MAIL_SERVER', 'smtp.gmail.com')
    MAIL_PORT = int(os.environ.get('MAIL_PORT', 587))
    MAIL_USE_TLS = os.environ.get('MAIL_USE_TLS', 'True').lower() == 'true'
    MAIL_USERNAME = os.environ.get('MAIL_USERNAME')
    MAIL_PASSWORD = os.environ.get('MAIL_PASSWORD')
    MAIL_DEFAULT_SENDER = os.environ.get('MAIL_DEFAULT_SENDER')
    MAIL_SUPPRESS_SEND  = False

    # ── Static assets ─────────────────────────────────────────────────────────
    SEND_FILE_MAX_AGE_DEFAULT = 31_536_000   # 1 year for static files

    # Startup DB bootstrap (create_all + compatibility patch + seed).
    # Keep disabled by default in hosted/prod environments unless explicitly enabled.
    AUTO_INIT_DB = os.environ.get('AUTO_INIT_DB', 'false').lower() == 'true'


class DevelopmentConfig(Config):
    DEBUG                     = True
    SESSION_COOKIE_SECURE     = False
    SQLALCHEMY_RECORD_QUERIES = True    # enable slow-query logging in dev
    CACHE_TYPE                = 'SimpleCache'
    MAIL_SUPPRESS_SEND        = True    # don't actually send mail in dev
    AUTO_INIT_DB              = True


class ProductionConfig(Config):
    DEBUG                 = False
    TESTING               = False
    SESSION_COOKIE_SECURE = True
    CACHE_TYPE            = os.environ.get('CACHE_TYPE', 'SimpleCache')
    CACHE_REDIS_URL       = os.environ.get('REDIS_URL')

    # Stricter CSP in production
    WTF_CSRF_SSL_STRICT   = True


class TestingConfig(Config):
    TESTING                    = True
    DEBUG                      = True
    SESSION_COOKIE_SECURE      = False
    WTF_CSRF_ENABLED           = False
    CACHE_TYPE                 = 'NullCache'
    MAIL_SUPPRESS_SEND         = True
    AUTO_INIT_DB               = False


config = {
    'development': DevelopmentConfig,
    'production':  ProductionConfig,
    'testing':     TestingConfig,
    'default':     DevelopmentConfig,
}
