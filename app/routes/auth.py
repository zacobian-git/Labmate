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

        # Authenticate via Supabase Auth
        auth_data = sign_in(email, form.password.data)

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
                db.session.commit()

            # Get membership for role and org
            membership = Membership.query.filter_by(user_id=uid).first()

            # Store session data
            session.clear()
            store_session(auth_data, profile=profile, membership=membership)

            from flask import current_app
            role = membership.role if membership else 'viewer'
            current_app.logger.info(
                f'Login: user={email} role={role} '
                f'ip={request.remote_addr}'
            )
            flash(f'Welcome back, {profile.full_name}!', 'success')
            return redirect(_safe_next(request.args.get('next')))

        # Constant-time failure message (same for unknown email / wrong password)
        flash('Invalid email or password.', 'danger')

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
def forgot_password():
    if current_user.is_authenticated:
        return redirect(url_for('main.index'))

    form = ForgotPasswordForm()
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        if reset_password_for_email(email):
            flash('A password reset link has been sent to your email.', 'success')
            return redirect(url_for('auth.login'))
        flash('Could not send reset link. Please check your email and try again.', 'danger')

    return render_template('auth/forgot_password.html', form=form)


@auth_bp.route('/reset-password', methods=['GET', 'POST'])
def reset_password():
    """
    User clicks link from email: http://localhost:5000/reset-password#access_token=...
    Supabase (by default) handles hash params. 
    We need to make sure the session is restored or access_token is used.
    """
    # Note: If Supabase redirects with a fragment (#), the browser won't send it to the server.
    # We may need a small JS bridge or handle the session restoration in a before_request.
    # For now, we assume the session might already be set or we handle it via the client.
    
    form = ResetPasswordForm()
    if form.validate_on_submit():
        # Get access token from hidden field if sent
        access_token = request.form.get('access_token')
        
        if update_user_password(form.password.data, access_token):
            flash('Your password has been reset successfully. Please log in with your new password.', 'success')
            return redirect(url_for('auth.login'))
        flash('Could not reset password. Your link may have expired or is invalid.', 'danger')

    return render_template('auth/reset_password.html', form=form)
