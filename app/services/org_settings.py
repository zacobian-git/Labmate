"""Organisation settings: defaults, validation and the helpers the app reads.

Settings columns are nullable so older rows keep working; every reader goes
through these helpers, which supply the default when a value is unset.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from flask import g

CURRENCIES: dict[str, tuple[str, str]] = {
    'INR': ('₹', 'Indian rupee'),
    'USD': ('$', 'US dollar'),
    'EUR': ('€', 'Euro'),
    'GBP': ('£', 'British pound'),
    'JPY': ('¥', 'Japanese yen'),
    'CNY': ('CN¥', 'Chinese yuan'),
    'AUD': ('A$', 'Australian dollar'),
    'CAD': ('C$', 'Canadian dollar'),
    'SGD': ('S$', 'Singapore dollar'),
    'AED': ('AED ', 'UAE dirham'),
    'CHF': ('CHF ', 'Swiss franc'),
    'ZAR': ('R', 'South African rand'),
}
# Latin-1 safe text for the PDF renderer, whose core fonts lack ₹ € etc.
PDF_CURRENCY = {'INR': 'Rs. ', 'USD': '$', 'EUR': 'EUR ', 'GBP': 'GBP ', 'JPY': 'JPY ', 'CNY': 'CNY ',
                'AUD': 'A$', 'CAD': 'C$', 'SGD': 'S$', 'AED': 'AED ', 'CHF': 'CHF ', 'ZAR': 'R'}

DEFAULT_CURRENCY = 'INR'
DEFAULT_EXPIRY_DAYS = 30
DEFAULT_REORDER_LEVEL = Decimal('5')
DEFAULT_PO_PREFIX = 'PO'

EXPIRY_CHOICES = (7, 14, 30, 60, 90, 180)
TIMEOUT_CHOICES = ((0, 'Never (stay signed in)'), (15, '15 minutes'), (30, '30 minutes'),
                   (60, '1 hour'), (240, '4 hours'), (480, '8 hours'))

_DOMAIN_RE = re.compile(r'^(?=.{3,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$')
_PREFIX_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9/_-]{0,11}$')
_EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')


def _settings(settings=None):
    return settings if settings is not None else g.get('settings')


# ── Readers ──────────────────────────────────────────────────────────────────

def currency_code(settings=None) -> str:
    code = getattr(_settings(settings), 'currency_code', None)
    return code if code in CURRENCIES else DEFAULT_CURRENCY


def currency_symbol(settings=None) -> str:
    return CURRENCIES[currency_code(settings)][0]


def pdf_currency(settings=None) -> str:
    return PDF_CURRENCY[currency_code(settings)]


def expiry_days(settings=None) -> int:
    days = getattr(_settings(settings), 'expiry_warning_days', None)
    return days if isinstance(days, int) and 1 <= days <= 365 else DEFAULT_EXPIRY_DAYS


def default_reorder_level(settings=None) -> Decimal:
    level = getattr(_settings(settings), 'default_reorder_level', None)
    return Decimal(level) if level is not None else DEFAULT_REORDER_LEVEL


def low_stock_alerts_on(settings=None) -> bool:
    value = getattr(_settings(settings), 'low_stock_alerts', None)
    return value is not False


def approval_required(settings=None) -> bool:
    value = getattr(_settings(settings), 'require_new_item_approval', None)
    return value is not False


def po_prefix(settings=None) -> str:
    return getattr(_settings(settings), 'po_prefix', None) or DEFAULT_PO_PREFIX


def session_timeout(settings=None) -> int:
    minutes = getattr(_settings(settings), 'session_timeout_minutes', None)
    return minutes if isinstance(minutes, int) and minutes > 0 else 0


def allowed_domains(settings=None) -> list[str]:
    raw = getattr(_settings(settings), 'allowed_email_domains', None) or ''
    return [d for d in (x.strip().lower().lstrip('@') for x in raw.split(',')) if d]


def email_domain_allowed(email: str, settings=None, domains=None) -> bool:
    """True if *email* is at an allowed domain (or a subdomain of one), or no list is set."""
    if domains is None:
        domains = allowed_domains(settings)
    if not domains:
        return True
    domain = (email or '').rsplit('@', 1)[-1].lower()
    return any(domain == d or domain.endswith('.' + d) for d in domains)


def next_po_number(org_id, settings=None, today=None) -> str:
    """Next free number like PO-202612-0007.

    Counting rows reuses numbers after a deletion; take the highest number
    already used this month instead, and skip anything still taken.
    """
    from datetime import date
    from app.models import PurchaseRecord

    stem = f'{po_prefix(settings)}-{(today or date.today()).strftime("%Y%m")}-'
    used = {n for (n,) in PurchaseRecord.query.with_entities(PurchaseRecord.po_number)
            .filter(PurchaseRecord.organization_id == org_id,
                    PurchaseRecord.po_number.like(stem.replace('%', r'\%').replace('_', r'\_') + '%',
                                                  escape='\\'))}
    highest = 0
    for n in used:
        tail = n[len(stem):]
        if tail.isdigit():
            highest = max(highest, int(tail))
    seq = highest + 1
    while f'{stem}{seq:04d}' in used:
        seq += 1
    return f'{stem}{seq:04d}'


# ── Validation of submitted values ───────────────────────────────────────────

def parse_domains(raw: str) -> tuple[str, list[str]]:
    """Normalise a comma/space separated domain list; returns (value, bad entries)."""
    parts = [p.strip().lower().lstrip('@') for p in re.split(r'[\s,;]+', raw or '') if p.strip()]
    bad = [p for p in parts if not _DOMAIN_RE.match(p)]
    good = list(dict.fromkeys(p for p in parts if _DOMAIN_RE.match(p)))
    return ', '.join(good), bad


def valid_prefix(value: str) -> bool:
    return bool(_PREFIX_RE.match(value or ''))


def valid_email(value: str) -> bool:
    return bool(_EMAIL_RE.match(value or ''))


def parse_decimal(value, *, minimum=Decimal('0'), maximum=Decimal('1000000')):
    try:
        d = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None
    if not d.is_finite() or d < minimum or d > maximum:
        return None
    return d
