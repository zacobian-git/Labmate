"""
Organisation self-registration via Supabase Auth.
POST /register  → creates Profile + Membership + Organization + SystemSettings.
"""
import re
import uuid

from flask import Blueprint, flash, redirect, render_template, request, url_for
from app.auth import current_user, sign_up
from app.extensions import db
from app.models import Organization, Profile, Membership, SystemSettings

register_bp = Blueprint('register', __name__)

# ── Form (kept consistent with templates if possible, or updated) ────────────

from flask_wtf import FlaskForm
from wtforms import StringField, PasswordField, SubmitField
from wtforms.validators import DataRequired, Email, EqualTo, Length, ValidationError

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
        # We can't easily check auth.users here, but we can check profiles
        if Profile.query.filter_by(email=field.data).first():
            raise ValidationError('Email already registered.')


# ── Route ─────────────────────────────────────────────────────────────────────

@register_bp.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('main.index'))

    form = RegistrationForm()
    if form.validate_on_submit():
        email = form.admin_email.data.strip().lower()

        # 1. Sign up user via Supabase Auth
        auth_data = sign_up(email, form.password.data, metadata={'full_name': form.admin_name.data})

        if not auth_data:
            flash("Registration failed. This account may already exist.", "danger")
            return render_template('register.html', form=form)

        uid = uuid.UUID(auth_data['user_id'])

        try:
            # 2. Build slug and Create Organization
            slug = _slugify(form.org_name.data)
            base, n = slug, 1
            while Organization.query.filter_by(slug=slug).first():
                slug = f'{base}-{n}'; n += 1

            org = Organization(name=form.org_name.data, slug=slug)
            db.session.add(org)
            db.session.flush()

            # 3. Create Profile
            profile = Profile(
                id=uid,
                full_name=form.admin_name.data,
                email=email,
                org_id=org.id
            )
            db.session.add(profile)

            # 4. Create Membership (admin)
            membership = Membership(
                user_id=uid,
                organization_id=org.id,
                role='admin'
            )
            db.session.add(membership)

            # 5. Create Settings
            db.session.add(SystemSettings(
                organization_id=org.id,
                organization_slug=slug
            ))

            db.session.commit()

            flash(f'Organisation "{org.name}" created. Please log in.', 'success')
            return redirect(url_for('auth.login'))

        except Exception as e:
            db.session.rollback()
            from flask import current_app
            current_app.logger.error(f"Registration error: {e}")
            flash("An error occurred. User created but organization setup failed. Contact support.", "warning")
            return redirect(url_for('auth.login'))

    return render_template('register.html', form=form)


def _slugify(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r'[^\w\s-]', '', text)
    text = re.sub(r'[\s_-]+', '-', text)
    return text[:50]
