from flask import Blueprint, render_template, request, flash, redirect, url_for, g
from app.auth import login_required, current_user
from app.models import Equipment, EquipmentMaintenance, EquipmentBooking
from app.extensions import db
from datetime import datetime
import uuid

equipment_bp = Blueprint('equipment', __name__)

def _oid():
    return g.org.id if g.get('org') else None

@equipment_bp.route('/')
@login_required
def index():
    org_id = _oid()
    if not org_id:
        flash('No organization context.', 'danger')
        return redirect(url_for('main.index'))
    equip_list = Equipment.for_org(org_id).all()
    return render_template('equipment/index.html', equipment=equip_list)

@equipment_bp.route('/add', methods=['GET', 'POST'])
@login_required
def add():
    if request.method == 'POST':
        name = request.form.get('name')
        serial_num = request.form.get('serial_num')
        location = request.form.get('location')
        
        eq = Equipment(
            organization_id=_oid(),
            name=name,
            serial_num=serial_num,
            location_text=location
        )
        db.session.add(eq)
        db.session.commit()
        flash('Equipment added successfully!', 'success')
        return redirect(url_for('equipment.index'))
    return render_template('equipment/add.html')

@equipment_bp.route('/view/<uuid:id>')
@login_required
def view(id):
    eq = Equipment.for_org(_oid()).filter_by(id=id).first_or_404()
    return render_template('equipment/view.html', equipment=eq)
