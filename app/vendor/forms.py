"""WTForms for the vendor portal."""
from flask_wtf import FlaskForm
from flask_wtf.file import FileField
from wtforms import (BooleanField, DateField, FloatField, HiddenField, PasswordField, SelectField,
                     SelectMultipleField, StringField, SubmitField, TextAreaField)
from wtforms.validators import DataRequired, EqualTo, Length, NumberRange, Optional, ValidationError

from app.vendor import validation as v

TERMS_VERSION = '2026-12'


def _strip(value):
    return value.strip() if isinstance(value, str) else value


def _upper(value):
    return v.normalise(value) if isinstance(value, str) else value


class _PasswordMixin:
    def validate_password(self, field):
        problem = v.password_error(field.data or '')
        if problem:
            raise ValidationError(problem)


class RegisterForm(_PasswordMixin, FlaskForm):
    business_name = StringField('Business name', filters=[_strip], validators=[DataRequired(), Length(2, 150)])
    contact_person = StringField('Your name', filters=[_strip], validators=[DataRequired(), Length(2, 100)])
    email = StringField('Work email', filters=[_strip], validators=[DataRequired(), Length(max=254)])
    phone = StringField('Mobile number', filters=[_strip], validators=[DataRequired(), Length(max=20)])
    password = PasswordField('Password', validators=[DataRequired()])
    confirm_password = PasswordField('Confirm password',
                                     validators=[DataRequired(), EqualTo('password', 'The passwords do not match.')])
    accept_terms = BooleanField('I agree to the supplier terms and the privacy policy',
                                validators=[DataRequired('Accept the terms to continue.')])
    submit = SubmitField('Create supplier account')

    def validate_email(self, field):
        if not v.email_ok(field.data):
            raise ValidationError('Enter a valid email address.')

    def validate_phone(self, field):
        if not v.normalise_mobile(field.data):
            raise ValidationError('Enter a 10-digit Indian mobile number, e.g. 98765 43210.')


class LoginForm(FlaskForm):
    email = StringField('Email', filters=[_strip], validators=[DataRequired(), Length(max=254)])
    password = PasswordField('Password', validators=[DataRequired(), Length(max=128)])
    next = HiddenField()
    submit = SubmitField('Sign in')


class ForgotForm(FlaskForm):
    email = StringField('Email', filters=[_strip], validators=[DataRequired(), Length(max=254)])
    submit = SubmitField('Send reset link')


class ResetForm(_PasswordMixin, FlaskForm):
    password = PasswordField('New password', validators=[DataRequired()])
    confirm_password = PasswordField('Confirm new password',
                                     validators=[DataRequired(), EqualTo('password', 'The passwords do not match.')])
    submit = SubmitField('Set new password')


class IdentityForm(FlaskForm):
    id_type = SelectField('Business ID type', choices=list(v.ID_TYPE_LABELS.items()), default='gstin')
    id_number = StringField('ID number', filters=[_upper], validators=[DataRequired(), Length(max=40)])
    legal_name = StringField('Legal name (as on the certificate)', filters=[_strip],
                             validators=[DataRequired(), Length(2, 200)])
    address_line = TextAreaField('Business address', filters=[_strip], validators=[DataRequired(), Length(5, 500)])
    city = StringField('City', filters=[_strip], validators=[DataRequired(), Length(2, 80)])
    state_code = SelectField('State', choices=[('', 'Choose a state')] + v.STATE_CHOICES,
                             validators=[DataRequired('Choose a state.')])
    pincode = StringField('PIN code', filters=[_strip], validators=[DataRequired()])
    categories = SelectMultipleField('What you supply (choose up to 5)', choices=[], validators=[Optional()])
    office_elsewhere = BooleanField('My GST registration is in a different state from this address')
    submit = SubmitField('Save and continue')

    def validate_id_number(self, field):
        problem = v.id_number_error(self.id_type.data, field.data or '')
        if problem:
            raise ValidationError(problem)

    def validate_pincode(self, field):
        if not v.pincode_ok(field.data):
            raise ValidationError('Enter a 6-digit PIN code.')

    def validate_categories(self, field):
        if not field.data:
            raise ValidationError('Choose at least one category.')
        if len(field.data) > 5:
            raise ValidationError('Choose at most 5 categories.')


