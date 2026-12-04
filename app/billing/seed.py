"""
Recommended plan catalogue (see docs/billing/03-pricing.md).

This is starting data, not configuration-in-code: ``flask billing seed-plans``
inserts any plan whose ``code`` is not yet in the database and never changes an
existing row, so prices edited in the database stay as edited. Razorpay plan
ids are not seeded; ``flask billing sync-plans`` creates them in whichever
Razorpay account and mode (test or live) the server's keys belong to.
"""
from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

GST_PERCENT = Decimal('18.00')

_ALL_MODULES = 'All modules: inventory, requests, purchasing, equipment, projects and reports'

DEFAULT_PLANS: list[dict[str, Any]] = [
    {
        'code': 'free', 'tier': 'free', 'name': 'Free', 'sort_order': 0,
        'description': 'For trying LabMate or a very small lab.',
        'price': Decimal('0.00'), 'tax_percent': GST_PERCENT, 'billing_period': 'monthly',
        'max_user': 2, 'max_items': 100, 'storage_limit': 100,
        'features': [_ALL_MODULES, 'Up to 2 users', 'Up to 100 inventory items', '100 MB file storage',
                     'Help centre support'],
    },
    {
        'code': 'lab_monthly', 'tier': 'lab', 'name': 'Lab', 'sort_order': 10,
        'description': 'For a working lab group.',
        'price': Decimal('299.00'), 'tax_percent': GST_PERCENT, 'billing_period': 'monthly',
        'max_user': 5, 'max_items': 1000, 'storage_limit': 1024,
        'features': [_ALL_MODULES, 'Up to 5 users', 'Up to 1,000 inventory items', '1 GB file storage',
                     'Email support'],
    },
    {
        'code': 'lab_yearly', 'tier': 'lab', 'name': 'Lab', 'sort_order': 11,
        'description': 'For a working lab group.',
        'price': Decimal('2990.00'), 'tax_percent': GST_PERCENT, 'billing_period': 'yearly',
        'max_user': 5, 'max_items': 1000, 'storage_limit': 1024,
        'features': [_ALL_MODULES, 'Up to 5 users', 'Up to 1,000 inventory items', '1 GB file storage',
                     'Email support'],
    },
    {
        'code': 'pro_monthly', 'tier': 'pro', 'name': 'Pro', 'sort_order': 20,
        'description': 'For a department or core facility.',
        'price': Decimal('799.00'), 'tax_percent': GST_PERCENT, 'billing_period': 'monthly',
        'max_user': 15, 'max_items': None, 'storage_limit': 10240,
        'features': [_ALL_MODULES, 'Up to 15 users', 'Unlimited inventory items', '10 GB file storage',
                     'Priority email support'],
    },
    {
        'code': 'pro_yearly', 'tier': 'pro', 'name': 'Pro', 'sort_order': 21,
        'description': 'For a department or core facility.',
        'price': Decimal('7990.00'), 'tax_percent': GST_PERCENT, 'billing_period': 'yearly',
        'max_user': 15, 'max_items': None, 'storage_limit': 10240,
        'features': [_ALL_MODULES, 'Up to 15 users', 'Unlimited inventory items', '10 GB file storage',
                     'Priority email support'],
    },
    # Vendor marketplace listing. ₹100 including GST (decision D1): tax_percent is
    # 0 here so Razorpay charges exactly ₹100; the vendor's GST invoice splits the
    # 18% out of the total (app/vendor/billing.py).
    {
        'code': 'vendor_monthly', 'tier': 'vendor', 'audience': 'vendor', 'name': 'Supplier listing',
        'sort_order': 100, 'description': 'Marketplace listing for suppliers.',
        'price': Decimal('100.00'), 'tax_percent': Decimal('0.00'), 'billing_period': 'monthly',
        'max_user': 1, 'max_items': None, 'storage_limit': 0,
        'features': ['Listed in the LABCORE vendor marketplace', 'Receive lab requests',
                     'Purchase orders, delivery updates and invoices'],
    },
]


def seed_plans_to_db(retire_legacy: bool = False) -> dict[str, int]:
    """Insert missing catalogue plans. Never edits or deletes existing rows.

    ``retire_legacy`` hides plans without a ``code`` (the pre-2026-12 catalogue)
    from new purchases by setting ``is_active = false``. Organisations already
    subscribed to them keep their plan and are renewed by Razorpay as before.
    """
    from app.extensions import db
    from app.models import plans

    inserted = retired = 0
    existing = {p.code for p in plans.query.filter(plans.code.isnot(None)).all()}
    for data in DEFAULT_PLANS:
        if data['code'] in existing:
            continue
        db.session.add(plans(id=uuid.uuid4(), is_active=True, is_public=True, **data))
        inserted += 1
    if retire_legacy:
        retired = (plans.query.filter(plans.code.is_(None), plans.is_active.is_(True))
                   .update({'is_active': False}, synchronize_session=False))
    db.session.commit()
    return {'inserted': inserted, 'retired': retired}
