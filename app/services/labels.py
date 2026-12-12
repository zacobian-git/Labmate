"""QR labels and scanning.

Every label carries a short link, ``https://<host>/q/<code>``, where the code is
one letter for the kind of record followed by its id in hex:
``s1f0c…`` is a sample. Any phone camera opens the link; the in-app scanner
reads it without leaving the scan page. Codes are resolved inside the signed-in
user's organisation only, so a label from another lab finds nothing.

Supplier barcodes (EAN, Code 128 …) and typed text are looked up against item
barcodes and catalog numbers, lot numbers, sample names and serial numbers.
"""
from __future__ import annotations

import base64
import io
import re
import uuid
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from flask import g, request, url_for
from sqlalchemy import func

from app.auth import current_user
from app.models import Equipment, InventoryItem, InventoryLot, Sample, SampleBox, StorageUnit
from app.rbac import P

MAX_LABELS = 500
MAX_CODE = 500

# letter → (model, label, icon)
KINDS: dict[str, tuple[type, str, str]] = {
    'i': (InventoryItem, 'Item', 'fa-flask'),
    'l': (InventoryLot, 'Lot', 'fa-layer-group'),
    's': (Sample, 'Sample', 'fa-vial'),
    'b': (SampleBox, 'Box', 'fa-table-cells'),
    'u': (StorageUnit, 'Freezer', 'fa-snowflake'),
    'e': (Equipment, 'Equipment', 'fa-microscope'),
}
_LETTER = {model: k for k, (model, _, _) in KINDS.items()}
# names used in label URLs (?item=…&sample=…)
PARAMS: dict[str, str] = {'item': 'i', 'lot': 'l', 'sample': 's', 'box': 'b', 'unit': 'u', 'equipment': 'e'}

_CODE = re.compile(r'^([ilsbue])([0-9a-f]{32})$', re.I)

SIZES: dict[str, tuple[str, int, int]] = {
    'tube':   ('Tube · 38 × 19 mm', 38, 19),
    'small':  ('Small · 50 × 25 mm', 50, 25),
    'medium': ('Medium · 70 × 37 mm (A4 sheet of 24)', 70, 37),
    'large':  ('Large · 100 × 50 mm', 100, 50),
}


# ── Codes ─────────────────────────────────────────────────────────────────────

def code_for(obj) -> str:
    return _LETTER[type(obj)] + obj.id.hex


def link_for(obj) -> str:
    """The absolute link printed in a label's QR code."""
    return url_for('scan.open_code', code=code_for(obj), _external=True)


def parse_code(text: str):
    """(letter, UUID) from a code, or from a /q/<code> link on any host; else None."""
    text = (text or '').strip()
    if '/' in text:
        path = urlsplit(text).path if '://' in text else text
        parts = [p for p in path.split('/') if p]
        if len(parts) < 2 or parts[-2] != 'q':
            return None
        text = parts[-1]
    m = _CODE.match(text)
    return (m.group(1).lower(), uuid.UUID(m.group(2))) if m else None


def can_see(letter: str) -> bool:
    """Whether the current user may open records of this kind (permission and plan)."""
    from app.billing.features import has_feature
    if letter in ('i', 'l'):
        return current_user.can(P.INVENTORY_VIEW)
    if letter in ('s', 'b', 'u'):
        return current_user.can(P.SAMPLE_VIEW) and has_feature('samples')
    if letter == 'e':
        return current_user.can(P.EQUIPMENT_VIEW) and has_feature('equipment')
    return False


def fetch(letter: str, obj_id):
    """The record in the current organisation, or None."""
    model = KINDS[letter][0]
    return model.for_org(g.org.id).filter_by(id=obj_id).first()


def page_for(obj) -> str:
    """The record's page in the app."""
    if isinstance(obj, InventoryItem):
        return url_for('inventory.view_inventory', item_id=obj.id)
    if isinstance(obj, InventoryLot):
        return url_for('lots.view_lot', item_id=obj.inventory_item_id, lot_id=obj.id)
    if isinstance(obj, Sample):
        return url_for('samples.view_sample', sample_id=obj.id)
    if isinstance(obj, SampleBox):
        return url_for('samples.view_box', box_id=obj.id)
    if isinstance(obj, StorageUnit):
        return url_for('samples.view_unit', unit_id=obj.id)
    if isinstance(obj, Equipment):
        return url_for('equipment.view', id=obj.id)
    raise TypeError(type(obj))


def _qty(value) -> str:
    from decimal import Decimal
    from app.services.stock import _fmt
    return _fmt(Decimal(str(value or 0)))


# ── Lookup (scan page) ────────────────────────────────────────────────────────

@dataclass
class Match:
    letter: str
    title: str
    sub: str
    url: str
    actions: list = field(default_factory=list)     # [(label, url, icon)]

    def as_dict(self) -> dict:
        model, kind, icon = KINDS[self.letter]
        return {'kind': kind, 'icon': icon, 'title': self.title, 'sub': self.sub, 'url': self.url,
                'actions': [{'label': a, 'url': u, 'icon': i} for a, u, i in self.actions]}


