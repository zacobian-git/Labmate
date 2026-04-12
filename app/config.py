"""
Configuration — single source of truth is DATABASE_URL in .env
"""
import os
from datetime import timedelta

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# ── Database URL ───────────────────────────────────────────────────────────────
def _db_url() -> str:
    url = os.environ.get('DATABASE_URL', '').strip()
    if not url:
        url = f'sqlite:///{os.path.join(_ROOT, "instance", "lab_inventory.db")}'
    elif url.startswith('sqlite:///') and not url.startswith('sqlite:////'):
        relative = url[len('sqlite:///'):]
        url = f'sqlite:///{os.path.join(_ROOT, relative)}'
    if url.startswith('postgres://'):
        url = url.replace('postgres://', 'postgresql://', 1)
    return url

# ── Engine options — auto-tuned per dialect ────────────────────────────────────
def _engine_opts() -> dict:
    url = _db_url()
    if url.startswith('sqlite'):
        return {
            'pool_pre_ping': True,
            'connect_args':  {'check_same_thread': False, 'timeout': 30},
        }
    return {
        'pool_pre_ping':  True,
        'pool_recycle':   300,
        'pool_size':      10,
        'max_overflow':   20,
        'pool_timeout':   30,
    }


class Config:
    # ── Security ───────────────────────────────────────────────────────────────
    _secret = os.environ.get('SECRET_KEY', '').strip()
    if not _secret:
        import warnings, secrets
        warnings.warn(
            'SECRET_KEY is not set. Using a random key — sessions will not '
            'persist across restarts. Set SECRET_KEY in your .env file.',
            stacklevel=2,
        )
        _secret = secrets.token_hex(32)

    SECRET_KEY                    = _secret
    WTF_CSRF_TIME_LIMIT           = 3600           # CSRF tokens expire in 1 h
    WTF_CSRF_SSL_STRICT           = False          # set True behind HTTPS proxy
    WTF_CSRF_HEADERS              = ['X-CSRFToken', 'X-CSRF-Token']  # AJAX header names

    # ── Database ──────────────────────────────────────────────────────────────
    SQLALCHEMY_DATABASE_URI        = _db_url()
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS      = _engine_opts()
    SQLALCHEMY_RECORD_QUERIES      = False

    # ── Uploads ───────────────────────────────────────────────────────────────
    MAX_CONTENT_LENGTH  = int(os.environ.get('MAX_CONTENT_LENGTH', 16 * 1024 * 1024))
    UPLOAD_FOLDER       = os.environ.get('UPLOAD_FOLDER', os.path.join(_ROOT, 'uploads'))
    ALLOWED_EXTENSIONS  = {'pdf', 'png', 'jpg', 'jpeg', 'gif', 'xlsx', 'xls', 'csv'}

    # ── Session ───────────────────────────────────────────────────────────────
    PERMANENT_SESSION_LIFETIME  = timedelta(hours=12)
    SESSION_COOKIE_HTTPONLY     = True
    SESSION_COOKIE_SAMESITE     = 'Lax'
    SESSION_COOKIE_SECURE       = os.environ.get('SESSION_COOKIE_SECURE', 'false').lower() == 'true'
    SESSION_COOKIE_NAME         = '__labmate_session'
    REMEMBER_COOKIE_DURATION    = timedelta(days=7)
    REMEMBER_COOKIE_HTTPONLY    = True
    REMEMBER_COOKIE_SECURE      = SESSION_COOKIE_SECURE

    # ── Caching ───────────────────────────────────────────────────────────────
    CACHE_TYPE          = 'SimpleCache'
    CACHE_DEFAULT_TIMEOUT = 300          # 5 minutes

    # ── Mail ──────────────────────────────────────────────────────────────────
    MAIL_SERVER         = os.environ.get('MAIL_SERVER', 'smtp.mailersend.net')
    MAIL_PORT           = int(os.environ.get('MAIL_PORT', 587))
    MAIL_USE_TLS        = os.environ.get('MAIL_USE_TLS', 'true').lower() == 'true'
    MAIL_USE_SSL        = os.environ.get('MAIL_USE_SSL', 'false').lower() == 'true'
    MAIL_USERNAME       = os.environ.get('MAIL_USERNAME')
    MAIL_PASSWORD       = os.environ.get('MAIL_PASSWORD')
    MAIL_DEFAULT_SENDER = os.environ.get('MAIL_DEFAULT_SENDER')
    MAIL_SUPPRESS_SEND  = False

    # ── Static assets ─────────────────────────────────────────────────────────
    SEND_FILE_MAX_AGE_DEFAULT = 31_536_000   # 1 year for static files


class DevelopmentConfig(Config):
    DEBUG                     = True
    SESSION_COOKIE_SECURE     = False
    SQLALCHEMY_RECORD_QUERIES = True    # enable slow-query logging in dev
    CACHE_TYPE                = 'SimpleCache'
    MAIL_SUPPRESS_SEND        = True    # don't actually send mail in dev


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
    SQLALCHEMY_DATABASE_URI    = 'sqlite:///:memory:'
    SQLALCHEMY_ENGINE_OPTIONS  = {'pool_pre_ping': True}
    WTF_CSRF_ENABLED           = False
    CACHE_TYPE                 = 'NullCache'
    MAIL_SUPPRESS_SEND         = True


config = {
    'development': DevelopmentConfig,
    'production':  ProductionConfig,
    'testing':     TestingConfig,
    'default':     DevelopmentConfig,
}
