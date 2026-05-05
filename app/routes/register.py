"""
Organisation self-registration via Supabase Auth.
POST /register  → creates Profile + Membership + Organization + SystemSettings.
"""
import re
import uuid

from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from app.auth import current_user, sign_up
from app.extensions import db
from app.models import Organization, Profile, Membership, SystemSettings

register_bp = Blueprint('register', __name__)

# ── Form (kept consistent with templates if possible, or updated) ────────────

from flask_wtf import FlaskForm
from wtforms import StringField, PasswordField, SubmitField
from wtforms.validators import DataRequired, Email, EqualTo, Length, ValidationError, Regexp


class RegistrationForm(FlaskForm):
    org_name         = StringField('Organisation Name',
                                   validators=[DataRequired(message='Organisation name is required.'),
                                               Length(min=2, max=150, message='Organisation name must be between 2 and 150 characters.')])
    admin_name       = StringField('Your Name',
                                   validators=[DataRequired(message='Your name is required.'),
                                               Length(min=2, max=100, message='Name must be between 2 and 100 characters.')])
    admin_email      = StringField('Admin Email',
                                   validators=[DataRequired(message='Email is required.'),
                                               Email(message='Please enter a valid email address.')])
    password         = PasswordField('Password',
                                     validators=[DataRequired(message='Password is required.'),
                                                 Length(min=8, message='Password must be at least 8 characters.')])
    confirm_password = PasswordField('Confirm Password',
                                     validators=[DataRequired(message='Please confirm your password.'),
                                                 EqualTo('password', message='Passwords do not match.')])
    submit           = SubmitField('Create Organisation')

    def validate_admin_email(self, field):
        email = (field.data or '').strip().lower()
        if not email:
            raise ValidationError('Email is required.')
        # Check profiles table for existing registrations.
        # Only block if the profile already belongs to an org (completed reg).
        # A bare profile created by a Supabase trigger should not block re-try.
        existing = Profile.query.filter_by(email=email).first()
        if existing and existing.org_id:
            raise ValidationError('This email is already registered. Please sign in instead.')
        # Also check if user has any memberships (could be added by admin)
        if existing:
            existing_membership = Membership.query.filter_by(user_id=existing.id).first()
            if existing_membership:
                raise ValidationError('This email is already registered. Please sign in instead.')

    def validate_password(self, field):
        password = field.data or ''
        if len(password) < 8:
            raise ValidationError('Password must be at least 8 characters.')
        # Check for at least one letter and one number
        has_letter = any(c.isalpha() for c in password)
        has_digit = any(c.isdigit() for c in password)
        if not (has_letter and has_digit):
            raise ValidationError('Password must contain both letters and numbers.')

    def validate_org_name(self, field):
        name = (field.data or '').strip()
        if not name:
            raise ValidationError('Organisation name is required.')
        # Check for very short or suspicious names
        if len(name) < 2:
            raise ValidationError('Organisation name must be at least 2 characters.')


# ── Route ─────────────────────────────────────────────────────────────────────

@register_bp.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('main.index'))

    form = RegistrationForm()
    if form.validate_on_submit():
        email = form.admin_email.data.strip().lower()
        org_name = form.org_name.data.strip()
        admin_name = form.admin_name.data.strip()

        # 1. Sign up user via Supabase Auth
        try:
            auth_data = sign_up(email, form.password.data, metadata={'full_name': admin_name})
        except ValueError as e:
            # User-friendly error from sign_up
            flash(str(e), "danger")
            return render_template('register.html', form=form)

        if not auth_data:
            flash("Registration failed. Please check your details and try again.", "danger")
            return render_template('register.html', form=form)

        uid = uuid.UUID(auth_data['user_id'])

        try:
            # 2. Build slug and Create Organization
            slug = _slugify(org_name)
            if not slug:
                slug = 'org'
            base, n = slug, 1
            while Organization.query.filter_by(slug=slug).first():
                slug = f'{base}-{n}'; n += 1

            org = Organization(name=org_name, slug=slug)
            db.session.add(org)
            db.session.flush()

            # 3. Create or Update Profile
            # Supabase may auto-create a profile row via a DB trigger on
            # auth.users.  If one already exists, update it instead of
            # inserting a duplicate (which would violate the PK constraint).
            profile = db.session.get(Profile, uid)
            if profile:
                # Profile was auto-created by Supabase trigger — update it
                profile.full_name = admin_name
                profile.email     = email
                profile.org_id    = org.id
            else:
                profile = Profile(
                    id=uid,
                    full_name=admin_name,
                    email=email,
                    org_id=org.id,
                )
                db.session.add(profile)

            db.session.flush()   # ensure profile PK is visible for membership FK

            # 4. Create Membership (admin)
            membership = Membership(
                user_id=uid,
                organization_id=org.id,
                role='admin',
            )
            db.session.add(membership)

            # 5. Create Settings
            db.session.add(SystemSettings(
                organization_id=org.id,
                organization_slug=slug,
            ))

            db.session.commit()

            flash(f'Organisation "{org.name}" created successfully! Please log in.', 'success')
            return redirect(url_for('auth.login'))

        except Exception as e:
            db.session.rollback()
            current_app.logger.error(f"Registration DB error: {e}", exc_info=True)

            flash(
                "Organisation setup failed. Please try again. "
                "If the problem persists, contact support.",
                "danger",
            )
            return render_template('register.html', form=form)

    return render_template('register.html', form=form)


def _slugify(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r'[^\w\s-]', '', text)
    text = re.sub(r'[\s_-]+', '-', text)
    text = text.strip('-')
    return text[:50]
