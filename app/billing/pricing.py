"""Price arithmetic shared by checkout, the pricing page and plan sync.

All money is Decimal, rounded half-up to the paisa. A plan's ``price`` is the
amount per cycle before tax; the customer pays ``price + GST``, and that total
(in paise) is what the Razorpay plan must charge.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

PAISA = Decimal('0.01')


def _money(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(PAISA, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Quote:
    base: Decimal          # per cycle, before tax
    tax_percent: Decimal
    tax: Decimal
    total: Decimal         # what the customer is charged per cycle
    period: str            # 'monthly' | 'yearly'

    @property
    def total_paise(self) -> int:
        return int(self.total * 100)

    @property
    def per_month(self) -> Decimal:
        """Effective monthly cost of the total (for annual plans)."""
        return _money(self.total / 12) if self.period == 'yearly' else self.total


def quote(plan) -> Quote:
    base = _money(plan.price)
    rate = Decimal(str(plan.tax_percent or 0))
    tax = _money(base * rate / 100)
    return Quote(base=base, tax_percent=rate, tax=tax, total=base + tax,
                 period='yearly' if plan.is_yearly else 'monthly')


def annual_saving(monthly_plan, yearly_plan) -> tuple[Decimal, int] | None:
    """Money saved per year by paying annually, and the saving in whole percent."""
    if not monthly_plan or not yearly_plan:
        return None
    twelve = quote(monthly_plan).total * 12
    yearly = quote(yearly_plan).total
    if twelve <= 0 or yearly >= twelve:
        return None
    saved = twelve - yearly
    return saved, int((saved / twelve * 100).to_integral_value(rounding=ROUND_HALF_UP))
