"""Organisation self-registration.
POST /register → creates a profile, membership, organization, and settings.
"""
import re
import uuid

from flask import Blueprint, current_app, flash, redirect, render_template, url_for
from app.auth import current_user, sign_up
from app.extensions import db
from app.models import Organization, Profile, Membership, SystemSettings, plans, subscription
from datetime import date

register_bp = Blueprint('register', __name__)

# ── Form (kept consistent with templates if possible, or updated) ────────────

from flask_wtf import FlaskForm
from wtforms import StringField, PasswordField, SubmitField
from wtforms.validators import DataRequired, Email, EqualTo, Length, ValidationError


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
        # Check the profiles table for existing registrations.
        # Only block if the profile already belongs to an org (completed registration).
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

    from app.services.platform_settings import registrations_open
    if not registrations_open('labs'):
        flash('New organisation sign-ups are paused at the moment. Please try again later.', 'warning')
        return redirect(url_for('auth.login'))

    form = RegistrationForm()
    if form.validate_on_submit():
        email = form.admin_email.data.strip().lower()
        org_name = form.org_name.data.strip()
        admin_name = form.admin_name.data.strip()

        # 1. Create the user profile and password hash
        try:
            auth_data = sign_up(email, form.password.data, metadata={'full_name': admin_name})
        except ValueError as e:
            # User-friendly error from sign_up
            flash(str(e), "danger")
            return render_template('auth.html', initial_mode='register')

        if not auth_data:
            flash("Registration failed. Please check your details and try again.", "danger")
            return render_template('auth.html', initial_mode='register')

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

            # 3. Create or update the profile row
            profile = db.session.get(Profile, uid)
            if profile:
                # Profile already exists — update it in place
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

            # 5.5 Provision Default Starter Subscription
            try:
                starter_plan = plans.query.filter_by(name='Starter', audience='lab').first()
                if not starter_plan:
                    starter_plan = (plans.query.filter_by(is_active=True, audience='lab')
                                    .order_by(plans.price.asc()).first())
                if starter_plan:
                    db.session.add(subscription(
                        id=uuid.uuid4(),
                        user_id=uid,
                        organization_id=org.id,
                        plan_id=starter_plan.id,
                        subscription_id=f'free_{uuid.uuid4().hex}',
                        status='active',
                        start_date=date.today(),
                        end_date=date.max,
                        next_billing_date=None,
                    ))
            except Exception as sub_err:
                current_app.logger.warning(f"Failed to auto-assign starter plan on registration: {sub_err}")

            # 5.6 Predefined categories and storage locations (every plan)
            from app.services.org_defaults import seed_org_defaults
            seed_org_defaults(org.id, commit=False)

            db.session.commit()

            # 6. Send Email Verification
            try:
                from app.auth import generate_verification_token
                from app.services.mailer import send_verification_email
                token = generate_verification_token(str(profile.id))
                send_verification_email(profile, token)
            except Exception as mail_err:
                current_app.logger.warning(f"Failed to dispatch registration verification email: {mail_err}")

            flash(f'Organisation "{org.name}" created successfully! A verification link has been sent to {email}. Please log in.', 'success')
            return redirect(url_for('auth.login'))

        except Exception as e:
            db.session.rollback()
            current_app.logger.error(f"Registration DB error: {e}", exc_info=True)

            flash(
                "Organisation setup failed. Please try again. "
                "If the problem persists, contact support.",
                "danger",
            )
            return render_template('auth.html', initial_mode='register')

    return render_template('auth.html', initial_mode='register')


def _slugify(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r'[^\w\s-]', '', text)
    text = re.sub(r'[\s_-]+', '-', text)
    text = text.strip('-')
    return text[:50]
