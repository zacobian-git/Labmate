"""Purchasing blueprint — all queries scoped to g.org."""
import json
import os
import re
import secrets
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from io import BytesIO

from flask import (Blueprint, current_app, flash, g, jsonify,
                   redirect, render_template, request, send_file, url_for)
from sqlalchemy import func
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import selectinload
from app.auth import current_user, login_required

from app.services.org_settings import next_po_number
from app.billing.features import feature_required
from app.decorators import permission_required, roles_required
from app.extensions import db
from app.forms import (BillForm, InventoryForm, PurchaseOrderForm,
                       PurchaseOrderMetadataForm, VendorForm)
from app.models import (Bill, Category, InventoryItem, Location, Membership,
                        NewItemRequest, Profile, Project, PurchaseRecord,
                        StockTransaction, Supplier, SupplierInvoice, SystemSettings)
from app.rbac import P
from app.services import stock as stock_svc
from app.services.storage import StorageService
from app.billing.access import get_plan_quotas

purchasing_bp = Blueprint('purchasing', __name__, url_prefix='/purchasing')


def _oid():
    return g.org.id


# ── Vendors ───────────────────────────────────────────────────────────────────

@purchasing_bp.route('/vendors')
@login_required
@permission_required(P.VENDOR_VIEW)
def vendors():
    org_id = _oid()
    vendor_list = Supplier.for_org(org_id).order_by(Supplier.name).all()
    # Grouped queries instead of loading every vendor's items, orders and bills.
    item_counts = dict(db.session.query(InventoryItem.supplier_id, func.count(InventoryItem.id))
                       .filter(InventoryItem.organization_id == org_id)
                       .group_by(InventoryItem.supplier_id).all())
    po_counts = dict(db.session.query(PurchaseRecord.supplier_id, func.count(PurchaseRecord.id))
                     .filter(PurchaseRecord.organization_id == org_id)
                     .group_by(PurchaseRecord.supplier_id).all())
    total_col = func.coalesce(PurchaseRecord.total, PurchaseRecord.total_amount, 0)
    spend_rows = (db.session.query(PurchaseRecord.supplier_id, func.sum(total_col), func.max(PurchaseRecord.created_at))
                  .filter(PurchaseRecord.organization_id == org_id, PurchaseRecord.status != 'cancelled')
                  .group_by(PurchaseRecord.supplier_id).all())
    spend = {sid: Decimal(str(total or 0)) for sid, total, _ in spend_rows}
    last_order = {sid: last for sid, _, last in spend_rows}
    outstanding = {}
    for b in Bill.for_org(org_id).filter(func.coalesce(Bill.payment_status, 'pending') != 'paid').all():
        outstanding[b.supplier_id] = outstanding.get(b.supplier_id, Decimal('0')) + bill_balance(b)[1]
    return render_template('purchasing/vendors.html', vendors=vendor_list,
                           item_counts=item_counts, po_counts=po_counts, spend=spend,
                           last_order=last_order, outstanding=outstanding,
                           active_count=sum(1 for v in vendor_list if item_counts.get(v.id)))


@purchasing_bp.route('/vendors/add', methods=['GET', 'POST'])
@login_required
@permission_required(P.VENDOR_CREATE)
def add_vendor():
    form = VendorForm()
    if form.validate_on_submit():
        if Supplier.for_org(_oid()).filter(
                db.func.lower(Supplier.name) == form.name.data.strip().lower()).first():
            form.name.errors.append('A vendor with this name already exists.')
            return render_template('purchasing/add_vendor.html', form=form), 400
        db.session.add(Supplier(
            organization_id=_oid(), name=form.name.data.strip(),
            contact_person=form.contact_person.data, email=(form.email.data or '').strip().lower() or None,
            phone=form.phone.data, address=form.address.data, gst_no=form.gst_no.data))
        db.session.commit(); flash('Supplier added.', 'success')
        return redirect(url_for('purchasing.vendors'))
    return render_template('purchasing/add_vendor.html', form=form)


@purchasing_bp.route('/vendors/view/<uuid:vendor_id>')
@login_required
@permission_required(P.VENDOR_VIEW)
def view_vendor(vendor_id):
    org_id = _oid()
    vendor = Supplier.for_org(org_id).filter_by(id=vendor_id).first_or_404()
    orders = (PurchaseRecord.for_org(org_id).filter_by(supplier_id=vendor.id)
              .order_by(PurchaseRecord.created_at.desc()).all())
    bills_ = (Bill.for_org(org_id).filter_by(supplier_id=vendor.id)
              .order_by(Bill.date.desc()).all())
    for b in bills_:
        b.paid_value, b.due_value = bill_balance(b)
    live = [o for o in orders if o.status != 'cancelled']
    stats = {
        'spend': sum((Decimal(str(o.grand_total or 0)) for o in live), Decimal('0')),
        'orders': len(orders),
        'open': sum(1 for o in orders if o.status == 'submitted'),
        'outstanding': sum((b.due_value for b in bills_), Decimal('0')),
        'unpaid': sum(1 for b in bills_ if b.due_value > 0),
        # Not 'items': Jinja would resolve stats.items to dict.items().
        'inventory_count': InventoryItem.for_org(org_id).filter_by(supplier_id=vendor.id).count(),
        'last_order': live[0].created_at if live else None,
        'recent_item': None,
    }
    # Most recently ordered line item from this vendor (latest sent order that has items).
    for o in live:
        if o.status == 'draft':
            continue
        try:
            rows = json.loads(o.items_json) if o.items_json else []
        except (TypeError, ValueError):
            rows = []
        names = [str(r.get('item_name') or r.get('name')) for r in rows
                 if isinstance(r, dict) and (r.get('item_name') or r.get('name'))]
        if names:
            stats['recent_item'] = {'name': names[0], 'more': len(names) - 1, 'po': o}
            break
    invoices = sorted(vendor.invoices, key=lambda i: i.uploaded_at or datetime.min, reverse=True)
    return render_template('purchasing/view_vendor.html', vendor=vendor, orders=orders[:8],
                           bills=bills_[:8], stats=stats, invoices=invoices,
                           **_marketplace.vendor_link_context(vendor))


@purchasing_bp.route('/vendors/items/<uuid:vendor_id>')
@login_required
@permission_required(P.VENDOR_VIEW)
def view_vendor_items(vendor_id):
    vendor = Supplier.for_org(_oid()).filter_by(id=vendor_id).first_or_404()
    return render_template('purchasing/vendor_items.html', vendor=vendor,
                           items=InventoryItem.for_org(_oid()).filter_by(supplier_id=vendor_id).all())


@purchasing_bp.route('/vendors/edit/<uuid:vendor_id>', methods=['GET', 'POST'])
@login_required
@permission_required(P.VENDOR_EDIT)
def edit_vendor(vendor_id):
    vendor = Supplier.for_org(_oid()).filter_by(id=vendor_id).first_or_404()
    form   = VendorForm(obj=vendor)
    if form.validate_on_submit():
        clash = Supplier.for_org(_oid()).filter(
            db.func.lower(Supplier.name) == form.name.data.strip().lower(),
            Supplier.id != vendor.id).first()
        if clash:
            form.name.errors.append('Another vendor already has this name.')
            return render_template('purchasing/edit_vendor.html', form=form, vendor=vendor), 400
        if vendor.vendor_id:
            # Identity fields come from the vendor's own marketplace profile.
            flash('This vendor manages its own details in the marketplace; they update automatically.', 'info')
            return redirect(url_for('purchasing.view_vendor', vendor_id=vendor.id))
        vendor.name = form.name.data.strip(); vendor.contact_person = form.contact_person.data
        vendor.email = (form.email.data or '').strip().lower() or None; vendor.phone = form.phone.data
        vendor.address = form.address.data; vendor.gst_no = form.gst_no.data
        db.session.commit(); flash('Vendor updated.', 'success')
        return redirect(url_for('purchasing.view_vendor', vendor_id=vendor.id))
    return render_template('purchasing/edit_vendor.html', form=form, vendor=vendor)


