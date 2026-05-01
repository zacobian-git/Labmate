"""
app/auth.py — Supabase Auth integration for LabMate.

Replaces Flask-Login's session-based auth with Supabase JWT auth.

Usage:
    from app.auth import login_required, get_current_user, current_user
"""
from __future__ import annotations

import logging
from functools import wraps
from typing import Callable

from flask import abort, flash, g, redirect, request, session, url_for

from app.supabase_client import get_supabase

logger = logging.getLogger(__name__)


# ── Sign in / out ─────────────────────────────────────────────────────────────

def sign_in(email: str, password: str) -> dict | None:
    """
    Authenticate with Supabase and return session data.
    Returns dict with access_token, refresh_token, user info on success.
    Returns None on failure.
    """
    try:
        sb = get_supabase()
        result = sb.auth.sign_in_with_password({
            'email': email,
            'password': password,
        })
        if result and result.user:
            session_data = {
                'user_id':       str(result.user.id),
                'email':         result.user.email,
            }
            # Extract session tokens if present
            if result.session:
                session_data['access_token']  = result.session.access_token
                session_data['refresh_token'] = result.session.refresh_token
            return session_data
    except Exception as e:
        error_msg = str(e).lower()
        # Provide specific logging for known error types without leaking details
        if 'invalid' in error_msg or 'credentials' in error_msg:
            logger.info(f'Supabase sign_in: invalid credentials for {email}')
        elif 'email not confirmed' in error_msg:
            logger.info(f'Supabase sign_in: email not confirmed for {email}')
        elif 'rate' in error_msg or 'limit' in error_msg:
            logger.warning(f'Supabase sign_in: rate limited for {email}')
        else:
            logger.warning(f'Supabase sign_in failed: {e}')
    return None


def sign_up(email: str, password: str, metadata: dict | None = None) -> dict | None:
    """
    Register a new user via Supabase Auth.
    Returns dict with user info (and session tokens if auto-confirmed) on success.
    Returns None on failure.
    Raises ValueError with a user-friendly message for known error conditions.
    """
    try:
        sb = get_supabase()
        options = {}
        if metadata:
            options['data'] = metadata
        result = sb.auth.sign_up({
            'email': email,
            'password': password,
            'options': options,
        })
        if result and result.user:
            # Check for "fake" signup — Supabase returns a user with
            # identities=[] when the email is already registered
            identities = getattr(result.user, 'identities', None)
            if identities is not None and len(identities) == 0:
                raise ValueError('An account with this email already exists.')

            data = {
                'user_id': str(result.user.id),
                'email':   result.user.email,
            }
            # Include session tokens if Supabase auto-confirmed the user
            if result.session:
                data['access_token']  = result.session.access_token
                data['refresh_token'] = result.session.refresh_token
            return data
    except ValueError:
        # Re-raise user-facing errors
        raise
    except Exception as e:
        error_msg = str(e).lower()
        if 'already registered' in error_msg or 'duplicate' in error_msg:
            raise ValueError('An account with this email already exists.')
        elif 'password' in error_msg and ('weak' in error_msg or 'short' in error_msg or 'length' in error_msg):
            raise ValueError('Password is too weak. Use at least 8 characters with a mix of letters and numbers.')
        elif 'rate' in error_msg or 'limit' in error_msg:
            raise ValueError('Too many sign-up attempts. Please wait a moment and try again.')
        elif 'invalid' in error_msg and 'email' in error_msg:
            raise ValueError('Please enter a valid email address.')
        logger.warning(f'Supabase sign_up failed: {e}')
    return None


def sign_out() -> None:
    """Sign out on the Supabase side (invalidate tokens) and clear Flask session."""
    try:
        access_token = session.get('access_token')
        if access_token:
            sb = get_supabase()
            try:
                # Attempt to sign out on Supabase (revoke the token)
                sb.auth.sign_out()
            except Exception as e:
                logger.debug(f'Supabase sign_out API call error (non-critical): {e}')
    except Exception as e:
        logger.warning(f'Supabase sign_out error: {e}')
    session.clear()


