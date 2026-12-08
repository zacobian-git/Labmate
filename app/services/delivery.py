"""Delivery status per purchase-order line item.

A supplier's delivery update covers either the whole order (``line_items`` is
NULL) or some line items, named by their position in ``items_json``. Positions
are stable: a PO's items can only be edited while it is a draft, and suppliers
never see drafts.

Each line item's status is the latest update that covers it.
"""
from __future__ import annotations

import json
from dataclasses import dataclass

# How far along each status is; 'delayed' is shown on top of the others.
PROGRESS = {'processing': 1, 'shipped': 2, 'delivered': 3}
LABELS = {'processing': 'Processing', 'shipped': 'Shipped', 'delivered': 'Delivered', 'delayed': 'Delayed'}


def tone(status: str | None) -> str:
    return {'delayed': 'danger', 'delivered': 'success'}.get(status or '', 'info')


def line_items(po) -> list[dict]:
    """The PO's line items as dicts, in stored order."""
    try:
        rows = json.loads(po.items_json) if po.items_json else []
    except (TypeError, ValueError):
        rows = []
    if isinstance(rows, list) and rows:
        return [r if isinstance(r, dict) else {} for r in rows]
    return [{'item_name': it.item_name, 'quantity': it.quantity, 'unit_price': it.unit_price,
             'total_price': it.total_price} for it in (po.items or [])]


def item_name(row: dict, index: int) -> str:
    return str(row.get('item_name') or row.get('name') or f'Item {index + 1}')[:200]


def item_states(po, items: list[dict] | None = None) -> list:
    """For each line item, the latest delivery update that covers it (or None)."""
    items = line_items(po) if items is None else items
    states = [None] * len(items)
    for update in po.delivery_updates:          # newest first (relationship order_by)
        covered = update.item_indexes
        for i in range(len(items)):
            if states[i] is None and (covered is None or i in covered):
                states[i] = update
        if all(states):
            break
    return states


@dataclass(frozen=True)
class DeliverySummary:
    status: str          # processing / shipped / delivered / delayed / partial
    label: str
    tone: str
    tracking_number: str | None


def summary(po) -> DeliverySummary | None:
    """One line for order lists: 'Shipped', or 'Partly delivered · 2 of 3' when items differ."""
    updates = po.delivery_updates
    if not updates:
        return None
    latest = updates[0]
    items = line_items(po)
    if not items:
        return DeliverySummary(latest.status, LABELS.get(latest.status, latest.status.title()),
                               tone(latest.status), latest.tracking_number)
    states = [u.status if u else None for u in item_states(po, items)]
    total = len(states)
    tracking = next((u.tracking_number for u in updates if u.tracking_number), None)
    if len(set(states)) == 1 and states[0]:
        s = states[0]
        return DeliverySummary(s, LABELS.get(s, s.title()), tone(s), tracking)
    delayed = states.count('delayed')
    if delayed:
        return DeliverySummary('delayed', f'Delayed · {delayed} of {total}', 'danger', tracking)
    for s, word in (('delivered', 'Partly delivered'), ('shipped', 'Partly shipped'),
                    ('processing', 'Processing')):
        done = sum(1 for x in states if x and PROGRESS.get(x, 0) >= PROGRESS[s])
        if done:
            return DeliverySummary('partial', f'{word} · {done} of {total}', 'warning', tracking)
    return DeliverySummary(latest.status, LABELS.get(latest.status, latest.status.title()),
                           tone(latest.status), tracking)


def select_items(items: list[dict], raw_values: list[str]) -> list[dict] | None:
    """Validate ticked positions from the form.

    Returns None when every item (or the order has no items) is ticked, meaning
    the whole order; otherwise the snapshot to store. Raises ValueError when no
    valid item is ticked.
    """
    if len(items) <= 1:
        return None
    chosen = set()
    for raw in raw_values:
        try:
            i = int(raw)
        except (TypeError, ValueError):
            continue
        if 0 <= i < len(items):
            chosen.add(i)
    if not chosen:
        raise ValueError('Tick at least one item this update is for.')
    if len(chosen) == len(items):
        return None
    return [{'i': i, 'name': item_name(items[i], i)} for i in sorted(chosen)]
