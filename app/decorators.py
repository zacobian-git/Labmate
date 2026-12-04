"""
app/decorators.py
=================
Flask route-protection decorators for LABCORE's RBAC system.

Usage
-----
    @permission_required(P.INVENTORY_EDIT)   # user must hold every listed permission
    @roles_required('admin')                 # user's role must be one of these
    @admin_required                          # admins and super admins only
"""
from __future__ import annotations

from functools import wraps
from typing import Callable

from urllib.parse import urlsplit

from flask import abort, flash, jsonify, redirect, request, url_for
from app.auth import current_user


ACCESS_DENIED_MESSAGE = 'Access denied. Please contact your administrator.'

# ── Internal helper ────────────────────────────────────────────────────────────

def _access_denied():
    """
    Show a standard access-denied popup for browser requests, or return JSON
    for API requests.
    """
    if request.accept_mimetypes.accept_json and not request.accept_mimetypes.accept_html:
        return jsonify({'error': ACCESS_DENIED_MESSAGE}), 403
    flash(ACCESS_DENIED_MESSAGE, 'access_denied')
    referrer = request.referrer
    if referrer and urlsplit(referrer).netloc in ('', request.host):
        return redirect(referrer)
    return redirect(url_for('main.index'))


def _login_redirect():
    flash("Please log in to access this page.", "warning")
    return redirect(url_for("auth.login", next=request.url))


# ── Core decorators ────────────────────────────────────────────────────────────

def permission_required(*permissions: str) -> Callable:
    """
    Decorator – allow access only if the current user holds ALL of the
    listed permissions.
    """
    def decorator(f: Callable) -> Callable:
        @wraps(f)
        def wrapped(*args, **kwargs):
            if not current_user.is_authenticated:
                return _login_redirect()
            if not current_user.has_all_permissions(*permissions):
                return _access_denied()
            return f(*args, **kwargs)
        return wrapped
    return decorator


# ── Role-based decorators (backward-compatible) ──────────────────────────────

def roles_required(*roles: str) -> Callable:
    """
    Allow access only if ``current_user.role`` is in *roles*.
    """
    def decorator(f: Callable) -> Callable:
        @wraps(f)
        def wrapped(*args, **kwargs):
            if not current_user.is_authenticated:
                return _login_redirect()
            if current_user.role not in roles and not current_user.is_super_admin:
                return _access_denied()
            return f(*args, **kwargs)
        return wrapped
    return decorator


# ── Convenience shorthand decorators ─────────────────────────────────────────

def admin_required(f: Callable) -> Callable:
    """Only admins (and super_admins) may access the decorated view."""
    @wraps(f)
    def wrapped(*args, **kwargs):
        if not current_user.is_authenticated:
            return _login_redirect()
        if not current_user.is_admin:
            return _access_denied()
        return f(*args, **kwargs)
    return wrapped
