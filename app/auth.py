"""Authentication helpers for LabMate.

This version uses the PostgreSQL-backed Profile table directly.
"""
from __future__ import annotations

import logging
import uuid
from functools import wraps
from typing import Callable

from flask import flash, g, redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

logger = logging.getLogger(__name__)


def _normalize_email(email: str) -> str:
    return (email or '').strip().lower()


# ── Token Generation & Verification ──────────────────────────────────────────

def generate_verification_token(email_or_id: str) -> str:
    """Generate a timed cryptographic token for email verification (valid 24h)."""
    from flask import current_app
    from itsdangerous import URLSafeTimedSerializer
    secret = current_app.config.get('SECRET_KEY', 'labmate-secret-fallback')
    s = URLSafeTimedSerializer(secret, salt='labmate-verify-email')
    return s.dumps(str(email_or_id))


def verify_verification_token(token: str, max_age: int = 86400) -> str | None:
    """Verify an email verification token. Return payload (email or id) or None if invalid/expired."""
    from flask import current_app
    from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
    secret = current_app.config.get('SECRET_KEY', 'labmate-secret-fallback')
    s = URLSafeTimedSerializer(secret, salt='labmate-verify-email')
    try:
        return s.loads(token, max_age=max_age)
    except (BadSignature, SignatureExpired, Exception) as e:
        logger.warning(f"Verification token failed: {e}")
        return None


def generate_reset_token(email: str) -> str:
    """Generate a timed cryptographic token for password recovery (valid 1h)."""
    from flask import current_app
    from itsdangerous import URLSafeTimedSerializer
    secret = current_app.config.get('SECRET_KEY', 'labmate-secret-fallback')
    s = URLSafeTimedSerializer(secret, salt='labmate-reset-password')
    return s.dumps(_normalize_email(email))


def verify_reset_token(token: str, max_age: int = 3600) -> str | None:
    """Verify a password reset token. Return email or None if invalid/expired."""
    from flask import current_app
    from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
    secret = current_app.config.get('SECRET_KEY', 'labmate-secret-fallback')
    s = URLSafeTimedSerializer(secret, salt='labmate-reset-password')
    try:
        return s.loads(token, max_age=max_age)
    except (BadSignature, SignatureExpired, Exception) as e:
        logger.warning(f"Password reset token failed: {e}")
        return None


# ── Sign in / out ─────────────────────────────────────────────────────────────

def sign_in(email: str, password: str) -> dict | None:
    """Authenticate a user against the local PostgreSQL profile table."""
    from app.extensions import db
    from app.models import Profile

    email = _normalize_email(email)
    profile = db.session.query(Profile).filter_by(email=email).first()
    if not profile or not profile.password_hash:
        return None

    if check_password_hash(profile.password_hash, password):
        return {
            'user_id': str(profile.id),
            'email': profile.email,
            'access_token': None,
            'refresh_token': None,
        }
    return None


def sign_up(email: str, password: str, metadata: dict | None = None) -> dict | None:
    """Create a new profile and password hash in PostgreSQL."""
    from app.extensions import db
    from app.models import Profile

    email = _normalize_email(email)
    if Profile.query.filter_by(email=email).first():
        raise ValueError('An account with this email already exists.')

    profile = Profile(
        id=uuid.uuid4(),
        full_name=(metadata or {}).get('full_name') or email.split('@')[0].title(),
        email=email,
        password_hash=generate_password_hash(password),
        is_verified=False,
    )
    db.session.add(profile)
    db.session.commit()
    return {'user_id': str(profile.id), 'email': profile.email}


def sign_out() -> None:
    """Clear the Flask session."""
    session.clear()


def reset_password_for_email(email: str) -> bool:
    """Generate a password reset token and dispatch an email to the user."""
    from app.extensions import db
    from app.models import Profile
    from app.services.mailer import send_password_reset_email

    norm_email = _normalize_email(email)
    profile = db.session.query(Profile).filter_by(email=norm_email).first()
    if not profile:
        # Return True without action to prevent account enumeration
        return True

    try:
        token = generate_reset_token(norm_email)
        send_password_reset_email(profile, token)
        return True
    except Exception as e:
        logger.error(f"Failed to send reset email for {norm_email}: {e}", exc_info=True)
        return False


def update_user_password(password: str, reset_token: str | None = None, user_id: str | None = None) -> bool:
    """Update the password hash for a profile via verified reset token or authenticated session."""
    from app.extensions import db
    from app.models import Profile

    profile = None

    # 1. Look up via reset token
    if reset_token:
        email = verify_reset_token(reset_token)
        if email:
            profile = db.session.query(Profile).filter_by(email=email).first()

    # 2. Look up via explicit user_id
    if not profile and user_id:
        try:
            profile = db.session.get(Profile, uuid.UUID(str(user_id)))
        except (ValueError, TypeError):
            profile = None

    # 3. Look up via active session user_id
    if not profile and session.get('user_id'):
        try:
            profile = db.session.get(Profile, uuid.UUID(str(session['user_id'])))
        except (ValueError, TypeError):
            profile = None

    if not profile:
        return False

    profile.password_hash = generate_password_hash(password)
    db.session.commit()
    return True


