from flask import Blueprint, render_template, request, flash, redirect, url_for, g
from flask_login import login_required, current_user
from app.models import Equipment, EquipmentMaintenance, EquipmentBooking
from app.extensions import db
from datetime import datetime

equipment_bp = Blueprint('equipment', __name__)

def _oid():
    return getattr(g, 'org', None).id if getattr(g, 'org', None) else 1

@equipment_bp.route('/')
@login_required
def index():
    equip_list = Equipment.for_org(_oid()).all()
    return render_template('equipment/index.html', equipment=equip_list)

@equipment_bp.route('/add', methods=['GET', 'POST'])
@login_required
def add():
    if request.method == 'POST':
        name = request.form.get('name')
        serial_num = request.form.get('serial_num')
        location = request.form.get('location')
        
        eq = Equipment(
            org_id=_oid(),
            name=name,
            serial_num=serial_num,
            location=location
        )
        db.session.add(eq)
        db.session.commit()
        flash('Equipment added successfully!', 'success')
        return redirect(url_for('equipment.index'))
    return render_template('equipment/add.html')

@equipment_bp.route('/view/<int:id>')
@login_required
def view(id):
    eq = Equipment.for_org(_oid()).filter_by(id=id).first_or_404()
    return render_template('equipment/view.html', equipment=eq)
