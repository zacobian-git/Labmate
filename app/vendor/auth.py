"""Vendor sign-in state, guards and signed tokens. Independent of app.auth (lab users)."""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from functools import wraps

from flask import flash, g, jsonify, redirect, request, session, url_for

from app.extensions import db

logger = logging.getLogger(__name__)

SESSION_USER = 'vendor_user_id'
SESSION_VERSION = 'vendor_sv'


def _wants_json() -> bool:
    return (request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
            or (request.accept_mimetypes.accept_json and not request.accept_mimetypes.accept_html))


def load_vendor_from_session() -> None:
    """Attach g.vendor_user / g.vendor for /vendor requests. Ends sessions that are no longer valid."""
    from app.models import VendorUser
    g.vendor_user = None
    g.vendor = None
    raw = session.get(SESSION_USER)
    if not raw:
        return
    try:
        user = db.session.get(VendorUser, uuid.UUID(str(raw)))
    except (ValueError, TypeError):
        user = None
    except Exception as exc:                       # database hiccup: treat as signed out
        logger.warning('load_vendor_from_session failed: %s', exc)
        db.session.rollback()
        user = None
    vendor = user.vendor if user else None
    if (not user or not user.is_active or not vendor or vendor.deleted_at
            or session.get(SESSION_VERSION) != user.session_version):
        session.clear()
        return
    if vendor.status == 'suspended':
        session.clear()
        session['_suspended'] = True
        return
    g.vendor_user = user
    g.vendor = vendor


def login_vendor(user) -> None:
    session.clear()
    session[SESSION_USER] = str(user.id)
    session[SESSION_VERSION] = user.session_version
    session.permanent = True
    user.last_login_at = datetime.now(timezone.utc)


def logout_vendor() -> None:
    session.clear()


def end_all_sessions(user) -> None:
    """Invalidate every signed-in session of this vendor user (password change, suspension)."""
    user.session_version = (user.session_version or 1) + 1


def vendor_login_required(f):
    @wraps(f)
    def wrapped(*args, **kwargs):
        if g.get('vendor_user') is None:
            suspended = session.pop('_suspended', False)
            if _wants_json():
                return jsonify(error='Please sign in to the supplier portal.'), 401
            if suspended:
                flash('This supplier account is suspended. Contact support for help.', 'danger')
            else:
                flash('Please sign in to the supplier portal.', 'info')
            return redirect(url_for('vendor.login', next=request.full_path if request.method == 'GET' else None))
        return f(*args, **kwargs)
    return wrapped


# ── Signed, single-purpose tokens ─────────────────────────────────────────────

def _serializer(purpose: str):
    from flask import current_app
    from itsdangerous import URLSafeTimedSerializer
    return URLSafeTimedSerializer(current_app.config['SECRET_KEY'], salt=f'labcore-vendor-{purpose}')


def _fingerprint(user, purpose: str) -> str:
    # A reset link stops working once the password changes; a verify link once used.
    if purpose == 'reset':
        return (user.password_hash or '')[-16:]
    if purpose == 'verify':
        return 'done' if user.email_verified_at else 'open'
    return ''


def make_token(purpose: str, user) -> str:
    return _serializer(purpose).dumps({'u': str(user.id), 'f': _fingerprint(user, purpose)})


def read_token(purpose: str, token: str, max_age: int):
    """The VendorUser a valid, unexpired, unused token belongs to; else None."""
    from itsdangerous import BadSignature
    from app.models import VendorUser
    try:
        data = _serializer(purpose).loads(token, max_age=max_age)
        user = db.session.get(VendorUser, uuid.UUID(data['u']))
    except (BadSignature, KeyError, TypeError, ValueError):
        return None
    if not user or data.get('f') != _fingerprint(user, purpose):
        return None
    return user
