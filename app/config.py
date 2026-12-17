import os
import re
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


def _ga_measurement_id() -> str:
    """Google Analytics 4 measurement id (G-XXXXXXX); anything else turns analytics off."""
    value = os.getenv("GA_MEASUREMENT_ID", "").strip().upper()
    return value if re.fullmatch(r"G-[A-Z0-9]{4,20}", value) else ""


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
    # Rate-limit counts: 'database' is shared by every instance (needed on Vercel);
    # 'memory' is per process (fine for one server).
    RATE_LIMIT_STORE = os.getenv("RATE_LIMIT_STORE", "database" if VERCEL else "memory")
    # Public address used in email links, e.g. https://app.labcore.in. When set, every
    # email links here (not to a *.vercel.app host or localhost from a background job).
    APP_BASE_URL = os.getenv("APP_BASE_URL", "").rstrip("/")
    CRON_SECRET = os.getenv("CRON_SECRET", "")
    # Our other products, linked from the landing page's Tools menu. Empty = shown as "Coming soon".
    CELLVAULT_URL = os.getenv("CELLVAULT_URL", "https://cellvault.labcore.co.in").strip().rstrip("/")
    # Google Analytics 4, loaded on public pages for signed-out visitors only. Empty = off.
    GA_MEASUREMENT_ID = _ga_measurement_id()
    CRON_BATCH_LIMIT = _positive_int_env("CRON_BATCH_LIMIT", 50)   # subscriptions per daily pass          # Vercel Cron bearer token (/internal/cron/daily)
    # Off unless explicitly enabled: schema changes go through reviewed SQL
    # migrations in migrations/, never through startup bootstrap.
    AUTO_INIT_DB = os.getenv("AUTO_INIT_DB", "false").lower() in {"1", "true", "yes", "on"}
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
    RAZORPAY_SUBSCRIPTION_YEARLY_TOTAL_COUNT = _positive_int_env(
        "RAZORPAY_SUBSCRIPTION_YEARLY_TOTAL_COUNT", 10
    )
    # Days a paid plan stays in force after its paid period while a renewal is
    # retried or its webhook is late.
    BILLING_GRACE_DAYS = _positive_int_env("BILLING_GRACE_DAYS", 5)
    # How long a started checkout can be paid before Razorpay expires it.
    BILLING_CHECKOUT_TTL_HOURS = _positive_int_env("BILLING_CHECKOUT_TTL_HOURS", 24)
    # After a webhook, send billing emails / Razorpay cancellations in a background thread.
    # Off on Vercel: a serverless function may be frozen once the response is sent.
    BILLING_ASYNC_SIDE_EFFECTS = os.getenv("BILLING_ASYNC_SIDE_EFFECTS",
                                           "false" if VERCEL else "true").lower() in {"1", "true", "yes", "on"}
    # Vendor portal (/vendor): ₹100/month listing, GST included in the price.
    VENDOR_GRACE_DAYS = _positive_int_env("VENDOR_GRACE_DAYS", 3)
    VENDOR_PLAN_GST_PERCENT = _positive_int_env("VENDOR_PLAN_GST_PERCENT", 18)
    VENDOR_INVOICE_PREFIX = os.getenv("VENDOR_INVOICE_PREFIX", "LCV")
    VENDOR_RATE_LIMITS = os.getenv("VENDOR_RATE_LIMITS", "true").lower() in {"1", "true", "yes", "on"}
    # Seller details printed on vendor GST invoices.
    PLATFORM_LEGAL_NAME = os.getenv("PLATFORM_LEGAL_NAME", "LABCORE")
    PLATFORM_GSTIN = os.getenv("PLATFORM_GSTIN", "")
    PLATFORM_ADDRESS = os.getenv("PLATFORM_ADDRESS", "")
    STORAGE_BACKEND = os.getenv("STORAGE_BACKEND", "supabase" if VERCEL else "local")
    SUPABASE_URL = os.getenv("SUPABASE_URL")
    SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
