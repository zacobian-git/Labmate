"""Supplier-facing account setup and portal routes."""
import hashlib
import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from io import BytesIO

from flask import (Blueprint, abort, current_app, flash, redirect, render_template,
                   send_file, session, url_for)
from flask_wtf import FlaskForm
from flask_wtf.file import FileAllowed, FileField
from werkzeug.security import generate_password_hash
from werkzeug.utils import secure_filename
from wtforms import DateField, FloatField, PasswordField, SelectField, StringField, SubmitField, TextAreaField
from wtforms.validators import DataRequired, EqualTo, Length, NumberRange, Optional
from sqlalchemy.exc import SQLAlchemyError

from app.auth import current_user, login_required, store_session
from app.extensions import db
from app.models import (PurchaseRecord, Supplier, SupplierDeliveryUpdate,
                        SupplierInvitation, SupplierInvoice, Profile)
from app.services.storage import StorageService

supplier_portal_bp = Blueprint('supplier_portal', __name__, url_prefix='/supplier')

DELIVERY_STATUSES = [
    ('processing', 'Processing'),
    ('shipped', 'Shipped'),
    ('delivered', 'Delivered'),
    ('delayed', 'Delayed'),
]


class SupplierRegistrationForm(FlaskForm):
    full_name = StringField('Contact name', validators=[DataRequired(), Length(min=2, max=100)])
    password = PasswordField('Password', validators=[DataRequired(), Length(min=10, max=128)])
    confirm_password = PasswordField(
        'Confirm password', validators=[DataRequired(), EqualTo('password')]
    )
    submit = SubmitField('Create supplier account')


class SupplierProfileForm(FlaskForm):
    name = StringField('Business name', validators=[DataRequired(), Length(min=2, max=150)])
    contact_person = StringField('Contact person', validators=[Optional(), Length(max=120)])
    phone = StringField('Phone', validators=[Optional(), Length(max=50)])
    address = TextAreaField('Address', validators=[Optional(), Length(max=2000)])
    gst_no = StringField('GST / tax number', validators=[Optional(), Length(max=100)])
    submit = SubmitField('Save profile')


class DeliveryUpdateForm(FlaskForm):
    status = SelectField('Delivery status', choices=DELIVERY_STATUSES, validators=[DataRequired()])
    tracking_number = StringField('Tracking number', validators=[Optional(), Length(max=120)])
    expected_date = DateField('Expected delivery', validators=[Optional()])
    note = TextAreaField('Update note', validators=[Optional(), Length(max=1000)])
    submit = SubmitField('Submit delivery update')


class SupplierInvoiceForm(FlaskForm):
    invoice_number = StringField('Invoice number', validators=[DataRequired(), Length(max=100)])
    invoice_date = DateField('Invoice date', validators=[DataRequired()])
    amount = FloatField('Invoice total', validators=[DataRequired(), NumberRange(min=0.01)])
    purchase_order_id = SelectField('Purchase order', choices=[], validators=[Optional()])
    invoice_file = FileField('Invoice PDF', validators=[
        DataRequired(), FileAllowed(['pdf'], 'Upload a PDF invoice.')
    ])
    submit = SubmitField('Upload invoice')


def _supplier_for_current_user():
    if not current_user.is_authenticated or current_user.role != 'supplier':
        abort(403)
    return Supplier.query.filter_by(portal_user_id=current_user.id).first_or_404()


def _find_invitation(token: str):
    token_hash = hashlib.sha256(token.encode('utf-8')).hexdigest()
    invitation = SupplierInvitation.query.filter_by(token_hash=token_hash).first()
    if not invitation or invitation.accepted_at:
        return None
    expires_at = invitation.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= datetime.now(timezone.utc):
        return None
    supplier = db.session.get(Supplier, invitation.supplier_id)
    if (not supplier or supplier.portal_user_id
            or (supplier.email or '').strip().lower() != invitation.email.strip().lower()):
        return None
    return invitation, supplier


def _render_dashboard(supplier, profile_form=None, invoice_form=None):
    org_id = supplier.organization_id
    sent_orders = (
        PurchaseRecord.for_org(org_id)
        .filter_by(supplier_id=supplier.id)
        .filter(PurchaseRecord.status != 'draft')
        .order_by(PurchaseRecord.created_at.desc())
        .all()
    )
    if invoice_form is None:
        invoice_form = SupplierInvoiceForm()
    invoice_form.purchase_order_id.choices = [
        ('', 'Not linked to a purchase order')
    ] + [
        (str(po.id), po.po_number or str(po.id))
        for po in sent_orders if po.status not in ('cancelled',)
    ]
    invoices = (
        SupplierInvoice.for_org(org_id)
        .filter_by(supplier_id=supplier.id)
        .order_by(SupplierInvoice.uploaded_at.desc())
        .all()
    )
    return render_template(
        'supplier/dashboard.html',
        supplier=supplier,
        purchase_orders=sent_orders,
        invoices=invoices,
        profile_form=profile_form or SupplierProfileForm(obj=supplier),
        invoice_form=invoice_form,
        delivery_updates=(
            SupplierDeliveryUpdate.query
            .filter_by(supplier_id=supplier.id)
            .order_by(SupplierDeliveryUpdate.created_at.desc())
            .limit(5)
            .all()
        ),
    )


