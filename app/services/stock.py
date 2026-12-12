"""Stock movement service — the single place inventory quantities change.

Every change to ``InventoryItem.quantity`` should go through
:func:`record_movement` so that

* the item row is locked while its balance is recalculated (no lost updates
  when two people move the same item at once),
* arithmetic is done in ``Decimal`` (no float drift on 0.1 + 0.2),
* every change leaves a ``StockTransaction`` row, which makes the movement
  history a complete ledger that the running balance can be rebuilt from,
* low-stock alerts fire exactly once, when the balance crosses the reorder
  level, and only after the change is committed.

Movement kinds
--------------
``in``     stock received / returned          → transaction type ``inbound``,  +qty
``out``    stock consumed / disposed          → transaction type ``outbound``, +qty
``count``  physical count sets the balance    → transaction type ``adjustment``, signed delta
``adjust`` a signed correction (edits, import) → transaction type ``adjustment``, signed delta

Lots
----
For an item with ``track_lots`` every movement names a lot, and the movement
applies to that lot: ``out`` cannot take more than the lot holds and ``count``
sets the lot's balance. The item's quantity moves by the same amount, so it
always equals the sum of its lots, and its ``expiry_date`` is kept at the
earliest expiry among lots that still hold stock (so expiry reports, alerts and
the item page keep working unchanged).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from flask import current_app
from sqlalchemy import case, func

from app.extensions import db
from app.models import InventoryItem, InventoryLot, StockTransaction

MAX_QUANTITY = Decimal('1000000000')   # sanity ceiling for a single balance
MAX_LOT_NUMBER = 80
EXISTING_STOCK_LOT = 'Existing stock'

# Reason codes shown in the movement form, grouped by movement kind.
REASONS: dict[str, list[tuple[str, str]]] = {
    'in': [
        ('received', 'Received from supplier'),
        ('returned', 'Returned to stock'),
        ('transfer_in', 'Transferred in'),
        ('other', 'Other'),
    ],
    'out': [
        ('used', 'Used in experiment / analysis'),
        ('issued', 'Issued to a person or team'),
        ('expired', 'Expired — disposed'),
        ('damaged', 'Damaged / spilled'),
        ('transfer_out', 'Transferred out'),
        ('returned_supplier', 'Returned to supplier'),
        ('other', 'Other'),
    ],
    'count': [
        ('stocktake', 'Physical stock count'),
        ('correction', 'Correcting a recording error'),
        ('other', 'Other'),
    ],
}
_KIND_TO_TYPE = {'in': 'inbound', 'out': 'outbound', 'count': 'adjustment', 'adjust': 'adjustment'}


class StockError(ValueError):
    """A movement that cannot be applied; the message is safe to show users."""


@dataclass
class MovementResult:
    movement: StockTransaction | None
    before: Decimal
    after: Decimal
    crossed_low_stock: bool

    @property
    def delta(self) -> Decimal:
        return self.after - self.before


def to_decimal(value, field: str = 'Quantity') -> Decimal:
    """Parse user/DB input into a finite Decimal or raise StockError."""
    if isinstance(value, Decimal):
        d = value
    else:
        try:
            d = Decimal(str(value).strip().replace(',', '')) if value not in (None, '') else None
        except (InvalidOperation, ValueError):
            d = None
    if d is None or not d.is_finite():
        raise StockError(f'{field} must be a number.')
    return d


def reason_label(kind: str, code: str) -> str | None:
    return dict(REASONS.get(kind, [])).get(code)


def _lock(item: InventoryItem) -> InventoryItem:
    """Re-read the item with a row lock (PostgreSQL); SQLite ignores the lock."""
    return (db.session.query(InventoryItem)
            .filter(InventoryItem.id == item.id)
            .with_for_update()
            .populate_existing()
            .one())


def _lock_lot(lot: InventoryLot) -> InventoryLot:
    return (db.session.query(InventoryLot)
            .filter(InventoryLot.id == lot.id)
            .with_for_update()
            .populate_existing()
            .one())


def record_movement(item: InventoryItem, kind: str, quantity, *, user_id=None,
                    reason: str = '', lock: bool = True,
                    allow_noop: bool = False, lot: InventoryLot | None = None) -> MovementResult:
    """Apply a stock movement to ``item`` and add its ledger row to the session.

    ``quantity`` is the amount moved for ``in``/``out``, the counted balance
    for ``count``, and the signed change for ``adjust``.  For a lot-tracked
    item ``lot`` is required and the movement applies to it (a ``count`` is a
    count of that lot).  The caller commits.
    """
    if kind not in _KIND_TO_TYPE:
        raise StockError('Unknown movement type.')
    qty = to_decimal(quantity)
    if lock:
        item = _lock(item)
    if lot is not None:
        if not item.track_lots:
            raise StockError('This item does not track lots.')
        # One session, one identity map: the lot's item is this very object.
        if lot.item is not item:
            raise StockError('That lot belongs to a different item.')
        # Lock saved lots; a new or just-edited lot is ours alone (re-reading would drop the edits).
        if lock and lot.id is not None and not db.session.is_modified(lot):
            lot = _lock_lot(lot)
    elif item.track_lots:
        raise StockError('Choose the lot this movement is for.')

    before = Decimal(str(item.quantity or 0))
    # The balance the movement acts on: the lot's for tracked items, else the item's.
    held = Decimal(str(lot.quantity or 0)) if lot is not None else before
    where = f'lot {lot.lot_number}' if lot is not None else 'stock'

    if kind == 'in':
        if qty <= 0:
            raise StockError('Quantity must be greater than zero.')
        held_after = held + qty
    elif kind == 'out':
        if qty <= 0:
            raise StockError('Quantity must be greater than zero.')
        if qty > held:
            raise StockError(f'Only {_fmt(held)} in {where} — you cannot remove {_fmt(qty)}.')
        held_after = held - qty
    elif kind == 'count':
        if qty < 0:
            raise StockError('A counted quantity cannot be negative.')
        held_after = qty
    else:  # adjust
        held_after = held + qty
        if held_after < 0:
            raise StockError('This change would make the stock negative.')

    delta = held_after - held
    after = before + delta
    if after > MAX_QUANTITY:
        raise StockError('That quantity is too large.')

    if delta == 0 and not allow_noop:
        if kind == 'count':
            raise StockError(f'The count matches the recorded {where} ({_fmt(held)}); nothing to adjust.')
        raise StockError('Nothing to record.')

    movement = None
    if delta != 0:
        now = datetime.now(timezone.utc)
        movement = StockTransaction(
            organization_id=item.organization_id,
            inventory_item_id=item.id,
            type=_KIND_TO_TYPE[kind],
            # inbound/outbound store the moved amount; adjustments store the signed delta
            quantity=qty if kind in ('in', 'out') else delta,
            performed_by=user_id,
            reason=(reason or '').strip()[:500] or None,
            approved=True,
            approved_by_id=user_id,
        )
        if lot is not None:
            movement.lot = lot
            lot.quantity = held_after
            lot.updated_at = now
        db.session.add(movement)
        item.quantity = after
        item.updated_at = now
    if lot is not None:
        sync_item_expiry(item)

    reorder = Decimal(str(item.min_stock_level if item.min_stock_level is not None else 5))
    crossed = before > reorder >= after
    return MovementResult(movement, before, after, crossed)


# ── Lots ──────────────────────────────────────────────────────────────────────

def clean_lot_number(value) -> str:
    number = ' '.join(str(value or '').split())
    if not number:
        raise StockError('Enter the lot number.')
    if len(number) > MAX_LOT_NUMBER:
        raise StockError(f'A lot number can be at most {MAX_LOT_NUMBER} characters.')
    return number


def find_lot(item: InventoryItem, lot_number: str) -> InventoryLot | None:
    """The item's lot with this number, ignoring case and spacing."""
    wanted = clean_lot_number(lot_number).casefold()
    for lot in InventoryLot.query.filter_by(inventory_item_id=item.id):
        if ' '.join(lot.lot_number.split()).casefold() == wanted:
            return lot
    return None


