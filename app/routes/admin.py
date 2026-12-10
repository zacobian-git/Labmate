"""Admin blueprint: user management, system settings."""
import json
from datetime import datetime, timezone
from decimal import Decimal
import secrets
import string

from flask import (Blueprint, abort, current_app, flash, g,
                   redirect, render_template, request, url_for)
from app.auth import current_user, login_required, create_user_via_admin

from app.billing.features import feature_required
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
    from app.rbac import FULL_ACCESS_ROLES, membership_role, effective_permissions, load_overrides_for_org
    org_id = g.org.id
    rows = (db.session.query(Membership, Profile)
            .join(Profile, Profile.id == Membership.user_id)
            .filter(Membership.organization_id == org_id)
            .all())
    overrides = load_overrides_for_org(org_id)
    total = len(_rbac_all_perms())
    members = []
    for m, profile in rows:
        role = membership_role(m.role)
        grants, revokes = overrides.get(profile.id, (frozenset(), frozenset()))
        full = role in FULL_ACCESS_ROLES
        members.append({
            'profile': profile,
            'role': role,
            'full_access': full,
            'granted': total if full else len(effective_permissions(role, grants, revokes)),
            'custom': 0 if full else len(grants) + len(revokes),
            'joined_at': m.joined_at,
        })
    members.sort(key=lambda r: (not r['full_access'], (r['profile'].full_name or r['profile'].email or '').lower()))
    return render_template('users.html', members=members, total_perms=total)


def _rbac_all_perms():
    from app.rbac import PERMISSION_META
    return PERMISSION_META.keys()


def _member_or_404(user_id):
    membership = Membership.query.filter_by(user_id=user_id, organization_id=g.org.id).first_or_404()
    if not membership.profile:
        abort(404)
    return membership


@admin_bp.route('/users/<uuid:user_id>/permissions', methods=['GET', 'POST'])
@login_required
@admin_required
@feature_required('custom_permissions')
def member_permissions(user_id):
    """Admin sets exactly what one member may do in this organisation."""
    from app.rbac import (ADMIN_ONLY_PERMISSIONS, FULL_ACCESS_ROLES, MEMBER_PRESETS, PERMISSION_GROUPS,
                          PERMISSION_META, membership_role, clear_member_permissions,
                          delegable_permissions, effective_permissions, get_db_permissions,
                          load_member_overrides, set_member_permissions)
    from app.models import AuditLog

    membership = _member_or_404(user_id)
    member = membership.profile
    role = membership_role(membership.role)
    full_access = role in FULL_ACCESS_ROLES
    org_id = g.org.id

    if request.method == 'POST':
        if full_access:
            flash('Admins always have full access, so their permissions cannot be changed.', 'warning')
            return redirect(url_for('admin.member_permissions', user_id=user_id))
        action = request.form.get('action', 'save')
        try:
            if action == 'reset':
                before = effective_permissions(role, *load_member_overrides(org_id, user_id))
                clear_member_permissions(org_id, user_id)
                after = effective_permissions(role)
                added, removed = after - before, before - after
            else:
                wanted = set(request.form.getlist('permissions'))
                added, removed = set_member_permissions(org_id, user_id, role, wanted,
                                                        updated_by=current_user.id)
            if added or removed:
                db.session.add(AuditLog(
                    organization_id=org_id, user_id=current_user.id, action='PERMISSIONS',
                    table_name='MemberPermission', record_id=str(user_id),
                    new_data=json.dumps({'member': member.email, 'granted': sorted(added),
                                         'revoked': sorted(removed)}),
                    ip_address=request.remote_addr))
            db.session.commit()
        except Exception:
            db.session.rollback()
            current_app.logger.exception('Failed to save permissions for %s', user_id)
            flash('Could not save permissions. Please try again.', 'danger')
            return redirect(url_for('admin.member_permissions', user_id=user_id))

        name = member.full_name or member.email
        if not (added or removed):
            flash(f'No changes to {name}\'s access.', 'info')
        else:
            parts = []
            if added:
                parts.append(f'{len(added)} granted')
            if removed:
                parts.append(f'{len(removed)} removed')
            flash(f'Access updated for {name}: ' + ', '.join(parts) + '. It applies on their next page load.',
                  'success')
        return redirect(url_for('admin.member_permissions', user_id=user_id))

    grants, revokes = load_member_overrides(org_id, user_id)
    granted = effective_permissions(role, grants, revokes)
    default = frozenset() if full_access else frozenset(get_db_permissions(role))
    delegable = delegable_permissions()
    groups = []
    for title, perms in PERMISSION_GROUPS.items():
        icon, _, name = title.partition(' ')
        items = [{
            'key': perm,
            'label': PERMISSION_META[perm]['label'],
            'description': PERMISSION_META[perm]['description'],
            'risk': PERMISSION_META[perm]['risk'],
            'depends_on': PERMISSION_META[perm].get('depends_on', []),
            'checked': perm in granted,
            'default': perm in default,
            'locked': full_access or perm not in delegable,
        } for perm in perms if perm in PERMISSION_META]
        groups.append({'name': name or title, 'icon': icon, 'items': items,
                       'admin_only': all(i['key'] in ADMIN_ONLY_PERMISSIONS for i in items)})
    from app.rbac import member_preset
    presets = {k: dict(v, permissions=sorted(member_preset(k))) for k, v in MEMBER_PRESETS.items()}
    labels = {k: v['label'] for k, v in PERMISSION_META.items()}
    return render_template(
        'admin/member_permissions.html',
        member=member, role=role, full_access=full_access, groups=groups,
        granted_count=len(granted), total=len(PERMISSION_META),
        custom_count=len(grants) + len(revokes),
        default_perms=sorted(default & delegable), presets=presets, labels=labels,
    )