@purchasing_bp.route('/vendors/delete/<uuid:vendor_id>', methods=['POST'])
@login_required
@permission_required(P.VENDOR_DELETE)
def delete_vendor(vendor_id):
    org_id = _oid()
    vendor = Supplier.for_org(org_id).filter_by(id=vendor_id).first_or_404()
    in_use = [label for label, model in (('inventory items', InventoryItem),
                                         ('purchase orders', PurchaseRecord),
                                         ('bills', Bill))
              if model.for_org(org_id).filter_by(supplier_id=vendor.id).first()]
    if in_use:
        flash(f'{vendor.name} cannot be deleted because it still has {" and ".join(in_use)}.', 'danger')
        return redirect(url_for('purchasing.view_vendor', vendor_id=vendor.id))
    try:
        db.session.delete(vendor); db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Failed to delete vendor %s', vendor_id)
        flash(f'{vendor.name} could not be deleted because other records still use it.', 'danger')
        return redirect(url_for('purchasing.view_vendor', vendor_id=vendor.id))
    flash('Supplier deleted.', 'success')
    return redirect(url_for('purchasing.vendors'))


@purchasing_bp.route('/vendors/invoices/<uuid:invoice_id>/download')
@login_required
@permission_required(P.VENDOR_VIEW)
def download_supplier_invoice(invoice_id):
    invoice = SupplierInvoice.for_org(_oid()).filter_by(id=invoice_id).first_or_404()
    file_bytes = StorageService.download_file('supplier_invoices', invoice.file_path)
    if file_bytes is None:
        current_app.logger.error('Supplier invoice file is missing: invoice=%s', invoice.id)
        return 'Invoice file is unavailable.', 404
    from werkzeug.utils import secure_filename
    filename = secure_filename(f'{invoice.invoice_number}.pdf') or 'supplier-invoice.pdf'
    return send_file(
        BytesIO(file_bytes),
        mimetype='application/pdf',
        as_attachment=True,
        download_name=filename,
    )


# ── Purchase Orders ───────────────────────────────────────────────────────────

@purchasing_bp.route('/purchase-orders')
@login_required
@permission_required(P.PO_VIEW)
def purchase_orders():
    org_id = _oid()
    pos = (PurchaseRecord.for_org(org_id)
           .options(selectinload(PurchaseRecord.delivery_updates),
                    selectinload(PurchaseRecord.supplier),
                    selectinload(PurchaseRecord.project),
                    selectinload(PurchaseRecord.bills))
           .order_by(PurchaseRecord.created_at.desc()).all())
    month_start = datetime.utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    def _total(po):
        return Decimal(str(po.grand_total or 0))

    summary = {
        'total': len(pos),
        'draft': sum(1 for p in pos if p.status == 'draft'),
        'open': sum(1 for p in pos if p.status == 'submitted'),
        'received': sum(1 for p in pos if p.status == 'received'),
        'cancelled': sum(1 for p in pos if p.status == 'cancelled'),
        'open_value': sum((_total(p) for p in pos if p.status == 'submitted'), Decimal('0')),
        'delayed': sum(1 for p in pos if p.status == 'submitted' and p.delivery_updates
                       and p.delivery_updates[0].status == 'delayed'),
        'month_value': sum((_total(p) for p in pos if p.status != 'cancelled' and p.created_at
                            and p.created_at.replace(tzinfo=None) >= month_start), Decimal('0')),
        'unbilled': sum(1 for p in pos if p.status == 'received' and not p.bills),
    }
    vendors = sorted({p.supplier for p in pos if p.supplier}, key=lambda v: (v.name or '').lower())
    return render_template('purchasing/purchase_order.html', purchase_orders=pos,
                           vendors=vendors, summary=summary)


DIRECT_PO_DENIED = ('Only admins can create a purchase order directly. Raise an item request instead: '
                    'once an admin approves it, you can turn it into a purchase order.')


def _orderable_requests(org_id, request_ids) -> bool:
    """True if every id is an approved request of this organisation without a purchase order."""
    from app.models import NewItemRequest
    if not request_ids:
        return False
    rows = NewItemRequest.for_org(org_id).filter(NewItemRequest.id.in_(request_ids)).all()
    return (len(rows) == len(set(request_ids))
            and all(r.status == 'approved' and not r.purchase_record_id for r in rows))


def _direct_po_denied():
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json:
        return jsonify({'error': DIRECT_PO_DENIED}), 403
    flash(DIRECT_PO_DENIED, 'warning')
    return redirect(url_for('requests.view_requests'))


@purchasing_bp.route('/purchase-orders/create', defaults={'vendor_id': None}, methods=['GET', 'POST'])
@purchasing_bp.route('/purchase-orders/create/<uuid:vendor_id>', methods=['GET', 'POST'])
@login_required
@permission_required(P.PO_CREATE)
def create_purchase_order(vendor_id=None):
    from app.models import NewItemRequest
    org_id = _oid()
    form = PurchaseOrderForm()
    if vendor_id:
        v = Supplier.for_org(org_id).filter_by(id=vendor_id).first_or_404()
        if not v.is_active:
            flash(f'{v.name} is disabled. Enable it before creating a purchase order.', 'warning')
            return redirect(url_for('purchasing.view_vendor', vendor_id=v.id))
        form.supplier_id.choices = [(str(v.id), v.name)]; form.supplier_id.data = str(v.id)
    else:
        form.supplier_id.choices = [(str(v.id), v.name) for v in Supplier.selectable_for(org_id).all()]
    form.project_id.choices = ([("0", 'Select Project')] +
                                [(str(p.id), p.name) for p in Project.for_org(org_id).all()])
    if not form.po_number.data:
        now = datetime.now()
        form.po_number.data = next_po_number(org_id)
    
    # Get request_ids from query params (for batch PO creation)
    request_ids_str = request.args.get('request_ids', '')
    request_ids = []
    if request_ids_str:
        try:
            request_ids = [uuid.UUID(r.strip()) for r in request_ids_str.split(',') if r.strip()]
        except Exception:
            pass

    # Only admins raise a purchase order directly. Everyone else orders through
    # an item request: once an admin approves it, they turn it into a PO.
    if not current_user.is_admin and (vendor_id or not _orderable_requests(org_id, request_ids)):
        return _direct_po_denied()
    from app.billing.features import quota_allows, quota_message
    if not quota_allows('purchase_orders'):
        message = quota_message('purchase_orders')
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json:
            return jsonify({'error': message}), 402
        flash(message, 'warning')
        return redirect(url_for('purchasing.purchase_orders'))

    if form.validate_on_submit():
        items_data, subtotal, tax = _parse_po_items(request.form)

        # ── Input validation ─────────────────────────────────────
        if not items_data:
            return jsonify({'error': 'At least one item is required to create a purchase order.'}), 400
        for idx, item in enumerate(items_data):
            if item.get('quantity') is None or item['quantity'] <= 0:
                return jsonify({'error': f'Item {idx + 1} is missing a valid quantity.'}), 400
            if item.get('unit_price') is None or item['unit_price'] < 0:
                return jsonify({'error': f'Item {idx + 1} is missing a valid unit_price.'}), 400

        shipping  = float(form.shipping.data or 0)
        round_off = float(request.form.get('round_off', 0) or 0)
        total_quantity = sum(item['quantity'] for item in items_data)
        computed_total = subtotal + tax + shipping + round_off
        selected_project = (
            Project.for_org(org_id).filter_by(
                id=uuid.UUID(form.project_id.data)
            ).first()
            if form.project_id.data and form.project_id.data != "0"
            else None
        )
        item_companies = list(dict.fromkeys(
            item['company'].strip()
            for item in items_data
            if item.get('company') and item['company'].strip()
        ))
        po = PurchaseRecord(
            organization_id=org_id, 
            po_number=form.po_number.data,
            supplier_id=uuid.UUID(form.supplier_id.data),
            project_id=selected_project.id if selected_project else None,
            project_name=form.project_name.data or (selected_project.name if selected_project else None),
            company=form.company.data or ', '.join(item_companies) or None,
            created_at=form.date.data, 
            approved_by=current_user.id,
            items_json=json.dumps(items_data), 
            subtotal=subtotal, 
            tax=tax,
            shipping=shipping, 
            total_amount=computed_total,
            total=computed_total,
            quantity=total_quantity,
            round_off=round_off, 
            status='draft', 
            notes=form.notes.data,
            catalog_number=form.catalog_number.data,
            quotation_number=form.quotation_number.data,
        )

        try:
            db.session.add(po)
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            current_app.logger.error(f'Error creating purchase order: {e}')
            return jsonify({'error': 'An internal error occurred while saving the purchase order.'}), 500
        
        # Link item requests to this PO
        if request_ids:
            item_requests = NewItemRequest.for_org(org_id).filter(
                NewItemRequest.id.in_(request_ids)).all()
            for req in item_requests:
                req.purchase_record_id = po.id
                req.po_status = 'draft'
            db.session.commit()
        
        # If user clicked "Send PO", mark as sent and email admins
        if request.form.get('action') == 'send' or 'save_send' in request.form:
            po.status = 'submitted'
            db.session.commit()
            
            # Update linked item requests to 'ordered' status
            from app.routes.requests import update_requests_on_po_submit
            update_requests_on_po_submit(po.id)
            
            from app.services.mailer import notify_po_sent
            from app.services.notifications import push_po_sent
            notify_po_sent(po)
            push_po_sent(po)
            flash(f'Purchase order {po.po_number} saved and sent. Admins have been notified.', 'success')
        else:
            flash('Purchase order saved as draft.', 'success')
        return redirect(url_for('purchasing.view_purchase_order', po_id=po.id))
    return render_template('purchasing/create_purchase_order.html',
                           form=form, inventory_items=InventoryItem.for_org(org_id).all())


