import os
from dotenv import load_dotenv

load_dotenv()


def _db_url():
    """Return the configured database URL without changing its SSL policy."""
    url = os.getenv("DATABASE_URL")
    if url and url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql://", 1)
    return url


def _positive_int_env(name: str, default: int) -> int:
    """Read a positive integer setting without making startup fragile."""
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


class Config:
    SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret-key")

    SQLALCHEMY_DATABASE_URI = _db_url()
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    if SQLALCHEMY_DATABASE_URI and "sqlite:///:memory:" in SQLALCHEMY_DATABASE_URI:
        from sqlalchemy.pool import StaticPool
        SQLALCHEMY_ENGINE_OPTIONS = {
            "poolclass": StaticPool,
            "connect_args": {"check_same_thread": False},
        }

    AUTO_INIT_DB = os.getenv("AUTO_INIT_DB", "true").lower() in {"1", "true", "yes", "on"}
    WTF_CSRF_ENABLED = os.getenv("WTF_CSRF_ENABLED", "true").lower() in {"1", "true", "yes", "on"}
    WTF_CSRF_CHECK_DEFAULT = WTF_CSRF_ENABLED

    # Render's proxy terminates TLS before the application. These settings
    # keep session cookies secure in production while preserving local HTTP
    # development defaults.
    SESSION_COOKIE_SECURE = os.getenv("SESSION_COOKIE_SECURE", "false").lower() in {"1", "true", "yes", "on"}
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    PREFERRED_URL_SCHEME = "https"
    
    from datetime import timedelta
    PERMANENT_SESSION_LIFETIME = timedelta(hours=12)

    # Set UPLOAD_FOLDER to a mounted disk or object-storage adapter path in
    # production. The repository path remains convenient for local use.
    UPLOAD_FOLDER = os.getenv("UPLOAD_FOLDER", os.path.join("app", "static", "uploads"))
    MAX_CONTENT_LENGTH = _positive_int_env("MAX_CONTENT_LENGTH", 16 * 1024 * 1024)

    MAIL_SERVER = os.getenv("MAIL_SERVER")
    MAIL_PORT = _positive_int_env("MAIL_PORT", 587)
    MAIL_USE_TLS = os.getenv("MAIL_USE_TLS", "true").lower() in {"1", "true", "yes", "on"}
    MAIL_USE_SSL = os.getenv("MAIL_USE_SSL", "false").lower() in {"1", "true", "yes", "on"}
    MAIL_USERNAME = os.getenv("MAIL_USERNAME")
    MAIL_PASSWORD = os.getenv("MAIL_PASSWORD")
    MAIL_DEFAULT_SENDER = os.getenv("MAIL_DEFAULT_SENDER")

    # Server-only Razorpay credentials.  Only RAZORPAY_KEY_ID is ever sent to
    # Checkout; the secret and webhook secret must remain on the server.
    RAZORPAY_KEY_ID = os.getenv("RAZORPAY_KEY_ID", "")
    RAZORPAY_KEY_SECRET = os.getenv("RAZORPAY_KEY_SECRET", "")
    RAZORPAY_WEBHOOK_SECRET = os.getenv("RAZORPAY_WEBHOOK_SECRET", "")
    RAZORPAY_SUBSCRIPTION_TOTAL_COUNT = _positive_int_env(
        "RAZORPAY_SUBSCRIPTION_TOTAL_COUNT", 60
    )
    STORAGE_BACKEND = os.getenv("STORAGE_BACKEND", "local")
    SUPABASE_URL = os.getenv("SUPABASE_URL")
    SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