@admin_bp.route('/users/add', methods=['GET', 'POST'])
@login_required
@admin_required
def add_user():
    org_id = g.org.id
    form = UserForm()
    if form.validate_on_submit():
        email = (form.email.data or '').strip().lower()
        name = (form.name.data or '').strip()
        role = 'user'

        if not email:
            flash('Email is required.', 'danger')
            return render_template('add_user.html', form=form)

        from app.services.org_settings import allowed_domains, email_domain_allowed
        if not email_domain_allowed(email):
            flash('Only addresses at ' + ', '.join('@' + d for d in allowed_domains())
                  + ' can be added. Change this under Organisation settings → Security.', 'danger')
            return render_template('add_user.html', form=form)
        if not user_can_add_member(org_id):
            flash('Your current plan has reached its member limit. Upgrade to add another member.', 'warning')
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
    
    form.password.validators         = [Optional(), Length(min=8)]
    form.confirm_password.validators = [EqualTo('password', message='Passwords must match')]
    if form.validate_on_submit():
        try:
            user.full_name  = (form.name.data or '').strip()
            user.email = (form.email.data or '').strip().lower()
            if form.password.data:
                user.password_hash = generate_password_hash(form.password.data)
            db.session.commit()
            flash('User profile updated successfully.', 'success')
            return redirect(url_for('admin.users'))
        except Exception as e:
            db.session.rollback()
            current_app.logger.error(f"Failed to update user: {e}")
            flash('Failed to update user profile. Please try again.', 'danger')

    from app.rbac import membership_role
    return render_template(
        'add_user.html',
        form=form,
        edit_mode=True,
        user=user,
        member_role=membership_role(membership.role),
    )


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
        from app.rbac import clear_member_permissions
        clear_member_permissions(org_id, user.id)
        db.session.delete(membership)
        db.session.commit()
        flash(f'User "{user_name}" removed from organization.', 'success')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Failed to delete user membership: {e}")
        flash('Failed to remove user. Please try again.', 'danger')

    return redirect(url_for('admin.users'))


# ── System Settings (admin only) ──────────────────────────────────────────────

