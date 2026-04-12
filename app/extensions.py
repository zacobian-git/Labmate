"""
app/extensions.py  — optimized with production-grade rate limiting and session refresh
"""
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager
from flask_migrate import Migrate
from flask_wtf.csrf import CSRFProtect
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_mail import Mail
from flask_caching import Cache

db            = SQLAlchemy()
login_manager = LoginManager()
migrate       = Migrate()
csrf          = CSRFProtect()
mail          = Mail()
cache         = Cache()

# Rate limiter: key by IP address.  Storage can be upgraded to Redis in prod.
limiter = Limiter(
    key_func=get_remote_address,
    default_limits=["200 per minute", "2000 per hour"],
    storage_uri="memory://",
)

login_manager.login_view             = 'auth.login'
login_manager.login_message          = 'Please log in to access this page.'
login_manager.login_message_category = 'info'
login_manager.session_protection     = 'strong'   # regenerate session ID on login