@purchasing_bp.route('/purchase-orders/view/<uuid:po_id>')
@login_required
@permission_required(P.PO_VIEW)
def view_purchase_order(po_id):
    from app.models import NewItemRequest

    po = (PurchaseRecord.for_org(_oid())
          .options(selectinload(PurchaseRecord.delivery_updates))
          .filter_by(id=po_id).first_or_404())
    linked_requests = (NewItemRequest.for_org(_oid())
                       .options(
                           selectinload(NewItemRequest.project),
                           selectinload(NewItemRequest.approver_profile),
                       )
                       .filter_by(purchase_record_id=po.id).all())

    project_display = po.project.name if po.project else po.project_name
    if not project_display:
        project_names = dict.fromkeys(
            req.project.name for req in linked_requests if req.project
        )
        project_display = ', '.join(project_names) or '—'

    approved_by_display = (
        po.approved_by_profile.name if po.approved_by_profile else None
    )
    if not approved_by_display:
        approver_names = dict.fromkeys(
            req.approver_profile.name
            for req in linked_requests if req.approver_profile
        )
        approved_by_display = ', '.join(approver_names) or '—'

    try:
        items = json.loads(po.items_json) if po.items_json else []
    except (TypeError, ValueError):
        items = []
    billed = sum((Decimal(str(b.total_amount or 0)) for b in po.bills), Decimal('0'))
    paid = sum((Decimal(str(b.amount_paid or 0)) if b.payment_status != 'paid'
                else Decimal(str(b.total_amount or 0)) for b in po.bills), Decimal('0'))
    from app.services import delivery
    item_delivery = delivery.item_states(po, items if isinstance(items, list) else [])
    return render_template('purchasing/view_purchase_order.html', po=po,
                           items=items, item_delivery=item_delivery, linked_requests=linked_requests,
                           billed=billed, paid=paid,
                           project_display=project_display,
                           approved_by_display=approved_by_display,
                           can_edit_metadata=current_user.has_permission(P.PO_EDIT))


@purchasing_bp.route('/purchase-orders/<uuid:po_id>/metadata', methods=['GET', 'POST'])
@login_required
@permission_required(P.PO_EDIT)
def edit_purchase_order_metadata(po_id):
    org_id = _oid()
    po = PurchaseRecord.for_org(org_id).filter_by(id=po_id).first_or_404()
    form = PurchaseOrderMetadataForm()
    projects = Project.for_org(org_id).order_by(Project.name).all()
    profiles = (Profile.query
                .join(Membership, Membership.user_id == Profile.id)
                .filter(Membership.organization_id == org_id)
                .order_by(Profile.full_name, Profile.email).all())
    form.project_id.choices = [('0', 'No project selected')] + [
        (str(project.id), project.name) for project in projects
    ]
    form.approved_by_id.choices = [('0', 'Not recorded')] + [
        (str(profile.id), profile.name) for profile in profiles
    ]

    linked_requests = NewItemRequest.for_org(org_id).filter_by(
        purchase_record_id=po.id
    ).all()
    if request.method == 'GET':
        form.project_id.data = str(po.project_id) if po.project_id else '0'
        if not po.project_id and not po.project_name:
            request_project_ids = {
                linked_request.project_id for linked_request in linked_requests
                if linked_request.project_id
            }
            if len(request_project_ids) == 1:
                form.project_id.data = str(next(iter(request_project_ids)))
        form.project_name.data = po.project_name or ''
        form.approved_by_id.data = str(po.approved_by) if po.approved_by else '0'
        if not po.approved_by:
            request_approver_ids = {
                linked_request.approved_by for linked_request in linked_requests
                if linked_request.approved_by
            }
            if len(request_approver_ids) == 1:
                form.approved_by_id.data = str(next(iter(request_approver_ids)))

    if form.validate_on_submit():
        selected_project = (
            Project.for_org(org_id).filter_by(id=uuid.UUID(form.project_id.data)).first()
            if form.project_id.data and form.project_id.data != '0'
            else None
        )
        selected_approver = (
            Profile.query.join(Membership, Membership.user_id == Profile.id)
            .filter(
                Membership.organization_id == org_id,
                Profile.id == uuid.UUID(form.approved_by_id.data),
            ).first()
            if form.approved_by_id.data and form.approved_by_id.data != '0'
            else None
        )
        po.project_id = selected_project.id if selected_project else None
        po.project_name = (
            selected_project.name if selected_project
            else (form.project_name.data or '').strip() or None
        )
        po.approved_by = selected_approver.id if selected_approver else None
        db.session.commit()
        flash('Purchase order details updated.', 'success')
        return redirect(url_for('purchasing.view_purchase_order', po_id=po.id))

    return render_template(
        'purchasing/edit_purchase_order_metadata.html',
        form=form,
        po=po,
    )