def open_lot(item: InventoryItem, lot_number, *, expiry_date=None, received_on=None,
             user_id=None) -> InventoryLot:
    """The item's lot with this number, created (empty) if it is new.

    One lot number is one batch, so it cannot be given two expiry dates.
    """
    number = clean_lot_number(lot_number)
    lot = find_lot(item, number) if item.id else None
    if lot is not None:
        if expiry_date and lot.expiry_date and expiry_date != lot.expiry_date:
            raise StockError(f'Lot {lot.lot_number} is already recorded with expiry '
                             f'{lot.expiry_date.strftime("%d %b %Y")}. Check the lot number or the date.')
        if expiry_date and not lot.expiry_date:
            lot.expiry_date = expiry_date
        return lot
    lot = InventoryLot(organization_id=item.organization_id, item=item, lot_number=number,
                       quantity=Decimal('0'), expiry_date=expiry_date,
                       received_on=received_on or date.today(), created_by=user_id)
    db.session.add(lot)
    return lot


def lots_for_use(item: InventoryItem) -> list[InventoryLot]:
    """Lots holding stock, in the order they should be used: earliest expiry
    first (first expired, first out), lots without an expiry last, then oldest."""
    lots = InventoryLot.query.filter(InventoryLot.inventory_item_id == item.id,
                                     InventoryLot.quantity > 0).all()
    return sorted(lots, key=lambda l: (l.expiry_date is None, l.expiry_date or date.max,
                                       l.received_on or date.max,
                                       l.created_at.timestamp() if l.created_at else float('inf')))


def all_lots(item: InventoryItem) -> list[InventoryLot]:
    """Every lot: those in stock in use order, then used-up ones, newest first."""
    in_stock = lots_for_use(item)
    empty = (InventoryLot.query.filter(InventoryLot.inventory_item_id == item.id,
                                       InventoryLot.quantity <= 0)
             .order_by(InventoryLot.updated_at.desc()).all())
    return in_stock + empty


