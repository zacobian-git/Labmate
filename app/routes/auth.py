"""Authentication blueprint: login, logout."""
from urllib.parse import urlparse

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user

from app.extensions import limiter
from app.forms import LoginForm
from app.models import User

auth_bp = Blueprint('auth', __name__)


def _safe_next(next_url: str | None) -> str:
    """Return next_url only if it is a relative path on this host (prevents open redirect)."""
    if next_url:
        parsed = urlparse(next_url)
        # Reject anything with a scheme or netloc (absolute URLs / protocol-relative)
        if not parsed.scheme and not parsed.netloc:
            return next_url
    return url_for('main.index')


@auth_bp.route('/login', methods=['GET', 'POST'])
@limiter.limit('10 per minute')
def login():
    if current_user.is_authenticated:
        return redirect(url_for('main.index'))
    form = LoginForm()
    if form.validate_on_submit():
        user = User.query.filter_by(email=form.email.data).first()
        if user and user.check_password(form.password.data):
            login_user(user)
            return redirect(_safe_next(request.args.get('next')))
        flash('Invalid email or password.', 'danger')
    return render_template('login.html', form=form)


@auth_bp.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('auth.login'))