@supplier_portal_bp.route('/register/<token>', methods=['GET', 'POST'])
def register(token):
    invitation_data = _find_invitation(token)
    if not invitation_data:
        flash('This supplier invitation is invalid, expired, or already used.', 'danger')
        return redirect(url_for('auth.login'))
    invitation, supplier = invitation_data

    if current_user.is_authenticated:
        if current_user.role == 'supplier':
            return redirect(url_for('supplier_portal.dashboard'))
        flash('Sign out before accepting a supplier invitation.', 'warning')
        return redirect(url_for('auth.logout'))

    form = SupplierRegistrationForm()
    if form.validate_on_submit():
        email = invitation.email.strip().lower()
        if Profile.query.filter_by(email=email).first():
            flash('An account already uses this email. Contact your laboratory administrator.', 'danger')
            return render_template('supplier/register.html', form=form, supplier=supplier)

        now = datetime.now(timezone.utc)
        profile = Profile(
            id=uuid.uuid4(),
            full_name=form.full_name.data.strip(),
            email=email,
            password_hash=generate_password_hash(form.password.data),
            is_verified=True,
            verified_at=now,
        )
        try:
            db.session.add(profile)
            db.session.flush()
            supplier.portal_user_id = profile.id
            invitation.accepted_at = now
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            current_app.logger.exception('Failed to accept supplier portal invitation')
            flash('Could not create your supplier account. Please try the invitation again.', 'danger')
            return render_template('supplier/register.html', form=form, supplier=supplier)

        profile._role = 'supplier'
        session_data = {
            'user_id': str(profile.id),
            'email': profile.email,
            'access_token': None,
            'refresh_token': None,
        }
        session.clear()
        store_session(session_data, profile=profile)
        flash('Supplier account created. Welcome to your supplier portal.', 'success')
        return redirect(url_for('supplier_portal.dashboard'))
    return render_template('supplier/register.html', form=form, supplier=supplier)


@supplier_portal_bp.route('/')
@supplier_portal_bp.route('/dashboard')
@login_required
def dashboard():
    return _render_dashboard(_supplier_for_current_user())


@supplier_portal_bp.route('/profile', methods=['POST'])
@login_required
def update_profile():
    supplier = _supplier_for_current_user()
    form = SupplierProfileForm()
    if form.validate_on_submit():
        supplier.name = form.name.data.strip()
        supplier.contact_person = (form.contact_person.data or '').strip() or None
        supplier.phone = (form.phone.data or '').strip() or None
        supplier.address = (form.address.data or '').strip() or None
        supplier.gst_no = (form.gst_no.data or '').strip() or None
        try:
            db.session.commit()
            flash('Supplier profile updated.', 'success')
            return redirect(url_for('supplier_portal.dashboard') + '#profile')
        except SQLAlchemyError:
            db.session.rollback()
            current_app.logger.exception('Failed to update supplier portal profile')
            flash('Could not save your profile. Please try again.', 'danger')
    return _render_dashboard(supplier, profile_form=form)


@supplier_portal_bp.route('/orders/<uuid:po_id>')
@login_required
def purchase_order(po_id):
    supplier = _supplier_for_current_user()
    po = (
        PurchaseRecord.for_org(supplier.organization_id)
        .filter_by(id=po_id, supplier_id=supplier.id)
        .filter(PurchaseRecord.status != 'draft')
        .first_or_404()
    )
    try:
        items = json.loads(po.items_json or '[]')
        if not isinstance(items, list):
            items = []
    except (TypeError, ValueError):
        current_app.logger.warning('Invalid item JSON on purchase order %s', po.id)
        items = []
    return render_template(
        'supplier/order.html',
        supplier=supplier,
        po=po,
        items=items,
        delivery_form=DeliveryUpdateForm(),
    )