@purchasing_bp.route('/purchase-orders/edit/<uuid:po_id>', methods=['GET', 'POST'])
@login_required
@permission_required(P.PO_EDIT)
def edit_purchase_order(po_id):
    org_id = _oid()
    po = PurchaseRecord.for_org(org_id).filter_by(id=po_id).first_or_404()
    if po.status != 'draft':
        flash('Only draft purchase orders can be edited.', 'danger')
        return redirect(url_for('purchasing.view_purchase_order', po_id=po_id))
    form = PurchaseOrderForm(obj=po)
    form.supplier_id.choices  = [(str(v.id), v.name)
                                 for v in Supplier.selectable_for(org_id, keep_id=po.supplier_id).all()]
    form.project_id.choices = ([("0", 'Select Project')] +
                                [(str(p.id), p.name) for p in Project.for_org(org_id).all()])
    
    # Manual form population for select fields that were int or renamed
    if request.method == 'GET':
        form.supplier_id.data = str(po.supplier_id)
        form.project_id.data = str(po.project_id) if po.project_id else "0"
        form.date.data = po.created_at

    po_items = json.loads(po.items_json) if po.items_json else []
    if form.validate_on_submit():
        items_data, subtotal, tax = _parse_po_items(request.form)
        shipping  = float(form.shipping.data or 0)
        round_off = float(request.form.get('round_off', 0) or 0)
        selected_project = (
            Project.for_org(org_id).filter_by(
                id=uuid.UUID(form.project_id.data)
            ).first()
            if form.project_id.data and form.project_id.data != "0"
            else None
        )
        item_companies = list(dict.fromkeys(
            item['company'].strip()
            for item in items_data
            if item.get('company') and item['company'].strip()
        ))
        po.supplier_id = uuid.UUID(form.supplier_id.data)
        po.project_id = selected_project.id if selected_project else None
        po.project_name = form.project_name.data or (selected_project.name if selected_project else None)
        po.company = form.company.data or ', '.join(item_companies) or None
        po.created_at = form.date.data; po.catalog_number = form.catalog_number.data
        po.quotation_number = form.quotation_number.data; po.shipping = shipping
        po.notes = form.notes.data  # status stays 'draft' — changed via send/cancel actions
        po.items_json = json.dumps(items_data); po.subtotal = subtotal; po.tax = tax
        po.total_amount = subtotal + tax + shipping + round_off
        po.total = po.total_amount
        po.quantity = sum(item['quantity'] for item in items_data)
        db.session.commit(); flash('Purchase order updated.', 'success')
        return redirect(url_for('purchasing.view_purchase_order', po_id=po_id))
    return render_template('purchasing/edit_purchase_order.html',
                           form=form, po=po, po_items=po_items)


@purchasing_bp.route('/purchase-orders/delete/<uuid:po_id>', methods=['POST'])
@login_required
@permission_required(P.PO_DELETE)
def delete_purchase_order(po_id):
    po = PurchaseRecord.for_org(_oid()).filter_by(id=po_id).first_or_404()
    if po.status != 'draft':
        flash('Only draft purchase orders can be deleted.', 'danger')
        return redirect(url_for('purchasing.purchase_orders'))
    if po.bills:
        flash('Cannot delete — purchase order has associated bills.', 'danger')
        return redirect(url_for('purchasing.purchase_orders'))
    try:
        # PurchaseOrderItem doesn't have OrgScoped, but purchase_record_id is enough
        from app.models import PurchaseOrderItem
        released = _release_linked_requests(po)
        PurchaseOrderItem.query.filter_by(purchase_record_id=po_id).delete()
        db.session.delete(po); db.session.commit()
        if released:
            flash(f'{released} linked request(s) are back in the approved list, ready to order again.', 'info')
        flash('Purchase order deleted.', 'success')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Error deleting PO {po_id}: {e}')
        flash('Error deleting purchase order.', 'danger')
    return redirect(url_for('purchasing.purchase_orders'))


@purchasing_bp.route('/purchase-orders/download/<uuid:po_id>')
@login_required
@permission_required(P.PO_VIEW)
def download_po_pdf(po_id):
    org_id = _oid()
    po       = PurchaseRecord.for_org(org_id).filter_by(id=po_id).first_or_404()
    settings = SystemSettings.query.filter_by(organization_id=org_id).first()
    from app.services.pdf import generate_enhanced_po_pdf
    buffer = generate_enhanced_po_pdf(po, settings, return_data=True)
    return send_file(buffer, as_attachment=True,
                     download_name=f'PO_{po.po_number}.pdf', mimetype='application/pdf')


@purchasing_bp.route('/purchase-orders/send/<uuid:po_id>', methods=['POST'])
@login_required
@permission_required(P.PO_EDIT)
def send_purchase_order(po_id):
    po = PurchaseRecord.for_org(_oid()).filter_by(id=po_id).first_or_404()
    if po.status != 'draft':
        flash('Only draft purchase orders can be sent.', 'warning')
        return redirect(url_for('purchasing.view_purchase_order', po_id=po_id))
    po.status = 'submitted'
    db.session.commit()
    
    # Update linked item requests to 'ordered' status
    from app.routes.requests import update_requests_on_po_submit
    updated_count = update_requests_on_po_submit(po_id)
    
    # Email the admin(s)
    from app.services.mailer import notify_po_sent
    from app.services.notifications import push_po_sent
    notify_po_sent(po)
    push_po_sent(po)
    flash(f'Purchase order {po.po_number} has been sent and admins notified.', 'success')
    return redirect(url_for('purchasing.view_purchase_order', po_id=po_id))


@purchasing_bp.route('/purchase-orders/cancel/<uuid:po_id>', methods=['POST'])
@login_required
@permission_required(P.PO_EDIT)
def cancel_purchase_order(po_id):
    po = PurchaseRecord.for_org(_oid()).filter_by(id=po_id).first_or_404()
    if po.status not in ('draft', 'submitted'):
        flash('Only draft or sent purchase orders can be cancelled.', 'warning')
        return redirect(url_for('purchasing.view_purchase_order', po_id=po_id))
    po.status = 'cancelled'
    released = _release_linked_requests(po)
    db.session.commit()
    flash(f'Purchase order {po.po_number} has been cancelled.'
          + (f' {released} linked request(s) can be ordered again.' if released else ''), 'info')
    return redirect(url_for('purchasing.view_purchase_order', po_id=po_id))


@purchasing_bp.route('/purchase-orders/receive/<uuid:po_id>', methods=['POST'])
@login_required
@permission_required(P.PO_RECEIVE)
def mark_po_received(po_id):
    org_id = _oid()
    po = PurchaseRecord.for_org(org_id).filter_by(id=po_id).first_or_404()
    if po.status != 'submitted':
        flash('Only submitted purchase orders can be marked as received.', 'warning')
        return redirect(url_for('purchasing.purchase_orders'))

    action = request.form.get('action')
    if action == 'add_to_inventory':
        if not current_user.has_permission(P.INVENTORY_CREATE):
            flash('You do not have permission to add items to inventory.', 'danger')
            return redirect(url_for('purchasing.view_purchase_order', po_id=po.id))
        return redirect(url_for('purchasing.add_received_po_items', po_id=po.id))
    if action != 'receive_without_inventory':
        flash('Choose whether to add the items to inventory.', 'warning')
        return redirect(url_for('purchasing.confirm_po_received', po_id=po.id))

    _complete_po_receipt(po, org_id)
    db.session.commit()
    flash('Purchase order marked as received without changing inventory.', 'success')
    return redirect(url_for('purchasing.view_purchase_order', po_id=po.id))


@purchasing_bp.route('/purchase-orders/receive/<uuid:po_id>/confirm')
@login_required
@permission_required(P.PO_RECEIVE)
def confirm_po_received(po_id):
    po = PurchaseRecord.for_org(_oid()).filter_by(id=po_id).first_or_404()
    if po.status != 'submitted':
        flash('Only submitted purchase orders can be marked as received.', 'warning')
        return redirect(url_for('purchasing.view_purchase_order', po_id=po.id))
    try:
        items = json.loads(po.items_json) if po.items_json else []
    except (TypeError, json.JSONDecodeError):
        current_app.logger.exception('Invalid item data for purchase order %s', po.id)
        flash('The purchase order items could not be read.', 'danger')
        return redirect(url_for('purchasing.view_purchase_order', po_id=po.id))
    return render_template(
        'purchasing/confirm_receive.html',
        po=po,
        item_count=len(items),
        can_add_inventory=current_user.has_permission(P.INVENTORY_CREATE),
    )


