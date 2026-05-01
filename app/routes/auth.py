"""Authentication blueprint: login, logout — Supabase Auth."""
from urllib.parse import urlparse

from flask import (Blueprint, flash, redirect, render_template,
                   request, session, url_for)

from app.auth import (current_user, reset_password_for_email, sign_in,
                      sign_out, store_session, update_user_password)
from app.extensions import limiter
from app.forms import ForgotPasswordForm, LoginForm, ResetPasswordForm

auth_bp = Blueprint('auth', __name__)


def _safe_next(next_url: str | None) -> str:
    """Return next_url only if it is a relative path on THIS host (open-redirect guard)."""
    if next_url:
        parsed = urlparse(next_url)
        if not parsed.scheme and not parsed.netloc:
            return next_url
    return url_for('main.index')


@auth_bp.route('/login', methods=['GET', 'POST'])
@limiter.limit('30 per minute; 100 per hour', error_message='Too many login attempts. Try again later.')
def login():
    if current_user.is_authenticated:
        return redirect(url_for('main.index'))

    form = LoginForm()
    if form.validate_on_submit():
        email = (form.email.data or '').strip().lower()
        password = form.password.data or ''

        if not email:
            flash('Please enter your email address.', 'danger')
            return render_template('login.html', form=form)

        if not password:
            flash('Please enter your password.', 'danger')
            return render_template('login.html', form=form)

        try:
            # Authenticate via Supabase Auth
            auth_data = sign_in(email, password)

            if auth_data:
                # Load profile and membership from DB
                from app.models import Membership, Profile
                from app.extensions import db
                import uuid
                uid = uuid.UUID(auth_data['user_id'])
                profile = db.session.get(Profile, uid)

                if not profile:
                    # Auto-create profile if it doesn't exist yet
                    # (Supabase Auth user exists but no profile row)
                    profile = Profile(
                        id=uid,
                        full_name=email.split('@')[0].title(),
                        email=email,
                    )
                    db.session.add(profile)
                    try:
                        db.session.commit()
                    except Exception as e:
                        db.session.rollback()
                        from flask import current_app
                        current_app.logger.error(f'Failed to create auto-profile: {e}')
                        flash('Account setup error. Please contact your administrator.', 'danger')
                        return render_template('login.html', form=form)

                # Get membership for role and org
                membership = Membership.query.filter_by(user_id=uid).first()

                if not membership:
                    # User has a profile but no membership — check if they have org_id on profile
                    if profile.org_id:
                        # Auto-create membership with default 'viewer' role
                        membership = Membership(
                            user_id=uid,
                            organization_id=profile.org_id,
                            role='viewer',
                        )
                        db.session.add(membership)
                        try:
                            db.session.commit()
                        except Exception:
                            db.session.rollback()

                # Store session data
                session.clear()
                store_session(auth_data, profile=profile, membership=membership)

                from flask import current_app
                role = membership.role if membership else 'viewer'
                current_app.logger.info(
                    f'Login: user={email} role={role} '
                    f'ip={request.remote_addr}'
                )

                display_name = profile.full_name or email.split('@')[0].title()
                flash(f'Welcome back, {display_name}!', 'success')

                # Determine redirect
                next_url = request.args.get('next') or request.form.get('next')
                return redirect(_safe_next(next_url))

            # Constant-time failure message (same for unknown email / wrong password)
            flash('Invalid email or password.', 'danger')

        except Exception as e:
            from flask import current_app
            current_app.logger.error(f'Login error: {e}', exc_info=True)
            flash('An unexpected error occurred. Please try again.', 'danger')

    return render_template('login.html', form=form)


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
@limiter.limit('5 per minute', error_message='Too many reset requests. Please wait a moment.')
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
    User clicks link from email: http://localhost:5000/reset-password#access_token=...
    Supabase (by default) handles hash params. 
    We need to make sure the session is restored or access_token is used.
    """
    form = ResetPasswordForm()
    if form.validate_on_submit():
        password = form.password.data
        
        # Validate password strength
        if len(password) < 8:
            flash('Password must be at least 8 characters.', 'danger')
            return render_template('auth/reset_password.html', form=form)

        # Get access token from hidden field if sent
        access_token = request.form.get('access_token')
        
        if not access_token:
            flash('Invalid reset link. Please request a new password reset.', 'danger')
            return render_template('auth/reset_password.html', form=form)

        try:
            if update_user_password(password, access_token):
                flash('Your password has been reset successfully. Please log in with your new password.', 'success')
                return redirect(url_for('auth.login'))
            flash('Could not reset password. Your link may have expired or is invalid.', 'danger')
        except Exception as e:
            from flask import current_app
            current_app.logger.error(f'Password reset error: {e}')
            flash('An error occurred while resetting your password. Please try again.', 'danger')

    return render_template('auth/reset_password.html', form=form)
