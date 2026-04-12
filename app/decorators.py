"""
app/decorators.py
=================
Flask route-protection decorators for LABMATE's RBAC system.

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
    @roles_required('admin', 'lab_manager')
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

from flask import abort, flash, redirect, request, url_for
from flask_login import current_user

from app.rbac import P, role_has_any, role_has_permission


# ── Internal helper ────────────────────────────────────────────────────────────

def _access_denied(message: str = "Access denied. You don't have permission to view this page."):
    """
    Flash an error and redirect to the dashboard, or return 403 for AJAX/API
    requests so the caller can handle it gracefully.
    """
    if request.accept_mimetypes.accept_json and not request.accept_mimetypes.accept_html:
        abort(403)
    flash(message, "danger")
    return redirect(url_for("main.index"))


def _login_redirect():
    flash("Please log in to access this page.", "warning")
    return redirect(url_for("auth.login", next=request.url))


def _ensure_authenticated() -> bool:
    return current_user.is_authenticated


# ── Core decorators ────────────────────────────────────────────────────────────

def permission_required(*permissions: str) -> Callable:
    """
    Decorator – allow access only if the current user holds ALL of the
    listed permissions.

    Works with both Flask-Login (session-based) users.  If the user is not
    authenticated they are redirected to the login page.

    Example::

        @inventory_bp.route('/edit/<int:item_id>', methods=['GET', 'POST'])
        @login_required
        @permission_required(P.INVENTORY_EDIT)
        def edit_inventory(item_id):
            ...
    """
    def decorator(f: Callable) -> Callable:
        @wraps(f)
        def wrapped(*args, **kwargs):
            if not _ensure_authenticated():
                return _login_redirect()
            # super_admin bypasses all checks
            if current_user.is_super_admin:
                return f(*args, **kwargs)
            for perm in permissions:
                if not role_has_permission(current_user.role, perm):
                    return _access_denied(
                        f"Access denied. The '{perm}' permission is required."
                    )
            return f(*args, **kwargs)
        return wrapped
    return decorator


def any_permission_required(*permissions: str) -> Callable:
    """
    Decorator – allow access if the current user holds AT LEAST ONE of
    the listed permissions (OR logic).

    Example::

        @any_permission_required(P.PO_CREATE, P.PO_EDIT)
        def po_form(): ...
    """
    def decorator(f: Callable) -> Callable:
        @wraps(f)
        def wrapped(*args, **kwargs):
            if not _ensure_authenticated():
                return _login_redirect()
            if current_user.is_super_admin:
                return f(*args, **kwargs)
            if not role_has_any(current_user.role, *permissions):
                return _access_denied(
                    "Access denied. Insufficient privileges."
                )
            return f(*args, **kwargs)
        return wrapped
    return decorator


def all_permissions_required(*permissions: str) -> Callable:
    """Alias – require ALL listed permissions (same as permission_required)."""
    return permission_required(*permissions)


# ── Role-based decorators (backward-compatible + new roles) ───────────────────

def roles_required(*roles: str) -> Callable:
    """
    Allow access only if ``current_user.role`` is in *roles*.

    Kept for backward compatibility; prefer ``permission_required`` for
    new routes.

    Example::

        @roles_required('admin', 'lab_manager')
        def manage(): ...
    """
    def decorator(f: Callable) -> Callable:
        @wraps(f)
        def wrapped(*args, **kwargs):
            if not _ensure_authenticated():
                return _login_redirect()
            if current_user.is_super_admin:
                return f(*args, **kwargs)
            if current_user.role not in roles:
                return _access_denied(
                    "Access denied. Your role does not permit this action."
                )
            return f(*args, **kwargs)
        return wrapped
    return decorator


# ── Convenience shorthand decorators ─────────────────────────────────────────

def admin_required(f: Callable) -> Callable:
    """Only admins (and super_admins) may access the decorated view."""
    @wraps(f)
    def wrapped(*args, **kwargs):
        if not _ensure_authenticated():
            return _login_redirect()
        if current_user.is_super_admin:
            return f(*args, **kwargs)
        if current_user.role != "admin":
            return _access_denied("Access denied. Admin privileges required.")
        return f(*args, **kwargs)
    return wrapped


def lab_manager_required(f: Callable) -> Callable:
    """Allow admin OR lab_manager (and super_admin)."""
    @wraps(f)
    def wrapped(*args, **kwargs):
        if not _ensure_authenticated():
            return _login_redirect()
        if current_user.is_super_admin:
            return f(*args, **kwargs)
        if current_user.role not in ("admin", "lab_manager"):
            return _access_denied(
                "Access denied. Lab Manager or Admin privileges required."
            )
        return f(*args, **kwargs)
    return wrapped


def staff_required(f: Callable) -> Callable:
    """Allow any role with operational access (excludes viewer)."""
    @wraps(f)
    def wrapped(*args, **kwargs):
        if not _ensure_authenticated():
            return _login_redirect()
        if current_user.is_super_admin:
            return f(*args, **kwargs)
        if current_user.role == "viewer":
            return _access_denied(
                "Access denied. This action requires at least Staff role."
            )
        return f(*args, **kwargs)
    return wrapped


def viewer_allowed(f: Callable) -> Callable:
    """
    Marker decorator – all authenticated users (including viewer) can access.
    Functionally equivalent to ``@login_required`` but makes intent explicit.
    """
    @wraps(f)
    def wrapped(*args, **kwargs):
        if not _ensure_authenticated():
            return _login_redirect()
        return f(*args, **kwargs)
    return wrapped


# ── Object-level ownership guard ──────────────────────────────────────────────

def owner_or_permission_required(permission: str) -> Callable:
    """
    Allow access if the user owns the resource **or** holds *permission*.

    The decorated view must accept an ``owner_id`` keyword argument that
    identifies the resource owner's user ID.

    Example::

        @owner_or_permission_required(P.REQUEST_APPROVE)
        def view_request(request_id, owner_id):
            ...
    """
    def decorator(f: Callable) -> Callable:
        @wraps(f)
        def wrapped(*args, **kwargs):
            if not _ensure_authenticated():
                return _login_redirect()
            if current_user.is_super_admin:
                return f(*args, **kwargs)
            owner_id = kwargs.get("owner_id")
            is_owner = (owner_id is not None and current_user.id == owner_id)
            has_perm = role_has_permission(current_user.role, permission)
            if not (is_owner or has_perm):
                return _access_denied(
                    "Access denied. You don't own this resource or lack "
                    f"the required permission ({permission})."
                )
            return f(*args, **kwargs)
        return wrapped
    return decorator