@purchasing_bp.route(
    '/purchase-orders/receive/<uuid:po_id>/inventory',
    methods=['GET', 'POST'],
)
@login_required
@permission_required(P.PO_RECEIVE, P.INVENTORY_CREATE)
def add_received_po_items(po_id):
    org_id = _oid()
    po = PurchaseRecord.for_org(org_id).filter_by(id=po_id).first_or_404()
    if po.status != 'submitted':
        flash('Only submitted purchase orders can be added to inventory.', 'warning')
        return redirect(url_for('purchasing.view_purchase_order', po_id=po.id))

    try:
        entries = _po_inventory_entries(
            po, org_id, form_data=request.form if request.method == 'POST' else None
        )
    except (TypeError, json.JSONDecodeError):
        current_app.logger.exception('Invalid item data for purchase order %s', po.id)
        flash('The purchase order items could not be read.', 'danger')
        return redirect(url_for('purchasing.view_purchase_order', po_id=po.id))
    if not entries:
        flash('This purchase order has no items to add to inventory.', 'warning')
        return redirect(url_for('purchasing.view_purchase_order', po_id=po.id))

    if request.method == 'POST':
        valid = True
        for entry in entries:
            form = entry['form']
            if not form.validate():
                valid = False
            if form.quantity.data is None or form.quantity.data <= 0:
                form.quantity.errors.append('Enter a received quantity greater than zero.')
                valid = False
            if form.unit_price.data is not None and form.unit_price.data < 0:
                form.unit_price.errors.append('Unit price cannot be negative.')
                valid = False
            if (entry['inventory_item'] is not None and entry['inventory_item'].track_lots
                    and not (form.lot_number.data or '').strip()):
                form.lot_number.errors.append('This item is tracked by lot. Enter the lot number on the label.')
                valid = False
        if valid:
            quotas = get_plan_quotas(org_id)
            new_item_count = len({
                (
                    entry['form'].name.data.strip().casefold(),
                    (entry['form'].catalog_number.data or '').casefold(),
                )
                for entry in entries if entry['inventory_item'] is None
            })
            max_items = quotas['max_items']
            if max_items is not None and quotas['current_items'] + new_item_count > max_items:
                flash(
                    'Adding these items would exceed your organization inventory limit. '
                    'Upgrade your plan or add fewer new items.',
                    'warning',
                )
                return render_template(
                    'purchasing/receive_inventory.html', po=po, entries=entries
                )

            try:
                created_items = {}
                locked = set()
                for entry in entries:
                    form = entry['form']
                    item = entry['inventory_item']
                    item_name = form.name.data.strip()
                    catalog_number = form.catalog_number.data or None
                    if item is None:
                        key = (item_name.casefold(), (catalog_number or '').casefold())
                        item = created_items.get(key)
                    if item is None:
                        item = InventoryItem(
                            organization_id=org_id,
                            name=item_name,
                            quantity=Decimal('0'),
                        )
                        db.session.add(item)
                        db.session.flush()
                        if entry['inventory_item'] is None:
                            created_items[
                                (item_name.casefold(), (catalog_number or '').casefold())
                            ] = item

                    qty = Decimal(str(form.quantity.data))
                    lot = None
                    if item.track_lots:
                        lot = stock_svc.open_lot(item, form.lot_number.data, expiry_date=form.expiry_date.data,
                                                 user_id=current_user.id)
                    # Ledger first: it locks and re-reads existing rows, so field edits come after.
                    stock_svc.record_movement(
                        item, 'in', qty, user_id=current_user.id,
                        reason=f'Received from supplier — {po.po_number}',
                        lock=entry['inventory_item'] is not None and item.id not in locked, lot=lot)
                    locked.add(item.id)
                    item.name = item_name
                    item.catalog_number = catalog_number
                    item.category_id = uuid.UUID(form.category_id.data)
                    item.supplier_id = uuid.UUID(form.supplier_id.data)
                    item.pack_size = form.pack_size.data or None
                    item.location_id = (
                        uuid.UUID(form.location_id.data) if form.location_id.data else None
                    )
                    item.unit_price = form.unit_price.data
                    if not item.track_lots:   # a tracked item's expiry comes from its lots
                        item.expiry_date = form.expiry_date.data
                    item.min_stock_level = form.min_stock_level.data
                    item.company = form.company.data or None
                    item.barcode = form.barcode.data or None
                    item.is_chemical = bool(form.is_chemical.data)
                    item.hazard_flags = form.hazard_flags.data or None
                    item.storage_reqs = form.storage_reqs.data or None
                _complete_po_receipt(po, org_id)
                db.session.commit()
            except stock_svc.StockError as e:
                db.session.rollback()
                flash(str(e), 'danger')
                return render_template(
                    'purchasing/receive_inventory.html', po=po, entries=entries
                )
            except Exception:
                db.session.rollback()
                current_app.logger.exception(
                    'Failed to add received PO %s items to inventory', po.id
                )
                flash('Could not save the received items. Please review and try again.', 'danger')
                return render_template(
                    'purchasing/receive_inventory.html', po=po, entries=entries
                )

            flash('Purchase order received and items added to inventory.', 'success')
            return redirect(url_for('purchasing.view_purchase_order', po_id=po.id))

    return render_template('purchasing/receive_inventory.html', po=po, entries=entries)


def _po_inventory_entries(po, org_id, form_data=None):
    item_data_list = json.loads(po.items_json) if po.items_json else []
    categories = Category.for_org(org_id).order_by(Category.name).all()
    suppliers = Supplier.for_org(org_id).order_by(Supplier.name).all()
    locations = Location.for_org(org_id).order_by(Location.name).all()
    requests = NewItemRequest.for_org(org_id).filter_by(
        purchase_record_id=po.id
    ).all()
    matched_requests = set()
    entries = []

    for index, item_data in enumerate(item_data_list):
        item_data = item_data if isinstance(item_data, dict) else {}
        item_name = (item_data.get('item_name') or item_data.get('name') or '').strip()
        catalog_number = item_data.get('catalog_number') or ''
        inventory_item = None
        item_id = item_data.get('item_id')
        if item_id:
            try:
                inventory_item = InventoryItem.for_org(org_id).filter_by(
                    id=uuid.UUID(str(item_id))
                ).first()
            except (ValueError, TypeError, AttributeError):
                inventory_item = None
        if inventory_item is None and item_name:
            query = InventoryItem.for_org(org_id).filter(
                db.func.lower(InventoryItem.name) == item_name.lower()
            )
            if catalog_number:
                query = query.filter(InventoryItem.catalog_number == catalog_number)
            inventory_item = query.first()

        item_request = next((
            candidate for candidate in requests
            if candidate.id not in matched_requests
            and candidate.item_name.strip().lower() == item_name.lower()
        ), None)
        if item_request:
            matched_requests.add(item_request.id)

        form = InventoryForm(
            prefix=f'item-{index}-',
            formdata=form_data,
        )
        form.category_id.choices = [('', 'Select category')] + [
            (str(category.id), category.name) for category in categories
        ]
        form.supplier_id.choices = [('', 'Select supplier')] + [
            (str(supplier.id), supplier.name) for supplier in suppliers
        ]
        form.location_id.choices = [('', 'Unassigned')] + [
            (str(location.id), location.path or location.name)
            for location in locations
        ]

        if form_data is None:
            form.name.data = item_name
            form.catalog_number.data = catalog_number
            form.category_id.data = str(
                item_data.get('category_id')
                or (inventory_item.category_id if inventory_item else None)
                or (item_request.category_id if item_request else '')
                or ''
            )
            form.supplier_id.data = str(
                (inventory_item.supplier_id if inventory_item else None)
                or (item_request.supplier_id if item_request else None)
                or po.supplier_id
            )
            form.quantity.data = float(item_data.get('quantity') or 0)
            form.unit_price.data = (
                float(item_data.get('unit_price') or 0)
                if item_data.get('unit_price') is not None
                else (
                    float(inventory_item.unit_price)
                    if inventory_item and inventory_item.unit_price is not None
                    else (
                        float(item_request.unit_price)
                        if item_request and item_request.unit_price is not None
                        else None
                    )
                )
            )
            form.pack_size.data = inventory_item.pack_size if inventory_item else ''
            form.location_id.data = (
                str(inventory_item.location_id)
                if inventory_item and inventory_item.location_id else ''
            )
            # A tracked item's expiry is its earliest lot's, not the new lot's.
            form.expiry_date.data = (inventory_item.expiry_date
                                     if inventory_item and not inventory_item.track_lots else None)
            form.min_stock_level.data = (
                float(inventory_item.min_stock_level)
                if inventory_item and inventory_item.min_stock_level is not None
                else 5
            )
            form.company.data = (
                item_data.get('company')
                or (inventory_item.company if inventory_item else None)
                or (item_request.company if item_request else '')
                or ''
            )
            form.barcode.data = inventory_item.barcode if inventory_item else ''
            form.is_chemical.data = bool(
                inventory_item.is_chemical if inventory_item else False
            )
            form.hazard_flags.data = inventory_item.hazard_flags if inventory_item else ''
            form.storage_reqs.data = inventory_item.storage_reqs if inventory_item else ''

        entries.append({
            'form': form,
            'inventory_item': inventory_item,
            'current_quantity': (
                inventory_item.quantity if inventory_item else Decimal('0')
            ),
        })
    return entries


