"""Admin blueprint: user management, system settings."""
import secrets
import string

from flask import (Blueprint, current_app, flash, g,
                   redirect, render_template, request, url_for)
from app.auth import current_user, login_required, create_user_via_admin

from app.decorators import admin_required, permission_required
from app.extensions import db
from app.forms import UserForm
from app.models import SystemSettings, Profile, Membership
from app.rbac import P
from app.services.mailer import notify_user_invited
from app.billing.access import user_can_add_member

admin_bp = Blueprint('admin', __name__, url_prefix='/admin')


def _generate_temp_password(length: int = 16) -> str:
    """Generate a secure temporary password for admin-created users."""
    chars = string.ascii_letters + string.digits + '!@#$%^&*'
    return ''.join(secrets.choice(chars) for _ in range(length))


# ── User Management (admin only) ──────────────────────────────────────────────

@admin_bp.route('/users')
@login_required
@admin_required
def users():
    from app.models import Membership
    org_id = g.org.id
    # Get all users who have a membership in this org
    memberships = Membership.query.filter_by(organization_id=org_id).all()
    users_list = []
    for m in memberships:
        if m.profile:
            m.profile.role = m.role
            users_list.append(m.profile)
    users_list.sort(key=lambda u: (u.full_name or u.email or '').lower())
    return render_template('users.html', users=users_list)


@admin_bp.route('/users/add', methods=['GET', 'POST'])
@login_required
@admin_required
def add_user():
    org_id = g.org.id
    form = UserForm()
    if form.validate_on_submit():
        if not user_can_add_member(org_id):
            flash('Your current plan has reached its member limit. Upgrade to add another member.', 'warning')
            return render_template('add_user.html', form=form)
        email = (form.email.data or '').strip().lower()
        name = (form.name.data or '').strip()
        role = form.role.data

        if not email:
            flash('Email is required.', 'danger')
            return render_template('add_user.html', form=form)

        # Check if profile already exists in this org
        existing_profile = Profile.query.filter_by(email=email).first()
        if existing_profile:
            # Check if they're already a member of this org
            existing_membership = Membership.query.filter_by(
                user_id=existing_profile.id,
                organization_id=org_id
            ).first()
            if existing_membership:
                flash('This user is already a member of your organisation.', 'danger')
                return render_template('add_user.html', form=form)

            # User exists in another org — add membership to this org
            membership = Membership(
                user_id=existing_profile.id,
                organization_id=org_id,
                role=role
            )
            db.session.add(membership)
            if form.password.data:
                from werkzeug.security import generate_password_hash
                existing_profile.password_hash = generate_password_hash(form.password.data)
            try:
                db.session.commit()
                flash(f'User "{existing_profile.full_name or email}" added to your organisation.', 'success')
                return redirect(url_for('admin.users'))
            except Exception as e:
                db.session.rollback()
                current_app.logger.error(f"Failed to add membership: {e}")
                flash('Failed to add user. Please try again.', 'danger')
                return render_template('add_user.html', form=form)

        # Create the profile and membership for the invited user
        user_password = form.password.data or _generate_temp_password()

        try:
            auth_data = create_user_via_admin(
                email=email,
                password=user_password,
                metadata={'full_name': name}
            )
        except ValueError as e:
            flash(str(e), 'danger')
            return render_template('add_user.html', form=form)

        if not auth_data:
            flash('Failed to create user account. Please try again.', 'danger')
            return render_template('add_user.html', form=form)

        import uuid
        uid = uuid.UUID(auth_data['user_id'])

        try:
            # Create or Update Profile
            # Create or refresh the profile record
            profile = db.session.get(Profile, uid)
            if profile:
                profile.full_name = name
                profile.email     = email
                profile.org_id    = org_id
            else:
                profile = Profile(
                    id=uid,
                    full_name=name,
                    email=email,
                    org_id=org_id,
                )
                db.session.add(profile)

            db.session.flush()

            # Create Membership
            membership = Membership(
                user_id=uid,
                organization_id=org_id,
                role=role,
            )
            db.session.add(membership)
            db.session.commit()

            # Send invitation email with password
            try:
                notify_user_invited(email, current_user.full_name, g.org.name, temp_password=user_password)
            except Exception as e:
                current_app.logger.error(f"Failed to send invite email: {e}")

            flash(
                f'User "{name}" created and added to your organisation as {role}. '
                f'An invitation email has been sent.',
                'success'
            )
            return redirect(url_for('admin.users'))

        except Exception as e:
            db.session.rollback()
            current_app.logger.error(f"Failed to create user profile/membership: {e}")

            # Roll back the local profile creation if the setup fails
            current_app.logger.warning("User profile setup failed; no external auth cleanup is required.")

            flash('Failed to set up user profile. Please try again.', 'danger')
            return render_template('add_user.html', form=form)

    return render_template('add_user.html', form=form)


