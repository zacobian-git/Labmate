"""Platform admin: vendor verification queue, vendor billing, categories."""
from __future__ import annotations

from datetime import date
from io import BytesIO

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, send_file, url_for
from sqlalchemy import func

from app.auth import current_user, login_required
from app.extensions import db
from app.models import (LabVendorLink, VendorAccount, VendorCategory, VendorDocument, VendorEvent, VendorPayment,
                        VendorSubscription)
from app.superadmin.decorators import super_admin_required
from app.services.storage import StorageService
from app.vendor import mail, services
from app.vendor import validation as v

vendor_admin_bp = Blueprint('vendor_admin', __name__, url_prefix='/superadmin')

STATUS_FILTERS = ('pending', 'verified', 'rejected', 'suspended', 'all')


def _vendor_or_404(vendor_id) -> VendorAccount:
    vendor = db.session.get(VendorAccount, vendor_id)
    if vendor is None:
        abort(404)
    return vendor


def _event(vendor, action, old=None, new=None, reason=None):
    db.session.add(VendorEvent(vendor_id=vendor.id, actor_id=current_user.id, actor_kind='admin', action=action,
                               old_status=old, new_status=new, reason=reason))


def _notify(vendor, status, reason=None):
    try:
        mail.send_vendor_status(vendor, status, reason)
    except Exception:
        current_app.logger.exception('Vendor status email failed')


@vendor_admin_bp.route('/vendors')
@login_required
@super_admin_required
def vendors():
    status = request.args.get('status', 'pending')
    if status not in STATUS_FILTERS:
        status = 'pending'
    q = VendorAccount.query.filter(VendorAccount.deleted_at.is_(None))
    if status != 'all':
        q = q.filter(VendorAccount.status == status)
    if status == 'pending':
        # Submitted ones first (oldest first), then accounts still filling in details.
        q = q.order_by(VendorAccount.submitted_at.is_(None), VendorAccount.submitted_at, VendorAccount.created_at)
    else:
        q = q.order_by(VendorAccount.created_at.desc())
    term = (request.args.get('q') or '').strip()
    if term:
        like = f'%{term[:80]}%'
        q = q.filter(VendorAccount.business_name.ilike(like) | VendorAccount.id_number.ilike(like)
                     | VendorAccount.email.ilike(like))
    counts = dict(db.session.query(VendorAccount.status, func.count(VendorAccount.id))
                  .filter(VendorAccount.deleted_at.is_(None)).group_by(VendorAccount.status).all())
    return render_template('vendor_admin/list.html', vendors=q.limit(500).all(), status=status, counts=counts,
                           q=term, states=v.GST_STATES)


@vendor_admin_bp.route('/vendors/<uuid:vendor_id>')
@login_required
@super_admin_required
def vendor_detail(vendor_id):
    vendor = _vendor_or_404(vendor_id)
    events = (VendorEvent.query.filter_by(vendor_id=vendor.id).order_by(VendorEvent.created_at.desc())
              .limit(100).all())
    links = LabVendorLink.query.filter_by(vendor_id=vendor.id).order_by(LabVendorLink.requested_at.desc()).all()
    return render_template('vendor_admin/detail.html', v=vendor, events=events, links=links,
                           entitlement=services.entitlement(vendor), states=v.GST_STATES,
                           id_labels=v.ID_TYPE_LABELS, doc_labels=v.DOCUMENT_KINDS,
                           flag_labels={'pan_reuse': 'PAN used by another account',
                                        'state_mismatch': 'GSTIN state differs from address',
                                        'individual_pan': 'Individual PAN (sole proprietor)',
                                        'legacy': 'Migrated from the invitation portal'})


@vendor_admin_bp.route('/vendors/<uuid:vendor_id>/documents/<uuid:doc_id>')
@login_required
@super_admin_required
def vendor_document(vendor_id, doc_id):
    doc = VendorDocument.query.filter_by(id=doc_id, vendor_id=vendor_id).first_or_404()
    data = StorageService.download_file('vendor_documents', doc.file_path)
    if data is None:
        abort(404)
    return send_file(BytesIO(data), mimetype=doc.content_type or 'application/octet-stream',
                     download_name=doc.original_name or 'document', as_attachment=False)


def _transition(vendor_id, allowed_from, new_status, action, *, reason_required=False, notify=None):
    vendor = _vendor_or_404(vendor_id)
    reason = (request.form.get('reason') or '').strip()[:1000] or None
    if vendor.status not in allowed_from:
        flash(f'This vendor is {vendor.status}; that action is not available.', 'warning')
        return redirect(url_for('vendor_admin.vendor_detail', vendor_id=vendor.id))
    if reason_required and not reason:
        flash('Give a reason; the vendor will see it.', 'danger')
        return redirect(url_for('vendor_admin.vendor_detail', vendor_id=vendor.id))
    old = vendor.status
    vendor.status = new_status
    vendor.status_reason = reason if new_status in ('rejected', 'suspended') else None
    if new_status == 'verified':
        vendor.verified_at = vendor.verified_at or services.utcnow()
        vendor.verified_by = current_user.id
        vendor.verification_due_at = None
        for doc in vendor.documents:
            doc.review_state = 'accepted'
    if new_status == 'suspended':
        services.close_vendor_relationships(vendor, 'The supplier is not available right now.')
        for user in vendor.users:
            user.session_version = (user.session_version or 1) + 1
    _event(vendor, action, old, new_status, reason)
    db.session.commit()
    _notify(vendor, notify or new_status, reason)
    flash(f'{vendor.business_name}: {old} → {new_status}.', 'success')
    return redirect(url_for('vendor_admin.vendor_detail', vendor_id=vendor.id))