def _complete_po_receipt(po, org_id):
    po.status = 'received'
    po.received_date = datetime.utcnow()
    po.received_by = current_user.id
    for item_request in NewItemRequest.for_org(org_id).filter_by(
        purchase_record_id=po.id, status='ordered'
    ).all():
        item_request.status = 'received'
        item_request.po_status = 'received'
        item_request.date_received = datetime.utcnow()


@purchasing_bp.route('/purchase-orders/api')
@purchasing_bp.route('/get_purchase_orders')
@login_required
@permission_required(P.PO_VIEW)
def get_purchase_orders_api():
    org_id = _oid()
    vendor_id = request.args.get('vendor_id') or request.args.get('supplier_id')
    query = PurchaseRecord.for_org(org_id)
    if vendor_id:
        try:
            v_uuid = uuid.UUID(vendor_id)
            query = query.filter_by(supplier_id=v_uuid)
        except (ValueError, TypeError):
            return jsonify([])
    pos = query.order_by(
        PurchaseRecord.created_at.desc().nullslast(),
        PurchaseRecord.id.desc()
    ).all()
    return jsonify([{
        'id': str(po.id),
        'po_number': po.po_number,
        'supplier_id': str(po.supplier_id) if po.supplier_id else '',
        'supplier_name': po.supplier.name if po.supplier else '',
        'date': po.created_at.strftime('%Y-%m-%d') if po.created_at else '',
        'subtotal': float(po.subtotal or 0),
        'tax': float(po.tax or 0),
        'shipping': float(po.shipping or 0),
        'total': float(po.total or po.total_amount or 0)
    } for po in pos])


# ── Bills ─────────────────────────────────────────────────────────────────────

@purchasing_bp.route('/bills')
@login_required
@permission_required(P.BILL_VIEW)
@feature_required('bills')
def bills():
    org_id = _oid()
    all_bills = (Bill.for_org(org_id)
                 .options(selectinload(Bill.supplier), selectinload(Bill.purchase_record))
                 .order_by(Bill.date.desc(), Bill.created_at.desc()).all())
    received_pos = (PurchaseRecord.for_org(org_id)
                    .options(selectinload(PurchaseRecord.bills), selectinload(PurchaseRecord.supplier))
                    .filter(PurchaseRecord.status == 'received').all())

    zero = Decimal('0')
    for b in all_bills:
        b.paid_value, b.due_value = bill_balance(b)
    month_start = date.today().replace(day=1)
    unbilled = [p for p in received_pos if not p.bills]
    summary = {
        'count': len(all_bills),
        'billed': sum((Decimal(str(b.total_amount or 0)) for b in all_bills), zero),
        'outstanding': sum((b.due_value for b in all_bills), zero),
        'unpaid_count': sum(1 for b in all_bills if b.due_value > 0),
        'paid_month': sum((b.paid_value for b in all_bills
                           if b.payment_date and b.payment_date >= month_start), zero),
        'unbilled_count': len(unbilled),
        'unbilled_value': sum((Decimal(str(p.grand_total or 0)) for p in unbilled), zero),
        'pending': sum(1 for b in all_bills if (b.payment_status or 'pending') not in ('paid', 'partial')),
        'partial': sum(1 for b in all_bills if b.payment_status == 'partial'),
        'paid': sum(1 for b in all_bills if b.payment_status == 'paid'),
    }
    vendors = sorted({b.supplier for b in all_bills if b.supplier}, key=lambda v: (v.name or '').lower())
    return render_template('purchasing/bills.html', bills=all_bills, vendors=vendors,
                           summary=summary, unbilled=unbilled)


def bill_balance(bill):
    """(paid, still due) for a bill, as Decimals. A partial payment counts only what was recorded."""
    total = Decimal(str(bill.total_amount or 0))
    status = (bill.payment_status or 'pending').lower()
    if status == 'paid':
        return total, Decimal('0')
    paid = Decimal(str(bill.amount_paid or 0)) if status == 'partial' else Decimal('0')
    paid = min(max(paid, Decimal('0')), total)
    return paid, total - paid


@purchasing_bp.route('/bills/<uuid:bill_id>/mark-paid', methods=['POST'])
@login_required
@permission_required(P.BILL_EDIT)
@feature_required('bills')
def mark_bill_paid(bill_id):
    bill = Bill.for_org(_oid()).filter_by(id=bill_id).first_or_404()
    if bill.payment_status == 'paid':
        flash('This bill is already paid.', 'info')
    else:
        bill.payment_status = 'paid'
        bill.amount_paid = bill.total_amount
        bill.payment_date = bill.payment_date or date.today()
        method = (request.form.get('payment_method') or '').strip()
        if method:
            bill.payment_method = method[:50]
        db.session.commit()
        flash(f'Bill {bill.bill_number or ""} marked as paid.'.replace('  ', ' '), 'success')
    nxt = request.form.get('next') or ''
    if nxt.startswith('/') and not nxt.startswith('//'):
        return redirect(nxt)
    return redirect(url_for('purchasing.view_bill', bill_id=bill.id))


@purchasing_bp.route('/bills/add', methods=['GET', 'POST'])
@login_required
@permission_required(P.BILL_CREATE)
@feature_required('bills')
def add_bill():
    org_id = _oid()
    form    = BillForm()
    vendors = Supplier.for_org(org_id).order_by(Supplier.name).all()
    pos     = PurchaseRecord.for_org(org_id).order_by(
        PurchaseRecord.created_at.desc().nullslast(),
        PurchaseRecord.id.desc()
    ).all()
    form.supplier_id.choices = [(str(v.id), v.name) for v in vendors]
    form.purchase_record_id.choices = ([("0", 'None')] +
                                [(str(po.id), f'{po.po_number} ({po.created_at.strftime("%Y-%m-%d") if po.created_at else ""}) - {po.supplier.name if po.supplier else ""}') for po in pos])

    if request.method == 'GET':
        po_id_param = request.args.get('po_id')
        if po_id_param:
            try:
                target_po = PurchaseRecord.for_org(org_id).filter_by(id=uuid.UUID(po_id_param)).first()
                if target_po:
                    form.purchase_record_id.data = str(target_po.id)
                    form.supplier_id.data = str(target_po.supplier_id)
            except Exception:
                pass

    if form.validate_on_submit() and (amounts := _bill_amounts(form)) is not None:
        db.session.add(Bill(
            organization_id=org_id,
            supplier_id=uuid.UUID(form.supplier_id.data),
            purchase_record_id=uuid.UUID(form.purchase_record_id.data) if form.purchase_record_id.data and form.purchase_record_id.data != "0" else None,
            date=form.date.data, bill_number=(form.bill_number.data or '').strip() or None,
            notes=form.notes.data, file_path=_save_bill_file(form.bill_file.data),
            **amounts,
        ))
        db.session.commit(); flash('Bill added.', 'success')
        return redirect(url_for('purchasing.bills'))
    return render_template('purchasing/add_bill.html',
                           form=form, vendors=vendors, purchase_orders=pos), (400 if form.errors else 200)


