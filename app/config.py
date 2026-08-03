import os
from dotenv import load_dotenv

load_dotenv()


def _db_url():
    """Return the configured database URL without changing its SSL policy."""
    return os.getenv("DATABASE_URL")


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

    AUTO_INIT_DB = os.getenv("AUTO_INIT_DB", "true").lower() in {"1", "true", "yes", "on"}

    UPLOAD_FOLDER = os.path.join("app", "static", "uploads")
    MAX_CONTENT_LENGTH = 16 * 1024 * 1024

    # Server-only Razorpay credentials.  Only RAZORPAY_KEY_ID is ever sent to
    # Checkout; the secret and webhook secret must remain on the server.
    RAZORPAY_KEY_ID = os.getenv("RAZORPAY_KEY_ID", "")
    RAZORPAY_KEY_SECRET = os.getenv("RAZORPAY_KEY_SECRET", "")
    RAZORPAY_WEBHOOK_SECRET = os.getenv("RAZORPAY_WEBHOOK_SECRET", "")
    RAZORPAY_SUBSCRIPTION_TOTAL_COUNT = _positive_int_env(
        "RAZORPAY_SUBSCRIPTION_TOTAL_COUNT", 120
    )
