"""
Super-admin panel — accessible only to users with role='super_admin'.
Manages organisations across the entire platform.
"""
import uuid
from functools import wraps

from flask import Blueprint, flash, redirect, render_template, request, url_for
from app.auth import current_user, login_required

from app.extensions import db
from app.models import Organization, Profile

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
    orgs  = Organization.query.order_by(Organization.name).all()
    users = Profile.query.count()
    return render_template('superadmin/dashboard.html', orgs=orgs, total_users=users)


@superadmin_bp.route('/organisations')
@login_required
@super_admin_required
def organisations():
    orgs = Organization.query.order_by(Organization.name).all()
    return render_template('superadmin/organisations.html', orgs=orgs)


@superadmin_bp.route('/organisations/<uuid:org_id>/toggle', methods=['POST'])
@login_required
@super_admin_required
def toggle_org(org_id):
    org = Organization.query.get_or_404(org_id)
    org.is_active = not org.is_active
    db.session.commit()
    state = 'activated' if org.is_active else 'suspended'
    flash(f'Organisation "{org.name}" {state}.', 'success')
    return redirect(url_for('superadmin.organisations'))


@superadmin_bp.route('/users')
@login_required
@super_admin_required
def all_users():
    users = Profile.query.order_by(Profile.organization_id, Profile.full_name).all()
    return render_template('superadmin/users.html', users=users)