@admin_bp.route('/settings', methods=['GET', 'POST'])
@login_required
@permission_required(P.SYSTEM_SETTINGS)
def system_settings():
    from app.services import org_settings as osvc

    org_id = g.org.id
    settings = SystemSettings.query.filter_by(organization_id=org_id).first()
    if not settings:
        settings = SystemSettings(organization_id=org_id)
        db.session.add(settings)
        db.session.commit()

    errors: dict[str, str] = {}
    if request.method == 'POST':
        errors, changed = _apply_settings(settings, request.form, request.files, osvc)
        if errors:
            db.session.rollback()     # the page shows the problems inline
        elif not changed:
            flash('No changes to save.', 'info')
            return redirect(url_for('admin.system_settings', _anchor=request.form.get('section') or None))
        else:
            from app.models import AuditLog
            settings.updated_at = datetime.now(timezone.utc)
            settings.updated_by = current_user.id
            db.session.add(AuditLog(
                organization_id=org_id, user_id=current_user.id, action='SETTINGS',
                table_name='SystemSettings', record_id=str(settings.id),
                new_data=json.dumps({'changed': sorted(changed)}), ip_address=request.remote_addr))
            try:
                db.session.commit()
            except Exception:
                db.session.rollback()
                current_app.logger.exception('Failed to update settings')
                flash('Could not save settings. Please try again.', 'danger')
                return redirect(url_for('admin.system_settings'))
            flash(f'Settings saved ({len(changed)} change{"s" if len(changed) != 1 else ""}).', 'success')
            return redirect(url_for('admin.system_settings', _anchor=request.form.get('section') or None))

    updated_by = db.session.get(Profile, settings.updated_by) if settings.updated_by else None
    return render_template(
        'admin/system_settings.html',
        settings=settings, errors=errors, form=request.form if errors else None,
        currencies=osvc.CURRENCIES, expiry_choices=osvc.EXPIRY_CHOICES,
        timeout_choices=osvc.TIMEOUT_CHOICES,
        current={
            'currency': osvc.currency_code(settings),
            'expiry_days': osvc.expiry_days(settings),
            'reorder': osvc.default_reorder_level(settings),
            'po_prefix': osvc.po_prefix(settings),
            'timeout': osvc.session_timeout(settings),
            'next_po': osvc.next_po_number(org_id, settings),
        },
        checklist=_settings_checklist(settings, osvc),
        updated_by=updated_by,
    ), (400 if errors else 200)


_LOGO_TYPES = {'png', 'jpg', 'jpeg', 'webp', 'gif'}
def _upload_limit():
    from app.services.storage import MAX_UPLOAD_BYTES, MAX_UPLOAD_LABEL
    return MAX_UPLOAD_BYTES, MAX_UPLOAD_LABEL


_TEXT_LIMITS = {
    'shipping_name': 200, 'shipping_contact': 120, 'shipping_phone': 40, 'shipping_gst': 30,
    'shipping_address': 1000, 'billing_name': 200, 'billing_address': 1000, 'billing_gst': 30,
    'payment_terms': 500, 'delivery_terms': 500, 'quality_terms': 500, 'terms_and_conditions': 10000,
}
_TOGGLES = ('require_new_item_approval', 'notify_admins_on_new_request',
            'notify_requesters_on_status_change', 'enable_push_notifications', 'low_stock_alerts')


