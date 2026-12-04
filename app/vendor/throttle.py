"""Small sliding-window rate limiter for vendor endpoints.

Counts are kept in process memory, so each worker limits independently. That is
enough to blunt password guessing and form spam; set VENDOR_RATE_LIMITS=False to
turn it off (tests do for most cases).
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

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
}


def client_ip() -> str:
    return request.remote_addr or 'unknown'


def allow(name: str, *parts: str) -> bool:
    """Record one attempt; False when the limit for this key is already used up."""
    if not current_app.config.get('VENDOR_RATE_LIMITS', True):
        return True
    limit, window = LIMITS[name]
    key = ':'.join((name,) + tuple(str(p).lower() for p in parts))
    now = time.monotonic()
    with _lock:
        q = _hits[key]
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        return True


def reset() -> None:
    with _lock:
        _hits.clear()
