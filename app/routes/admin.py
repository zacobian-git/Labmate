"""Admin blueprint: user management, system settings."""
import os

from flask import (Blueprint, current_app, flash, g,
                   redirect, render_template, request, url_for)
from flask_login import current_user, login_required
from werkzeug.utils import secure_filename

from app.decorators import admin_required, permission_required
from app.extensions import db
from app.forms import UserForm
from app.models import SystemSettings, User
from app.rbac import P

admin_bp = Blueprint('admin', __name__, url_prefix='/admin')


# ── User Management (admin only) ──────────────────────────────────────────────

@admin_bp.route('/users')
@login_required
@admin_required
def users():
    return render_template('users.html',
        users=User.query.filter_by(org_id=g.org.id).order_by(User.name).all())


@admin_bp.route('/users/add', methods=['GET', 'POST'])
@login_required
@admin_required
def add_user():
    form = UserForm()
    if form.validate_on_submit():
        if User.query.filter_by(email=form.email.data).first():
            flash('Email already registered.', 'danger')
            return render_template('add_user.html', form=form)
        user = User(name=form.name.data, email=form.email.data,
                    role=form.role.data, org_id=g.org.id)
        user.set_password(form.password.data)
        db.session.add(user)
        db.session.commit()
        flash('User added successfully.', 'success')
        return redirect(url_for('admin.users'))
    return render_template('add_user.html', form=form)


@admin_bp.route('/users/edit/<int:user_id>', methods=['GET', 'POST'])
@login_required
@admin_required
def edit_user(user_id):
    user = User.query.filter_by(org_id=g.org.id, id=user_id).first_or_404()
    form = UserForm(obj=user)
    form.password.validators         = []
    form.confirm_password.validators = []
    if form.validate_on_submit():
        user.name  = form.name.data
        user.email = form.email.data
        user.role  = form.role.data
        if form.password.data:
            user.set_password(form.password.data)
        db.session.commit()
        flash('User updated successfully.', 'success')
        return redirect(url_for('admin.users'))
    return render_template('add_user.html', form=form, edit_mode=True, user=user)


@admin_bp.route('/users/delete/<int:user_id>', methods=['POST'])
@login_required
@admin_required
def delete_user(user_id):
    user = User.query.filter_by(org_id=g.org.id, id=user_id).first_or_404()
    if user.id == current_user.id:
        flash('You cannot delete your own account.', 'danger')
        return redirect(url_for('admin.users'))
    db.session.delete(user)
    db.session.commit()
    flash(f'User "{user.name}" deleted successfully.', 'success')
    return redirect(url_for('admin.users'))


# ── System Settings (admin + lab_manager) ─────────────────────────────────────
# lab_manager role has P.SYSTEM_SETTINGS permission; admin has it too.

@admin_bp.route('/settings', methods=['GET', 'POST'])
@login_required
@permission_required(P.SYSTEM_SETTINGS)
def system_settings():
    settings = SystemSettings.query.filter_by(org_id=g.org.id).first()
    if not settings:
        settings = SystemSettings(org_id=g.org.id)
        db.session.add(settings)
        db.session.commit()

    if request.method == 'POST':
        settings.require_new_item_approval          = 'require_new_item_approval'          in request.form
        settings.notify_admins_on_new_request       = 'notify_admins_on_new_request'       in request.form
        settings.notify_requesters_on_status_change = 'notify_requesters_on_status_change' in request.form
        settings.organization_name = request.form.get('organization_name', '')

        if 'organization_logo' in request.files and request.files['organization_logo'].filename:
            logo_file = request.files['organization_logo']
            allowed   = {'png', 'jpg', 'jpeg', 'gif', 'webp'}
            ext       = logo_file.filename.rsplit('.', 1)[-1].lower() if '.' in logo_file.filename else ''
            if ext not in allowed:
                flash('Invalid logo file type. Allowed: png, jpg, jpeg, gif, webp.', 'danger')
                return redirect(url_for('admin.system_settings'))
            logo_dir  = os.path.join(current_app.config['UPLOAD_FOLDER'], 'logos')
            os.makedirs(logo_dir, exist_ok=True)
            import uuid as _uuid
            fname = f'{_uuid.uuid4()}.{ext}'
            logo_file.save(os.path.join(logo_dir, fname))
            settings.organization_logo = fname

        for field in ('shipping_name', 'shipping_address', 'shipping_contact',
                      'shipping_phone', 'shipping_gst', 'payment_terms',
                      'delivery_terms', 'quality_terms', 'terms_and_conditions'):
            setattr(settings, field, request.form.get(field, ''))

        settings.same_as_shipping = 'same_as_shipping' in request.form
        if not settings.same_as_shipping:
            for field in ('billing_name', 'billing_address', 'billing_gst'):
                setattr(settings, field, request.form.get(field, ''))

        db.session.commit()
        flash('System settings updated successfully.', 'success')
        return redirect(url_for('admin.system_settings'))

    return render_template('admin/system_settings.html', settings=settings)


# ── Audit Logs (admin + lab_manager) ──────────────────────────────────────────

@admin_bp.route('/audit-logs')
@login_required
@permission_required(P.AUDIT_LOG_VIEW)
def audit_logs():
    from app.models import AuditLog
    logs = AuditLog.query.filter_by(org_id=g.org.id).order_by(
        AuditLog.timestamp.desc()).limit(200).all()
    return render_template('admin/audit_logs.html', logs=logs)
