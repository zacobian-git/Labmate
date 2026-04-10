"""
Super-admin panel — accessible only to users with role='super_admin'.
Manages organisations across the entire platform.
"""
from functools import wraps

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.models import Organisation, SystemSettings, User

superadmin_bp = Blueprint('superadmin', __name__, url_prefix='/superadmin')


def super_admin_required(f):
    @wraps(f)
    def wrapped(*args, **kwargs):
        if not current_user.is_authenticated or current_user.role != 'super_admin':
            flash('Super-admin access required.', 'danger')
            return redirect(url_for('main.index'))
        return f(*args, **kwargs)
    return wrapped


@superadmin_bp.route('/')
@login_required
@super_admin_required
def dashboard():
    orgs  = Organisation.query.order_by(Organisation.name).all()
    users = User.query.count()
    return render_template('superadmin/dashboard.html', orgs=orgs, total_users=users)


@superadmin_bp.route('/organisations')
@login_required
@super_admin_required
def organisations():
    orgs = Organisation.query.order_by(Organisation.name).all()
    return render_template('superadmin/organisations.html', orgs=orgs)


@superadmin_bp.route('/organisations/<int:org_id>/toggle', methods=['POST'])
@login_required
@super_admin_required
def toggle_org(org_id):
    org = Organisation.query.get_or_404(org_id)
    org.is_active = not org.is_active
    db.session.commit()
    state = 'activated' if org.is_active else 'suspended'
    flash(f'Organisation "{org.name}" {state}.', 'success')
    return redirect(url_for('superadmin.organisations'))


@superadmin_bp.route('/users')
@login_required
@super_admin_required
def all_users():
    users = User.query.order_by(User.org_id, User.name).all()
    return render_template('superadmin/users.html', users=users)
