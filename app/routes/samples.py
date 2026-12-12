"""Sample & freezer storage: freezers → racks → boxes (grids) → samples.

Pro plan feature "samples". Permissions: sample:view to look, sample:edit to
add and handle samples, sample:storage to set up freezers, racks and boxes and
to delete sample records. All queries are scoped to g.org.
"""
import uuid
from datetime import date

from flask import Blueprint, flash, g, jsonify, redirect, render_template, request, url_for
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app.auth import current_user, login_required
from app.decorators import permission_required
from app.extensions import db
from app.models import (Location, Membership, Profile, Project, Sample, SampleBox, SampleRack,
                        StorageUnit)
from app.rbac import P
from app.services import samples as svc
from app.services.samples import SampleError

samples_bp = Blueprint('samples', __name__, url_prefix='/samples')


@samples_bp.before_request
def _require_plan():
    """Sample storage is a Pro feature. Signed-out visitors go on to the login check."""
    from app.billing.features import blocked_response, has_feature
    if current_user.is_authenticated and g.get('org') and not has_feature('samples'):
        return blocked_response('samples')


@samples_bp.context_processor
def _sample_helpers():
    return {'sample_types': svc.SAMPLE_TYPES, 'unit_kinds': svc.UNIT_KINDS, 'status_labels': svc.STATUS_LABELS,
            'event_labels': svc.EVENT_LABELS, 'type_label': svc.type_label, 'type_colour': svc.type_colour,
            'position_label': svc.position_label}


def _oid():
    return g.org.id


def _uuid(value):
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def _get(model, obj_id):
    return model.for_org(_oid()).filter_by(id=obj_id).first_or_404()


def _text(name, limit=200):
    return (request.form.get(name) or '').strip()[:limit] or None


def _date(name):
    raw = (request.form.get(name) or '').strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise SampleError('Enter a valid date.')


def _all_boxes():
    return (SampleBox.for_org(_oid())
            .options(selectinload(SampleBox.unit), selectinload(SampleBox.rack))
            .join(StorageUnit, StorageUnit.id == SampleBox.unit_id)
            .order_by(StorageUnit.name, SampleBox.name).all())


def _members():
    return (Profile.query.join(Membership, Membership.user_id == Profile.id)
            .filter(Membership.organization_id == _oid())
            .order_by(Profile.full_name, Profile.email).all())


# ── Overview ──────────────────────────────────────────────────────────────────

@samples_bp.route('/')
@login_required
@permission_required(P.SAMPLE_VIEW)
def index():
    units = (StorageUnit.for_org(_oid()).options(selectinload(StorageUnit.boxes), selectinload(StorageUnit.location))
             .order_by(StorageUnit.name).all())
    fills = svc.fill_counts([b for u in units for b in u.boxes])
    unit_stats = {u.id: {'boxes': len(u.boxes),
                         'capacity': sum(b.capacity for b in u.boxes),
                         'used': sum(fills.get(b.id, 0) for b in u.boxes)} for u in units}
    samples = (Sample.for_org(_oid())
               .options(selectinload(Sample.box).selectinload(SampleBox.unit),
                        selectinload(Sample.box).selectinload(SampleBox.rack),
                        selectinload(Sample.owner), selectinload(Sample.project))
               .order_by(Sample.updated_at.desc()).limit(1000).all())
    summary = {
        'stored': sum(1 for s in samples if s.status == 'stored'),
        'out': sum(1 for s in samples if s.status == 'out'),
        'finished': sum(1 for s in samples if not s.is_active),
        'units': len(units),
        'free': sum(st['capacity'] - st['used'] for st in unit_stats.values()),
        'mine': sum(1 for s in samples if s.is_active and s.owner_id == current_user.id),
    }
    return render_template('samples/index.html', units=units, unit_stats=unit_stats, samples=samples,
                           summary=summary, projects=Project.for_org(_oid()).order_by(Project.name).all())


# ── Freezers / storage units ──────────────────────────────────────────────────

