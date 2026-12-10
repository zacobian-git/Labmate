"""Equipment register, bookings and maintenance log — all queries scoped to g.org."""
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from app.auth import current_user, login_required
from app.decorators import _access_denied, permission_required
from app.extensions import db
from app.models import Equipment, EquipmentBooking, EquipmentMaintenance, Location, Profile
from app.rbac import P

equipment_bp = Blueprint('equipment', __name__)


@equipment_bp.before_request
def _require_plan():
    """Equipment and bookings are a Pro feature. Signed-out visitors go on to the login check."""
    from app.billing.features import blocked_response, has_feature
    if current_user.is_authenticated and g.get('org') and not has_feature('equipment'):
        return blocked_response('equipment')

MAINT_SOON_DAYS = 14          # "due soon" window for calibration / service
MAX_BOOKING = timedelta(hours=24)


def _oid():
    return g.org.id if g.get('org') else None


def _parse_date(value):
    """'YYYY-MM-DD' → date; '' → None; anything else raises ValueError."""
    value = (value or '').strip()
    return datetime.strptime(value, '%Y-%m-%d').date() if value else None


def maint_state(eq, today=None):
    """'overdue' | 'due' | 'ok' | None (no schedule) for an equipment row."""
    if not eq.next_maint:
        return None
    days = (eq.next_maint - (today or date.today())).days
    if days < 0:
        return 'overdue'
    return 'due' if days <= MAINT_SOON_DAYS else 'ok'


def _equipment_form(eq):
    """Validate the add/edit form into `eq`. Returns a dict of field errors."""
    errors = {}
    name = (request.form.get('name') or '').strip()
    if not name:
        errors['name'] = 'Enter a name.'
    elif Equipment.for_org(_oid()).filter(db.func.lower(Equipment.name) == name.lower(),
                                         Equipment.id != eq.id).first():
        errors['name'] = 'Another instrument already has this name.'
    dates = {}
    for field in ('last_maint', 'next_maint'):
        try:
            dates[field] = _parse_date(request.form.get(field))
        except ValueError:
            errors[field] = 'Enter a valid date.'
    if not errors.get('last_maint') and dates.get('last_maint') and dates['last_maint'] > date.today():
        errors['last_maint'] = 'The last service cannot be in the future.'
    if (dates.get('last_maint') and dates.get('next_maint')
            and dates['next_maint'] < dates['last_maint']):
        errors['next_maint'] = 'The next service must be after the last one.'
    if errors:
        return errors
    eq.name = name[:200]
    eq.serial_num = (request.form.get('serial_num') or '').strip() or None
    loc = request.form.get('location_id') or ''
    location = None
    if loc:
        try:
            location = Location.for_org(_oid()).filter_by(id=loc).first()
        except Exception:
            location = None
    eq.location_id = location.id if location else None
    eq.location_text = None if location else ((request.form.get('location') or '').strip() or None)
    eq.last_maint = dates.get('last_maint')
    eq.next_maint = dates.get('next_maint')
    eq.is_active = request.form.get('is_active') == 'on'
    return {}


def _locations():
    return Location.for_org(_oid()).order_by(Location.name).all()


@equipment_bp.route('/')
@login_required
@permission_required(P.EQUIPMENT_VIEW)
def index():
    org_id = _oid()
    if not org_id:
        flash('No organization context.', 'danger')
        return redirect(url_for('main.index'))
    equip_list = Equipment.for_org(org_id).order_by(Equipment.name).all()
    now = datetime.now()
    upcoming = (EquipmentBooking.for_org(org_id)
                .filter(EquipmentBooking.status == 'active', EquipmentBooking.end_time >= now)
                .order_by(EquipmentBooking.start_time).all())
    in_use, next_slot = {}, {}
    for b in upcoming:
        start, end = _naive(b.start_time), _naive(b.end_time)
        if start <= now <= end:
            in_use[b.equipment_id] = b
        elif b.equipment_id not in next_slot:
            next_slot[b.equipment_id] = b
    states = {eq.id: maint_state(eq) for eq in equip_list}
    mine = [b for b in upcoming if b.user_id == current_user.id][:5]
    summary = {
        'total': len(equip_list),
        'active': sum(1 for e in equip_list if e.is_active),
        'in_use': len(in_use),
        'overdue': sum(1 for s in states.values() if s == 'overdue'),
        'due': sum(1 for s in states.values() if s == 'due'),
        'today': sum(1 for b in upcoming if _naive(b.start_time).date() == now.date()),
    }
    return render_template('equipment/index.html', equipment=equip_list, states=states,
                           in_use=in_use, next_slot=next_slot, summary=summary, my_bookings=mine,
                           can_manage_equipment=current_user.can(P.EQUIPMENT_MANAGE))


