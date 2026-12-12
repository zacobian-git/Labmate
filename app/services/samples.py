"""Sample & freezer storage rules.

A box is a grid of ``rows`` × ``cols`` positions, named like a plate: rows are
letters (A, B, …) and columns numbers, so "B7" is row 2, column 7. A sample
that is stored (or taken out for a while) holds one position; used-up and
discarded samples give their position back. Every change is written to the
sample's history (``SampleEvent``) so its chain of custody can be read back.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from sqlalchemy import func

from app.extensions import db
from app.models import Sample, SampleBox, SampleEvent

MAX_GRID = 26
MAX_COPIES = 96

# key → (label, colour used in the box grid)
SAMPLE_TYPES: dict[str, tuple[str, str]] = {
    'dna':       ('DNA', '#2563eb'),
    'rna':       ('RNA', '#7c3aed'),
    'protein':   ('Protein', '#0d9488'),
    'cells':     ('Cells / cell line', '#db2777'),
    'tissue':    ('Tissue', '#b45309'),
    'blood':     ('Blood / serum / plasma', '#dc2626'),
    'microbe':   ('Bacteria / yeast strain', '#65a30d'),
    'plasmid':   ('Plasmid', '#0284c7'),
    'antibody':  ('Antibody', '#9333ea'),
    'chemical':  ('Compound / chemical', '#475569'),
    'other':     ('Other', '#64748b'),
}

UNIT_KINDS: dict[str, str] = {
    'freezer_80': '−80 °C freezer',
    'freezer_20': '−20 °C freezer',
    'fridge':     '4 °C fridge',
    'ln2':        'Liquid nitrogen tank',
    'room':       'Room temperature cabinet',
    'other':      'Other',
}

STATUS_LABELS: dict[str, tuple[str, str]] = {
    'stored':    ('Stored', 'success'),
    'out':       ('Taken out', 'warning'),
    'used':      ('Used up', 'neutral'),
    'discarded': ('Discarded', 'danger'),
}

EVENT_LABELS: dict[str, tuple[str, str]] = {
    'created':   ('Added', 'fa-plus'),
    'edited':    ('Details changed', 'fa-pen'),
    'moved':     ('Moved', 'fa-right-left'),
    'thawed':    ('Thawed', 'fa-temperature-arrow-up'),
    'taken_out': ('Taken out', 'fa-arrow-up-from-bracket'),
    'returned':  ('Put back', 'fa-arrow-down'),
    'used':      ('Used up', 'fa-flask-vial'),
    'discarded': ('Discarded', 'fa-trash-can'),
    'restored':  ('Restored', 'fa-rotate-left'),
}

_POSITION = re.compile(r'^\s*([A-Za-z])\s*0*(\d{1,2})\s*$')


class SampleError(ValueError):
    """A sample change that cannot be applied; the message is safe to show users."""


def type_label(key: str) -> str:
    return SAMPLE_TYPES.get(key, SAMPLE_TYPES['other'])[0]


def type_colour(key: str) -> str:
    return SAMPLE_TYPES.get(key, SAMPLE_TYPES['other'])[1]


def position_label(row: int, col: int) -> str:
    return f'{chr(64 + row)}{col}'


def parse_position(value: str, box: SampleBox) -> tuple[int, int]:
    """'b7' → (2, 7), checked against the box size."""
    m = _POSITION.match(value or '')
    if not m:
        raise SampleError('Enter a position like A1 or C12.')
    row, col = ord(m.group(1).upper()) - 64, int(m.group(2))
    if not (1 <= row <= box.rows and 1 <= col <= box.cols):
        raise SampleError(f'{box.name} has positions A1 to {position_label(box.rows, box.cols)}.')
    return row, col


def occupied(box: SampleBox) -> dict[tuple[int, int], Sample]:
    return {(s.pos_row, s.pos_col): s
            for s in Sample.query.filter(Sample.box_id == box.id, Sample.pos_row.isnot(None))}


def free_positions(box: SampleBox, start: tuple[int, int] | None = None, taken=None):
    """Free positions in reading order (A1, A2 … B1 …), from ``start`` on."""
    taken = occupied(box) if taken is None else taken
    start_index = ((start[0] - 1) * box.cols + start[1] - 1) if start else 0
    for i in range(start_index, box.capacity):
        pos = (i // box.cols + 1, i % box.cols + 1)
        if pos not in taken:
            yield pos


def fill_counts(boxes) -> dict:
    """{box_id: number of positions in use} in one query."""
    ids = [b.id for b in boxes]
    if not ids:
        return {}
    rows = (db.session.query(Sample.box_id, func.count(Sample.id))
            .filter(Sample.box_id.in_(ids), Sample.pos_row.isnot(None))
            .group_by(Sample.box_id).all())
    return dict(rows)


def log(sample: Sample, kind: str, detail: str | None = None, user_id=None) -> SampleEvent:
    # Stamped here, not by the database: now() is fixed for a whole transaction,
    # and the history is read back newest first.
    now = datetime.now(timezone.utc)
    event = SampleEvent(organization_id=sample.organization_id, sample=sample, kind=kind,
                        detail=(detail or '').strip()[:500] or None, user_id=user_id, created_at=now)
    db.session.add(event)
    sample.updated_at = now
    return event


def place(sample: Sample, box: SampleBox, row: int, col: int) -> None:
    """Put ``sample`` at box position (row, col), which must be free."""
    if box.organization_id != sample.organization_id:
        raise SampleError('That box was not found.')
    if not (1 <= row <= box.rows and 1 <= col <= box.cols):
        raise SampleError(f'{box.name} has positions A1 to {position_label(box.rows, box.cols)}.')
    other = Sample.query.filter(Sample.box_id == box.id, Sample.pos_row == row, Sample.pos_col == col,
                                Sample.id != sample.id).first() if box.id else None
    if other is not None:
        raise SampleError(f'{position_label(row, col)} in {box.name} already holds {other.name}.')
    sample.box, sample.box_id, sample.pos_row, sample.pos_col = box, box.id, row, col


def where(sample: Sample) -> str:
    """'Freezer A › Rack 2 › Box 7 · B4', or '' if it holds no position."""
    if sample.box is None or sample.position is None:
        return ''
    return f'{sample.box.path} · {sample.position}'


# ── Things that happen to a sample ────────────────────────────────────────────

def move(sample: Sample, box: SampleBox, row: int, col: int, *, user_id=None) -> None:
    if not sample.is_active:
        raise SampleError('Only stored samples can be moved. Restore it first.')
    before = where(sample)
    place(sample, box, row, col)
    after = f'{box.path} · {position_label(row, col)}'
    if before == after:
        raise SampleError('The sample is already there.')
    log(sample, 'moved', f'{before or "No position"} → {after}', user_id)


def thaw(sample: Sample, *, note: str = '', user_id=None) -> None:
    if not sample.is_active:
        raise SampleError('This sample is no longer in storage.')
    sample.thaw_count = (sample.thaw_count or 0) + 1
    detail = f'Freeze–thaw cycle {sample.thaw_count}' + (f' — {note}' if note else '')
    log(sample, 'thawed', detail, user_id)


def take_out(sample: Sample, *, note: str = '', user_id=None) -> None:
    if sample.status != 'stored':
        raise SampleError('Only stored samples can be taken out.')
    sample.status = 'out'
    log(sample, 'taken_out', note or 'Position kept for it', user_id)


def put_back(sample: Sample, *, note: str = '', user_id=None) -> None:
    if sample.status != 'out':
        raise SampleError('This sample is not taken out.')
    sample.status = 'stored'
    log(sample, 'returned', note, user_id)


def finish(sample: Sample, status: str, *, note: str = '', user_id=None) -> None:
    """Mark used up or discarded; its box position becomes free."""
    if status not in ('used', 'discarded'):
        raise SampleError('Unknown status.')
    if not sample.is_active:
        raise SampleError('This sample is already finished.')
    was = where(sample)
    sample.status = status
    sample.box_id, sample.box, sample.pos_row, sample.pos_col = None, None, None, None
    log(sample, status, ' — '.join(p for p in (note, f'was at {was}' if was else '') if p), user_id)


def restore(sample: Sample, box: SampleBox, row: int, col: int, *, user_id=None) -> None:
    """Undo "used up" / "discarded": back into storage at a free position."""
    if sample.is_active:
        raise SampleError('This sample is still in storage.')
    place(sample, box, row, col)
    sample.status = 'stored'
    log(sample, 'restored', f'Back at {box.path} · {position_label(row, col)}', user_id)