@samples_bp.route('/units/new', methods=['GET', 'POST'])
@samples_bp.route('/units/<uuid:unit_id>/edit', methods=['GET', 'POST'])
@login_required
@permission_required(P.SAMPLE_STORAGE)
def unit_form(unit_id=None):
    unit = _get(StorageUnit, unit_id) if unit_id else StorageUnit(organization_id=_oid())
    errors = {}
    if request.method == 'POST':
        name = _text('name')
        if not name:
            errors['name'] = 'Enter a name.'
        elif (StorageUnit.for_org(_oid()).filter(db.func.lower(StorageUnit.name) == name.lower(),
                                                 StorageUnit.id != unit.id).first()):
            errors['name'] = 'Another freezer already has this name.'
        kind = request.form.get('kind')
        if kind not in svc.UNIT_KINDS:
            errors['kind'] = 'Choose a type.'
        loc_id = _uuid(request.form.get('location_id'))
        location = Location.for_org(_oid()).filter_by(id=loc_id).first() if loc_id else None
        if not errors:
            unit.name, unit.kind = name, kind
            unit.temperature = _text('temperature', 40)
            unit.location_id = location.id if location else None
            unit.notes = _text('notes', 2000)
            if unit_id is None:
                db.session.add(unit)
            db.session.commit()
            flash(f'{unit.name} saved.', 'success')
            return redirect(url_for('samples.view_unit', unit_id=unit.id))
    locations = Location.for_org(_oid()).order_by(Location.name).all()
    return render_template('samples/unit_form.html', unit=unit, editing=unit_id is not None, errors=errors,
                           locations=locations, form=request.form if errors else None)


@samples_bp.route('/units/<uuid:unit_id>')
@login_required
@permission_required(P.SAMPLE_VIEW)
def view_unit(unit_id):
    unit = _get(StorageUnit, unit_id)
    fills = svc.fill_counts(unit.boxes)
    loose = [b for b in unit.boxes if b.rack_id is None]
    return render_template('samples/unit.html', unit=unit, fills=fills, loose_boxes=loose)


@samples_bp.route('/units/<uuid:unit_id>/delete', methods=['POST'])
@login_required
@permission_required(P.SAMPLE_STORAGE)
def delete_unit(unit_id):
    unit = _get(StorageUnit, unit_id)
    if sum(svc.fill_counts(unit.boxes).values()):
        flash(f'{unit.name} still holds samples. Move them out or mark them used up first.', 'danger')
        return redirect(url_for('samples.view_unit', unit_id=unit.id))
    name = unit.name
    db.session.delete(unit)
    db.session.commit()
    flash(f'{name} deleted.', 'success')
    return redirect(url_for('samples.index'))


# ── Racks ─────────────────────────────────────────────────────────────────────

@samples_bp.route('/units/<uuid:unit_id>/racks', methods=['POST'])
@login_required
@permission_required(P.SAMPLE_STORAGE)
def add_rack(unit_id):
    unit = _get(StorageUnit, unit_id)
    name = _text('name', 120)
    if not name:
        flash('Enter a name for the rack or shelf.', 'danger')
    else:
        order = max([r.sort_order for r in unit.racks] or [0]) + 1
        db.session.add(SampleRack(organization_id=_oid(), unit=unit, name=name, sort_order=order))
        db.session.commit()
        flash(f'{name} added to {unit.name}.', 'success')
    return redirect(url_for('samples.view_unit', unit_id=unit.id))


@samples_bp.route('/racks/<uuid:rack_id>/edit', methods=['POST'])
@login_required
@permission_required(P.SAMPLE_STORAGE)
def edit_rack(rack_id):
    rack = _get(SampleRack, rack_id)
    name = _text('name', 120)
    if name:
        rack.name = name
        db.session.commit()
        flash('Rack renamed.', 'success')
    else:
        flash('Enter a name for the rack or shelf.', 'danger')
    return redirect(url_for('samples.view_unit', unit_id=rack.unit_id))


@samples_bp.route('/racks/<uuid:rack_id>/delete', methods=['POST'])
@login_required
@permission_required(P.SAMPLE_STORAGE)
def delete_rack(rack_id):
    rack = _get(SampleRack, rack_id)
    unit_id, name = rack.unit_id, rack.name
    for box in rack.boxes:          # boxes stay in the freezer, just not in a rack
        box.rack_id = None
    db.session.delete(rack)
    db.session.commit()
    flash(f'{name} removed. Its boxes are still in the freezer.', 'success')
    return redirect(url_for('samples.view_unit', unit_id=unit_id))


# ── Boxes ─────────────────────────────────────────────────────────────────────