@equipment_bp.route('/add', methods=['GET', 'POST'])
@login_required
@permission_required(P.EQUIPMENT_MANAGE)
def add():
    eq = Equipment(organization_id=_oid(), is_active=True)
    errors = {}
    if request.method == 'POST':
        errors = _equipment_form(eq)
        if not errors:
            db.session.add(eq)
            db.session.commit()
            flash(f'{eq.name} registered.', 'success')
            return redirect(url_for('equipment.view', id=eq.id))
    return render_template('equipment/add.html', equipment=eq, errors=errors,
                           locations=_locations()), (400 if errors else 200)


@equipment_bp.route('/edit/<uuid:id>', methods=['GET', 'POST'])
@login_required
@permission_required(P.EQUIPMENT_MANAGE)
def edit(id):
    eq = Equipment.for_org(_oid()).filter_by(id=id).first_or_404()
    errors = {}
    if request.method == 'POST':
        errors = _equipment_form(eq)
        if not errors:
            db.session.commit()
            flash('Equipment updated.', 'success')
            return redirect(url_for('equipment.view', id=eq.id))
        db.session.rollback()
    return render_template('equipment/add.html', equipment=eq, edit_mode=True, errors=errors,
                           locations=_locations()), (400 if errors else 200)


@equipment_bp.route('/view/<uuid:id>')
@login_required
@permission_required(P.EQUIPMENT_VIEW)
def view(id):
    org_id = _oid()
    eq = Equipment.for_org(org_id).filter_by(id=id).first_or_404()
    now = datetime.now()
    active = (EquipmentBooking.for_org(org_id)
              .filter_by(equipment_id=eq.id, status='active')
              .order_by(EquipmentBooking.start_time.asc()).all())
    upcoming = [b for b in active if _naive(b.end_time) >= now]
    past = sorted((b for b in active if _naive(b.end_time) < now),
                  key=lambda b: b.start_time, reverse=True)[:10]
    users = {p.id: p for p in Profile.query.filter(
        Profile.id.in_({b.user_id for b in upcoming + past})).all()} if active else {}
    maintenance = (EquipmentMaintenance.for_org(org_id).filter_by(equipment_id=eq.id)
                   .order_by(EquipmentMaintenance.date_performed.desc()).all())
    return render_template(
        'equipment/view.html', equipment=eq, bookings=upcoming, past_bookings=past,
        users=users, maintenance=maintenance, state=maint_state(eq),
        maint_cost=sum((Decimal(str(m.cost or 0)) for m in maintenance), Decimal('0')),
        now=now, today=date.today(),
        can_manage_equipment=current_user.can(P.EQUIPMENT_MANAGE),
        can_book=current_user.can(P.EQUIPMENT_BOOK))


def _naive(dt):
    return dt.replace(tzinfo=None) if dt and dt.tzinfo else dt