class DocumentForm(FlaskForm):
    kind = SelectField('Document', choices=list(v.DOCUMENT_KINDS.items()))
    file = FileField('File', validators=[DataRequired('Choose a file to upload.')])
    submit = SubmitField('Upload')


class ProfileForm(FlaskForm):
    business_name = StringField('Business name', filters=[_strip], validators=[DataRequired(), Length(2, 150)])
    contact_person = StringField('Contact person', filters=[_strip], validators=[DataRequired(), Length(2, 100)])
    email = StringField('Business email (shown to labs)', filters=[_strip], validators=[DataRequired()])
    phone = StringField('Business phone', filters=[_strip], validators=[DataRequired()])
    website = StringField('Website', filters=[_strip], validators=[Optional(), Length(max=200)])
    description = TextAreaField('About your business', filters=[_strip], validators=[Optional(), Length(max=2000)])
    categories = SelectMultipleField('Categories (up to 5)', choices=[], validators=[Optional()])
    service_states = SelectMultipleField('States you deliver to (leave empty for all of India)',
                                         choices=v.STATE_CHOICES, validators=[Optional()])
    listed = BooleanField('Show my business in the marketplace')
    logo = FileField('Logo (PNG or JPG, max 500 KB)')
    submit = SubmitField('Save profile')

    def validate_email(self, field):
        if not v.email_ok(field.data):
            raise ValidationError('Enter a valid email address.')

    def validate_phone(self, field):
        if not v.normalise_mobile(field.data) and not (7 <= len(''.join(c for c in field.data if c.isdigit())) <= 15):
            raise ValidationError('Enter a valid phone number.')

    def validate_website(self, field):
        if field.data and not field.data.lower().startswith(('http://', 'https://')):
            field.data = 'https://' + field.data

    def validate_categories(self, field):
        if not field.data:
            raise ValidationError('Choose at least one category.')
        if len(field.data) > 5:
            raise ValidationError('Choose at most 5 categories.')


class ChangePasswordForm(_PasswordMixin, FlaskForm):
    current_password = PasswordField('Current password', validators=[DataRequired()])
    password = PasswordField('New password', validators=[DataRequired()])
    confirm_password = PasswordField('Confirm new password',
                                     validators=[DataRequired(), EqualTo('password', 'The passwords do not match.')])
    submit = SubmitField('Change password')


class DeleteAccountForm(FlaskForm):
    password = PasswordField('Password', validators=[DataRequired()])
    confirm = StringField('Type DELETE to confirm', filters=[_strip], validators=[DataRequired()])
    submit = SubmitField('Delete account')

    def validate_confirm(self, field):
        if field.data != 'DELETE':
            raise ValidationError('Type DELETE in capital letters.')


DELIVERY_STATUSES = [('processing', 'Processing'), ('shipped', 'Shipped'), ('delivered', 'Delivered'),
                     ('delayed', 'Delayed')]


class DeliveryUpdateForm(FlaskForm):
    status = SelectField('Delivery status', choices=DELIVERY_STATUSES, validators=[DataRequired()])
    tracking_number = StringField('Tracking number', filters=[_strip], validators=[Optional(), Length(max=120)])
    expected_date = DateField('Expected delivery', validators=[Optional()])
    note = TextAreaField('Update note', filters=[_strip], validators=[Optional(), Length(max=1000)])
    submit = SubmitField('Submit delivery update')


class InvoiceForm(FlaskForm):
    lab_supplier_id = SelectField('Lab', choices=[], validators=[DataRequired('Choose the lab to invoice.')])
    purchase_order_id = SelectField('Purchase order', choices=[], validators=[Optional()], validate_choice=False)
    invoice_number = StringField('Invoice number', filters=[_strip], validators=[DataRequired(), Length(max=100)])
    invoice_date = DateField('Invoice date', validators=[DataRequired()])
    amount = FloatField('Invoice total (₹)', validators=[DataRequired(), NumberRange(min=0.01)])
    invoice_file = FileField('Invoice PDF', validators=[DataRequired('Attach the invoice PDF.')])
    submit = SubmitField('Upload invoice')


class DeclineForm(FlaskForm):
    reason = TextAreaField('Reason (optional, shared with the lab)', filters=[_strip],
                           validators=[Optional(), Length(max=500)])