def _box_fields(box, unit) -> dict:
    """Read the box form into ``box``; return {field: message} for anything wrong."""
    errors = {}
    name = _text('name', 120)
    if not name:
        errors['name'] = 'Enter a name.'
    try:
        rows, cols = int(request.form.get('rows') or 0), int(request.form.get('cols') or 0)
        if not (1 <= rows <= svc.MAX_GRID and 1 <= cols <= svc.MAX_GRID):
            raise ValueError
    except ValueError:
        errors['size'] = f'Rows and columns must each be between 1 and {svc.MAX_GRID}.'
        rows = cols = None
    if rows and box.id:
        far = [s for s in svc.occupied(box).values() if s.pos_row > rows or s.pos_col > cols]
        if far:
            errors['size'] = (f'{len(far)} sample{"s are" if len(far) != 1 else " is"} outside a {rows} × {cols} '
                              f'grid (e.g. {far[0].name} at {far[0].position}). Move them first.')
    rack_id = _uuid(request.form.get('rack_id'))
    rack = SampleRack.for_org(_oid()).filter_by(id=rack_id, unit_id=unit.id).first() if rack_id else None
    if not errors:
        box.name, box.rows, box.cols = name, rows, cols
        box.rack_id = rack.id if rack else None
        box.notes = _text('notes', 2000)
    return errors


@samples_bp.route('/units/<uuid:unit_id>/boxes', methods=['POST'])
@login_required
@permission_required(P.SAMPLE_STORAGE)
def add_box(unit_id):
    unit = _get(StorageUnit, unit_id)
    box = SampleBox(organization_id=_oid(), unit_id=unit.id)
    errors = _box_fields(box, unit)
    if errors:
        flash(' '.join(errors.values()), 'danger')
        return redirect(url_for('samples.view_unit', unit_id=unit.id))
    db.session.add(box)
    db.session.commit()
    flash(f'Box {box.name} added.', 'success')
    return redirect(url_for('samples.view_box', box_id=box.id))


@samples_bp.route('/boxes/<uuid:box_id>/edit', methods=['POST'])
@login_required
@permission_required(P.SAMPLE_STORAGE)
def edit_box(box_id):
    box = _get(SampleBox, box_id)
    errors = _box_fields(box, box.unit)
    if errors:
        db.session.rollback()
        flash(' '.join(errors.values()), 'danger')
    else:
        db.session.commit()
        flash('Box saved.', 'success')
    return redirect(url_for('samples.view_box', box_id=box.id))


@samples_bp.route('/boxes/<uuid:box_id>/delete', methods=['POST'])
@login_required
@permission_required(P.SAMPLE_STORAGE)
def delete_box(box_id):
    box = _get(SampleBox, box_id)
    if Sample.query.filter_by(box_id=box.id).first():
        flash(f'Box {box.name} still holds samples. Move them or mark them used up first.', 'danger')
        return redirect(url_for('samples.view_box', box_id=box.id))
    unit_id, name = box.unit_id, box.name
    db.session.delete(box)
    db.session.commit()
    flash(f'Box {name} deleted.', 'success')
    return redirect(url_for('samples.view_unit', unit_id=unit_id))


@samples_bp.route('/boxes/<uuid:box_id>')
@login_required
@permission_required(P.SAMPLE_VIEW)
def view_box(box_id):
    box = _get(SampleBox, box_id)
    taken = svc.occupied(box)
    return render_template('samples/box.html', box=box, taken=taken)


@samples_bp.route('/api/boxes/<uuid:box_id>/free')
@login_required
@permission_required(P.SAMPLE_VIEW)
def free_positions(box_id):
    """Free positions of a box, for the position pickers."""
    box = _get(SampleBox, box_id)
    keep = _uuid(request.args.get('sample'))        # a sample's own position counts as free for it
    taken = {pos: s for pos, s in svc.occupied(box).items() if s.id != keep}
    return jsonify({'box': box.name, 'positions': [svc.position_label(r, c)
                                                   for r, c in svc.free_positions(box, taken=taken)]})


# ── Samples ───────────────────────────────────────────────────────────────────

