"""Sliding-window rate limiter for sign-in, registration and vendor forms.

Two stores (config RATE_LIMIT_STORE):

* ``memory``   - counts in process memory; each worker limits on its own. Fine
                 for one long-running server.
* ``database`` - counts in ``rate_limit_hits``, shared by every instance. The
                 default on Vercel, where each request may hit a fresh instance.
                 Uses its own connection, so it never commits a request's work;
                 if the database fails it falls back to memory.

Set RATE_LIMITS=False (all limits) or VENDOR_RATE_LIMITS=False to turn it off
(tests do for most cases).
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

from flask import current_app, request

_hits: dict[str, deque] = defaultdict(deque)
_lock = threading.Lock()

LIMITS = {                       # name: (max requests, window seconds)
    'login': (10, 15 * 60),
    'register': (5, 60 * 60),
    'forgot': (5, 60 * 60),
    'upload': (20, 60 * 60),
    'respond': (60, 60 * 60),
    'lab_request': (30, 24 * 60 * 60),
    # Lab sign-in (/login), shared with the vendor limiter for one implementation.
    'lab_login': (10, 15 * 60),          # per IP + email
    'lab_login_ip': (50, 15 * 60),       # per IP, across emails
    'lab_totp': (5, 15 * 60),            # per account
}


def client_ip() -> str:
    return request.remote_addr or 'unknown'


def allow(name: str, *parts: str) -> bool:
    """Record one attempt; False when the limit for this key is already used up."""
    if not current_app.config.get('VENDOR_RATE_LIMITS', True) or not current_app.config.get('RATE_LIMITS', True):
        return True
    limit, window = LIMITS[name]
    key = ':'.join((name,) + tuple(str(p).lower() for p in parts))
    if current_app.config.get('RATE_LIMIT_STORE') == 'database':
        try:
            return _db_allow(key, limit, window)
        except Exception:
            current_app.logger.exception('Database rate limiter failed; using in-memory limits')
    return _memory_allow(key, limit, window)


def _memory_allow(key: str, limit: int, window: int) -> bool:
    now = time.monotonic()
    with _lock:
        q = _hits[key]
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        return True


def _db_allow(key: str, limit: int, window: int) -> bool:
    from sqlalchemy import func, insert, select

    from app.extensions import db
    from app.models import RateLimitHit
    t = RateLimitHit.__table__
    now = datetime.now(timezone.utc)
    with db.engine.begin() as conn:            # separate transaction from the request's session
        used = conn.execute(select(func.count()).select_from(t)
                            .where(t.c.key == key, t.c.hit_at >= now - timedelta(seconds=window))).scalar()
        if used >= limit:
            return False
        conn.execute(insert(t).values(key=key, hit_at=now))
    return True


def purge(older_than: timedelta = timedelta(days=1)) -> int:
    """Delete old database hits (daily cron). Returns the number removed."""
    from sqlalchemy import delete

    from app.extensions import db
    from app.models import RateLimitHit
    t = RateLimitHit.__table__
    with db.engine.begin() as conn:
        return conn.execute(delete(t).where(t.c.hit_at < datetime.now(timezone.utc) - older_than)).rowcount or 0


def reset() -> None:
    with _lock:
        _hits.clear()
