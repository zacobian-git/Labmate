"""
Role-based access control decorators.
"""
from functools import wraps
from flask import flash, redirect, url_for
from flask_login import current_user


def roles_required(*roles):
    """Allow only users whose role is in *roles*."""
    def decorator(f):
        @wraps(f)
        def wrapped(*args, **kwargs):
            if current_user.role not in roles:
                flash('Access denied. Insufficient privileges.', 'danger')
                return redirect(url_for('main.index'))
            return f(*args, **kwargs)
        return wrapped
    return decorator


def admin_required(f):
    """Allow only admin users."""
    @wraps(f)
    def wrapped(*args, **kwargs):
        if current_user.role != 'admin':
            flash('Access denied. Admin privileges required.', 'danger')
            return redirect(url_for('main.index'))
        return f(*args, **kwargs)
    return wrapped