def _apply_settings(settings, form, files, osvc):
    """Validate the submitted form and copy it onto *settings*.

    Returns (errors, changed field names). Nothing is committed here.
    """
    errors: dict[str, str] = {}
    changed: set[str] = set()

    def put(field, value):
        if getattr(settings, field) != value:
            setattr(settings, field, value)
            changed.add(field)

    # General
    name = (form.get('organization_name') or '').strip()
    if not name:
        errors['organization_name'] = 'Enter the organisation name.'
    elif len(name) > 120:
        errors['organization_name'] = 'Keep the name under 120 characters.'
    elif g.org.name != name:
        g.org.name = name
        changed.add('organization_name')

    email = (form.get('contact_email') or '').strip().lower()
    if email and not osvc.valid_email(email):
        errors['contact_email'] = 'Enter a valid email address.'
    else:
        put('contact_email', email or None)

    website = (form.get('website') or '').strip()
    if website and not website.lower().startswith(('http://', 'https://')):
        website = 'https://' + website
    if website and ('.' not in website or ' ' in website):
        errors['website'] = 'Enter a web address such as https://lab.example.org.'
    else:
        put('website', website or None)

    # Regional
    currency = form.get('currency_code') or osvc.DEFAULT_CURRENCY
    if currency not in osvc.CURRENCIES:
        errors['currency_code'] = 'Choose a currency from the list.'
    else:
        put('currency_code', currency)

    # Inventory
    try:
        days = int(form.get('expiry_warning_days') or osvc.DEFAULT_EXPIRY_DAYS)
        if not 1 <= days <= 365:
            raise ValueError
        put('expiry_warning_days', days)
    except ValueError:
        errors['expiry_warning_days'] = 'Use a number of days between 1 and 365.'

    raw_reorder = (form.get('default_reorder_level') or '').strip()
    reorder = osvc.parse_decimal(raw_reorder or osvc.DEFAULT_REORDER_LEVEL)
    if reorder is None:
        errors['default_reorder_level'] = 'Enter zero or a positive number.'
    elif settings.default_reorder_level is None or Decimal(settings.default_reorder_level) != reorder:
        settings.default_reorder_level = reorder
        changed.add('default_reorder_level')

    # Toggles (unchecked boxes are absent from the form)
    for field in _TOGGLES:
        put(field, field in form)

    # Purchasing
    prefix = (form.get('po_prefix') or '').strip().upper() or osvc.DEFAULT_PO_PREFIX
    if not osvc.valid_prefix(prefix):
        errors['po_prefix'] = 'Use up to 12 letters, digits, "-", "_" or "/".'
    else:
        put('po_prefix', prefix)

    for field, limit in _TEXT_LIMITS.items():
        if field.startswith('billing_') and 'same_as_shipping' in form:
            continue
        value = (form.get(field) or '').strip()
        if len(value) > limit:
            errors[field] = f'Keep this under {limit:,} characters.'
        else:
            put(field, value or None)
    put('same_as_shipping', 'same_as_shipping' in form)

    # Security
    try:
        timeout = int(form.get('session_timeout_minutes') or 0)
        if timeout not in {m for m, _ in osvc.TIMEOUT_CHOICES}:
            raise ValueError
        put('session_timeout_minutes', timeout or None)
    except ValueError:
        errors['session_timeout_minutes'] = 'Choose a timeout from the list.'

    domains, bad = osvc.parse_domains(form.get('allowed_email_domains') or '')
    if bad:
        errors['allowed_email_domains'] = 'Not a valid domain: ' + ', '.join(bad[:3])
    elif domains and not osvc.email_domain_allowed(current_user.email or '', domains=domains.split(', ')):
        errors['allowed_email_domains'] = (f'Your own address ({current_user.email}) is not in this list; '
                                           'add its domain so you can still manage the team.')
    else:
        put('allowed_email_domains', domains or None)

    # Logo
    if form.get('remove_logo') and settings.organization_logo:
        from app.services.storage import StorageService
        if '/' in settings.organization_logo:
            StorageService.delete_file('logos', settings.organization_logo)
        settings.organization_logo = None
        changed.add('organization_logo')
    logo = files.get('organization_logo')
    if logo and logo.filename and 'organization_logo' not in errors:
        ext = logo.filename.rsplit('.', 1)[-1].lower() if '.' in logo.filename else ''
        logo.seek(0, 2); size = logo.tell(); logo.seek(0)
        if ext not in _LOGO_TYPES:
            errors['organization_logo'] = 'Upload a PNG, JPG, WEBP or GIF image.'
        elif size > _upload_limit()[0]:
            errors['organization_logo'] = f'The logo must be {_upload_limit()[1]} or smaller.'
        elif not errors:
            from app.services.storage import StorageService
            path = StorageService.upload_file(logo, 'logos', str(settings.organization_id))
            if not path:
                errors['organization_logo'] = 'The logo could not be uploaded. Try again.'
            else:
                if settings.organization_logo and '/' in settings.organization_logo:
                    StorageService.delete_file('logos', settings.organization_logo)
                settings.organization_logo = path
                changed.add('organization_logo')

    return errors, changed


def _settings_checklist(settings, osvc):
    """What an organisation should fill in before sending purchase orders."""
    return [
        ('Organisation name & logo', bool(settings.organization_logo), 'general'),
        ('Contact email for suppliers', bool(settings.contact_email), 'general'),
        ('Delivery address', bool(settings.shipping_address), 'addresses'),
        ('Tax / GST number', bool(settings.shipping_gst or settings.billing_gst), 'addresses'),
        ('Purchase order terms', bool(settings.payment_terms and settings.delivery_terms), 'purchasing'),
    ]


# ── Audit Logs (admin only) ───────────────────────────────────────────────────

@admin_bp.route('/audit-logs')
@login_required
@permission_required(P.AUDIT_LOG_VIEW)
@feature_required('audit_trail')
def audit_logs():
    from app.models import AuditLog
    logs = AuditLog.query.filter_by(organization_id=g.org.id).order_by(
        AuditLog.created_at.desc()).limit(200).all()
    # Warm the identity map so each row's `log.user` is a cache hit,
    # not one query per row.
    user_ids = {log.user_id for log in logs if log.user_id}
    if user_ids:
        from app.models import Profile
        Profile.query.filter(Profile.id.in_(user_ids)).all()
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
        flash('Sending the test email failed. Check the mail server settings and application logs.', 'danger')

    return redirect(url_for('admin.system_settings'))

