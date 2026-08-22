"""
app/billing/seed.py
===================
Initial seed data and helper functions for LabCore subscription plans.
"""

from __future__ import annotations
import uuid
from decimal import Decimal
from typing import Any, List, Dict

DEFAULT_PLANS: List[Dict[str, Any]] = [
    {
        "name": "Starter",
        "price": Decimal("0.00"),
        "billing_period": "monthly",
        "max_user": 2,
        "storage_limit": 50,  # 50 MB
        "is_active": True,
        "razorpay_plan_id": None,
        "features": [
            "Up to 2 user accounts",
            "Up to 25 inventory items",
            "Basic inventory tracking",
            "Manual entry",
            "50 MB file storage",
            "Community support",
        ],
    },
    {
        "name": "Basic Monthly",
        "price": Decimal("399.00"),
        "billing_period": "monthly",
        "max_user": 3,
        "storage_limit": 250,  # 250 MB
        "is_active": True,
        "razorpay_plan_id": "plan_TSnlMujwLAq43J",
        "features": [
            "Up to 3 users",
            "Up to 200 inventory items",
            "Inventory + purchase orders",
            "Low stock alerts",
            "Basic reporting",
            "250 MB file storage",
            "Email support",
        ],
    },
    {
        "name": "Basic Annual",
        "price": Decimal("3591.00"),
        "billing_period": "yearly",
        "max_user": 3,
        "storage_limit": 250,  # 250 MB
        "is_active": True,
        "razorpay_plan_id": "plan_TSnnJNHmO7S4F8",
        "features": [
            "Up to 3 users",
            "Up to 200 inventory items",
            "Inventory + purchase orders",
            "Low stock alerts",
            "Basic reporting",
            "250 MB file storage",
            "Email support",
            "Save 25% on annual billing",
        ],
    },
    {
        "name": "Pro Monthly",
        "price": Decimal("999.00"),
        "billing_period": "monthly",
        "max_user": 10,
        "storage_limit": 10240,  # 10 GB
        "is_active": True,
        "razorpay_plan_id": "plan_TSnmSHuBSWzmDn",
        "features": [
            "Up to 10 users",
            "Unlimited inventory items",
            "Full lab management suite",
            "Sample & experiment tracking",
            "Advanced analytics & reports",
            "Barcode & QR code support",
            "Data export (Excel, CSV, PDF)",
            "10 GB file storage",
            "Priority support",
        ],
    },
    {
        "name": "Pro Annual",
        "price": Decimal("8991.00"),
        "billing_period": "yearly",
        "max_user": 10,
        "storage_limit": 10240,  # 10 GB
        "is_active": True,
        "razorpay_plan_id": "plan_TSnp4AJwnqxjwl",
        "features": [
            "Up to 10 users",
            "Unlimited inventory items",
            "Full lab management suite",
            "Sample & experiment tracking",
            "Advanced analytics & reports",
            "Barcode & QR code support",
            "Data export (Excel, CSV, PDF)",
            "10 GB file storage",
            "Priority support",
            "Save 25% on annual billing",
        ],
    },
    {
        "name": "Enterprise",
        "price": Decimal("4999.00"),
        "billing_period": "monthly",
        "max_user": 100,
        "storage_limit": 102400,  # 100 GB
        "is_active": True,
        "razorpay_plan_id": "plan_TSnoLqmIg2VHaR",
        "features": [
            "Unlimited users",
            "Unlimited data & items",
            "Custom integrations & API access",
            "Dedicated account manager",
            "GxP audit log compliance",
            "100 GB file storage",
            "24/7 SLA & phone support",
        ],
    },
]


def seed_plans_to_db() -> int:
    """
    Seed standard subscription plans into the `plans` table if not already present.
    Returns the number of plans inserted.
    """
    from app.extensions import db
    from app.models import plans

    inserted = 0
    updated = 0
    for plan_data in DEFAULT_PLANS:
        existing = plans.query.filter_by(name=plan_data["name"]).first()
        if not existing:
            new_plan = plans(
                id=uuid.uuid4(),
                name=plan_data["name"],
                price=plan_data["price"],
                billing_period=plan_data["billing_period"],
                max_user=plan_data["max_user"],
                storage_limit=plan_data["storage_limit"],
                is_active=plan_data["is_active"],
                razorpay_plan_id=plan_data.get("razorpay_plan_id"),
                features=plan_data.get("features", []),
            )
            db.session.add(new_plan)
            inserted += 1
        else:
            changed = False
            for key, val in plan_data.items():
                if getattr(existing, key) != val:
                    setattr(existing, key, val)
                    changed = True
            if changed:
                updated += 1

    if inserted > 0 or updated > 0:
        db.session.commit()

    return inserted + updated
