import os
from datetime import timedelta

from dotenv import load_dotenv

load_dotenv()


def _db_url():
    """Use the installed PostgreSQL driver without changing URL query options."""
    url = os.getenv("DATABASE_URL")
    if url and url.startswith(("postgres://", "postgresql://")):
        remainder = url.split("://", 1)[1]
        url = f"postgresql+psycopg2://{remainder}"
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
    if SQLALCHEMY_DATABASE_URI and SQLALCHEMY_DATABASE_URI.startswith(
        ("postgres://", "postgresql://", "postgresql+psycopg://", "postgresql+psycopg2://")
    ):
        # Keep each serverless instance's connection footprint small. Supabase's
        # transaction pooler handles pooling across short-lived function instances.
        SQLALCHEMY_ENGINE_OPTIONS = {
            "pool_size": 2,
            "max_overflow": 0,
            "pool_pre_ping": True,
            "pool_recycle": 300,
        }
    elif SQLALCHEMY_DATABASE_URI and "sqlite:///:memory:" in SQLALCHEMY_DATABASE_URI:
        from sqlalchemy.pool import StaticPool
        SQLALCHEMY_ENGINE_OPTIONS = {
            "poolclass": StaticPool,
            "connect_args": {"check_same_thread": False},
        }

    VERCEL = os.getenv("VERCEL") == "1"
    AUTO_INIT_DB = os.getenv(
        "AUTO_INIT_DB",
        "false" if os.getenv("FLASK_ENV") == "production" else "true",
    ).lower() in {"1", "true", "yes", "on"}
    WTF_CSRF_ENABLED = os.getenv("WTF_CSRF_ENABLED", "true").lower() in {"1", "true", "yes", "on"}
    WTF_CSRF_CHECK_DEFAULT = WTF_CSRF_ENABLED

    # Hosting platforms terminate TLS before the application; local HTTP stays
    # convenient while production cookies remain HTTPS-only by default.
    SESSION_COOKIE_SECURE = os.getenv(
        "SESSION_COOKIE_SECURE",
        "true" if os.getenv("FLASK_ENV") == "production" or os.getenv("VERCEL") == "1" else "false",
    ).lower() in {"1", "true", "yes", "on"}
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    PREFERRED_URL_SCHEME = "https"
    PERMANENT_SESSION_LIFETIME = timedelta(hours=12)
    # Templates rarely change in production; skip the per-render mtime check.
    TEMPLATES_AUTO_RELOAD = os.getenv("FLASK_ENV") != "production"

    # Set UPLOAD_FOLDER to a mounted disk or object-storage adapter path in
    # production. The repository path remains convenient for local use.
    UPLOAD_FOLDER = os.getenv("UPLOAD_FOLDER", os.path.join("app", "static", "uploads"))
    PRIVATE_UPLOAD_FOLDER = os.getenv("PRIVATE_UPLOAD_FOLDER")
    MAX_CONTENT_LENGTH = _positive_int_env("MAX_CONTENT_LENGTH", 16 * 1024 * 1024)

    MAIL_SERVER = os.getenv("MAIL_SERVER")
    MAIL_PORT = _positive_int_env("MAIL_PORT", 587)
    MAIL_USE_TLS = os.getenv("MAIL_USE_TLS", "true").lower() in {"1", "true", "yes", "on"}
    MAIL_USE_SSL = os.getenv("MAIL_USE_SSL", "false").lower() in {"1", "true", "yes", "on"}
    MAIL_USERNAME = os.getenv("MAIL_USERNAME")
    MAIL_PASSWORD = os.getenv("MAIL_PASSWORD")
    MAIL_DEFAULT_SENDER = os.getenv("MAIL_DEFAULT_SENDER")
    # Where in-app feedback is emailed; falls back to MAIL_DEFAULT_SENDER.
    FEEDBACK_EMAIL = os.getenv("FEEDBACK_EMAIL")

    # Server-only Razorpay credentials.  Only RAZORPAY_KEY_ID is ever sent to
    # Checkout; the secret and webhook secret must remain on the server.
    RAZORPAY_KEY_ID = os.getenv("RAZORPAY_KEY_ID", "")
    RAZORPAY_KEY_SECRET = os.getenv("RAZORPAY_KEY_SECRET", "")
    RAZORPAY_WEBHOOK_SECRET = os.getenv("RAZORPAY_WEBHOOK_SECRET", "")
    RAZORPAY_SUBSCRIPTION_TOTAL_COUNT = _positive_int_env(
        "RAZORPAY_SUBSCRIPTION_TOTAL_COUNT", 60
    )
    STORAGE_BACKEND = os.getenv("STORAGE_BACKEND", "supabase" if VERCEL else "local")
    SUPABASE_URL = os.getenv("SUPABASE_URL")
    SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
