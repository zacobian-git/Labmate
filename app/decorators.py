"""
app/decorators.py
=================
Flask route-protection decorators for LABCORE's RBAC system.

Usage examples
--------------
    # Require a specific permission
    @permission_required(P.INVENTORY_EDIT)
    def edit_item(item_id): ...

    # Require ANY of the listed permissions (OR logic)
    @any_permission_required(P.PO_CREATE, P.PO_EDIT)
    def po_form(): ...

    # Require ALL listed permissions (AND logic)
    @all_permissions_required(P.PO_CREATE, P.VENDOR_CREATE)
    def quick_po(): ...

    # Legacy: restrict to named roles (backward-compatible)
    @roles_required('admin')
    def admin_only_view(): ...

    # Convenience shorthand
    @admin_required
    def admin_panel(): ...

    @lab_manager_required
    def manager_section(): ...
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


def any_permission_required(*permissions: str) -> Callable:
    """
    Decorator – allow access if the current user holds AT LEAST ONE of
    the listed permissions (OR logic).
    """
    def decorator(f: Callable) -> Callable:
        @wraps(f)
        def wrapped(*args, **kwargs):
            if not current_user.is_authenticated:
                return _login_redirect()
            if not current_user.has_any_permission(*permissions):
                return _access_denied()
            return f(*args, **kwargs)
        return wrapped
    return decorator


def all_permissions_required(*permissions: str) -> Callable:
    """Alias – require ALL listed permissions."""
    return permission_required(*permissions)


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


def lab_manager_required(f: Callable) -> Callable:
    """Legacy alias for Admin-only routes (and super_admin)."""
    @wraps(f)
    def wrapped(*args, **kwargs):
        if not current_user.is_authenticated:
            return _login_redirect()
        if not current_user.is_lab_manager:
            return _access_denied()
        return f(*args, **kwargs)
    return wrapped


def staff_required(f: Callable) -> Callable:
    """Allow standard Users, Admins, and super_admins."""
    @wraps(f)
    def wrapped(*args, **kwargs):
        if not current_user.is_authenticated:
            return _login_redirect()
        if not current_user.is_staff_or_above:
            return _access_denied()
        return f(*args, **kwargs)
    return wrapped


def viewer_allowed(f: Callable) -> Callable:
    """
    Marker decorator – all authenticated users can access.
    """
    @wraps(f)
    def wrapped(*args, **kwargs):
        if not current_user.is_authenticated:
            return _login_redirect()
        return f(*args, **kwargs)
    return wrapped


# ── Object-level ownership guard ──────────────────────────────────────────────

def owner_or_permission_required(permission: str) -> Callable:
    """
    Allow access if the user owns the resource **or** holds *permission*.
    """
    def decorator(f: Callable) -> Callable:
        @wraps(f)
        def wrapped(*args, **kwargs):
            if not current_user.is_authenticated:
                return _login_redirect()
            if current_user.is_super_admin:
                return f(*args, **kwargs)
            
            owner_id = kwargs.get("owner_id")
            # Convert owner_id to string for UUID comparison if needed
            is_owner = (owner_id is not None and str(current_user.id) == str(owner_id))
            has_perm = current_user.has_permission(permission)
            
            if not (is_owner or has_perm):
                return _access_denied()
            return f(*args, **kwargs)
        return wrapped
    return decorator