def reset_password_for_email(email: str) -> bool:
    """
    Send a password reset email to the specified user.
    """
    try:
        sb = get_supabase()
        # Redirect URL where user goes after clicking link
        # This should point back to our /reset-password route
        redirect_url = url_for('auth.reset_password', _external=True)
        sb.auth.reset_password_for_email(email, {"redirect_to": redirect_url})
        return True
    except Exception as e:
        logger.warning(f'Supabase reset_password_for_email failed: {e}')
    return False


def update_user_password(password: str, access_token: str | None = None) -> bool:
    """
    Update the password for the current user.
    If access_token is provided, use it to authenticate first.
    """
    try:
        sb = get_supabase()
        if access_token:
            # Set session manually using the token from the reset link
            sb.auth.set_session(access_token, "") # refresh_token not strictly needed for this
        
        sb.auth.update_user({"password": password})
        return True
    except Exception as e:
        logger.warning(f'Supabase update_user_password failed: {e}')
    return False


def refresh_access_token(refresh_token: str) -> dict | None:
    """
    Attempt to refresh the access token using the refresh token.
    Returns new session data on success, None on failure.
    """
    try:
        sb = get_supabase()
        result = sb.auth.refresh_session(refresh_token)
        if result and result.session:
            return {
                'access_token':  result.session.access_token,
                'refresh_token': result.session.refresh_token,
            }
    except Exception as e:
        logger.info(f'Token refresh failed: {e}')
    return None


def create_user_via_admin(email: str, password: str, metadata: dict | None = None) -> dict | None:
    """
    Create a new user via the Supabase Admin API (service role).
    Used by admins to invite/add users to their organization.
    Returns dict with user_id and email on success, None on failure.
    Raises ValueError with a user-friendly message for known errors.
    """
    try:
        sb = get_supabase()
        user_attrs = {
            'email': email,
            'password': password,
            'email_confirm': True,  # Auto-confirm since admin is creating them
        }
        if metadata:
            user_attrs['user_metadata'] = metadata

        result = sb.auth.admin.create_user(user_attrs)
        if result and result.user:
            return {
                'user_id': str(result.user.id),
                'email':   result.user.email,
            }
    except Exception as e:
        error_msg = str(e).lower()
        if 'already' in error_msg or 'duplicate' in error_msg or 'exists' in error_msg:
            raise ValueError('A user with this email already exists in the system.')
        logger.warning(f'Admin create_user failed: {e}')
        raise ValueError(f'Failed to create user account. Please try again.')
    return None


# ── Session management ────────────────────────────────────────────────────────

def store_session(auth_data: dict, profile=None, membership=None) -> None:
    """
    Store auth and user data in the Flask session after successful login.
    """
    session['access_token']    = auth_data.get('access_token')
    session['refresh_token']   = auth_data.get('refresh_token')
    session['user_id']         = auth_data.get('user_id')
    session['user_email']      = auth_data.get('email')
    session.permanent          = True

    if profile:
        session['user_name'] = profile.full_name or profile.email
    if membership:
        session['organization_id'] = str(membership.organization_id)
        session['role']            = membership.role


def get_current_user():
    """
    Return the current user's Profile object from g, or None.
    Populated in the before_request hook.
    """
    return g.get('current_user')


class _CurrentUserProxy:
    """
    Proxy object that mimics Flask-Login's current_user.
    Property access is forwarded to g.current_user or an anonymous stub.
    """
    def __getattr__(self, name):
        user = g.get('current_user')
        if user is None:
            # Anonymous user stubs
            if name == 'is_authenticated': return False
            if name == 'is_anonymous':     return True
            if name == 'is_active':        return False
            if name == 'id':               return None
            if name == 'email':            return None
            if name == 'role':             return 'viewer'
            if name == 'name':             return 'Anonymous'
            if name == 'full_name':        return 'Anonymous'
            if name == 'is_super_admin':   return False
            if name == 'is_admin':         return False
            if name == 'organization_id':  return None
            if name == 'org_id':           return None
            if name == 'avatar_url':       return None
            if name == 'profile_picture':  return None
            if name == 'phone':            return None
            if name == 'department':       return None
            if name == 'designation':      return None
            if name == 'bio':              return None
            if name == 'is_lab_manager':   return False
            if name == 'is_staff_or_above': return False
            if name == 'role_label':       return 'Viewer'
            # For permission checks, return a method that always returns False
            if name in ('can', 'has_permission', 'has_any_permission', 'has_all_permissions'):
                return lambda *args, **kwargs: False
            if name == 'permissions':      return set()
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