@admin_bp.route('/users/edit/<uuid:user_id>', methods=['GET', 'POST'])
@login_required
@admin_required
def edit_user(user_id):
    from wtforms.validators import Optional, Length, EqualTo
    from werkzeug.security import generate_password_hash

    org_id = g.org.id
    # Get the user and verify they have a membership in this org
    membership = Membership.query.filter_by(user_id=user_id, organization_id=org_id).first_or_404()
    user = membership.profile
    if not user:
        flash('User profile not found.', 'danger')
        return redirect(url_for('admin.users'))

    form = UserForm(obj=user)
    # Manual form mapping for field names that changed
    if request.method == 'GET':
        form.name.data = user.full_name
        form.role.data = membership.role
    
    form.password.validators         = [Optional(), Length(min=8)]
    form.confirm_password.validators = [EqualTo('password', message='Passwords must match')]
    if form.validate_on_submit():
        try:
            user.full_name  = (form.name.data or '').strip()
            user.email = (form.email.data or '').strip().lower()
            membership.role = form.role.data
            if form.password.data:
                user.password_hash = generate_password_hash(form.password.data)
            db.session.commit()
            flash('User profile updated successfully.', 'success')
            return redirect(url_for('admin.users'))
        except Exception as e:
            db.session.rollback()
            current_app.logger.error(f"Failed to update user: {e}")
            flash('Failed to update user profile. Please try again.', 'danger')

    return render_template('add_user.html', form=form, edit_mode=True, user=user)


@admin_bp.route('/users/delete/<uuid:user_id>', methods=['POST'])
@login_required
@admin_required
def delete_user(user_id):
    org_id = g.org.id
    membership = Membership.query.filter_by(user_id=user_id, organization_id=org_id).first_or_404()
    user = membership.profile
    if not user:
        flash('User not found.', 'danger')
        return redirect(url_for('admin.users'))
    if user.id == current_user.id:
        flash('You cannot delete your own account.', 'danger')
        return redirect(url_for('admin.users'))
    
    user_name = user.full_name or user.email or 'Unknown'
    try:
        # Just remove the membership; the profile record remains for other orgs
        db.session.delete(membership)
        db.session.commit()
        flash(f'User "{user_name}" removed from organization.', 'success')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Failed to delete user membership: {e}")
        flash('Failed to remove user. Please try again.', 'danger')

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
        settings.enable_push_notifications          = 'enable_push_notifications'          in request.form
        
        # Organization name is stored on organizations table, not system_settings
        org_name = request.form.get('organization_name', '')
        if org_name and g.org:
            g.org.name = org_name

        if 'organization_logo' in request.files and request.files['organization_logo'].filename:
            from app.services.storage import StorageService
            logo_file = request.files['organization_logo']
            
            # Delete the old logo file if it exists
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

        try:
            db.session.commit()
            flash('System settings updated successfully.', 'success')
        except Exception as e:
            db.session.rollback()
            current_app.logger.error(f"Failed to update settings: {e}")
            flash('Failed to update settings. Please try again.', 'danger')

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


# ── Test Email Endpoint (admin only) ─────────────────────────────────────────

@admin_bp.route('/settings/test-email', methods=['POST'])
@login_required
@admin_required
def test_email():
    """Send a diagnostic test email to verify mail delivery configuration."""
    from app.services.mailer import send_test_email
    recipient = (request.form.get('test_email_recipient') or current_user.email or '').strip().lower()
    
    if not recipient:
        flash('Please enter a recipient email address for testing.', 'danger')
        return redirect(url_for('admin.system_settings'))

    try:
        success = send_test_email(recipient)
        if success:
            flash(f'Test email sent successfully to {recipient}! Please check your inbox.', 'success')
        else:
            flash(f'Failed to send test email to {recipient}. Check application logs and mail settings.', 'danger')
    except Exception as e:
        current_app.logger.error(f"Test email error: {e}", exc_info=True)
        flash(f'An error occurred while sending test email: {e}', 'danger')

    return redirect(url_for('admin.system_settings'))

