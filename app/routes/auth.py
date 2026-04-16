"""Authentication blueprint: login, logout — Supabase Auth."""
from urllib.parse import urlparse

from flask import (Blueprint, flash, redirect, render_template,
                   request, session, url_for)

from app.auth import current_user, sign_in, sign_out, store_session
from app.extensions import limiter
from app.forms import LoginForm

auth_bp = Blueprint('auth', __name__)


def _safe_next(next_url: str | None) -> str:
    """Return next_url only if it is a relative path on THIS host (open-redirect guard)."""
    if next_url:
        parsed = urlparse(next_url)
        if not parsed.scheme and not parsed.netloc:
            return next_url
    return url_for('main.index')


@auth_bp.route('/login', methods=['GET', 'POST'])
@limiter.limit('10 per minute; 50 per hour', error_message='Too many login attempts. Try again later.')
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
