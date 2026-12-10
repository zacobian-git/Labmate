"""Vendor portal: registration, verification, lab requests, orders, invoices, subscription.

Every route here runs under /vendor with its own cookie (see app.vendor.session),
so a lab session and a vendor session never mix. A vendor only ever sees data
reached through an *accepted* lab link (services.scoped_supplier_ids).
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from io import BytesIO

from flask import (Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template, request,
                   send_file, session, url_for)
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from werkzeug.datastructures import FileStorage
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

from app.billing import razorpay_service
from app.billing.service import BillingError
from app.extensions import db
from app.models import (LabVendorLink, PurchaseRecord, Supplier, SupplierDeliveryUpdate, SupplierInvoice,
                        SystemSettings, VendorAccount, VendorCategory, VendorDocument, VendorEvent,
                        VendorPayment, VendorSubscription, VendorUser)
from app.services import delivery
from app.services.storage import StorageService
from app.vendor import billing as vbilling
from app.vendor import forms as F
from app.vendor import mail, services, throttle
from app.vendor import validation as v
from app.vendor.auth import (end_all_sessions, login_vendor, logout_vendor, make_token, read_token,
                             vendor_login_required)

vendor_bp = Blueprint('vendor', __name__, url_prefix='/vendor')

VERIFY_MAX_AGE = 24 * 3600
RESET_MAX_AGE = 3600
DUMMY_HASH = generate_password_hash('labcore-vendor-timing-guard')


# ── Helpers ───────────────────────────────────────────────────────────────────

def _wants_json() -> bool:
    return (request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
            or request.accept_mimetypes.best == 'application/json')


def _too_many():
    msg = 'Too many attempts. Please wait a while and try again.'
    if _wants_json():
        return jsonify(error=msg), 429
    flash(msg, 'danger')
    return None


def _safe_next(target: str | None) -> str | None:
    if target and target.startswith('/vendor') and not target.startswith('//') and '\\' not in target:
        return target
    return None


def log_event(vendor, action, *, actor=None, actor_kind='vendor', old=None, new=None, reason=None):
    db.session.add(VendorEvent(vendor_id=vendor.id, actor_id=getattr(actor, 'id', None), actor_kind=actor_kind,
                               action=action, old_status=old, new_status=new, reason=reason))


def _category_choices():
    return [(c.slug, c.name) for c in VendorCategory.query.order_by(VendorCategory.name).all()]


def _set_categories(vendor, slugs):
    vendor.categories = VendorCategory.query.filter(VendorCategory.slug.in_(list(slugs or []))).all()


def _uuid(value):
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def _editable_identity(vendor) -> bool:
    return vendor.status in ('pending', 'rejected')


def _onboarding_steps(vendor, user):
    ent = services.entitlement(vendor)
    docs_needed = v.DOCUMENT_FOR_ID.get(vendor.id_type or '')
    has_doc = any(d.kind == docs_needed for d in vendor.documents) if docs_needed else bool(vendor.documents)
    return [
        {'key': 'email', 'label': 'Verify your email', 'done': bool(user.email_verified_at)},
        {'key': 'identity', 'label': 'Add your business ID and documents',
         'done': bool(vendor.id_number and has_doc and vendor.submitted_at)},
        {'key': 'review', 'label': 'Verification by LABCORE', 'done': vendor.status == 'verified'},
        {'key': 'subscribe', 'label': 'Subscribe (₹100/month) to be listed', 'done': ent.entitled},
    ]


WIZARD = (
    ('account', 'Account', 'fa-user'),
    ('email', 'Verify email', 'fa-envelope'),
    ('details', 'Business details', 'fa-building'),
    ('documents', 'Documents', 'fa-file-arrow-up'),
    ('review', 'Review', 'fa-magnifying-glass'),
    ('live', 'Go live', 'fa-store'),
)


IST = timezone(timedelta(hours=5, minutes=30))   # dashboard greeting and dates


def wizard_steps(vendor=None, user=None, *, at=None):
    """Registration progress for the stepper: [{key, label, icon, state, url}], state done|current|error|todo.

    Without a signed-in vendor, ``at`` says where the visitor is ('account' or 'email').
    """
    done = set()
    error = None
    links = {}
    if vendor is None:
        if at == 'email':
            done.add('account')
    else:
        done.add('account')
        if user is not None and user.email_verified_at:
            done.add('email')
        if vendor.id_number and vendor.state_code and vendor.categories:
            done.add('details')
        needed = v.DOCUMENT_FOR_ID.get(vendor.id_type or '')
        if vendor.documents and (not needed or any(d.kind == needed for d in vendor.documents)):
            done.add('documents')
        if vendor.status == 'verified':
            done.update(('details', 'documents', 'review'))
            if services.entitlement(vendor).entitled:
                done.add('live')
        elif vendor.status == 'rejected':
            error = 'review'
        links = {'email': url_for('vendor.onboarding'), 'details': url_for('vendor.identity'),
                 'documents': url_for('vendor.identity') + '#documents', 'review': url_for('vendor.onboarding'),
                 'live': url_for('vendor.subscription')}
    current = next((key for key, _, _ in WIZARD if key not in done and key != error), None)
    if error:
        current = 'details' if 'details' not in done else error
    steps = []
    for key, label, icon in WIZARD:
        if key == error:
            state = 'error'
        elif key in done:
            state = 'done'
        elif key == current:
            state = 'current'
        else:
            state = 'todo'
        if key == 'review' and state == 'current' and vendor is not None and vendor.submitted_at:
            label = 'Under review'
        steps.append({'key': key, 'label': label, 'icon': icon, 'state': state, 'url': links.get(key)})
    return steps


@vendor_bp.app_template_filter('vendor_state')
def _state_name(code):
    return v.GST_STATES.get(code or '', code or '')


@vendor_bp.context_processor
def _inject():
    vendor = g.get('vendor')
    pending = 0
    if vendor is not None:
        pending = LabVendorLink.query.filter_by(vendor_id=vendor.id, status='requested').count()
    def supplier_price():
        plan = vbilling.vendor_plan()
        return plan.price if plan else Decimal('100')

    return {'vendor': vendor, 'vendor_user': g.get('vendor_user'), 'pending_requests': pending,
            'supplier_price': supplier_price,
            'wizard_steps': lambda at=None: wizard_steps(vendor, g.get('vendor_user'), at=at),
            'id_type_labels': v.ID_TYPE_LABELS, 'document_kinds': v.DOCUMENT_KINDS}


# ── Public pages ──────────────────────────────────────────────────────────────

@vendor_bp.route('/')
def landing():
    plan = vbilling.vendor_plan()
    return render_template('vendor/landing.html', price=plan.price if plan else Decimal('100'))


@vendor_bp.route('/register', methods=['GET', 'POST'])
def register():
    if g.get('vendor_user'):
        return redirect(url_for('vendor.dashboard'))
    from app.services.platform_settings import registrations_open
    if not registrations_open('vendors'):
        flash('New supplier sign-ups are paused at the moment. Please try again later.', 'warning')
        return redirect(url_for('vendor.login'))
    form = F.RegisterForm()
    if request.method == 'POST' and not throttle.allow('register', throttle.client_ip()):
        _too_many()
        return render_template('vendor/register.html', form=form), 429
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        existing = VendorUser.query.filter(db.func.lower(VendorUser.email) == email).first()
        if existing:
            # Same outcome in the browser either way, so the form cannot reveal who is registered.
            try:
                mail.send_vendor_already_registered(email)
            except Exception:
                current_app.logger.exception('Vendor already-registered email failed')
            return render_template('vendor/check_email.html', email=email)
        now = services.utcnow()
        phone = v.normalise_mobile(form.phone.data)
        vendor = VendorAccount(id=uuid.uuid4(), business_name=form.business_name.data,
                               slug=services.unique_slug(form.business_name.data),
                               contact_person=form.contact_person.data, email=email, phone=phone,
                               status='pending', terms_version=F.TERMS_VERSION, terms_accepted_at=now)
        user = VendorUser(id=uuid.uuid4(), vendor_id=vendor.id, email=email, full_name=form.contact_person.data,
                          password_hash=generate_password_hash(form.password.data), is_owner=True)
        db.session.add_all([vendor, user])
        log_event(vendor, 'registered', actor=user, new='pending')
        try:
            db.session.commit()
        except IntegrityError:                  # a parallel registration with the same email won
            db.session.rollback()
            return render_template('vendor/check_email.html', email=email)
        try:
            mail.send_vendor_verification(user, make_token('verify', user))
        except Exception:
            current_app.logger.exception('Vendor verification email failed')
        return render_template('vendor/check_email.html', email=email)
    return render_template('vendor/register.html', form=form)


@vendor_bp.route('/verify/<token>')
def verify_email(token):
    user = read_token('verify', token, VERIFY_MAX_AGE)
    if user is None:
        return render_template('vendor/verify_result.html', ok=False), 400
    user.email_verified_at = services.utcnow()
    log_event(user.vendor, 'email_verified', actor=user)
    db.session.commit()
    flash('Email verified. You can continue setting up your account.', 'success')
    if g.get('vendor_user') and g.vendor_user.id == user.id:
        return redirect(url_for('vendor.onboarding'))
    return redirect(url_for('vendor.login'))


@vendor_bp.route('/verify/resend', methods=['POST'])
@vendor_login_required
def resend_verification():
    user = g.vendor_user
    if user.email_verified_at:
        flash('Your email is already verified.', 'info')
    elif not throttle.allow('forgot', 'verify', user.email):
        _too_many()
    else:
        mail.send_vendor_verification(user, make_token('verify', user))
        flash(f'We sent a new verification link to {user.email}.', 'success')
    return redirect(url_for('vendor.onboarding'))


@vendor_bp.route('/login', methods=['GET', 'POST'])
def login():
    if g.get('vendor_user'):
        return redirect(url_for('vendor.dashboard'))
    form = F.LoginForm()
    if request.method == 'GET':
        form.next.data = _safe_next(request.args.get('next'))
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        if not throttle.allow('login', throttle.client_ip(), email):
            _too_many()
            return render_template('vendor/login.html', form=form), 429
        user = VendorUser.query.filter(db.func.lower(VendorUser.email) == email).first()
        ok = check_password_hash(user.password_hash if user else DUMMY_HASH, form.password.data)
        vendor = user.vendor if user else None
        if not ok or not user or not user.is_active or not vendor or vendor.deleted_at:
            flash('Email or password is incorrect.', 'danger')
            return render_template('vendor/login.html', form=form), 401
        if vendor.status == 'suspended':
            flash('This supplier account is suspended. Contact support for help.', 'danger')
            return render_template('vendor/login.html', form=form), 403
        login_vendor(user)
        db.session.commit()
        target = _safe_next(form.next.data)
        if target:
            return redirect(target)
        return redirect(url_for('vendor.dashboard' if vendor.status == 'verified' else 'vendor.onboarding'))
    return render_template('vendor/login.html', form=form)


@vendor_bp.route('/logout', methods=['GET', 'POST'])
def logout():
    logout_vendor()
    flash('You have signed out of the supplier portal.', 'info')
    return redirect(url_for('vendor.login'))


@vendor_bp.route('/forgot', methods=['GET', 'POST'])
def forgot_password():
    form = F.ForgotForm()
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        if throttle.allow('forgot', throttle.client_ip()) and throttle.allow('forgot', email):
            user = VendorUser.query.filter(db.func.lower(VendorUser.email) == email).first()
            if user and user.is_active and user.vendor and not user.vendor.deleted_at:
                try:
                    mail.send_vendor_reset(user, make_token('reset', user))
                except Exception:
                    current_app.logger.exception('Vendor reset email failed')
        flash('If that email has a supplier account, a reset link is on its way.', 'info')
        return redirect(url_for('vendor.login'))
    return render_template('vendor/forgot.html', form=form)


@vendor_bp.route('/reset/<token>', methods=['GET', 'POST'])
def reset_password(token):
    user = read_token('reset', token, RESET_MAX_AGE)
    if user is None:
        flash('This reset link is invalid, expired or already used. Ask for a new one.', 'danger')
        return redirect(url_for('vendor.forgot_password'))
    form = F.ResetForm()
    if form.validate_on_submit():
        user.password_hash = generate_password_hash(form.password.data)
        user.email_verified_at = user.email_verified_at or services.utcnow()   # they proved the inbox
        end_all_sessions(user)
        log_event(user.vendor, 'password_reset', actor=user)
        db.session.commit()
        flash('Password changed. Sign in with your new password.', 'success')
        return redirect(url_for('vendor.login'))
    return render_template('vendor/reset.html', form=form)


# ── Onboarding: identity and documents ───────────────────────────────────────

@vendor_bp.route('/onboarding')
@vendor_login_required
def onboarding():
    vendor = g.vendor
    return render_template('vendor/onboarding.html', steps=_onboarding_steps(vendor, g.vendor_user),
                           entitlement=services.entitlement(vendor))


@vendor_bp.route('/onboarding/identity', methods=['GET', 'POST'])
@vendor_login_required
def identity():
    vendor, user = g.vendor, g.vendor_user
    form = F.IdentityForm(obj=vendor if request.method == 'GET' else None)
    form.categories.choices = _category_choices()
    if request.method == 'GET':
        form.categories.data = [c.slug for c in vendor.categories]
        form.office_elsewhere.data = 'state_mismatch' in vendor.flags
    editable = _editable_identity(vendor)
    if request.method == 'POST':
        if not user.email_verified_at:
            flash('Verify your email address first.', 'warning')
            return redirect(url_for('vendor.onboarding'))
        if not editable:
            flash('Your business details are locked after verification. Contact support to change them.', 'warning')
            return redirect(url_for('vendor.identity'))
        if form.validate_on_submit():
            id_type, number = form.id_type.data, v.normalise(form.id_number.data)
            if id_type == 'udyam':
                number = form.id_number.data.strip().upper()
            problem = None
            if services.id_taken(id_type, number, exclude_id=vendor.id):
                label = v.ID_TYPE_LABELS.get(id_type, 'ID')
                problem = f"This {label} is already registered. If it's yours, contact support."
                form.id_number.errors.append(problem)
            if id_type == 'gstin' and number[:2] != form.state_code.data and not form.office_elsewhere.data:
                problem = 'The GSTIN state does not match the address state.'
                form.state_code.errors.append(
                    f'Your GSTIN is registered in {v.GST_STATES.get(number[:2], number[:2])}. Choose that state, '
                    'or tick the box below if this address is in another state.')
            if problem is None:
                old_status = vendor.status
                vendor.id_type, vendor.id_number = id_type, number
                vendor.gstin = number if id_type == 'gstin' else None
                vendor.pan = v.pan_from(id_type, number)
                vendor.legal_name = form.legal_name.data
                vendor.address_line, vendor.city = form.address_line.data, form.city.data
                vendor.state_code, vendor.pincode = form.state_code.data, form.pincode.data
                _set_categories(vendor, form.categories.data)
                flags = [f for f in vendor.flags if f not in ('state_mismatch', 'pan_reuse', 'individual_pan')]
                vendor.review_flags = ','.join(flags) or None
                if id_type == 'gstin' and number[:2] != form.state_code.data:
                    vendor.add_flag('state_mismatch')
                if services.pan_reused(vendor.pan, exclude_id=vendor.id):
                    vendor.add_flag('pan_reuse')
                if vendor.pan and len(vendor.pan) == 10 and vendor.pan[3] == 'P':
                    vendor.add_flag('individual_pan')
                if old_status == 'rejected':
                    vendor.submitted_at = None          # needs a fresh submission
                log_event(vendor, 'identity_saved', actor=user)
                try:
                    db.session.commit()
                except IntegrityError:
                    db.session.rollback()
                    form.id_number.errors.append('This ID is already registered. If it is yours, contact support.')
                else:
                    flash('Business details saved. Upload the matching document, then submit for review.', 'success')
                    return redirect(url_for('vendor.identity') + '#documents')
    return render_template('vendor/identity.html', form=form, doc_form=F.DocumentForm(), editable=editable,
                           required_doc=v.DOCUMENT_FOR_ID.get(vendor.id_type or form.id_type.data or 'gstin'),
                           max_docs=v.MAX_DOCUMENTS)


@vendor_bp.route('/onboarding/submit', methods=['POST'])
@vendor_login_required
def submit_for_review():
    vendor, user = g.vendor, g.vendor_user
    if not _editable_identity(vendor):
        flash('Your account has already been reviewed.', 'info')
        return redirect(url_for('vendor.onboarding'))
    if not user.email_verified_at:
        flash('Verify your email address first.', 'warning')
        return redirect(url_for('vendor.onboarding'))
    needed = v.DOCUMENT_FOR_ID.get(vendor.id_type or '')
    if not vendor.id_number or not vendor.state_code or not vendor.categories:
        flash('Complete your business details first.', 'warning')
        return redirect(url_for('vendor.identity'))
    if needed and not any(d.kind == needed for d in vendor.documents) or not vendor.documents:
        flash(f'Upload your {v.DOCUMENT_KINDS.get(needed, "document").lower()} before submitting.', 'warning')
        return redirect(url_for('vendor.identity') + '#documents')
    old = vendor.status
    vendor.status = 'pending'
    vendor.status_reason = None
    vendor.submitted_at = services.utcnow()
    log_event(vendor, 'submitted', actor=user, old=old, new='pending')
    db.session.commit()
    flash('Submitted for review. We usually respond within 2 working days.', 'success')
    return redirect(url_for('vendor.onboarding'))


def _document_response(ok: bool, message: str, status: int = 200, **extra):
    if _wants_json():
        body = {'error': message} if not ok else {'message': message, **extra}
        return jsonify(body), status
    flash(message, 'success' if ok else 'danger')
    return redirect(url_for('vendor.identity') + '#documents')


@vendor_bp.route('/documents', methods=['POST'])
@vendor_login_required
def upload_document():
    vendor = g.vendor
    if not _editable_identity(vendor):
        return _document_response(False, 'Documents are locked after verification.', 403)
    if not throttle.allow('upload', str(vendor.id)):
        return _document_response(False, 'Too many uploads. Try again later.', 429)
    kind = request.form.get('kind', '')
    upload = request.files.get('file')
    if kind not in v.DOCUMENT_KINDS:
        return _document_response(False, 'Choose the type of document.', 400)
    if not upload or not upload.filename:
        return _document_response(False, 'Choose a file to upload.', 400)
    if len(vendor.documents) >= v.MAX_DOCUMENTS:
        return _document_response(False, f'You can upload at most {v.MAX_DOCUMENTS} documents. Remove one first.', 400)
    data = upload.stream.read(v.MAX_DOCUMENT_BYTES + 1)
    if not data:
        return _document_response(False, 'The file is empty.', 400)
    if len(data) > v.MAX_DOCUMENT_BYTES:
        return _document_response(False, f'Files can be at most {v.MAX_UPLOAD_LABEL}.', 400)
    sniffed = v.sniff_upload(data)
    if not sniffed:
        return _document_response(False, 'Upload a PDF, JPG or PNG file.', 400)
    ext, ctype = sniffed
    data = v.strip_image_metadata(data, ext)
    if len(data) > v.MAX_DOCUMENT_BYTES:          # re-encoding an image can make it larger
        return _document_response(False, f'Files can be at most {v.MAX_UPLOAD_LABEL}. Try a smaller scan.', 400)
    digest = v.sha256(data)
    if any(d.sha256 == digest for d in vendor.documents):
        return _document_response(False, 'You already uploaded this file.', 409)
    path = StorageService.upload_file(FileStorage(BytesIO(data), filename=f'document.{ext}', content_type=ctype),
                                      'vendor_documents', str(vendor.id))
    if not path:
        return _document_response(False, 'Upload failed. Please try again.', 502)
    doc = VendorDocument(vendor_id=vendor.id, kind=kind, original_name=secure_filename(upload.filename)[:200] or None,
                         file_path=path, sha256=digest, size_bytes=len(data), content_type=ctype)
    db.session.add(doc)
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        StorageService.delete_file('vendor_documents', path)
        return _document_response(False, 'Upload failed. Please try again.', 500)
    return _document_response(True, f'{v.DOCUMENT_KINDS[kind]} uploaded.', 201, id=str(doc.id),
                              name=doc.original_name, kind=kind)


@vendor_bp.route('/documents/<uuid:doc_id>', methods=['DELETE'])
@vendor_bp.route('/documents/<uuid:doc_id>/delete', methods=['POST'])
@vendor_login_required
def delete_document(doc_id):
    vendor = g.vendor
    doc = VendorDocument.query.filter_by(id=doc_id, vendor_id=vendor.id).first()
    if doc is None:
        return _document_response(False, 'Document not found.', 404)
    if not _editable_identity(vendor) or (vendor.submitted_at and vendor.status == 'pending'):
        return _document_response(False, 'Documents cannot be removed while under review or after verification.', 403)
    path = doc.file_path
    db.session.delete(doc)
    db.session.commit()
    StorageService.delete_file('vendor_documents', path)
    return _document_response(True, 'Document removed.')


@vendor_bp.route('/documents/<uuid:doc_id>')
@vendor_login_required
def view_document(doc_id):
    doc = VendorDocument.query.filter_by(id=doc_id, vendor_id=g.vendor.id).first_or_404()
    data = StorageService.download_file('vendor_documents', doc.file_path)
    if data is None:
        abort(404)
    return send_file(BytesIO(data), mimetype=doc.content_type or 'application/octet-stream',
                     download_name=doc.original_name or 'document', as_attachment=False)


# ── Dashboard and lab requests ────────────────────────────────────────────────

@vendor_bp.route('/dashboard')
@vendor_login_required
def dashboard():
    vendor = g.vendor
    orders_q = services.vendor_orders(vendor.id)
    open_orders = orders_q.filter(PurchaseRecord.status.notin_(('received', 'cancelled'))).all()
    since = services.utcnow() - timedelta(days=3)
    stale = []
    for po in open_orders:
        last = max((services.aware(u.created_at) for u in po.delivery_updates if u.created_at), default=None)
        if last is None or last < since:
            stale.append(po)
    requests_open = (LabVendorLink.query.filter_by(vendor_id=vendor.id, status='requested')
                     .order_by(LabVendorLink.requested_at).all())
    invoices_open = SupplierInvoice.query.filter(SupplierInvoice.supplier_id.in_(
        services.scoped_supplier_ids(vendor.id)), SupplierInvoice.status == 'submitted').count()
    recent = orders_q.order_by(PurchaseRecord.created_at.desc()).limit(6).all()
    delayed = [po for po in open_orders if po.delivery_summary and po.delivery_summary.status == 'delayed']
    return render_template('vendor/dashboard.html', entitlement=services.entitlement(vendor),
                           steps=_onboarding_steps(vendor, g.vendor_user),
                           metrics={'requests': len(requests_open), 'labs': len(services.linked_labs(vendor.id)),
                                    'orders': len(open_orders), 'invoices': invoices_open},
                           overview=services.dashboard_overview(vendor, open_orders),
                           requests_open=requests_open[:5], stale_orders=stale[:5], delayed_orders=delayed[:5],
                           recent_orders=recent, now=services.utcnow().astimezone(IST))


@vendor_bp.route('/requests', endpoint='requests')
@vendor_login_required
def requests_page():
    vendor = g.vendor
    services.expire_stale_requests()
    db.session.commit()
    pending = (LabVendorLink.query.filter_by(vendor_id=vendor.id, status='requested')
               .order_by(LabVendorLink.requested_at).all())
    history = (LabVendorLink.query.filter(LabVendorLink.vendor_id == vendor.id,
                                          LabVendorLink.status != 'requested')
               .order_by(LabVendorLink.requested_at.desc()).limit(100).all())
    can_accept, why = services.can_accept_requests(vendor)
    return render_template('vendor/requests.html', pending=pending, history=history, can_accept=can_accept,
                           accept_block_reason=why, decline_form=F.DeclineForm())


def _respond(link_id, accept: bool):
    vendor, user = g.vendor, g.vendor_user
    if not throttle.allow('respond', str(vendor.id)):
        return jsonify(error='Too many actions. Try again later.'), 429
    try:
        if accept:
            link = services.accept_link(link_id, vendor, user)
        else:
            reason = (request.get_json(silent=True) or {}).get('reason') if request.is_json else request.form.get('reason')
            link = services.decline_link(link_id, vendor, user, reason)
        log_event(vendor, 'request_accepted' if accept else 'request_declined', actor=user,
                  reason=link.organization.name if link.organization else None)
        db.session.commit()
    except services.LinkError as exc:
        db.session.commit()                 # keeps an 'expired' status change
        if not _wants_json():
            flash(exc.message, 'danger')
            return redirect(url_for('vendor.requests'))
        return jsonify(exc.as_json()), exc.status
    except IntegrityError:
        db.session.rollback()
        msg = 'This lab is already linked to your account.'
        if not _wants_json():
            flash(msg, 'warning')
            return redirect(url_for('vendor.requests'))
        return jsonify(error=msg), 409
    try:
        mail.send_link_response(link, accept)
    except Exception:
        current_app.logger.exception('Link response email failed')
    org = link.organization
    if not _wants_json():
        flash(f'You are now linked with {org.name}.' if accept else 'Request declined.', 'success')
        return redirect(url_for('vendor.requests'))
    body = {'status': link.status, 'lab': {'name': org.name if org else ''}}
    if accept:
        body['linked_at'] = services.aware(link.responded_at).isoformat()
    return jsonify(body), 200


@vendor_bp.route('/requests/<link_id>/accept', methods=['POST'])
@vendor_login_required
def accept_request(link_id):
    return _respond(link_id, True)


@vendor_bp.route('/requests/<link_id>/decline', methods=['POST'])
@vendor_login_required
def decline_request(link_id):
    return _respond(link_id, False)


# ── Linked labs, orders, delivery updates ────────────────────────────────────

def _lab_rows(vendor_id):
    rows = []
    for link in services.linked_labs(vendor_id):
        sup = link.supplier
        orders = (PurchaseRecord.query.filter(PurchaseRecord.supplier_id == link.supplier_id,
                                              PurchaseRecord.status != 'draft')
                  .order_by(PurchaseRecord.created_at.desc()).all()) if link.supplier_id else []
        rows.append({'link': link, 'org': link.organization, 'supplier': sup,
                     'active': bool(sup and sup.is_active),
                     'open_orders': sum(1 for o in orders if o.status not in ('received', 'cancelled')),
                     'last_order': orders[0].created_at if orders else None, 'orders': orders})
    return rows


@vendor_bp.route('/labs')
@vendor_login_required
def labs():
    return render_template('vendor/labs.html', rows=_lab_rows(g.vendor.id))


@vendor_bp.route('/labs/<uuid:org_id>')
@vendor_login_required
def lab_detail(org_id):
    row = next((r for r in _lab_rows(g.vendor.id) if r['org'] and r['org'].id == org_id), None)
    if row is None:
        abort(404)
    return render_template('vendor/lab_detail.html', row=row)


@vendor_bp.route('/orders')
@vendor_login_required
def orders():
    vendor = g.vendor
    query = services.vendor_orders(vendor.id)
    lab = _uuid(request.args.get('lab'))
    status = request.args.get('status', '')
    if lab:
        query = query.filter(PurchaseRecord.organization_id == lab)
    if status == 'open':
        query = query.filter(PurchaseRecord.status.notin_(('received', 'cancelled')))
    elif status:
        query = query.filter(PurchaseRecord.status == status)
    rows = query.order_by(PurchaseRecord.created_at.desc()).limit(500).all()
    labs_list = [(r['org'].id, r['org'].name) for r in _lab_rows(vendor.id) if r['org']]
    return render_template('vendor/orders.html', orders=rows, labs=labs_list, lab=lab, status=status)


@vendor_bp.route('/orders/<po_id>')
@vendor_login_required
def order(po_id):
    po = services.vendor_order(g.vendor.id, po_id)
    if po is None:
        abort(404)
    items = delivery.line_items(po)
    return render_template('vendor/order.html', po=po, items=items, states=delivery.item_states(po, items),
                           delivery_form=F.DeliveryUpdateForm(), delivery_tone=delivery.tone,
                           can_update=po.status not in ('draft', 'cancelled', 'received'))


@vendor_bp.route('/orders/<po_id>/delivery', methods=['POST'])
@vendor_login_required
def order_delivery(po_id):
    po = services.vendor_order(g.vendor.id, po_id)
    if po is None:
        abort(404)
    if po.status in ('cancelled', 'received'):
        flash('This order is closed; delivery updates are no longer accepted.', 'warning')
        return redirect(url_for('vendor.order', po_id=po.id))
    form = F.DeliveryUpdateForm()
    if not form.validate_on_submit():
        flash('Check the delivery update fields and try again.', 'danger')
        return redirect(url_for('vendor.order', po_id=po.id))
    try:
        chosen = delivery.select_items(delivery.line_items(po), request.form.getlist('items'))
    except ValueError as exc:
        flash(str(exc), 'danger')
        return redirect(url_for('vendor.order', po_id=po.id))
    db.session.add(SupplierDeliveryUpdate(
        purchase_record_id=po.id, supplier_id=po.supplier_id, status=form.status.data,
        tracking_number=form.tracking_number.data or None, expected_date=form.expected_date.data,
        note=form.note.data or None, vendor_user_id=g.vendor_user.id, line_items=chosen,
        created_at=services.utcnow()))
    try:
        db.session.commit()
        flash('Delivery update sent to the lab.' if chosen is None else
              f'Delivery update for {len(chosen)} item{"s" if len(chosen) != 1 else ""} sent to the lab.',
              'success')
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception('Vendor delivery update failed')
        flash('Could not save the delivery update. Please try again.', 'danger')
    return redirect(url_for('vendor.order', po_id=po.id))


@vendor_bp.route('/orders/<po_id>/pdf')
@vendor_login_required
def order_pdf(po_id):
    po = services.vendor_order(g.vendor.id, po_id)
    if po is None:
        abort(404)
    from app.services.pdf import generate_enhanced_po_pdf
    settings = SystemSettings.query.filter_by(organization_id=po.organization_id).first()
    buffer = generate_enhanced_po_pdf(po, settings, return_data=True)
    name = secure_filename(f'PO_{po.po_number or po.id}.pdf') or 'purchase-order.pdf'
    return send_file(buffer, as_attachment=True, download_name=name, mimetype='application/pdf')


# ── Invoices to labs ──────────────────────────────────────────────────────────

def _invoice_form_choices(form, vendor):
    links = services.linked_labs(vendor.id)
    form.lab_supplier_id.choices = [('', 'Choose a lab')] + [
        (str(l.supplier_id), l.organization.name if l.organization else 'Lab') for l in links if l.supplier_id]
    sup_id = _uuid(form.lab_supplier_id.data)
    pos = []
    if sup_id and any(l.supplier_id == sup_id for l in links):
        pos = (services.vendor_orders(vendor.id).filter(PurchaseRecord.supplier_id == sup_id,
                                                        PurchaseRecord.status != 'cancelled')
               .order_by(PurchaseRecord.created_at.desc()).all())
    form.purchase_order_id.choices = [('', 'Not linked to a purchase order')] + [
        (str(p.id), p.po_number or str(p.id)) for p in pos]
    return links, pos


@vendor_bp.route('/invoices', methods=['GET', 'POST'])
@vendor_login_required
def invoices():
    vendor = g.vendor
    form = F.InvoiceForm()
    links, pos = _invoice_form_choices(form, vendor)
    if request.method == 'POST' and form.validate_on_submit():
        sup_id = _uuid(form.lab_supplier_id.data)
        link = next((l for l in links if l.supplier_id == sup_id), None)
        po_id = _uuid(form.purchase_order_id.data) if form.purchase_order_id.data else None
        error = None
        if link is None:
            error = 'Choose one of your linked labs.'
        elif form.purchase_order_id.data and not any(p.id == po_id for p in pos):
            error = 'Choose a purchase order from this lab.'
        try:
            amount = Decimal(str(form.amount.data))
            if not amount.is_finite() or amount <= 0:
                raise InvalidOperation
        except (InvalidOperation, ValueError):
            error = error or 'Invoice total must be greater than zero.'
        upload = form.invoice_file.data
        data = upload.stream.read(v.MAX_DOCUMENT_BYTES + 1) if upload else b''
        if not error and (not data or len(data) > v.MAX_DOCUMENT_BYTES or not data.startswith(b'%PDF-')):
            error = f'Attach the invoice as a PDF of at most {v.MAX_UPLOAD_LABEL}.'
        if error:
            flash(error, 'danger')
        else:
            path = StorageService.upload_file(
                FileStorage(BytesIO(data), filename='invoice.pdf', content_type='application/pdf'),
                'supplier_invoices', str(sup_id))
            if not path:
                flash('Invoice upload failed. Please try again later.', 'danger')
            else:
                db.session.add(SupplierInvoice(
                    organization_id=link.organization_id, supplier_id=sup_id, purchase_record_id=po_id,
                    invoice_number=form.invoice_number.data, invoice_date=form.invoice_date.data,
                    amount=amount, file_path=path, vendor_user_id=g.vendor_user.id, status='submitted'))
                try:
                    db.session.commit()
                    flash(f'Invoice sent to {link.organization.name}.', 'success')
                    return redirect(url_for('vendor.invoices'))
                except SQLAlchemyError:
                    db.session.rollback()
                    StorageService.delete_file('supplier_invoices', path)
                    flash('Could not submit the invoice. Please try again.', 'danger')
    elif request.method == 'POST':
        flash('Check the invoice details.', 'danger')
    rows = (SupplierInvoice.query.filter(SupplierInvoice.supplier_id.in_(services.scoped_supplier_ids(vendor.id)))
            .order_by(SupplierInvoice.uploaded_at.desc()).limit(200).all())
    lab_names = {l.supplier_id: (l.organization.name if l.organization else '') for l in links}
    return render_template('vendor/invoices.html', form=form, invoices=rows, lab_names=lab_names)


@vendor_bp.route('/invoices/orders')
@vendor_login_required
def invoice_orders():
    """PO choices for one linked lab (JSON for the invoice form)."""
    form = F.InvoiceForm(formdata=None)
    form.lab_supplier_id.data = request.args.get('lab_supplier_id', '')
    _invoice_form_choices(form, g.vendor)
    return jsonify(orders=[{'id': k, 'label': lbl} for k, lbl in form.purchase_order_id.choices if k])


@vendor_bp.route('/invoices/<uuid:invoice_id>/download')
@vendor_login_required
def download_invoice(invoice_id):
    inv = SupplierInvoice.query.filter(SupplierInvoice.id == invoice_id, SupplierInvoice.supplier_id.in_(
        services.scoped_supplier_ids(g.vendor.id))).first_or_404()
    data = StorageService.download_file('supplier_invoices', inv.file_path)
    if data is None:
        abort(404)
    return send_file(BytesIO(data), mimetype='application/pdf', as_attachment=True,
                     download_name=secure_filename(f'{inv.invoice_number}.pdf') or 'invoice.pdf')


# ── Public profile ────────────────────────────────────────────────────────────

@vendor_bp.route('/profile', methods=['GET', 'POST'])
@vendor_login_required
def profile():
    vendor = g.vendor
    form = F.ProfileForm(obj=vendor if request.method == 'GET' else None)
    form.categories.choices = _category_choices()
    if request.method == 'GET':
        form.categories.data = [c.slug for c in vendor.categories]
        form.service_states.data = [s for s in (vendor.service_states or '').split(',') if s]
    if form.validate_on_submit():
        logo = form.logo.data
        logo_path = None
        if logo and getattr(logo, 'filename', ''):
            data = logo.stream.read(v.MAX_DOCUMENT_BYTES + 1)
            sniffed = v.sniff_upload(data) if data else None
            if not sniffed or sniffed[0] not in ('png', 'jpg') or len(data) > v.MAX_DOCUMENT_BYTES:
                form.logo.errors.append(f'Upload a PNG or JPG logo of at most {v.MAX_UPLOAD_LABEL}.')
            elif len(data := v.strip_image_metadata(data, sniffed[0])) > v.MAX_DOCUMENT_BYTES:
                form.logo.errors.append(f'Upload a PNG or JPG logo of at most {v.MAX_UPLOAD_LABEL}.')
            else:
                logo_path = StorageService.upload_file(
                    FileStorage(BytesIO(data), filename=f'logo.{sniffed[0]}', content_type=sniffed[1]),
                    'logos', f'vendor-{vendor.id}')
                if not logo_path:
                    form.logo.errors.append('Logo upload failed. Please try again.')
        if not form.logo.errors:
            phone = v.normalise_mobile(form.phone.data) or form.phone.data
            vendor.business_name, vendor.contact_person = form.business_name.data, form.contact_person.data
            vendor.email, vendor.phone = form.email.data.lower(), phone
            vendor.website, vendor.description = form.website.data or None, form.description.data or None
            vendor.service_states = ','.join(s for s in form.service_states.data if s in v.GST_STATES) or None
            vendor.listed = bool(form.listed.data)
            _set_categories(vendor, form.categories.data)
            old_logo = vendor.logo_path if logo_path else None
            if logo_path:
                vendor.logo_path = logo_path
            synced = services.sync_linked_suppliers(vendor)
            db.session.commit()
            if old_logo:
                StorageService.delete_file('logos', old_logo)
            msg = 'Profile saved.'
            if synced:
                msg += f' Your details were updated for {synced} linked lab{"s" if synced != 1 else ""}.'
            flash(msg, 'success')
            return redirect(url_for('vendor.profile'))
    preview = services.public_profile(vendor)
    return render_template('vendor/profile.html', form=form, preview=preview,
                           listed_now=services.is_listed(vendor))


# ── Subscription and billing ──────────────────────────────────────────────────

@vendor_bp.route('/subscription')
@vendor_login_required
def subscription():
    vendor = g.vendor
    ent = services.entitlement(vendor)
    live = (VendorSubscription.query.filter(VendorSubscription.vendor_id == vendor.id,
                                            VendorSubscription.status.in_(vbilling.LIVE + ('authenticated',)))
            .order_by(VendorSubscription.created_at.desc()).first())
    plan = vbilling.vendor_plan()
    taxable, gst, total = vbilling.gst_split(plan.price if plan else 100)
    return render_template('vendor/subscription.html', entitlement=ent, live=live, plan=plan,
                           price={'taxable': taxable, 'gst': gst, 'total': total},
                           status_labels=vbilling.STATUS_LABELS, gateway_ready=razorpay_service.is_configured())


def _billing_error(exc: BillingError):
    return jsonify(error=str(exc), code=getattr(exc, 'code', 'invalid')), getattr(exc, 'status', 400)


@vendor_bp.route('/subscription/checkout', methods=['POST'])
@vendor_login_required
def subscription_checkout():
    vendor, user = g.vendor, g.vendor_user
    if not razorpay_service.is_configured():
        return jsonify(error='Online payments are not set up yet. Please try again later.'), 503
    try:
        row = vbilling.start_checkout(vendor, user)
    except BillingError as exc:
        db.session.rollback()
        return _billing_error(exc)
    except razorpay_service.GatewayError:
        db.session.rollback()
        current_app.logger.exception('Vendor checkout failed at Razorpay')
        return jsonify(error='The payment service is not responding. Please try again in a minute.'), 502
    return jsonify(key=current_app.config.get('RAZORPAY_KEY_ID'), subscription_id=row.gateway_id,
                   name='LABCORE Supplier', description='Supplier listing, ₹100/month (incl. GST)',
                   prefill={'email': user.email, 'contact': vendor.phone, 'name': user.full_name})


@vendor_bp.route('/subscription/verify', methods=['POST'])
@vendor_login_required
def subscription_verify():
    data = request.get_json(silent=True) or request.form
    try:
        notices = vbilling.confirm_checkout(g.vendor, data.get('razorpay_subscription_id', ''),
                                            data.get('razorpay_payment_id', ''), data.get('razorpay_signature', ''))
    except BillingError as exc:
        db.session.rollback()
        return _billing_error(exc)
    vbilling.send_notices(notices)
    ent = services.entitlement(g.vendor)
    return jsonify(status='active' if ent.entitled else 'processing',
                   paid_through=ent.paid_through.isoformat() if ent.paid_through else None,
                   redirect_url=url_for('vendor.subscription'))


@vendor_bp.route('/subscription/status')
@vendor_login_required
def subscription_status():
    ent = services.entitlement(g.vendor)
    return jsonify(status='active' if ent.entitled else ent.state, redirect_url=url_for('vendor.subscription'),
                   paid_through=ent.paid_through.isoformat() if ent.paid_through else None)


@vendor_bp.route('/subscription/cancel', methods=['POST'])
@vendor_login_required
def subscription_cancel():
    try:
        vbilling.cancel(g.vendor)
        log_event(g.vendor, 'subscription_cancelled', actor=g.vendor_user)
        db.session.commit()
        ent = services.entitlement(g.vendor)
        until = ent.paid_through.strftime('%d %b %Y') if ent.paid_through else None
        flash('Subscription cancelled. ' + (f'You stay listed until {until}.' if until else ''), 'success')
    except BillingError as exc:
        db.session.rollback()
        flash(str(exc), 'warning')
    except razorpay_service.GatewayError:
        db.session.rollback()
        flash('The payment service is not responding. Please try again in a minute.', 'danger')
    return redirect(url_for('vendor.subscription'))


@vendor_bp.route('/billing')
@vendor_login_required
def billing():
    rows = (VendorPayment.query.filter_by(vendor_id=g.vendor.id)
            .order_by(VendorPayment.created_at.desc()).limit(200).all())
    return render_template('vendor/billing.html', payments=rows)


@vendor_bp.route('/billing/<uuid:payment_id>/invoice.pdf')
@vendor_login_required
def billing_invoice(payment_id):
    pay = VendorPayment.query.filter_by(id=payment_id, vendor_id=g.vendor.id).first_or_404()
    if not pay.invoice_number:
        abort(404)
    from app.vendor.invoice_pdf import render_invoice
    pdf = render_invoice(pay)
    return send_file(BytesIO(pdf), mimetype='application/pdf', as_attachment=True,
                     download_name=secure_filename(pay.invoice_number.replace('/', '-')) + '.pdf')


# ── Account ───────────────────────────────────────────────────────────────────

@vendor_bp.route('/account', methods=['GET', 'POST'])
@vendor_login_required
def account():
    user = g.vendor_user
    pw_form = F.ChangePasswordForm(prefix='pw')
    del_form = F.DeleteAccountForm(prefix='del')
    action = request.form.get('action')
    if request.method == 'POST' and action == 'password' and pw_form.validate_on_submit():
        if not check_password_hash(user.password_hash, pw_form.current_password.data):
            pw_form.current_password.errors.append('Your current password is incorrect.')
        else:
            user.password_hash = generate_password_hash(pw_form.password.data)
            end_all_sessions(user)
            log_event(user.vendor, 'password_changed', actor=user)
            db.session.commit()
            login_vendor(user)                    # keep this browser signed in
            db.session.commit()
            flash('Password changed. Other devices have been signed out.', 'success')
            return redirect(url_for('vendor.account'))
    elif request.method == 'POST' and action == 'signout_all':
        end_all_sessions(user)
        db.session.commit()
        login_vendor(user)
        db.session.commit()
        flash('Signed out of all other devices.', 'success')
        return redirect(url_for('vendor.account'))
    elif request.method == 'POST' and action == 'delete' and del_form.validate_on_submit():
        if not check_password_hash(user.password_hash, del_form.password.data):
            del_form.password.errors.append('Your password is incorrect.')
        else:
            return _delete_account(user)
    return render_template('vendor/account.html', pw_form=pw_form, del_form=del_form)


def _delete_account(user):
    vendor = user.vendor
    live = VendorSubscription.query.filter(VendorSubscription.vendor_id == vendor.id,
                                           VendorSubscription.status.in_(vbilling.LIVE + ('authenticated',))).all()
    for row in live:
        try:
            razorpay_service.cancel_subscription(row.gateway_id, at_cycle_end=False)
        except Exception:
            current_app.logger.exception('Could not cancel vendor subscription %s on deletion', row.gateway_id)
            flash('We could not stop your subscription with the payment service. Please try again, '
                  'or cancel it first from the Subscription page.', 'danger')
            return redirect(url_for('vendor.account'))
        row.cancel_at_period_end = True
    now = services.utcnow()
    vendor.deleted_at = now
    vendor.listed = False
    services.close_vendor_relationships(vendor, 'The supplier closed their account.')
    for u in vendor.users:
        u.is_active = False
        u.email = f'deleted+{u.id}@invalid.labcore'
        end_all_sessions(u)
    log_event(vendor, 'account_deleted', actor=user)
    db.session.commit()
    logout_vendor()
    flash('Your supplier account was deleted. Labs keep their own records of past orders.', 'info')
    return redirect(url_for('vendor.landing'))
