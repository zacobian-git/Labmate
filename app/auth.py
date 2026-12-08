"""Authentication helpers for LabCore.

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
    secret = current_app.config.get('SECRET_KEY', 'labcore-secret-fallback')
    s = URLSafeTimedSerializer(secret, salt='labcore-verify-email')
    return s.dumps(str(email_or_id))


def verify_verification_token(token: str, max_age: int = 86400) -> str | None:
    """Verify an email verification token. Return payload (email or id) or None if invalid/expired."""
    from flask import current_app
    from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
    secret = current_app.config.get('SECRET_KEY', 'labcore-secret-fallback')
    s = URLSafeTimedSerializer(secret, salt='labcore-verify-email')
    try:
        return s.loads(token, max_age=max_age)
    except (BadSignature, SignatureExpired, Exception) as e:
        logger.warning(f"Verification token failed: {e}")
        return None


def generate_reset_token(email: str) -> str:
    """Generate a timed cryptographic token for password recovery (valid 1h)."""
    from flask import current_app
    from itsdangerous import URLSafeTimedSerializer
    secret = current_app.config.get('SECRET_KEY', 'labcore-secret-fallback')
    s = URLSafeTimedSerializer(secret, salt='labcore-reset-password')
    return s.dumps(_normalize_email(email))


def verify_reset_token(token: str, max_age: int = 3600) -> str | None:
    """Verify a password reset token. Return email or None if invalid/expired."""
    from flask import current_app
    from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
    secret = current_app.config.get('SECRET_KEY', 'labcore-secret-fallback')
    s = URLSafeTimedSerializer(secret, salt='labcore-reset-password')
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
    profile.must_reset_password = False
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
    if membership and not (profile and profile.is_super_admin_flag):
        from app.rbac import membership_role
        session['organization_id'] = str(membership.organization_id)
        session['role'] = membership_role(membership.role)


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
                return 'user'
            if name == 'name':
                return 'Anonymous'
            if name == 'full_name':
                return 'Anonymous'
            if name in ('is_super_admin', 'is_super_admin_flag', 'is_banned', 'totp_enabled'):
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
                return 'User'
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
            if session.pop('_blocked', False):
                pass   # the reason was already flashed by load_user_from_session
            elif session.pop('_idle_logout', False):
                flash('You were signed out after a period of inactivity. Please log in again.', 'warning')
            else:
                flash('Please log in to access this page.', 'info')
            return redirect(url_for('auth.login', next=request.url))
        if g.get('current_user') is None:
            flash('Your session has expired. Please log in again.', 'warning')
            session.clear()
            return redirect(url_for('auth.login', next=request.url))
        return f(*args, **kwargs)

    return wrapped


def _idle_timed_out(settings) -> bool:
    """Apply the organisation's idle timeout; refreshes the last-activity stamp."""
    import time
    from app.services.org_settings import session_timeout
    limit = session_timeout(settings) * 60
    now = int(time.time())
    last = session.get('_seen')
    if limit and isinstance(last, int) and now - last > limit:
        return True
    if not isinstance(last, int) or now - last >= 30:   # avoid rewriting the cookie on every request
        session['_seen'] = now
    return False


# ── Account blocks (ban, suspension, forced reset) ────────────────────────────

BANNED_MESSAGE = 'Your account has been disabled. Contact support if you think this is a mistake.'
SUSPENDED_MESSAGE = ('Your organisation has been suspended. Contact your organisation\'s administrator '
                     'or LABCORE support.')
RESET_REQUIRED_MESSAGE = ('You need to set a new password before signing in. Use the link we emailed you, '
                          'or choose "Forgot password".')


def account_block_reason(profile) -> str | None:
    """Why this profile may not sign in, or None. Organisation state is checked
    separately (a user may belong to several organisations)."""
    if profile is None:
        return None
    if profile.is_banned:
        return BANNED_MESSAGE
    if profile.must_reset_password:
        return RESET_REQUIRED_MESSAGE
    return None


def _block_session(message: str) -> None:
    """Sign the browser out immediately and say why on the next page."""
    session.clear()
    session['_blocked'] = True
    flash(message, 'danger')
    g.current_user = g.org = g.settings = None
    g.pop('impersonator', None)


def _usable_org_filter(query):
    from app.models import Organization
    return query.filter(Organization.is_active.is_(True), Organization.deleted_at.is_(None))


# Blueprints whose pages need an organisation (they read g.org.id).
ORG_SCOPED_BLUEPRINTS = frozenset({'admin', 'billing', 'equipment', 'inventory', 'projects', 'purchasing',
                                   'requests', 'storage', 'supplier_portal', 'tasks'})
ORG_SCOPED_ENDPOINTS = frozenset({'main.index', 'main.notifications', 'main.notification_stream'})


