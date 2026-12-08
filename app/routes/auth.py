"""Authentication blueprint for login and password recovery."""
from urllib.parse import urlparse

from flask import (Blueprint, flash, redirect, render_template,
                   request, session, url_for)

from app.auth import (current_user, reset_password_for_email, sign_in,
                      sign_out, store_session, update_user_password)
from app.forms import ForgotPasswordForm, LoginForm, ResetPasswordForm

auth_bp = Blueprint('auth', __name__)


def _safe_next(next_url: str | None) -> str:
    """Return next_url only if it is a relative path on THIS host (open-redirect guard)."""
    if next_url:
        parsed = urlparse(next_url)
        if not parsed.scheme and not parsed.netloc:
            return next_url
    return url_for('main.index')


TOTP_PENDING_KEY = '_totp_pending'
TOTP_WINDOW_SECONDS = 5 * 60


def _login_page(status: int = 200):
    return render_template('auth.html', initial_mode='login'), status


def _complete_login(profile, auth_data: dict, next_url: str | None):
    """Start the signed-in session (after any second factor)."""
    from datetime import datetime, timezone
    from flask import current_app
    from app.extensions import db
    from app.models import Membership, Organization

    membership = None
    if not profile.is_super_admin_flag:
        membership = (Membership.query.join(Organization, Organization.id == Membership.organization_id)
                      .filter(Membership.user_id == profile.id, Organization.is_active.is_(True),
                              Organization.deleted_at.is_(None))
                      .order_by(Membership.joined_at).first())

    session.clear()
    store_session(auth_data, profile=profile, membership=membership)
    profile.last_login_at = datetime.now(timezone.utc)
    db.session.commit()

    from app.rbac import membership_role
    role = 'super_admin' if profile.is_super_admin_flag else (membership_role(membership.role) if membership else 'user')
    current_app.logger.info(f'Login: user={profile.email} role={role} ip={request.remote_addr}')
    flash(f'Welcome back, {profile.full_name or profile.email.split("@")[0].title()}!', 'success')
    if profile.is_super_admin_flag and not next_url:
        return redirect(url_for('superadmin.dashboard'))
    return redirect(_safe_next(next_url))


@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('main.index'))

    form = LoginForm()
    if form.validate_on_submit():
        email = (form.email.data or '').strip().lower()
        password = form.password.data or ''

        if not email:
            flash('Please enter your email address.', 'danger')
            return _login_page()

        if not password:
            flash('Please enter your password.', 'danger')
            return _login_page()

        from app.vendor import throttle
        ip = throttle.client_ip()
        if not throttle.allow('lab_login_ip', ip) or not throttle.allow('lab_login', ip, email):
            flash('Too many sign-in attempts. Please wait 15 minutes and try again.', 'danger')
            return _login_page(429)

        try:
            # Authenticate against the local PostgreSQL-backed profile table
            auth_data = sign_in(email, password)

            if auth_data:
                # Load profile and membership from DB
                from app.auth import SUSPENDED_MESSAGE, account_block_reason
                from app.models import Membership, Organization, Profile, Supplier
                from app.extensions import db
                import uuid
                uid = uuid.UUID(auth_data['user_id'])
                profile = db.session.get(Profile, uid)

                if not profile:
                    flash('Invalid email or password.', 'danger')
                    return _login_page(401)

                # Suppliers sign in at /vendor. An old invitation-portal profile that has
                # not been migrated yet gets the same answer as a wrong password.
                if (Supplier.query.filter_by(portal_user_id=uid).first()
                        and not Membership.query.filter_by(user_id=uid).first()):
                    flash('Invalid email or password.', 'danger')
                    return _login_page(401)

                # Blocks are revealed only after a correct password (no enumeration).
                reason = account_block_reason(profile)
                if reason:
                    flash(reason, 'danger')
                    return _login_page(403)

                if not profile.is_super_admin_flag:
                    memberships = Membership.query.filter_by(user_id=uid).all()
                    if not memberships and profile.org_id:
                        # Profile has an org but no membership yet: add the standard user role.
                        db.session.add(Membership(user_id=uid, organization_id=profile.org_id, role='user'))
                        try:
                            db.session.commit()
                        except Exception:
                            db.session.rollback()
                        memberships = Membership.query.filter_by(user_id=uid).all()
                    if memberships:
                        usable = (Organization.query
                                  .filter(Organization.id.in_([m.organization_id for m in memberships]),
                                          Organization.is_active.is_(True), Organization.deleted_at.is_(None))
                                  .first())
                        if usable is None:
                            flash(SUSPENDED_MESSAGE, 'danger')
                            return _login_page(403)

                next_url = request.args.get('next') or request.form.get('next')
                if profile.is_super_admin_flag and profile.totp_enabled:
                    import time
                    session.clear()
                    session[TOTP_PENDING_KEY] = {'user_id': str(uid), 'next': next_url, 'at': int(time.time())}
                    return redirect(url_for('auth.login_totp'))

                return _complete_login(profile, auth_data, next_url)

            # Constant-time failure message (same for unknown email / wrong password)
            flash('Invalid email or password.', 'danger')

        except Exception as e:
            from flask import current_app
            current_app.logger.error(f'Login error: {e}', exc_info=True)
            flash('An unexpected error occurred. Please try again.', 'danger')

    return _login_page()


