from flask import Blueprint, render_template, request, flash, redirect, url_for, g
from app.auth import login_required, current_user
from app.decorators import permission_required
from app.models import Equipment, EquipmentBooking
from app.extensions import db
from app.rbac import P
from datetime import datetime

equipment_bp = Blueprint('equipment', __name__)

def _oid():
    return g.org.id if g.get('org') else None

def _parse_date(value):
    if not value:
        return None
    return datetime.strptime(value, '%Y-%m-%d').date()

def _apply_equipment_form(eq):
    eq.name = request.form.get('name')
    eq.serial_num = request.form.get('serial_num') or None
    eq.location_text = request.form.get('location') or None
    eq.last_maint = _parse_date(request.form.get('last_maint'))
    eq.next_maint = _parse_date(request.form.get('next_maint'))
    eq.is_active = request.form.get('is_active') == 'on'

def _parse_booking_datetime(date_value, time_value):
    return datetime.strptime(f'{date_value} {time_value}', '%Y-%m-%d %H:%M')

@equipment_bp.route('/')
@login_required
def index():
    org_id = _oid()
    if not org_id:
        flash('No organization context.', 'danger')
        return redirect(url_for('main.index'))
    equip_list = Equipment.for_org(org_id).all()
    return render_template(
        'equipment/index.html',
        equipment=equip_list,
        can_manage_equipment=current_user.can(P.EQUIPMENT_MANAGE)
    )

@equipment_bp.route('/add', methods=['GET', 'POST'])
@login_required
def add():
    if request.method == 'POST':
        eq = Equipment(
            organization_id=_oid(),
            name=request.form.get('name')
        )
        _apply_equipment_form(eq)
        db.session.add(eq)
        db.session.commit()
        flash('Equipment added successfully!', 'success')
        return redirect(url_for('equipment.index'))
    return render_template('equipment/add.html')

@equipment_bp.route('/view/<uuid:id>')
@login_required
def view(id):
    org_id = _oid()
    eq = Equipment.for_org(org_id).filter_by(id=id).first_or_404()
    bookings = EquipmentBooking.for_org(org_id).filter_by(
        equipment_id=eq.id,
        status='active'
    ).order_by(EquipmentBooking.start_time.asc()).all()
    return render_template(
        'equipment/view.html',
        equipment=eq,
        bookings=bookings,
        can_manage_equipment=current_user.can(P.EQUIPMENT_MANAGE)
    )

@equipment_bp.route('/book/<uuid:id>', methods=['POST'])
@login_required
@permission_required(P.EQUIPMENT_BOOK)
def book(id):
    org_id = _oid()
    eq = Equipment.for_org(org_id).filter_by(id=id).first_or_404()
    start_time = _parse_booking_datetime(
        request.form.get('date'),
        request.form.get('start_time')
    )
    end_time = _parse_booking_datetime(
        request.form.get('date'),
        request.form.get('end_time')
    )

    if end_time <= start_time:
        flash('End time must be after start time.', 'danger')
        return redirect(url_for('equipment.view', id=eq.id))

    has_overlap = EquipmentBooking.for_org(org_id).filter(
        EquipmentBooking.equipment_id == eq.id,
        EquipmentBooking.status == 'active',
        EquipmentBooking.start_time < end_time,
        EquipmentBooking.end_time > start_time
    ).first()
    if has_overlap:
        flash('That slot overlaps with an existing booking.', 'danger')
        return redirect(url_for('equipment.view', id=eq.id))

    booking = EquipmentBooking(
        organization_id=org_id,
        equipment_id=eq.id,
        user_id=current_user.id,
        start_time=start_time,
        end_time=end_time,
        purpose=request.form.get('purpose')
    )
    db.session.add(booking)
    db.session.commit()
    flash('Equipment booking confirmed.', 'success')
    return redirect(url_for('equipment.view', id=eq.id))

@equipment_bp.route('/edit/<uuid:id>', methods=['GET', 'POST'])
@login_required
@permission_required(P.EQUIPMENT_MANAGE)
def edit(id):
    eq = Equipment.for_org(_oid()).filter_by(id=id).first_or_404()
    if request.method == 'POST':
        _apply_equipment_form(eq)
        db.session.commit()
        flash('Equipment updated successfully!', 'success')
        return redirect(url_for('equipment.view', id=eq.id))
    return render_template('equipment/add.html', equipment=eq, edit_mode=True)

@equipment_bp.route('/delete/<uuid:id>', methods=['POST'])
@login_required
@permission_required(P.EQUIPMENT_MANAGE)
def delete(id):
    eq = Equipment.for_org(_oid()).filter_by(id=id).first_or_404()
    db.session.delete(eq)
    db.session.commit()
    flash('Equipment deleted.', 'success')
    return redirect(url_for('equipment.index'))
