"""Admin blueprint: user management, system settings."""
import os

from flask import (Blueprint, current_app, flash, g,
                   redirect, render_template, request, url_for)
from app.auth import current_user, login_required
from werkzeug.utils import secure_filename

from app.decorators import admin_required, permission_required
from app.extensions import db
from app.forms import UserForm
from app.models import SystemSettings, Profile, Membership
from app.rbac import P
from app.services.mailer import notify_user_invited

admin_bp = Blueprint('admin', __name__, url_prefix='/admin')


# ── User Management (admin only) ──────────────────────────────────────────────

@admin_bp.route('/users')
@login_required
@admin_required
def users():
    from app.models import Membership
    org_id = g.org.id
    # Get all users who have a membership in this org
    memberships = Membership.query.filter_by(organization_id=org_id).all()
    users_list = [m.profile for m in memberships]
    users_list.sort(key=lambda u: u.full_name or u.email)
    return render_template('users.html', users=users_list)


@admin_bp.route('/users/add', methods=['GET', 'POST'])
@login_required
@admin_required
def add_user():
    org_id = g.org.id
    form = UserForm()
    if form.validate_on_submit():
        if Profile.query.filter_by(email=form.email.data).first():
            flash('Email already registered.', 'danger')
            return render_template('add_user.html', form=form)
        user = Profile(full_name=form.name.data, email=form.email.data,
                    role=form.role.data, organization_id=org_id)
        # Note: In Supabase-integrated LabMate, users should ideally be invited via Supabase Auth.
        # This just creates the profile record.
        db.session.add(user)
        db.session.commit()
        
        # Send invitation email
        try:
            notify_user_invited(user.email, current_user.full_name, g.org.name)
        except Exception as e:
            current_app.logger.error(f"Failed to send invite email: {e}")
            
        flash('User profile added successfully and invitation sent.', 'success')
        return redirect(url_for('admin.users'))
    return render_template('add_user.html', form=form)


@admin_bp.route('/users/edit/<uuid:user_id>', methods=['GET', 'POST'])
@login_required
@admin_required
def edit_user(user_id):
    org_id = g.org.id
    # Get the user and verify they have a membership in this org
    membership = Membership.query.filter_by(user_id=user_id, organization_id=org_id).first_or_404()
    user = membership.profile
    form = UserForm(obj=user)
    # Manual form mapping for field names that changed
    if request.method == 'GET':
        form.name.data = user.full_name
    
    form.password.validators         = []
    form.confirm_password.validators = []
    if form.validate_on_submit():
        user.full_name  = form.name.data
        user.email = form.email.data
        membership.role = form.role.data
        db.session.commit()
        flash('User profile updated successfully.', 'success')
        return redirect(url_for('admin.users'))
    return render_template('add_user.html', form=form, edit_mode=True, user=user)


@admin_bp.route('/users/delete/<uuid:user_id>', methods=['POST'])
@login_required
@admin_required
def delete_user(user_id):
    org_id = g.org.id
    membership = Membership.query.filter_by(user_id=user_id, organization_id=org_id).first_or_404()
    user = membership.profile
    if user.id == current_user.id:
        flash('You cannot delete your own account.', 'danger')
        return redirect(url_for('admin.users'))
    # Just remove the membership; the profile record remains for other orgs
    db.session.delete(membership)
    db.session.commit()
    flash(f'User "{user.full_name}" removed from organization.', 'success')
    return redirect(url_for('admin.users'))


# ── System Settings (admin + lab_manager) ─────────────────────────────────────
# lab_manager role has P.SYSTEM_SETTINGS permission; admin has it too.

@admin_bp.route('/settings', methods=['GET', 'POST'])
@login_required
@permission_required(P.SYSTEM_SETTINGS)
def system_settings():
    org_id = g.org.id
    settings = SystemSettings.query.filter_by(organization_id=org_id).first()
    if not settings:
        settings = SystemSettings(organization_id=org_id)
        db.session.add(settings)
        db.session.commit()

    if request.method == 'POST':
        settings.require_new_item_approval          = 'require_new_item_approval'          in request.form
        settings.notify_admins_on_new_request       = 'notify_admins_on_new_request'       in request.form
        settings.notify_requesters_on_status_change = 'notify_requesters_on_status_change' in request.form
        
        # Organization name is stored on organizations table, not system_settings
        org_name = request.form.get('organization_name', '')
        if org_name and g.org:
            g.org.name = org_name

        if 'organization_logo' in request.files and request.files['organization_logo'].filename:
            from app.services.storage import StorageService
            logo_file = request.files['organization_logo']
            
            # Delete old logo if it exists on Supabase
            if settings.organization_logo and '/' in settings.organization_logo:
                StorageService.delete_file('logos', settings.organization_logo)
            
            # Upload new logo
            path = StorageService.upload_file(logo_file, 'logos', str(org_id))
            if path:
                settings.organization_logo = path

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
    logs = AuditLog.query.filter_by(organization_id=g.org.id).order_by(
        AuditLog.created_at.desc()).limit(200).all()
    return render_template('admin/audit_logs.html', logs=logs)