@auth_bp.route('/login/verify', methods=['GET', 'POST'])
def login_totp():
    """Second sign-in step for super admins who turned on TOTP."""
    import time
    import uuid
    from app.auth import account_block_reason
    from app.extensions import db
    from app.models import Profile
    from app.superadmin import totp
    from app.vendor import throttle

    pending = session.get(TOTP_PENDING_KEY) or {}
    if not pending or int(time.time()) - int(pending.get('at', 0)) > TOTP_WINDOW_SECONDS:
        session.pop(TOTP_PENDING_KEY, None)
        flash('Please sign in again.', 'info')
        return redirect(url_for('auth.login'))
    try:
        profile = db.session.get(Profile, uuid.UUID(pending['user_id']))
    except (KeyError, ValueError, TypeError):
        profile = None
    if profile is None or not profile.totp_enabled or account_block_reason(profile):
        session.pop(TOTP_PENDING_KEY, None)
        return redirect(url_for('auth.login'))

    if request.method == 'POST':
        if not throttle.allow('lab_totp', str(profile.id)):
            session.pop(TOTP_PENDING_KEY, None)
            flash('Too many incorrect codes. Please wait 15 minutes and sign in again.', 'danger')
            return redirect(url_for('auth.login'))
        if totp.verify(profile.totp_secret, request.form.get('code')):
            return _complete_login(profile, {'user_id': str(profile.id), 'email': profile.email},
                                   pending.get('next'))
        flash('That code did not match. Try the newest code in your authenticator app.', 'danger')
    return render_template('auth/totp.html', email=profile.email)


@auth_bp.route('/logout')
def logout():
    from flask import current_app
    if current_user.is_authenticated:
        current_app.logger.info(
            f'Logout: user={current_user.email} ip={request.remote_addr}'
        )
    sign_out()
    flash('You have been logged out.', 'info')
    return redirect(url_for('auth.login'))


@auth_bp.route('/forgot-password', methods=['GET', 'POST'])
def forgot_password():
    if current_user.is_authenticated:
        return redirect(url_for('main.index'))

    form = ForgotPasswordForm()
    if form.validate_on_submit():
        email = (form.email.data or '').strip().lower()
        try:
            # Always show success message (don't reveal if email exists)
            reset_password_for_email(email)
            flash('If an account exists with that email, a password reset link has been sent.', 'success')
            return redirect(url_for('auth.login'))
        except Exception as e:
            from flask import current_app
            current_app.logger.error(f'Forgot password error: {e}')
            flash('Could not send reset link. Please try again later.', 'danger')

    return render_template('auth/forgot_password.html', form=form)