def create_user_via_admin(email: str, password: str, metadata: dict | None = None) -> dict | None:
    """Create a profile for an admin-invited user."""
    from app.extensions import db
    from app.models import Profile

    email = _normalize_email(email)
    if Profile.query.filter_by(email=email).first():
        raise ValueError('A user with this email already exists in the system.')

    profile = Profile(
        id=uuid.uuid4(),
        full_name=(metadata or {}).get('full_name') or email.split('@')[0].title(),
        email=email,
        password_hash=generate_password_hash(password),
        is_verified=False,
    )
    db.session.add(profile)
    db.session.commit()
    return {'user_id': str(profile.id), 'email': profile.email}


# ── Session management ────────────────────────────────────────────────────────

def store_session(auth_data: dict, profile=None, membership=None) -> None:
    """Store auth and user data in the Flask session after successful login."""
    session['access_token'] = auth_data.get('access_token')
    session['refresh_token'] = auth_data.get('refresh_token')
    session['user_id'] = auth_data.get('user_id')
    session['user_email'] = auth_data.get('email')
    session.permanent = True

    if profile:
        session['user_name'] = profile.full_name or profile.email
    if membership:
        session['organization_id'] = str(membership.organization_id)
        session['role'] = membership.role


def get_current_user():
    """Return the current user's Profile object from g, or None."""
    return g.get('current_user')


class _CurrentUserProxy:
    """Proxy object that mimics Flask-Login's current_user."""

    def __getattr__(self, name):
        user = g.get('current_user')
        if user is None:
            if name == 'is_authenticated':
                return False
            if name == 'is_anonymous':
                return True
            if name == 'is_active':
                return False
            if name == 'id':
                return None
            if name == 'email':
                return None
            if name == 'role':
                return 'viewer'
            if name == 'name':
                return 'Anonymous'
            if name == 'full_name':
                return 'Anonymous'
            if name == 'is_super_admin':
                return False
            if name == 'is_admin':
                return False
            if name == 'organization_id':
                return None
            if name == 'org_id':
                return None
            if name == 'avatar_url':
                return None
            if name == 'profile_picture':
                return None
            if name == 'phone':
                return None
            if name == 'department':
                return None
            if name == 'designation':
                return None
            if name == 'bio':
                return None
            if name == 'is_lab_manager':
                return False
            if name == 'is_staff_or_above':
                return False
            if name == 'is_verified':
                return False
            if name == 'role_label':
                return 'Viewer'
            if name in ('can', 'has_permission', 'has_any_permission', 'has_all_permissions'):
                return lambda *args, **kwargs: False
            if name == 'permissions':
                return set()
            raise AttributeError(f"Anonymous user has no attribute '{name}'")
        return getattr(user, name)

    def __setattr__(self, name, value):
        user = g.get('current_user')
        if user:
            setattr(user, name, value)
        else:
            super().__setattr__(name, value)

    def __bool__(self):
        return g.get('current_user') is not None

    def __repr__(self):
        user = g.get('current_user')
        return repr(user) if user else '<AnonymousUser>'


current_user = _CurrentUserProxy()


# ── Decorators ────────────────────────────────────────────────────────────────

def login_required(f: Callable) -> Callable:
    """Simple login guard for the Flask session."""

    @wraps(f)
    def wrapped(*args, **kwargs):
        if not session.get('user_id'):
            flash('Please log in to access this page.', 'info')
            return redirect(url_for('auth.login', next=request.url))
        if g.get('current_user') is None:
            flash('Your session has expired. Please log in again.', 'warning')
            session.clear()
            return redirect(url_for('auth.login', next=request.url))
        return f(*args, **kwargs)

    return wrapped


def load_user_from_session() -> None:
    """Load the Profile and role from the session into g."""
    from app.extensions import db
    from app.models import Membership, Organization, Profile, SystemSettings

    g.current_user = None
    g.org = None
    g.settings = None

    user_id = session.get('user_id')
    if not user_id:
        return

    try:
        uid = uuid.UUID(user_id)
        profile = db.session.get(Profile, uid)
        if not profile:
            logger.info(f'Profile not found for user_id={user_id}, clearing session')
            session.clear()
            return

        cached_role = session.get('role')
        if cached_role:
            profile._role = cached_role

        g.current_user = profile

        org_id_str = session.get('organization_id')
        if org_id_str:
            try:
                org_id = uuid.UUID(org_id_str)
                g.org = db.session.get(Organization, org_id)
                if g.org:
                    g.settings = SystemSettings.query.filter_by(organization_id=g.org.id).first()
                    profile._organization_id = org_id
                else:
                    logger.info(f'Organization {org_id_str} not found, clearing from session')
                    session.pop('organization_id', None)
                    session.pop('role', None)
            except (ValueError, TypeError) as e:
                logger.warning(f'Invalid organization_id in session: {org_id_str}: {e}')
                session.pop('organization_id', None)
        else:
            membership = Membership.query.filter_by(user_id=uid).first()
            if membership:
                g.org = db.session.get(Organization, membership.organization_id)
                if g.org:
                    session['organization_id'] = str(membership.organization_id)
                    session['role'] = membership.role
                    profile._role = membership.role
                    profile._organization_id = membership.organization_id
                    g.settings = SystemSettings.query.filter_by(organization_id=g.org.id).first()

    except Exception as e:
        logger.warning(f'load_user_from_session error: {e}')
        g.current_user = None