def sync_item_expiry(item: InventoryItem) -> None:
    """A tracked item's expiry is the earliest expiry among lots holding stock."""
    item.expiry_date = (db.session.query(func.min(InventoryLot.expiry_date))
                        .filter(InventoryLot.inventory_item_id == item.id, InventoryLot.quantity > 0)
                        .scalar())


def enable_lot_tracking(item: InventoryItem, lot_number=None, *, user_id=None) -> InventoryLot | None:
    """Start tracking ``item`` by lot. Stock already on hand goes into one lot
    (named ``lot_number``, or "Existing stock"), carrying the item's expiry date;
    the item's total does not change, so no ledger row is written."""
    item = _lock(item)
    if item.track_lots:
        return None
    on_hand = Decimal(str(item.quantity or 0))
    item.track_lots = True
    lot = None
    if on_hand > 0:
        lot = open_lot(item, lot_number or EXISTING_STOCK_LOT, expiry_date=item.expiry_date, user_id=user_id)
        lot.quantity = Decimal(str(lot.quantity or 0)) + on_hand
        lot.notes = lot.notes or 'Stock on hand when lot tracking was turned on.'
        sync_item_expiry(item)
    item.updated_at = datetime.now(timezone.utc)
    return lot


def disable_lot_tracking(item: InventoryItem) -> None:
    """Stop tracking by lot. The item keeps its total; the lots stay as a
    record (and in the movement history) but no longer hold stock."""
    item = _lock(item)
    if not item.track_lots:
        return
    for lot in InventoryLot.query.filter(InventoryLot.inventory_item_id == item.id, InventoryLot.quantity != 0):
        lot.quantity = Decimal('0')
    item.track_lots = False
    item.updated_at = datetime.now(timezone.utc)


def signed_delta(m: StockTransaction) -> Decimal:
    """Change in stock caused by a ledger row (+ in, − out, ± adjustment)."""
    q = Decimal(str(m.quantity or 0))
    return -q if m.type == 'outbound' else q


def with_running_balance(item, movements: list[StockTransaction]) -> list[dict]:
    """Attach balance-after to each movement (newest first), walking back from
    today's stock. ``item`` may be an item, or a lot with that lot's movements."""
    balance = Decimal(str(item.quantity or 0))
    rows = []
    for m in movements:
        d = signed_delta(m)
        rows.append({'m': m, 'delta': d, 'after': balance})
        balance -= d
    return rows


def usage_stats(item: InventoryItem, today: date | None = None) -> dict:
    """Consumption figures for the item page: one aggregate query."""
    today = today or date.today()
    now = datetime.now(timezone.utc)
    d30, d90 = now - timedelta(days=30), now - timedelta(days=90)
    T = StockTransaction
    out = T.type == 'outbound'
    row = db.session.query(
        func.coalesce(func.sum(case((out & (T.created_at >= d30), T.quantity), else_=0)), 0),
        func.coalesce(func.sum(case((out & (T.created_at >= d90), T.quantity), else_=0)), 0),
        func.max(case((T.type == 'inbound', T.created_at))),
        func.max(case((out, T.created_at))),
        func.min(T.created_at),
        func.count(T.id),
    ).filter(T.organization_id == item.organization_id, T.inventory_item_id == item.id).one()

    used_30, used_90 = Decimal(str(row[0])), Decimal(str(row[1]))
    first = row[4]
    if first is not None and first.tzinfo is None:
        first = first.replace(tzinfo=timezone.utc)
    # Average over the time we actually have history for (max 90 days, min 7)
    span = 90 if first is None else max(7, min(90, (now - first).days or 1))
    daily = used_90 / Decimal(span) if used_90 else Decimal(0)
    on_hand = Decimal(str(item.quantity or 0))
    days_cover = int(on_hand / daily) if daily > 0 else None

    runout = today + timedelta(days=days_cover) if days_cover is not None else None
    expiry = item.expiry_date
    return {
        'used_30': used_30,
        'used_90': used_90,
        'avg_daily': daily,
        'days_cover': days_cover,
        'runout_date': runout,
        # Stock that will still be on the shelf when it expires, at today's usage rate.
        'expires_before_use': bool(expiry and expiry >= today and
                                   (runout is None or expiry < runout) and on_hand > 0),
        'last_in': row[2],
        'last_out': row[3],
        'movement_count': int(row[5] or 0),
    }


def notify_if_low(result: MovementResult, item: InventoryItem) -> None:
    """Send low-stock alerts after commit; never let an alert failure break the request."""
    if not result.crossed_low_stock:
        return
    from app.services.org_settings import low_stock_alerts_on
    if not low_stock_alerts_on():
        return
    from app.services.mailer import notify_low_stock
    from app.services.notifications import push_low_stock
    for send in (push_low_stock, notify_low_stock):
        try:
            send(item)
        except Exception:
            current_app.logger.exception('Low-stock alert failed for item %s', item.id)


def _fmt(d: Decimal) -> str:
    s = f'{d.normalize():f}'
    return '0' if s in ('-0', '') else s
