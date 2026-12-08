"""Platform-wide switches set by the super admin.

    announcement   banner shown on every lab and vendor page
    maintenance    everyone except super admins sees a maintenance page
    registrations  whether new labs / vendors may sign up

Reads are cached per process for a few seconds, so a change reaches every
worker within ``_TTL`` seconds. If the table does not exist yet (migration not
run), the defaults apply and nothing fails.
"""
from __future__ import annotations

import copy
import logging
import time

from flask import g, render_template, request

logger = logging.getLogger(__name__)

DEFAULTS: dict[str, dict] = {
    'announcement': {'enabled': False, 'message': '', 'level': 'info'},
    'maintenance': {'enabled': False,
                    'message': 'LABCORE is being updated and will be back shortly. Thank you for your patience.'},
    'registrations': {'labs': True, 'vendors': True},
}
ANNOUNCEMENT_LEVELS = ('info', 'warning', 'danger', 'success')
_TTL = 10.0
_cache: dict = {'at': 0.0, 'values': None}


def invalidate() -> None:
    _cache['at'] = 0.0
    _cache['values'] = None
    g.pop('_platform_settings', None)


def _load() -> dict:
    from app.extensions import db
    from app.models import PlatformSetting
    values = copy.deepcopy(DEFAULTS)
    try:
        for row in PlatformSetting.query.all():
            if row.key in values and isinstance(row.value, dict):
                values[row.key].update({k: v for k, v in row.value.items() if k in values[row.key]})
    except Exception as e:                 # table missing before the migration
        logger.debug('platform_settings unavailable, using defaults: %s', e)
        db.session.rollback()
    return values


def all_settings() -> dict:
    cached = g.get('_platform_settings')
    if cached is not None:
        return cached
    now = time.monotonic()
    if _cache['values'] is None or now - _cache['at'] > _TTL:
        _cache['values'] = _load()
        _cache['at'] = now
    g._platform_settings = _cache['values']
    return _cache['values']


def get(key: str) -> dict:
    return all_settings()[key]


def save(actor, key: str, value: dict) -> dict:
    """Store one setting (super admin console) and audit it. Commits."""
    from app.extensions import db
    from app.models import PlatformSetting
    from app.superadmin.services import audit
    if key not in DEFAULTS:
        raise KeyError(key)
    clean = copy.deepcopy(DEFAULTS[key])
    clean.update({k: v for k, v in value.items() if k in clean})
    row = db.session.get(PlatformSetting, key)
    before = dict(row.value) if row else None
    if row is None:
        row = PlatformSetting(key=key, value=clean, updated_by=actor.id)
        db.session.add(row)
    else:
        row.value = clean
        row.updated_by = actor.id
    audit(actor, f'settings.{key}', 'PlatformSetting', key, {'before': before, 'after': clean})
    db.session.commit()
    invalidate()
    return clean


# ── Enforcement used by the main app ──────────────────────────────────────────

def registrations_open(kind: str) -> bool:
    return bool(get('registrations').get(kind, True))


def announcement() -> dict | None:
    a = get('announcement')
    return a if a.get('enabled') and (a.get('message') or '').strip() else None


# Reachable during maintenance: sign-in (so the super admin can get in),
# health checks, payment webhooks, scheduled jobs and static files.
_MAINTENANCE_EXEMPT = frozenset({'static', 'main.health_check', 'auth.login', 'auth.login_totp', 'auth.logout',
                                 'billing.razorpay_webhook', 'main.robots_txt', 'cron.daily'})


def maintenance_response():
    """A 503 page while maintenance mode is on, for everyone but super admins."""
    endpoint = request.endpoint or ''
    if endpoint in _MAINTENANCE_EXEMPT or endpoint.endswith('.static') or 'webhook' in endpoint:
        return None
    m = get('maintenance')
    if not m.get('enabled'):
        return None
    user = g.get('current_user')
    if (user is not None and getattr(user, 'is_super_admin_flag', False)) or g.get('impersonator') is not None:
        return None
    resp = render_template('errors/maintenance.html', message=m.get('message')), 503
    return resp[0], 503, {'Retry-After': '600'}
