"""Flask extensions used by LabMate."""
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_mail import Mail



db = SQLAlchemy()
csrf = CSRFProtect()
mail = Mail()


limiter = Limiter(
    key_func=get_remote_address,
    default_limits=['200 per minute', '2000 per hour'],
    storage_uri='memory://',
)
