"""
Organisation self-registration.
POST /register  → creates Organisation + first admin User in one step.
"""
import re

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user
from flask_wtf import FlaskForm
from wtforms import StringField, PasswordField, SubmitField
from wtforms.validators import DataRequired, Email, EqualTo, Length, ValidationError

from app.extensions import db
from app.models import Organisation, SystemSettings, User

register_bp = Blueprint('register', __name__)


# ── Form ──────────────────────────────────────────────────────────────────────

class RegistrationForm(FlaskForm):
    org_name         = StringField('Organisation Name',
                                   validators=[DataRequired(), Length(max=150)])
    admin_name       = StringField('Your Name',
                                   validators=[DataRequired(), Length(max=100)])
    admin_email      = StringField('Admin Email',
                                   validators=[DataRequired(), Email()])
    password         = PasswordField('Password',
                                     validators=[DataRequired(), Length(min=8)])
    confirm_password = PasswordField('Confirm Password',
                                     validators=[DataRequired(), EqualTo('password')])
    submit           = SubmitField('Create Organisation')

    def validate_admin_email(self, field):
        if User.query.filter_by(email=field.data).first():
            raise ValidationError('Email already registered.')


# ── Route ─────────────────────────────────────────────────────────────────────

@register_bp.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('main.index'))

    form = RegistrationForm()
    if form.validate_on_submit():
        # Build a URL-safe slug from the org name
        slug = _slugify(form.org_name.data)
        # Ensure slug is unique
        base, n = slug, 1
        while Organisation.query.filter_by(slug=slug).first():
            slug = f'{base}-{n}'; n += 1

        org = Organisation(name=form.org_name.data, slug=slug)
        db.session.add(org)
        db.session.flush()          # get org.id before committing

        # Create default settings for this org
        db.session.add(SystemSettings(
            org_id=org.id,
            organization_name=form.org_name.data,
        ))

        # Create the first admin user
        admin = User(
            org_id=org.id,
            name=form.admin_name.data,
            email=form.admin_email.data,
            role='admin',
        )
        admin.set_password(form.password.data)
        db.session.add(admin)
        db.session.commit()

        flash(f'Organisation "{org.name}" created. Please log in.', 'success')
        return redirect(url_for('auth.login'))

    return render_template('register.html', form=form)


def _slugify(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r'[^\w\s-]', '', text)
    text = re.sub(r'[\s_-]+', '-', text)
    return text[:50]