@purchasing_bp.route('/bills/view/<uuid:bill_id>')
@login_required
@permission_required(P.BILL_VIEW)
@feature_required('bills')
def view_bill(bill_id):
    bill = Bill.for_org(_oid()).filter_by(id=bill_id).first_or_404()
    paid, due = bill_balance(bill)
    po_gap = None
    if bill.purchase_record:
        # Positive: still to be billed against the PO; negative: billed above the PO.
        billed_on_po = sum((Decimal(str(b.total_amount or 0)) for b in bill.purchase_record.bills), Decimal('0'))
        po_gap = Decimal(str(bill.purchase_record.grand_total or 0)) - billed_on_po
    return render_template('purchasing/view_bill.html', bill=bill, paid=paid, due=due, po_gap=po_gap)


@purchasing_bp.route('/bills/edit/<uuid:bill_id>', methods=['GET', 'POST'])
@login_required
@permission_required(P.BILL_EDIT)
@feature_required('bills')
def edit_bill(bill_id):
    org_id = _oid()
    bill = Bill.for_org(org_id).filter_by(id=bill_id).first_or_404()
    form = BillForm(obj=bill)
    pos = PurchaseRecord.for_org(org_id).order_by(
        PurchaseRecord.created_at.desc().nullslast(),
        PurchaseRecord.id.desc()
    ).all()
    form.supplier_id.choices = [(str(v.id), v.name) for v in Supplier.for_org(org_id).order_by(Supplier.name).all()]
    form.purchase_record_id.choices = ([("0", 'None')] +
                                [(str(po.id), f'{po.po_number} ({po.created_at.strftime("%Y-%m-%d") if po.created_at else ""}) - {po.supplier.name if po.supplier else ""}')
                                 for po in pos])
    
    if request.method == 'GET':
        form.supplier_id.data = str(bill.supplier_id)
        form.purchase_record_id.data = str(bill.purchase_record_id) if bill.purchase_record_id else "0"
        if bill.amount_paid:
            form.amount_paid.data = float(bill.amount_paid)

    if form.validate_on_submit() and (amounts := _bill_amounts(form)) is not None:
        if form.bill_file.data:
            from app.services.storage import StorageService
            if bill.file_path and '/' in bill.file_path:
                StorageService.delete_file('bills', bill.file_path)
            bill.file_path = _save_bill_file(form.bill_file.data)
        bill.supplier_id = uuid.UUID(form.supplier_id.data)
        bill.purchase_record_id = uuid.UUID(form.purchase_record_id.data) if form.purchase_record_id.data and form.purchase_record_id.data != "0" else None
        bill.date = form.date.data
        bill.bill_number = (form.bill_number.data or '').strip() or None
        bill.notes = form.notes.data
        for k, v in amounts.items():
            setattr(bill, k, v)
        db.session.commit(); flash('Bill updated.', 'success')
        return redirect(url_for('purchasing.view_bill', bill_id=bill.id))
    return render_template('purchasing/edit_bill.html', form=form, bill=bill,
                           purchase_orders=pos), (400 if form.errors else 200)


@purchasing_bp.route('/bills/delete/<uuid:bill_id>', methods=['POST'])
@login_required
@permission_required(P.BILL_DELETE)
@feature_required('bills')
def delete_bill(bill_id):
    bill = Bill.for_org(_oid()).filter_by(id=bill_id).first_or_404()
    if bill.file_path and '/' in bill.file_path:
        from app.services.storage import StorageService
        StorageService.delete_file('bills', bill.file_path)
    db.session.delete(bill); db.session.commit()
    flash('Bill deleted.', 'success')
    return redirect(url_for('purchasing.bills'))


@purchasing_bp.route('/bills/download/<uuid:bill_id>')
@login_required
@permission_required(P.BILL_VIEW)
@feature_required('bills')
def download_bill_file(bill_id):
    bill = Bill.for_org(_oid()).filter_by(id=bill_id).first_or_404()
    if not bill.file_path:
        flash('Bill file not found.', 'danger')
        return redirect(request.referrer or url_for('purchasing.bills'))
    
    # If the stored value is a local path, return it directly
    if '/' in bill.file_path:
        url = bill.file_url
        if url:
            return redirect(url)
    
    # Fallback for old local files
    if os.path.exists(bill.file_path):
        return send_file(bill.file_path, as_attachment=True,
                         download_name=os.path.basename(bill.file_path))
    
    flash('Bill file not found.', 'danger')
    return redirect(request.referrer or url_for('purchasing.bills'))


# ── Financial Dashboard ───────────────────────────────────────────────────────

@purchasing_bp.route('/reports/financial')
@login_required
@permission_required(P.REPORT_FINANCIAL)
@feature_required('financial_reports')
def financial_dashboard():
    """Spend, payments, what is owed and what is committed, over a chosen period."""
    org_id = _oid()
    try:
        months_n = int(request.args.get('months', 12))
    except ValueError:
        months_n = 12
    months_n = months_n if months_n in (3, 6, 12, 24) else 12
    today = date.today()
    # Calendar months, oldest first: real month arithmetic, not 30-day steps.
    starts = []
    y, m = today.year, today.month
    for _ in range(months_n):
        starts.append(date(y, m, 1))
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    starts.reverse()
    period_start = starts[0]
    zero = Decimal('0')

    all_bills = (Bill.for_org(org_id).options(selectinload(Bill.supplier))
                 .order_by(Bill.date.desc()).all())
    for b in all_bills:
        b.paid_value, b.due_value = bill_balance(b)
    bills_in = [b for b in all_bills if b.date and b.date >= period_start]

    def month_key(d):
        return date(d.year, d.month, 1)

    billed_by_month = {s_: zero for s_ in starts}
    paid_by_month = {s_: zero for s_ in starts}
    for b in all_bills:
        if b.date and month_key(b.date) in billed_by_month:
            billed_by_month[month_key(b.date)] += Decimal(str(b.total_amount or 0))
        if b.paid_value and b.payment_date and month_key(b.payment_date) in paid_by_month:
            paid_by_month[month_key(b.payment_date)] += b.paid_value

    # Ageing of what is still owed, by bill date.
    buckets = [('0–30 days', 0, 30), ('31–60 days', 31, 60), ('61–90 days', 61, 90), ('Over 90 days', 91, None)]
    ageing = []
    for label, lo, hi in buckets:
        rows = [b for b in all_bills if b.due_value > 0 and b.date
                and (today - b.date).days >= lo and (hi is None or (today - b.date).days <= hi)]
        ageing.append({'label': label, 'count': len(rows),
                       'amount': sum((b.due_value for b in rows), zero)})

    pos = (PurchaseRecord.for_org(org_id)
           .options(selectinload(PurchaseRecord.bills), selectinload(PurchaseRecord.supplier),
                    selectinload(PurchaseRecord.project)).all())
    live = [p for p in pos if p.status in ('submitted', 'received')]
    # Committed: sent or received orders, less what has already been billed on them.
    committed = sum((max(Decimal(str(p.grand_total or 0))
                         - sum((Decimal(str(b.total_amount or 0)) for b in p.bills), zero), zero)
                     for p in live), zero)
    ordered_in = [p for p in live if p.created_at and p.created_at.date() >= period_start]

    vendor_spend, project_spend = {}, {}
    for p in ordered_in:
        total = Decimal(str(p.grand_total or 0))
        name = p.supplier.name if p.supplier else 'No vendor'
        vendor_spend[name] = vendor_spend.get(name, zero) + total
        pname = (p.project.name if p.project else p.project_name) or 'No project'
        project_spend[pname] = project_spend.get(pname, zero) + total
    top_vendors = sorted(vendor_spend.items(), key=lambda kv: kv[1], reverse=True)
    if len(top_vendors) > 8:                      # fold the tail into "Other"
        other = sum((v for _, v in top_vendors[7:]), zero)
        top_vendors = top_vendors[:7] + [('Other vendors', other)]
    projects_ = sorted(project_spend.items(), key=lambda kv: kv[1], reverse=True)

    summary = {
        'billed': sum((Decimal(str(b.total_amount or 0)) for b in bills_in), zero),
        'paid': sum(paid_by_month.values(), zero),
        'outstanding': sum((b.due_value for b in all_bills), zero),
        'unpaid_count': sum(1 for b in all_bills if b.due_value > 0),
        'committed': committed,
        'ordered': sum((Decimal(str(p.grand_total or 0)) for p in ordered_in), zero),
        'orders': len(ordered_in),
        'overdue_90': ageing[-1]['amount'],
    }

    if request.args.get('format') == 'csv':
        import csv
        import io
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(['Month', 'Billed', 'Paid'])
        for s_ in starts:
            w.writerow([s_.strftime('%Y-%m'), f'{billed_by_month[s_]:.2f}', f'{paid_by_month[s_]:.2f}'])
        w.writerow([])
        w.writerow(['Vendor', f'Ordered (last {months_n} months)'])
        for name, v in top_vendors:
            w.writerow([name, f'{v:.2f}'])
        return current_app.response_class(
            buf.getvalue(), mimetype='text/csv',
            headers={'Content-Disposition': f'attachment; filename=financial-summary-{today:%Y%m%d}.csv'})

    return render_template('reports/financial_dashboard.html',
        months_n=months_n, period_start=period_start, summary=summary, ageing=ageing,
        months=[s_.strftime('%b %Y') for s_ in starts],
        monthly_billed=[float(billed_by_month[s_]) for s_ in starts],
        monthly_paid=[float(paid_by_month[s_]) for s_ in starts],
        top_vendors=top_vendors, projects=projects_,
        recent_bills=all_bills[:10])