def _sample_fields(sample) -> dict:
    """Read the descriptive sample fields into ``sample``; return errors."""
    errors = {}
    name = _text('name', 200)
    if not name:
        errors['name'] = 'Enter a name or label.'
    kind = request.form.get('sample_type') or 'other'
    if kind not in svc.SAMPLE_TYPES:
        errors['sample_type'] = 'Choose a sample type.'
    try:
        collected = _date('collected_on')
    except SampleError as e:
        errors['collected_on'] = str(e)
        collected = None
    owner_id = _uuid(request.form.get('owner_id'))
    if owner_id and not Membership.query.filter_by(user_id=owner_id, organization_id=_oid()).first():
        owner_id = None
    project_id = _uuid(request.form.get('project_id'))
    if project_id and not Project.for_org(_oid()).filter_by(id=project_id).first():
        project_id = None
    if not errors:
        sample.name, sample.sample_type, sample.collected_on = name, kind, collected
        sample.source = _text('source')
        sample.amount = _text('amount', 60)
        sample.concentration = _text('concentration', 60)
        sample.owner_id, sample.project_id = owner_id, project_id
        sample.notes = _text('notes', 2000)
    return errors


def _box_and_position(require=True):
    """(box, (row, col)) from the form's box_id / position, or raise SampleError."""
    box_id = _uuid(request.form.get('box_id'))
    box = SampleBox.for_org(_oid()).filter_by(id=box_id).first() if box_id else None
    if box is None:
        if require:
            raise SampleError('Choose a box.')
        return None, None
    return box, svc.parse_position(request.form.get('position'), box)


@samples_bp.route('/new', methods=['GET', 'POST'])
@login_required
@permission_required(P.SAMPLE_EDIT)
def new_sample():
    boxes = _all_boxes()
    if not boxes:
        flash('Set up a freezer and a box first.' if current_user.can(P.SAMPLE_STORAGE)
              else 'No boxes are set up yet. Ask an admin to add a freezer and boxes.', 'info')
        return redirect(url_for('samples.unit_form') if current_user.can(P.SAMPLE_STORAGE)
                        else url_for('samples.index'))
    errors = {}
    if request.method == 'POST':
        template = Sample(organization_id=_oid())
        errors = _sample_fields(template)
        try:
            copies = int(request.form.get('copies') or 1)
            if not 1 <= copies <= svc.MAX_COPIES:
                raise ValueError
        except ValueError:
            errors['copies'] = f'Enter a number of tubes from 1 to {svc.MAX_COPIES}.'
            copies = 1
        try:
            box, start = _box_and_position()
        except SampleError as e:
            errors['position'] = str(e)
            box = start = None
        positions = []
        if not errors:
            positions = list(svc.free_positions(box, start))[:copies]
            if not positions or positions[0] != start:
                errors['position'] = f'{svc.position_label(*start)} in {box.name} is already taken.'
            elif len(positions) < copies:
                errors['copies'] = (f'Only {len(positions)} free position{"s" if len(positions) != 1 else ""} '
                                    f'from {svc.position_label(*start)} to the end of {box.name}.')
        if not errors:
            created = []
            for i, (row, col) in enumerate(positions, start=1):
                s = Sample(organization_id=_oid(), status='stored', created_by=current_user.id, thaw_count=0,
                           **{f: getattr(template, f) for f in ('sample_type', 'source', 'collected_on', 'owner_id',
                                                                'project_id', 'amount', 'concentration', 'notes')})
                s.name = template.name if copies == 1 else f'{template.name}-{i}'
                db.session.add(s)
                svc.place(s, box, row, col)
                svc.log(s, 'created', f'Stored at {box.path} · {svc.position_label(row, col)}', current_user.id)
                created.append(s)
            try:
                db.session.commit()
            except IntegrityError:      # someone filled the position a moment ago
                db.session.rollback()
                errors['position'] = 'One of those positions was just taken. Pick another.'
            else:
                if copies == 1:
                    flash(f'{created[0].name} stored at {svc.where(created[0])}.', 'success')
                    return redirect(url_for('samples.view_sample', sample_id=created[0].id))
                flash(f'{copies} tubes of {template.name} stored in {box.name} '
                      f'({created[0].position}–{created[-1].position}).', 'success')
                return redirect(url_for('samples.view_box', box_id=box.id))
    preset_box = _uuid(request.form.get('box_id') if errors else request.args.get('box'))
    return render_template('samples/sample_form.html', sample=None, errors=errors, boxes=boxes,
                           members=_members(), projects=Project.for_org(_oid()).order_by(Project.name).all(),
                           form=request.form if errors else None, preset_box=preset_box,
                           preset_position=(request.form.get('position') if errors else request.args.get('pos')) or '')


