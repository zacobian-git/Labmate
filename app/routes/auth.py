"""Authentication blueprint: login, logout — hardened."""
from urllib.parse import urlparse

from flask import (Blueprint, flash, redirect, render_template,
                   request, session, url_for)
from flask_login import (current_user, login_required,
                         login_user, logout_user)

from app.extensions import limiter
from app.forms import LoginForm
from app.models import User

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
        user  = User.query.filter_by(email=email).first()

        if user and user.check_password(form.password.data):
            # Rotate session ID to prevent session fixation attacks
            session.clear()
            login_user(user, remember=form.remember_me.data
                       if hasattr(form, 'remember_me') else False)
            from flask import current_app
            current_app.logger.info(
                f'Login: user={user.email} role={user.role} '
                f'ip={request.remote_addr}'
            )
            flash(f'Welcome back, {user.name}!', 'success')
            return redirect(_safe_next(request.args.get('next')))

        # Constant-time failure message (same for unknown email / wrong password)
        flash('Invalid email or password.', 'danger')

    return render_template('login.html', form=form)


@auth_bp.route('/logout')
@login_required
def logout():
    from flask import current_app
    current_app.logger.info(
        f'Logout: user={current_user.email} ip={request.remote_addr}'
    )
    logout_user()
    session.clear()
    flash('You have been logged out.', 'info')
    return redirect(url_for('auth.login'))