# ── Projects ──────────────────────────────────────────────────────────────────

@purchasing_bp.route('/projects', methods=['GET'])
@login_required
def projects():
    return jsonify([{'id': str(p.id), 'name': p.name}
                    for p in Project.for_org(_oid()).order_by(Project.name).all()])


@purchasing_bp.route('/projects/add', methods=['POST'])
@login_required
@permission_required(P.PO_CREATE)
def add_project():
    org_id = _oid()
    data = request.json if request.is_json else request.form
    name = data.get('name', '').strip()
    if not name:
        return jsonify({'success': False, 'message': 'Project name required'}), 400
    if Project.for_org(org_id).filter_by(name=name).first():
        return jsonify({'success': False, 'message': 'Project already exists'}), 400
    project = Project(organization_id=org_id, name=name,
                      description=data.get('description', ''))
    db.session.add(project); db.session.commit()
    return jsonify({'success': True, 'id': str(project.id), 'name': project.name})

@purchasing_bp.route('/api/vendors/add', methods=['POST'])
@login_required
@permission_required(P.VENDOR_CREATE)
def api_add_vendor():
    org_id = _oid()
    data = request.get_json()
    name = (data.get('name') or '').strip()
    if not name:
        return jsonify({'status': 'error', 'message': 'Supplier name required'}), 400
        
    existing = Supplier.for_org(org_id).filter_by(name=name).first()
    if existing:
        return jsonify({'status': 'error', 'message': 'Supplier already exists'}), 400
        
    vendor = Supplier(
        organization_id=org_id, name=name,
        contact_person=data.get('contact_person'),
        email=data.get('email'), phone=data.get('phone')
    )
    db.session.add(vendor)
    db.session.commit()
    
    return jsonify({
        'status': 'success',
        'vendor': {'id': str(vendor.id), 'name': vendor.name}
    })

# ── Helpers ───────────────────────────────────────────────────────────────────

def _bill_amounts(form):
    """Validate the money fields of a bill form.

    Returns a dict of column values, or None after adding errors to the form.
    The total is taken as entered; when only a subtotal is given it becomes
    subtotal + tax + shipping. A partial payment needs the amount actually paid.
    """
    def dec(v):
        return Decimal(str(v)).quantize(Decimal('0.01')) if v not in (None, '') else Decimal('0')
    ok = True
    tax, shipping, total = dec(form.tax.data), dec(form.shipping.data), dec(form.total_amount.data)
    sub_raw = (request.form.get('subtotal') or '').strip()
    try:
        subtotal = dec(sub_raw) if sub_raw else None
    except Exception:
        subtotal = None
    if subtotal is not None and subtotal > 0 and (total == 0 or total == subtotal):
        total = subtotal + tax + shipping
    for f, v in ((form.tax, tax), (form.shipping, shipping), (form.total_amount, total)):
        if v < 0:
            f.errors.append('Cannot be negative.'); ok = False
    if total <= 0:
        form.total_amount.errors.append('Enter the bill total.'); ok = False
    status = form.payment_status.data
    paid = Decimal('0')
    if status == 'paid':
        paid = total
    elif status == 'partial':
        paid = dec(form.amount_paid.data)
        if paid <= 0:
            form.amount_paid.errors.append('Enter how much has been paid.'); ok = False
        elif paid >= total > 0:
            form.amount_paid.errors.append('That covers the whole bill: choose "Paid" instead.'); ok = False
    if not ok:
        return None
    paying = status in ('paid', 'partial')
    return {'total_amount': total, 'tax': tax, 'shipping': shipping, 'payment_status': status,
            'amount_paid': paid,
            'payment_method': (form.payment_method.data or '').strip()[:50] or None if paying else None,
            'payment_date': (form.payment_date.data or date.today()) if paying else None}


def _release_linked_requests(po):
    """Detach item requests from a PO that is being cancelled or deleted.

    Without this they keep pointing at a PO that will never arrive (or no longer
    exists, which breaks the foreign key), and nobody can order them again.
    """
    from app.models import NewItemRequest
    linked = NewItemRequest.for_org(po.organization_id).filter_by(purchase_record_id=po.id).all()
    for req in linked:
        req.purchase_record_id = None
        req.po_status = None
        if req.status == 'ordered':
            req.status = 'approved'
    return len(linked)


def _parse_po_items(form_data):
    items_data, subtotal, tax_total = [], 0.0, 0.0
    for key in form_data:
        if key.startswith('items[') and key.endswith('][item_id]'):
            idx   = key.split('[')[1].split(']')[0]
            item_id_raw = form_data.get(f'items[{idx}][item_id]')
            qty   = float(form_data.get(f'items[{idx}][quantity]', 0))
            price = float(form_data.get(f'items[{idx}][unit_price]', 0))
            tax_r = float(form_data.get(f'items[{idx}][tax]', 0))
            sub   = qty * price; item_tax = sub * tax_r / 100
            subtotal += sub; tax_total += item_tax
            items_data.append({
                'item_id':       str(uuid.UUID(item_id_raw)) if item_id_raw and item_id_raw != 'None' else None,
                'item_name':     form_data.get(f'items[{idx}][item_name]'),
                'catalog_number':form_data.get(f'items[{idx}][catalog_number]'),
                'company':       form_data.get(f'items[{idx}][company]', ''),
                'quantity': qty, 'unit_price': price,
                'tax': tax_r,    'total': sub + item_tax,
            })
    return items_data, subtotal, tax_total


def _save_bill_file(file_field):
    if not file_field:
        return None
    from app.services.storage import StorageService
    # Using org_id for structured pathing: bills/{org_id}/filename
    return StorageService.upload_file(file_field, 'bills', str(_oid()))


# Marketplace routes register on purchasing_bp.
from app.routes import marketplace as _marketplace  # noqa: E402,F401