def describe(obj) -> Match:
    """A scan result for ``obj`` with the quick actions the user may take."""
    from app.services import samples as sample_svc
    letter = _LETTER[type(obj)]
    url = page_for(obj)
    if isinstance(obj, InventoryItem):
        bits = [f'{_qty(obj.quantity)} in stock', obj.catalog_number and f'Cat. {obj.catalog_number}',
                obj.location and (obj.location.path or obj.location.name)]
        m = Match(letter, obj.name, ' · '.join(b for b in bits if b), url)
        if current_user.can(P.STOCK_MOVE):
            m.actions += [('Use stock', url_for('inventory.stock_movement', item_id=obj.id, type='out'), 'fa-minus'),
                          ('Receive', url_for('inventory.stock_movement', item_id=obj.id, type='in'), 'fa-plus')]
        return m
    if isinstance(obj, InventoryLot):
        bits = [f'{_qty(obj.quantity)} left', obj.expiry_date and f'expires {obj.expiry_date:%d %b %Y}']
        m = Match(letter, f'{obj.item.name} · lot {obj.lot_number}', ' · '.join(b for b in bits if b), url)
        if current_user.can(P.STOCK_MOVE) and obj.in_stock:
            m.actions.append(('Use from this lot', url_for('inventory.stock_movement', item_id=obj.inventory_item_id,
                                                           type='out', lot=obj.id), 'fa-minus'))
        return m
    if isinstance(obj, Sample):
        status = sample_svc.STATUS_LABELS.get(obj.status, (obj.status,))[0]
        bits = [sample_svc.type_label(obj.sample_type), sample_svc.where(obj) or status]
        if obj.status == 'out':
            bits.append(status)
        m = Match(letter, obj.name, ' · '.join(bits), url)
        if obj.box_id:
            m.actions.append(('Open box', url_for('samples.view_box', box_id=obj.box_id), 'fa-table-cells'))
        return m
    if isinstance(obj, SampleBox):
        used = sample_svc.fill_counts([obj]).get(obj.id, 0)
        m = Match(letter, obj.name, f'{obj.path} · {used} of {obj.capacity} used', url)
        if current_user.can(P.SAMPLE_EDIT) and used < obj.capacity:
            m.actions.append(('Add sample', url_for('samples.new_sample', box=obj.id), 'fa-plus'))
        return m
    if isinstance(obj, StorageUnit):
        return Match(letter, obj.name, sample_svc.UNIT_KINDS.get(obj.kind, 'Storage'), url)
    if isinstance(obj, Equipment):
        return Match(letter, obj.name, ' · '.join(b for b in (obj.serial_num and f'S/N {obj.serial_num}',
                                                               obj.location_name) if b), url)
    raise TypeError(type(obj))


def lookup(text: str) -> dict:
    """What a scanned or typed code points to.

    Returns ``{'matches': [...], 'exact': bool}``, or ``{'redirect': url}`` for a
    link to another page of this site (e.g. an older label that links straight
    to an item page).
    """
    text = (text or '').strip()[:MAX_CODE]
    if not text:
        return {'matches': [], 'exact': False}

    parsed = parse_code(text)
    if parsed:
        letter, obj_id = parsed
        obj = fetch(letter, obj_id) if can_see(letter) else None
        return {'matches': [describe(obj).as_dict()] if obj else [], 'exact': obj is not None}

    if '://' in text:
        parts = urlsplit(text)
        same_site = parts.netloc and parts.netloc.lower() == request.host.lower()
        if same_site and parts.path.startswith('/') and not parts.path.startswith('//'):
            return {'redirect': parts.path + (f'?{parts.query}' if parts.query else '')}
        return {'matches': [], 'exact': False, 'foreign': True}

    oid, key = g.org.id, text.lower()
    found: list = []
    if can_see('i'):
        try:
            found += InventoryItem.for_org(oid).filter_by(id=uuid.UUID(text)).all()   # old labels print the id
        except ValueError:
            pass
        found += (InventoryItem.for_org(oid)
                  .filter((func.lower(InventoryItem.barcode) == key) | (func.lower(InventoryItem.catalog_number) == key))
                  .limit(20).all())
        found += InventoryLot.for_org(oid).filter(func.lower(InventoryLot.lot_number) == key).limit(20).all()
    if can_see('s'):
        found += Sample.for_org(oid).filter(func.lower(Sample.name) == key).limit(20).all()
        found += SampleBox.for_org(oid).filter(func.lower(SampleBox.name) == key).limit(5).all()
    if can_see('e'):
        found += Equipment.for_org(oid).filter(func.lower(Equipment.serial_num) == key).limit(5).all()
    exact = bool(found)
    if not found and len(key) >= 2:
        like = f'%{key.replace("%", "").replace("_", "")}%'
        if can_see('i'):
            found += InventoryItem.for_org(oid).filter(func.lower(InventoryItem.name).like(like)).limit(8).all()
        if can_see('s'):
            found += (Sample.for_org(oid).filter(func.lower(Sample.name).like(like), Sample.status.in_(('stored', 'out')))
                      .limit(8).all())
    seen, unique = set(), []
    for obj in found:
        if (type(obj), obj.id) not in seen:
            seen.add((type(obj), obj.id))
            unique.append(obj)
    return {'matches': [describe(o).as_dict() for o in unique[:20]], 'exact': exact}