@supplier_portal_bp.route('/orders/<uuid:po_id>/delivery', methods=['POST'])
@login_required
def update_delivery(po_id):
    supplier = _supplier_for_current_user()
    po = (
        PurchaseRecord.for_org(supplier.organization_id)
        .filter_by(id=po_id, supplier_id=supplier.id)
        .filter(PurchaseRecord.status.notin_(['draft', 'cancelled', 'received']))
        .first_or_404()
    )
    form = DeliveryUpdateForm()
    if not form.validate_on_submit():
        flash('Check the delivery update fields and try again.', 'danger')
        return redirect(url_for('supplier_portal.purchase_order', po_id=po.id))
    update = SupplierDeliveryUpdate(
        purchase_record_id=po.id,
        supplier_id=supplier.id,
        status=form.status.data,
        tracking_number=(form.tracking_number.data or '').strip() or None,
        expected_date=form.expected_date.data,
        note=(form.note.data or '').strip() or None,
        updated_by=current_user.id,
        created_at=datetime.now(timezone.utc),
    )
    db.session.add(update)
    try:
        db.session.commit()
        flash('Delivery update submitted.', 'success')
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception('Failed to save supplier delivery update')
        flash('Could not save the delivery update. Please try again.', 'danger')
    return redirect(url_for('supplier_portal.purchase_order', po_id=po.id))


@supplier_portal_bp.route('/invoices', methods=['POST'])
@login_required
def upload_invoice():
    supplier = _supplier_for_current_user()
    form = SupplierInvoiceForm()
    sent_orders = (
        PurchaseRecord.for_org(supplier.organization_id)
        .filter_by(supplier_id=supplier.id)
        .filter(PurchaseRecord.status.notin_(['draft', 'cancelled']))
        .all()
    )
    form.purchase_order_id.choices = [('', 'Not linked to a purchase order')] + [
        (str(po.id), po.po_number or str(po.id)) for po in sent_orders
    ]
    if not form.validate_on_submit():
        flash('Check the invoice details and upload a PDF invoice.', 'danger')
        return _render_dashboard(supplier, invoice_form=form)

    amount = Decimal(str(form.amount.data))
    if not amount.is_finite() or amount <= 0:
        flash('Invoice total must be a finite amount greater than zero.', 'danger')
        return _render_dashboard(supplier, invoice_form=form)

    invoice_file = form.invoice_file.data
    if not StorageService.validate_file(invoice_file, {'pdf'}, max_size_mb=10):
        flash('Invoice must be a non-empty PDF no larger than 10 MB.', 'danger')
        return _render_dashboard(supplier, invoice_form=form)
    if not invoice_file.stream.read(5).startswith(b'%PDF-'):
        invoice_file.stream.seek(0)
        flash('The uploaded file is not a valid PDF document.', 'danger')
        return _render_dashboard(supplier, invoice_form=form)
    invoice_file.stream.seek(0)

    purchase_record_id = None
    if form.purchase_order_id.data:
        try:
            purchase_record_id = uuid.UUID(form.purchase_order_id.data)
        except (ValueError, TypeError):
            abort(400)
        if not any(po.id == purchase_record_id for po in sent_orders):
            abort(400)

    path = StorageService.upload_file(invoice_file, 'supplier_invoices', str(supplier.id))
    if not path:
        current_app.logger.error('Supplier invoice storage failed for supplier %s', supplier.id)
        flash('Invoice upload failed. Please try again later.', 'danger')
        return _render_dashboard(supplier, invoice_form=form)

    invoice = SupplierInvoice(
        organization_id=supplier.organization_id,
        supplier_id=supplier.id,
        purchase_record_id=purchase_record_id,
        invoice_number=form.invoice_number.data.strip(),
        invoice_date=form.invoice_date.data,
        amount=amount,
        file_path=path,
        uploaded_by=current_user.id,
        status='submitted',
    )
    db.session.add(invoice)
    try:
        db.session.commit()
        flash('Invoice uploaded and submitted to the laboratory.', 'success')
        return redirect(url_for('supplier_portal.dashboard') + '#invoices')
    except SQLAlchemyError:
        db.session.rollback()
        StorageService.delete_file('supplier_invoices', path)
        current_app.logger.exception('Failed to save supplier invoice metadata')
        flash('Could not submit the invoice. Please try again.', 'danger')
        return _render_dashboard(supplier, invoice_form=form)


@supplier_portal_bp.route('/invoices/<uuid:invoice_id>/download')
@login_required
def download_invoice(invoice_id):
    supplier = _supplier_for_current_user()
    invoice = (
        SupplierInvoice.for_org(supplier.organization_id)
        .filter_by(id=invoice_id, supplier_id=supplier.id)
        .first_or_404()
    )
    file_bytes = StorageService.download_file('supplier_invoices', invoice.file_path)
    if file_bytes is None:
        abort(404)
    filename = secure_filename(f'{invoice.invoice_number}.pdf') or 'supplier-invoice.pdf'
    return send_file(
        BytesIO(file_bytes),
        mimetype='application/pdf',
        as_attachment=True,
        download_name=filename,
    )