@vendor_admin_bp.route('/vendors/<uuid:vendor_id>/approve', methods=['POST'])
@login_required
@super_admin_required
def approve(vendor_id):
    vendor = _vendor_or_404(vendor_id)
    if not vendor.id_number:
        flash('This vendor has not submitted a business ID yet.', 'warning')
        return redirect(url_for('vendor_admin.vendor_detail', vendor_id=vendor.id))
    if services.id_taken(vendor.id_type, vendor.id_number, exclude_id=vendor.id) and \
            VendorAccount.query.filter(VendorAccount.id != vendor.id, VendorAccount.status == 'verified',
                                       VendorAccount.id_number == vendor.id_number).first():
        flash('Another verified account already uses this business ID.', 'danger')
        return redirect(url_for('vendor_admin.vendor_detail', vendor_id=vendor.id))
    return _transition(vendor_id, ('pending', 'rejected'), 'verified', 'approved')


@vendor_admin_bp.route('/vendors/<uuid:vendor_id>/reject', methods=['POST'])
@login_required
@super_admin_required
def reject(vendor_id):
    return _transition(vendor_id, ('pending',), 'rejected', 'rejected', reason_required=True)


@vendor_admin_bp.route('/vendors/<uuid:vendor_id>/suspend', methods=['POST'])
@login_required
@super_admin_required
def suspend(vendor_id):
    return _transition(vendor_id, ('pending', 'verified'), 'suspended', 'suspended', reason_required=True)


@vendor_admin_bp.route('/vendors/<uuid:vendor_id>/reinstate', methods=['POST'])
@login_required
@super_admin_required
def reinstate(vendor_id):
    vendor = _vendor_or_404(vendor_id)
    target = 'verified' if vendor.verified_at else 'pending'
    return _transition(vendor_id, ('suspended',), target, 'reinstated', notify='reinstated')


@vendor_admin_bp.route('/vendor-billing')
@login_required
@super_admin_required
def vendor_billing():
    subs = VendorSubscription.query.order_by(VendorSubscription.created_at.desc()).limit(300).all()
    failed = (VendorPayment.query.filter(VendorPayment.status == 'failed')
              .order_by(VendorPayment.created_at.desc()).limit(100).all())
    captured = VendorPayment.query.filter(VendorPayment.status.in_(('captured', 'partially_refunded'))).all()
    by_month = {}
    for pay in captured:
        when = pay.paid_at or pay.created_at
        if when is None:
            continue
        key = when.strftime('%Y-%m')
        by_month[key] = by_month.get(key, 0) + float(pay.amount) - float(pay.amount_refunded or 0)
    today = date.today()
    active = sum(1 for s in subs if s.paid_through and s.paid_through >= today)
    return render_template('vendor_admin/billing.html', subs=subs, failed=failed, active=active,
                           revenue=sorted(by_month.items(), reverse=True)[:12])


@vendor_admin_bp.route('/vendor-categories', methods=['GET', 'POST'])
@login_required
@super_admin_required
def vendor_categories():
    if request.method == 'POST':
        action = request.form.get('action')
        if action == 'add':
            name = (request.form.get('name') or '').strip()[:80]
            slug = v.slugify(name)
            if not name:
                flash('Enter a category name.', 'danger')
            elif VendorCategory.query.filter_by(slug=slug).first():
                flash('That category already exists.', 'warning')
            else:
                db.session.add(VendorCategory(slug=slug, name=name))
                db.session.commit()
                flash(f'Added {name}.', 'success')
        elif action == 'rename':
            cat = VendorCategory.query.filter_by(slug=request.form.get('slug')).first_or_404()
            name = (request.form.get('name') or '').strip()[:80]
            if name:
                cat.name = name
                db.session.commit()
                flash('Category renamed.', 'success')
        elif action == 'delete':
            cat = VendorCategory.query.filter_by(slug=request.form.get('slug')).first_or_404()
            in_use = VendorAccount.query.filter(VendorAccount.categories.any(VendorCategory.id == cat.id)).count()
            if in_use:
                flash(f'{cat.name} is used by {in_use} vendor(s); rename it instead.', 'warning')
            else:
                db.session.delete(cat)
                db.session.commit()
                flash('Category deleted.', 'success')
        return redirect(url_for('vendor_admin.vendor_categories'))
    cats = VendorCategory.query.order_by(VendorCategory.name).all()
    usage = {c.id: VendorAccount.query.filter(VendorAccount.categories.any(VendorCategory.id == c.id)).count()
             for c in cats}
    return render_template('vendor_admin/categories.html', categories=cats, usage=usage)