# ── Labels ────────────────────────────────────────────────────────────────────

def qr_data_uri(text: str) -> str:
    """An SVG QR code as a data: URI (error correction M, quiet zone of 2)."""
    import qrcode
    import qrcode.image.svg
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=2,
                       image_factory=qrcode.image.svg.SvgPathImage)
    qr.add_data(text)
    qr.make(fit=True)
    buf = io.BytesIO()
    qr.make_image().save(buf)
    return 'data:image/svg+xml;base64,' + base64.b64encode(buf.getvalue()).decode()


def label_for(obj) -> dict:
    """What a label shows: a title, up to three short lines, and its QR link."""
    from app.services import samples as sample_svc
    if isinstance(obj, InventoryItem):
        title = obj.name
        lines = [obj.catalog_number and f'Cat. {obj.catalog_number}', obj.company,
                 obj.location and (obj.location.path or obj.location.name)]
    elif isinstance(obj, InventoryLot):
        title = obj.item.name
        lines = [f'Lot {obj.lot_number}', obj.expiry_date and f'Exp. {obj.expiry_date:%d %b %Y}',
                 obj.received_on and f'Rec. {obj.received_on:%d %b %Y}']
    elif isinstance(obj, Sample):
        title = obj.name
        lines = [' · '.join(b for b in (sample_svc.type_label(obj.sample_type), obj.concentration) if b),
                 obj.box and f'{obj.box.name} · {obj.position}',
                 ' · '.join(b for b in (obj.collected_on and f'{obj.collected_on:%d %b %Y}',
                                        obj.owner and (obj.owner.full_name or obj.owner.email)) if b)]
    elif isinstance(obj, SampleBox):
        title = obj.name
        lines = [obj.unit.name if obj.unit else None, obj.rack.name if obj.rack else None, f'{obj.rows} × {obj.cols}']
    elif isinstance(obj, StorageUnit):
        title = obj.name
        lines = [sample_svc.UNIT_KINDS.get(obj.kind), obj.temperature,
                 obj.location and (obj.location.path or obj.location.name)]
    elif isinstance(obj, Equipment):
        title = obj.name
        lines = [obj.serial_num and f'S/N {obj.serial_num}', obj.location_name]
    else:
        raise TypeError(type(obj))
    link = link_for(obj)
    return {'kind': KINDS[_LETTER[type(obj)]][1], 'title': title, 'lines': [ln for ln in lines if ln][:3],
            'code': code_for(obj), 'link': link, 'qr': qr_data_uri(link)}


def _ids(values) -> list:
    out = []
    for raw in values:
        for part in str(raw).split(','):
            try:
                out.append(uuid.UUID(part.strip()))
            except ValueError:
                continue
    return out


def collect(args) -> list:
    """Records to label from ?item=…&lot=…&sample=… (lists
    or comma-separated). With ``contents=1`` a box brings its samples, a freezer
    its boxes and an item its lots in stock. Kinds come in a fixed order (items,
    lots, samples, boxes, freezers, equipment), each in the order given; kinds the
    user cannot see are skipped."""
    from app.services import samples as sample_svc
    contents = args.get('contents') in ('1', 'true', 'on')
    out, seen = [], set()

    def add(obj):
        key = (type(obj), obj.id)
        if key not in seen and len(out) < MAX_LABELS:
            seen.add(key)
            out.append(obj)

    for param, letter in PARAMS.items():
        ids = _ids(args.getlist(param))
        if not ids or not can_see(letter):
            continue
        model = KINDS[letter][0]
        rows = {o.id: o for o in model.for_org(g.org.id).filter(model.id.in_(ids[:MAX_LABELS])).all()}
        for obj_id in ids:
            obj = rows.get(obj_id)
            if obj is None:
                continue
            add(obj)
            if not contents:
                continue
            if isinstance(obj, InventoryItem):
                from app.services.stock import all_lots
                for lot in all_lots(obj):
                    if lot.in_stock:
                        add(lot)
            elif isinstance(obj, SampleBox):
                taken = sample_svc.occupied(obj)
                for key in sorted(taken):
                    add(taken[key])
            elif isinstance(obj, StorageUnit):
                for box in obj.boxes:
                    add(box)
    return out
