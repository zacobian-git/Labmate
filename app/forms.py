"""
WTForms form definitions.
"""
from datetime import date

from flask_wtf import FlaskForm
from flask_wtf.file import FileField, FileAllowed, FileSize

from app.services.storage import MAX_UPLOAD_BYTES, MAX_UPLOAD_LABEL
from wtforms import (
    BooleanField, DateField, FloatField, PasswordField,
    SelectField, StringField, SubmitField, TextAreaField,
)
from wtforms.validators import DataRequired, Email, EqualTo, Length, NumberRange, Optional


class LoginForm(FlaskForm):
    email    = StringField('Email',    validators=[DataRequired(), Email()])
    password = PasswordField('Password', validators=[DataRequired()])
    submit   = SubmitField('Login')


class ForgotPasswordForm(FlaskForm):
    email  = StringField('Email', validators=[DataRequired(), Email()])
    submit = SubmitField('Send Reset Link')


class ResetPasswordForm(FlaskForm):
    token            = StringField('Token')
    password         = PasswordField('New Password', validators=[DataRequired(), Length(min=8, message='Password must be at least 8 characters long')])
    confirm_password = PasswordField('Confirm Password', validators=[DataRequired(), EqualTo('password', message='Passwords must match')])
    submit           = SubmitField('Reset Password')


class ResendVerificationForm(FlaskForm):
    email  = StringField('Email', validators=[DataRequired(), Email()])
    submit = SubmitField('Resend Verification Email')


class UserForm(FlaskForm):
    name             = StringField('Name',  validators=[DataRequired()])
    email            = StringField('Email', validators=[DataRequired(), Email()])
    password         = PasswordField('Password',         validators=[DataRequired(), Length(min=8)])
    confirm_password = PasswordField('Confirm Password', validators=[DataRequired(), EqualTo('password')])
    submit = SubmitField('Save User')


class CategoryForm(FlaskForm):
    name        = StringField('Category Name', validators=[DataRequired()])
    description = TextAreaField('Description')
    submit      = SubmitField('Save Category')


class InventoryForm(FlaskForm):
    name             = StringField('Item Name',       validators=[DataRequired()])
    catalog_number   = StringField('Catalog Number')
    category_id      = SelectField('Category',        coerce=str, validators=[DataRequired()])
    supplier_id      = SelectField('Supplier',        coerce=str, validators=[DataRequired()])
    quantity         = FloatField('Quantity',        default=0)
    pack_size        = StringField('Pack Size')
    location_id      = SelectField('Storage Location', coerce=str, validators=[Optional()])
    unit_price       = FloatField('Unit Price',        validators=[Optional()])
    expiry_date      = DateField('Expiry Date', format='%Y-%m-%d', validators=[Optional()])
    min_stock_level  = FloatField('Min Stock Level',  default=5)
    notes            = TextAreaField('Notes')
    company          = StringField('Company',          validators=[Optional()])
    
    # ── QR Code / Tracking ──
    barcode          = StringField('Barcode / QR Code', validators=[Optional()])

    # ── Lot tracking (Pro) ── lot_number names the lot that the opening or
    # received quantity goes into; expiry_date is then that lot's expiry.
    track_lots       = BooleanField('Track lots', default=False)
    lot_number       = StringField('Lot number', validators=[Optional(), Length(max=80)])

    # ── Chemical Safety & MSDS ──
    is_chemical      = BooleanField('Is Chemical / Hazardous?', default=False)
    hazard_flags     = SelectField('Hazard Flags', choices=[
        ('', 'None'),
        ('Flammable', 'Flammable'),
        ('Toxic', 'Toxic'),
        ('Corrosive', 'Corrosive'),
        ('Biohazard', 'Biohazard')
    ], validators=[Optional()])
    storage_reqs     = SelectField('Storage Requirements', choices=[
        ('', 'Room Temperature'),
        ('4°C', 'Store at 4°C'),
        ('-20°C', 'Store at -20°C'),
        ('-80°C', 'Store at -80°C'),
        ('Dark Place', 'Store in Dark')
    ], validators=[Optional()])
    msds_file        = FileField('Upload MSDS (PDF)', validators=[
        FileAllowed(['pdf'], 'PDF only'),
        FileSize(MAX_UPLOAD_BYTES, message=f'The file can be at most {MAX_UPLOAD_LABEL}.')])

    submit           = SubmitField('Save Item')

    # Backward-compat aliases used by legacy routes/templates
    @property
    def item_name(self):
        return self.name

    @property
    def min_stock_alert(self):
        return self.min_stock_level

    @property
    def location(self):
        return self.location_id


class StockMovementForm(FlaskForm):
    """Stock in / stock out / physical count. Quantity is parsed as an exact
    Decimal by the stock service, so it is a plain string field here."""
    movement_type = SelectField('Movement', choices=[('in', 'Stock in'), ('out', 'Stock out'),
                                                     ('count', 'Stock count')],
                                default='in', validators=[DataRequired()])
    quantity    = StringField('Quantity', validators=[DataRequired(message='Enter a quantity.'),
                                                      Length(max=20)])
    reason_code = StringField('Reason', validators=[DataRequired(message='Choose a reason.'),
                                                    Length(max=40)])
    note        = TextAreaField('Note', validators=[Optional(), Length(max=400)])
    # Lot-tracked items: an existing lot, or (stock in) "new" plus its number and expiry.
    lot_id      = StringField('Lot', validators=[Optional(), Length(max=40)])
    lot_number  = StringField('Lot number', validators=[Optional(), Length(max=80)])
    lot_expiry  = DateField('Lot expiry', format='%Y-%m-%d', validators=[Optional()])
    submit      = SubmitField('Record movement')