def org_context_redirect():
    """Keep signed-in people without an organisation (super admins, or users
    whose only organisation is gone) away from pages that need one, instead
    of letting those pages fail on ``g.org`` being None."""
    if g.get('current_user') is None or g.get('org') is not None or not request.endpoint:
        return None
    blueprint = request.blueprints[0] if request.blueprints else ''
    if blueprint not in ORG_SCOPED_BLUEPRINTS and request.endpoint not in ORG_SCOPED_ENDPOINTS:
        return None
    if g.current_user.is_super_admin_flag:
        return redirect(url_for('superadmin.dashboard'))
    if request.endpoint == 'main.index':
        return None       # index explains and offers to create an organisation
    flash('Your account is not associated with any organisation.', 'warning')
    return redirect(url_for('main.index'))


def load_user_from_session() -> None:
    """Load the Profile, organisation and role for this request into g.

    Runs on every request, so it issues as few queries as possible: the
    profile by primary key and a single joined query for the membership +
    organisation (plus the org's settings row).

    It also enforces platform decisions immediately, even for sessions that
    were signed in before them: banned users, users who must reset their
    password and members of suspended or deleted organisations are signed out.
    """
    from app.extensions import db
    from app.models import Membership, Organization, Profile, SystemSettings
    from app.rbac import FULL_ACCESS_ROLES, load_member_overrides, membership_role

    g.current_user = None
    g.org = None
    g.settings = None
    g.pop('impersonator', None)

    user_id = session.get('user_id')
    if not user_id:
        return

    try:
        uid = uuid.UUID(str(user_id))
    except (ValueError, TypeError):
        session.clear()
        return

    try:
        profile = db.session.get(Profile, uid)
        if not profile:
            logger.info('Profile not found for user_id=%s, clearing session', user_id)
            session.clear()
            return

        impersonator_id = session.get('_impersonator_id')
        if impersonator_id:
            try:
                impersonator = db.session.get(Profile, uuid.UUID(str(impersonator_id)))
            except (ValueError, TypeError):
                impersonator = None
            if impersonator is None or not impersonator.is_super_admin_flag or impersonator.is_banned \
                    or profile.is_super_admin_flag:
                logger.warning('Invalid impersonation session for user=%s; signing out', user_id)
                session.clear()
                return
            g.impersonator = impersonator

        reason = account_block_reason(profile)
        if reason:
            logger.info('Blocked session for user=%s: %s', user_id, reason)
            _block_session(reason)
            return
        g.current_user = profile

        if profile.is_super_admin_flag:
            # Platform account: no organisation, no membership.
            if _idle_timed_out(None):
                session.clear()
                session['_idle_logout'] = True
                g.current_user = None
            return

        membership_q = _usable_org_filter(
            db.session.query(Membership, Organization)
            .join(Organization, Organization.id == Membership.organization_id)
            .filter(Membership.user_id == uid)
        )
        row = None
        org_id_str = session.get('organization_id')
        if org_id_str:
            try:
                row = membership_q.filter(
                    Membership.organization_id == uuid.UUID(str(org_id_str))
                ).first()
            except (ValueError, TypeError):
                logger.warning('Invalid organization_id in session: %s', org_id_str)
            if row is None:
                logger.info('Membership unavailable for user=%s, organization=%s; '
                            'falling back to first membership', user_id, org_id_str)
                session.pop('organization_id', None)
                session.pop('role', None)
        if row is None:
            row = membership_q.order_by(Membership.joined_at).first()
        if row is None:
            if Membership.query.filter_by(user_id=uid).first() is not None:
                # Every organisation this user belongs to is suspended or deleted.
                logger.info('Blocked session for user=%s: organisation suspended', user_id)
                _block_session(SUSPENDED_MESSAGE)
            return

        membership, organization = row
        role = membership_role(membership.role)
        g.org = organization
        g.settings = SystemSettings.query.filter_by(organization_id=organization.id).first()
        if _idle_timed_out(g.settings):
            logger.info('Idle session timeout for user=%s', user_id)
            session.clear()
            session['_idle_logout'] = True
            g.current_user = g.org = g.settings = None
            g.pop('impersonator', None)
            return
        profile._organization_id = organization.id
        profile._role = role
        if role in FULL_ACCESS_ROLES:
            profile._perm_grants = profile._perm_revokes = frozenset()
        else:
            profile._perm_grants, profile._perm_revokes = load_member_overrides(organization.id, uid)
        session['organization_id'] = str(organization.id)
        session['role'] = role

    except Exception as e:
        logger.warning('load_user_from_session error: %s', e)
        db.session.rollback()
        g.current_user = None
        g.org = None
        g.settings = None