@auth_bp.route('/reset-password', methods=['GET', 'POST'])
def reset_password():
    """
    User opens the password reset link from their email and sets a new password.
    Accepts token via GET ?token=... or POST form token.
    """
    token = request.args.get('token') or request.form.get('token') or request.form.get('access_token')
    
    if not token:
        flash('Missing password reset token. Please request a new password reset.', 'danger')
        return redirect(url_for('auth.forgot_password'))

    from app.auth import verify_reset_token
    email = verify_reset_token(token)
    if not email:
        flash('This password reset link is invalid or has expired. Please request a new link.', 'danger')
        return redirect(url_for('auth.forgot_password'))

    form = ResetPasswordForm()
    if request.method == 'GET':
        form.token.data = token

    if form.validate_on_submit():
        password = form.password.data
        if len(password) < 8:
            flash('Password must be at least 8 characters.', 'danger')
            return render_template('auth/reset_password.html', form=form, token=token)

        try:
            if update_user_password(password, reset_token=token):
                flash('Your password has been reset successfully. Please log in with your new password.', 'success')
                return redirect(url_for('auth.login'))
            flash('Could not reset password. Your link may have expired or is invalid.', 'danger')
        except Exception as e:
            from flask import current_app
            current_app.logger.error(f'Password reset error: {e}', exc_info=True)
            flash('An error occurred while resetting your password. Please try again.', 'danger')

    return render_template('auth/reset_password.html', form=form, token=token)


@auth_bp.route('/verify-email/<token>')
def verify_email(token: str):
    """
    Verify user email from the link sent in the confirmation / invitation email.
    """
    from datetime import datetime, timezone
    from app.auth import verify_verification_token
    from app.extensions import db
    from app.models import Profile

    payload = verify_verification_token(token)
    if not payload:
        flash('This verification link is invalid or has expired. Please request a new one.', 'danger')
        return render_template('auth/verify_email.html', success=False, message='Verification link expired or invalid.')

    # payload could be email or UUID string
    profile = None
    if '@' in payload:
        profile = db.session.query(Profile).filter_by(email=payload.strip().lower()).first()
    else:
        try:
            import uuid
            profile = db.session.get(Profile, uuid.UUID(payload))
        except (ValueError, TypeError):
            profile = None

    if not profile:
        flash('Account not found.', 'danger')
        return render_template('auth/verify_email.html', success=False, message='Account not found.')

    if profile.is_verified:
        flash('Your email is already verified. You can log in anytime.', 'info')
        return render_template('auth/verify_email.html', success=True, already_verified=True, user=profile)

    profile.is_verified = True
    profile.verified_at = datetime.now(timezone.utc)
    try:
        db.session.commit()
        flash('Your email has been verified successfully! You now have full access to LABCORE.', 'success')
        return render_template('auth/verify_email.html', success=True, user=profile)
    except Exception as e:
        db.session.rollback()
        from flask import current_app
        current_app.logger.error(f"Email verification commit error: {e}", exc_info=True)
        flash('An error occurred while verifying your email. Please try again.', 'danger')
        return render_template('auth/verify_email.html', success=False, message='Could not update verification status.')


@auth_bp.route('/resend-verification', methods=['GET', 'POST'])
def resend_verification():
    """
    Resend verification email to the user.
    """
    from app.auth import generate_verification_token
    from app.forms import ResendVerificationForm
    from app.models import Profile
    from app.services.mailer import send_verification_email

    form = ResendVerificationForm()
    
    # Pre-fill email if user is currently logged in
    if request.method == 'GET' and current_user.is_authenticated:
        form.email.data = current_user.email

    if form.validate_on_submit():
        email = (form.email.data or '').strip().lower()
        profile = Profile.query.filter_by(email=email).first()

        if profile and not profile.is_verified:
            try:
                token = generate_verification_token(str(profile.id))
                send_verification_email(profile, token)
                flash(f'A verification email has been sent to {email}. Please check your inbox.', 'success')
                return redirect(url_for('auth.login'))
            except Exception as e:
                from flask import current_app
                current_app.logger.error(f"Failed to resend verification email: {e}")
                flash('Could not send verification email. Please try again later.', 'danger')
        elif profile and profile.is_verified:
            flash('This email is already verified. Please log in.', 'info')
            return redirect(url_for('auth.login'))
        else:
            # Generic message to prevent enumeration
            flash(f'If an unverified account exists for {email}, a verification link has been sent.', 'success')
            return redirect(url_for('auth.login'))

    return render_template('auth/verify_email.html', resend_mode=True, form=form)