@equipment_bp.route('/book/<uuid:id>', methods=['POST'])
@login_required
@permission_required(P.EQUIPMENT_BOOK)
def book(id):
    org_id = _oid()
    eq = Equipment.for_org(org_id).filter_by(id=id).first_or_404()
    back = redirect(url_for('equipment.view', id=eq.id))
    if not eq.is_active:
        flash(f'{eq.name} is out of service and cannot be booked.', 'danger')
        return back
    try:
        day = request.form.get('date', '')
        start_time = datetime.strptime(f"{day} {request.form.get('start_time', '')}", '%Y-%m-%d %H:%M')
        end_time = datetime.strptime(f"{request.form.get('end_date') or day} {request.form.get('end_time', '')}",
                                     '%Y-%m-%d %H:%M')
    except ValueError:
        flash('Enter a date, start time and end time.', 'danger')
        return back
    if end_time <= start_time:
        flash('End time must be after start time.', 'danger')
        return back
    if end_time - start_time > MAX_BOOKING:
        flash('A single booking can be at most 24 hours. Book longer runs as separate slots.', 'danger')
        return back
    if end_time < datetime.now():
        flash('That slot is already in the past.', 'danger')
        return back

    clash = EquipmentBooking.for_org(org_id).filter(
        EquipmentBooking.equipment_id == eq.id,
        EquipmentBooking.status == 'active',
        EquipmentBooking.start_time < end_time,
        EquipmentBooking.end_time > start_time
    ).first()
    if clash:
        who = clash.user.name if clash.user else 'someone'
        flash(f'That slot overlaps a booking by {who} '
              f'({clash.start_time:%d %b %H:%M}–{clash.end_time:%H:%M}).', 'danger')
        return back

    db.session.add(EquipmentBooking(
        organization_id=org_id, equipment_id=eq.id, user_id=current_user.id,
        start_time=start_time, end_time=end_time,
        purpose=(request.form.get('purpose') or '').strip()[:500] or None))
    db.session.commit()
    flash(f'{eq.name} booked for {start_time:%d %b, %H:%M}–{end_time:%H:%M}.', 'success')
    return back


@equipment_bp.route('/booking/<uuid:booking_id>/cancel', methods=['POST'])
@login_required
@permission_required(P.EQUIPMENT_BOOK)
def cancel_booking(booking_id):
    booking = EquipmentBooking.for_org(_oid()).filter_by(id=booking_id).first_or_404()
    if booking.user_id != current_user.id and not current_user.can(P.EQUIPMENT_MANAGE):
        return _access_denied()
    if booking.status == 'active':
        booking.status = 'cancelled'
        db.session.commit()
        flash('Booking cancelled.', 'success')
    return redirect(url_for('equipment.view', id=booking.equipment_id))


@equipment_bp.route('/maintenance/<uuid:id>', methods=['POST'])
@login_required
@permission_required(P.EQUIPMENT_MANAGE)
def log_maintenance(id):
    org_id = _oid()
    eq = Equipment.for_org(org_id).filter_by(id=id).first_or_404()
    back = redirect(url_for('equipment.view', id=eq.id, _anchor='maintenance'))
    try:
        performed = _parse_date(request.form.get('date_performed')) or date.today()
        next_due = _parse_date(request.form.get('next_maint'))
        cost = Decimal(request.form.get('cost') or '0')
    except (ValueError, InvalidOperation):
        flash('Check the dates and cost.', 'danger')
        return back
    if performed > date.today():
        flash('The service date cannot be in the future.', 'danger')
        return back
    if cost < 0 or not cost.is_finite():
        flash('The cost cannot be negative.', 'danger')
        return back
    if next_due and next_due <= performed:
        flash('The next service must be after this one.', 'danger')
        return back
    db.session.add(EquipmentMaintenance(
        organization_id=org_id, equipment_id=eq.id, date_performed=performed,
        performed_by=(request.form.get('performed_by') or '').strip()[:200] or current_user.name,
        notes=(request.form.get('notes') or '').strip() or None, cost=cost))
    if not eq.last_maint or performed >= eq.last_maint:
        eq.last_maint = performed
    if next_due:
        eq.next_maint = next_due
    if request.form.get('reactivate') == 'on':
        eq.is_active = True
    db.session.commit()
    flash('Maintenance logged.', 'success')
    return back


@equipment_bp.route('/delete/<uuid:id>', methods=['POST'])
@login_required
@permission_required(P.EQUIPMENT_MANAGE)
def delete(id):
    eq = Equipment.for_org(_oid()).filter_by(id=id).first_or_404()
    name = eq.name
    db.session.delete(eq)
    db.session.commit()
    flash(f'{name} deleted.', 'success')
    return redirect(url_for('equipment.index'))