class VendorForm(FlaskForm):
    name           = StringField('Supplier Name', validators=[DataRequired()])
    contact_person = StringField('Contact Person')
    email          = StringField('Email', validators=[Optional(), Email()])
    phone          = StringField('Phone')
    address        = TextAreaField('Address')
    gst_no         = StringField('GST No.')
    submit         = SubmitField('Save Supplier')


# Backward-compat alias
SupplierForm = VendorForm


class PurchaseOrderForm(FlaskForm):
    po_number        = StringField('PO Number', render_kw={'readonly': True})
    supplier_id      = SelectField('Supplier',  coerce=str, validators=[DataRequired()])
    date             = DateField('Date', format='%Y-%m-%d', default=date.today)
    project_id       = SelectField('Project', coerce=str, validators=[Optional()])
    project_name     = StringField('Project/Department')
    company          = StringField('Company')
    status           = SelectField('Status', choices=[
        ('draft', 'Draft'), 
        ('approved', 'Approved'),
        ('submitted', 'Submitted'),
        ('received', 'Received'), 
        ('cancelled', 'Cancelled'),
    ], default='draft')
    subtotal         = FloatField('Subtotal (₹)', default=0)
    tax              = FloatField('Tax (₹)',      default=0)
    shipping         = FloatField('Shipping (₹)', default=0)
    round_off        = FloatField('Round Off (₹)', default=0)
    total            = FloatField('Total (₹)',    default=0)
    currency         = SelectField('Currency', choices=[('INR', 'Indian Rupees')], default='INR')
    notes            = TextAreaField('Notes')
    catalog_number   = StringField('Catalog Number')
    quotation_number = StringField('Quotation Number')
    submit           = SubmitField('Save Purchase Order')


class PurchaseOrderMetadataForm(FlaskForm):
    project_id = SelectField('Project', coerce=str, validators=[Optional()])
    project_name = StringField('Project / Department name', validators=[Optional(), Length(max=200)])
    approved_by_id = SelectField('Approved By', coerce=str, validators=[Optional()])
    submit = SubmitField('Save details')


class NewItemRequestForm(FlaskForm):
    name           = StringField('Item Name',     validators=[DataRequired()])
    catalog_number = StringField('Catalog Number')
    category_id    = SelectField('Category',      coerce=str, validators=[DataRequired()])
    supplier_id    = SelectField('Supplier',      coerce=str, validators=[DataRequired()])
    quantity       = FloatField('Quantity',        validators=[DataRequired(), NumberRange(min=0.1)])
    unit_price     = FloatField('Estimated Unit Price', validators=[Optional()])
    tax            = FloatField('Estimated Tax (%)',    validators=[Optional(), NumberRange(min=0, max=100)], default=0)
    urgency        = SelectField('Urgency', choices=[
        ('low', 'Low - Not urgent'), ('normal', 'Normal - Within a month'),
        ('high', 'High - Within a week'), ('critical', 'Critical - ASAP'),
    ], default='normal')
    reason         = TextAreaField('Reason for Request', validators=[DataRequired()])
    specifications = TextAreaField('Item Specifications')
    project_id     = SelectField('Project', coerce=str, validators=[Optional()])
    company        = StringField('Company')
    submit         = SubmitField('Submit Request')

    # Backward-compat alias used by request routes
    @property
    def item_name(self):
        return self.name


class BillForm(FlaskForm):
    bill_number    = StringField('Bill/Invoice Number')
    supplier_id    = SelectField('Supplier',       coerce=str, validators=[DataRequired()])
    purchase_record_id = SelectField('Purchase Record',  coerce=str, validators=[Optional()], choices=[])
    date           = DateField('Date', format='%Y-%m-%d', default=date.today, validators=[DataRequired()])
    total_amount   = FloatField('Total Amount',     validators=[DataRequired()])
    tax            = FloatField('Tax',    default=0)
    shipping       = FloatField('Shipping', default=0)
    payment_status = SelectField('Payment Status', choices=[
        ('pending', 'Pending'), 
        ('partial', 'Partial'), 
        ('paid', 'Paid')
    ], default='pending')
    amount_paid    = FloatField('Amount Paid', default=0, validators=[Optional()])
    payment_method = StringField('Payment Method')
    payment_date   = DateField('Payment Date', format='%Y-%m-%d', validators=[Optional()])
    notes          = TextAreaField('Notes')
    bill_file      = FileField('Upload Bill', validators=[
        FileAllowed(['pdf', 'jpg', 'jpeg', 'png'], 'PDF, JPG or PNG only'),
        FileSize(MAX_UPLOAD_BYTES, message=f'The file can be at most {MAX_UPLOAD_LABEL}.')])
    submit         = SubmitField('Save Bill')


class ProjectForm(FlaskForm):
    name        = StringField('Project Name', validators=[DataRequired()])
    description = TextAreaField('Description')
    submit      = SubmitField('Add Project')
