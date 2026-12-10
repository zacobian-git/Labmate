"""Give a test organisation a plan level, the way a super admin grant does."""
import uuid
from datetime import date, timedelta
from decimal import Decimal

from app.extensions import db
from app.models import plans

_TIERS = {0: 'free', 1: 'basic', 2: 'pro', 3: 'enterprise'}


def grant_plan(org, level: int = 3):
    """Put ``org`` on a plan of the given feature level (0 free … 3 enterprise) for a year."""
    tier = _TIERS[level]
    plan = plans.query.filter_by(code=f'test_{tier}').first()
    if plan is None:
        plan = plans(id=uuid.uuid4(), code=f'test_{tier}', tier=tier, name=tier.title(),
                     price=Decimal('0') if level == 0 else Decimal('100'), tax_percent=Decimal('0'),
                     billing_period='monthly', max_user=100, max_items=None, storage_limit=1024,
                     is_active=True, is_public=False, audience='lab')
        db.session.add(plan)
        db.session.flush()
    if level == 0:
        org.access_until, org.access_plan_id = None, None
    else:
        org.access_until, org.access_plan_id = date.today() + timedelta(days=365), plan.id
    db.session.commit()
    from app.billing.access import invalidate_cache
    try:
        invalidate_cache()
    except RuntimeError:
        pass
    return plan
