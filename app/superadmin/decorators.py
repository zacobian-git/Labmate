"""Access control for the platform console."""
from __future__ import annotations

from functools import wraps
from typing import Callable

from flask import abort, g

from app.auth import login_required


def is_platform_admin(user) -> bool:
    """True only for a real super admin profile (never an impersonated session)."""
    return bool(user is not None and getattr(user, 'is_super_admin_flag', False)
                and not getattr(user, 'is_banned', False) and not g.get('impersonator'))


def super_admin_required(f: Callable) -> Callable:
    """Signed-in super admins only. Everyone else gets 404, so the console's
    existence is not revealed. Anonymous visitors go to the login page."""

    @wraps(f)
    @login_required
    def wrapped(*args, **kwargs):
        if not is_platform_admin(g.get('current_user')):
            abort(404)
        return f(*args, **kwargs)

    return wrapped
