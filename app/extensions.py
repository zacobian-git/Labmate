"""
Shared Flask extension instances — import from here to avoid circular imports.
"""
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager
from flask_migrate import Migrate
from flask_wtf.csrf import CSRFProtect
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

db           = SQLAlchemy()
login_manager = LoginManager()
migrate      = Migrate()
csrf         = CSRFProtect()
limiter      = Limiter(
    key_func=get_remote_address,
    default_limits=[],
    storage_uri="memory://",          # explicit in-memory (silences the warning)
    # In production set RATELIMIT_STORAGE_URI=redis://... in your environment
)

login_manager.login_view             = 'auth.login'
login_manager.login_message          = 'Please log in to access this page.'
login_manager.login_message_category = 'info'