# Global proxy — use exactly like Flask-Login's current_user
current_user = _CurrentUserProxy()


# ── Decorators ────────────────────────────────────────────────────────────────

def login_required(f: Callable) -> Callable:
    """
    Decorator that ensures the user is authenticated via Supabase Auth.
    Checks for a valid session token in the Flask session.
    """
    @wraps(f)
    def wrapped(*args, **kwargs):
        if not session.get('user_id'):
            flash('Please log in to access this page.', 'info')
            return redirect(url_for('auth.login', next=request.url))
        if g.get('current_user') is None:
            # Try token refresh before giving up
            refresh_tok = session.get('refresh_token')
            if refresh_tok:
                new_tokens = refresh_access_token(refresh_tok)
                if new_tokens:
                    session['access_token'] = new_tokens['access_token']
                    session['refresh_token'] = new_tokens['refresh_token']
                    # Re-run user load
                    load_user_from_session()
                    if g.get('current_user') is not None:
                        return f(*args, **kwargs)
            flash('Your session has expired. Please log in again.', 'warning')
            session.clear()
            return redirect(url_for('auth.login', next=request.url))
        return f(*args, **kwargs)
    return wrapped


def load_user_from_session() -> None:
    """
    Before-request hook: load the Profile and role from session into g.
    Called from app.__init__.create_app().
    """
    from app.extensions import db
    from app.models import Membership, Organization, Profile, SystemSettings

    g.current_user = None
    g.org           = None
    g.settings      = None

    user_id = session.get('user_id')
    if not user_id:
        return

    try:
        import uuid
        uid = uuid.UUID(user_id)
        profile = db.session.get(Profile, uid)
        if not profile:
            logger.info(f'Profile not found for user_id={user_id}, clearing session')
            session.clear()
            return

        # Set cached role from session (avoids DB round-trip on every request)
        cached_role = session.get('role')
        if cached_role:
            profile._role = cached_role

        g.current_user = profile

        # Load org context
        org_id_str = session.get('organization_id')
        if org_id_str:
            try:
                org_id = uuid.UUID(org_id_str)
                g.org = db.session.get(Organization, org_id)
                if g.org:
                    if not g.org.is_active:
                        # Org is suspended — still load it so the middleware can block
                        pass
                    g.settings = SystemSettings.query.filter_by(
                        organization_id=g.org.id).first()
                    profile._organization_id = org_id
                else:
                    # Org was deleted — clear it from session
                    logger.info(f'Organization {org_id_str} not found, clearing from session')
                    session.pop('organization_id', None)
                    session.pop('role', None)
            except (ValueError, TypeError) as e:
                logger.warning(f'Invalid organization_id in session: {org_id_str}: {e}')
                session.pop('organization_id', None)
        else:
            # No org in session — try to find one from membership
            membership = Membership.query.filter_by(user_id=uid).first()
            if membership:
                import uuid as _uuid
                g.org = db.session.get(Organization, membership.organization_id)
                if g.org:
                    session['organization_id'] = str(membership.organization_id)
                    session['role'] = membership.role
                    profile._role = membership.role
                    profile._organization_id = membership.organization_id
                    g.settings = SystemSettings.query.filter_by(
                        organization_id=g.org.id).first()

    except Exception as e:
        logger.warning(f'load_user_from_session error: {e}')
        g.current_user = None