@samples_bp.route('/<uuid:sample_id>')
@login_required
@permission_required(P.SAMPLE_VIEW)
def view_sample(sample_id):
    sample = _get(Sample, sample_id)
    return render_template('samples/sample.html', sample=sample, boxes=_all_boxes(),
                           where=svc.where(sample))


@samples_bp.route('/<uuid:sample_id>/edit', methods=['GET', 'POST'])
@login_required
@permission_required(P.SAMPLE_EDIT)
def edit_sample(sample_id):
    sample = _get(Sample, sample_id)
    errors = {}
    if request.method == 'POST':
        errors = _sample_fields(sample)
        if not errors:
            svc.log(sample, 'edited', None, current_user.id)
            db.session.commit()
            flash('Sample saved.', 'success')
            return redirect(url_for('samples.view_sample', sample_id=sample.id))
        db.session.rollback()
    return render_template('samples/sample_form.html', sample=sample, errors=errors, boxes=[],
                           members=_members(), projects=Project.for_org(_oid()).order_by(Project.name).all(),
                           form=request.form if errors else None, preset_box=None, preset_position='')


@samples_bp.route('/<uuid:sample_id>/action', methods=['POST'])
@login_required
@permission_required(P.SAMPLE_EDIT)
def sample_action(sample_id):
    """Thaw, take out, put back, use up or discard a sample."""
    sample = _get(Sample, sample_id)
    action = request.form.get('action')
    note = (request.form.get('note') or '').strip()[:300]
    try:
        if action == 'thaw':
            svc.thaw(sample, note=note, user_id=current_user.id)
            msg = f'Thaw recorded: {sample.thaw_count} freeze–thaw cycle{"s" if sample.thaw_count != 1 else ""}.'
        elif action == 'take_out':
            svc.take_out(sample, note=note, user_id=current_user.id)
            msg = f'{sample.name} taken out; {sample.position} is kept for it.'
        elif action == 'put_back':
            svc.put_back(sample, note=note, user_id=current_user.id)
            msg = f'{sample.name} put back at {svc.where(sample)}.'
        elif action in ('used', 'discarded'):
            svc.finish(sample, action, note=note, user_id=current_user.id)
            msg = f'{sample.name} marked {"used up" if action == "used" else "discarded"}; its position is free.'
        else:
            raise SampleError('Unknown action.')
        db.session.commit()
        flash(msg, 'success')
    except SampleError as e:
        db.session.rollback()
        flash(str(e), 'danger')
    return redirect(url_for('samples.view_sample', sample_id=sample.id))


@samples_bp.route('/<uuid:sample_id>/move', methods=['POST'])
@login_required
@permission_required(P.SAMPLE_EDIT)
def move_sample(sample_id):
    """Move to another position, or (for a finished sample) restore it to storage."""
    sample = _get(Sample, sample_id)
    try:
        box, (row, col) = _box_and_position()
        if sample.is_active:
            svc.move(sample, box, row, col, user_id=current_user.id)
            msg = f'{sample.name} moved to {svc.where(sample)}.'
        else:
            svc.restore(sample, box, row, col, user_id=current_user.id)
            msg = f'{sample.name} is back in storage at {svc.where(sample)}.'
        db.session.commit()
        flash(msg, 'success')
    except SampleError as e:
        db.session.rollback()
        flash(str(e), 'danger')
    except IntegrityError:
        db.session.rollback()
        flash('That position was just taken. Pick another.', 'danger')
    return redirect(url_for('samples.view_sample', sample_id=sample.id))


@samples_bp.route('/<uuid:sample_id>/delete', methods=['POST'])
@login_required
@permission_required(P.SAMPLE_STORAGE)
def delete_sample(sample_id):
    sample = _get(Sample, sample_id)
    box_id, name = sample.box_id, sample.name
    db.session.delete(sample)
    db.session.commit()
    flash(f'{name} and its history deleted.', 'success')
    return redirect(url_for('samples.view_box', box_id=box_id) if box_id else url_for('samples.index'))
