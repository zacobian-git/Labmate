"""Purchasing blueprint — all queries scoped to g.org."""
import json
import os
import uuid
from datetime import datetime, timedelta

from flask import (Blueprint, current_app, flash, g, jsonify,
                   redirect, render_template, request, send_file, url_for)
from app.auth import current_user, login_required

from app.decorators import permission_required, roles_required
from app.extensions import db
from app.forms import BillForm, PurchaseOrderForm, VendorForm
from app.models import (Bill, InventoryItem, Project, PurchaseRecord,
                        StockTransaction, SystemSettings, Supplier)
from app.rbac import P

purchasing_bp = Blueprint('purchasing', __name__, url_prefix='/purchasing')


def _oid():
    return g.org.id


# ── Vendors ───────────────────────────────────────────────────────────────────

@purchasing_bp.route('/vendors')
@login_required
def vendors():
    return render_template('purchasing/vendors.html',
                           vendors=Supplier.for_org(_oid()).order_by(Supplier.name).all())


@purchasing_bp.route('/vendors/add', methods=['GET', 'POST'])
@login_required
@permission_required(P.VENDOR_CREATE)
def add_vendor():
    form = VendorForm()
    if form.validate_on_submit():
        if Supplier.for_org(_oid()).filter(
                db.func.lower(Supplier.name) == form.name.data.strip().lower()).first():
            flash('A supplier with this name already exists.', 'warning')
            return render_template('purchasing/add_vendor.html', form=form)
        db.session.add(Supplier(
            organization_id=_oid(), name=form.name.data,
            contact_person=form.contact_person.data, email=form.email.data,
            phone=form.phone.data, address=form.address.data, gst_no=form.gst_no.data))
        db.session.commit(); flash('Supplier added.', 'success')
        return redirect(url_for('purchasing.vendors'))
    return render_template('purchasing/add_vendor.html', form=form)


@purchasing_bp.route('/vendors/view/<uuid:vendor_id>')
@login_required
def view_vendor(vendor_id):
    return render_template('purchasing/view_vendor.html',
                           vendor=Supplier.for_org(_oid()).filter_by(id=vendor_id).first_or_404())


@purchasing_bp.route('/vendors/items/<uuid:vendor_id>')
@login_required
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
        vendor.name = form.name.data; vendor.contact_person = form.contact_person.data
        vendor.email = form.email.data; vendor.phone = form.phone.data
        vendor.address = form.address.data; vendor.gst_no = form.gst_no.data
        db.session.commit(); flash('Supplier updated.', 'success')
        return redirect(url_for('purchasing.vendors'))
    return render_template('purchasing/edit_vendor.html', form=form, vendor=vendor)


@purchasing_bp.route('/vendors/delete/<uuid:vendor_id>', methods=['POST'])
@login_required
@permission_required(P.VENDOR_DELETE)
def delete_vendor(vendor_id):
    vendor = Supplier.for_org(_oid()).filter_by(id=vendor_id).first_or_404()
    db.session.delete(vendor); db.session.commit()
    flash('Supplier deleted.', 'success')
    return redirect(url_for('purchasing.vendors'))


# ── Purchase Orders ───────────────────────────────────────────────────────────

@purchasing_bp.route('/purchase-orders')
@login_required
def purchase_orders():
    org_id = _oid()
    return render_template('purchasing/purchase_order.html',
        purchase_orders=PurchaseRecord.for_org(org_id).order_by(PurchaseRecord.created_at.desc()).all(),
        vendors=Supplier.for_org(org_id).all())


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
        form.supplier_id.choices = [(str(v.id), v.name)]; form.supplier_id.data = str(v.id)
    else:
        form.supplier_id.choices = [(str(v.id), v.name)
                                  for v in Supplier.for_org(org_id).order_by(Supplier.name).all()]
    form.project_id.choices = ([("0", 'Select Project')] +
                                [(str(p.id), p.name) for p in Project.for_org(org_id).all()])
    if not form.po_number.data:
        now = datetime.now()
        form.po_number.data = (f'PO-{now.strftime("%Y%m")}-'
                               f'{PurchaseRecord.for_org(org_id).count() + 1:04d}')
    
    # Get request_ids from query params (for batch PO creation)
    request_ids_str = request.args.get('request_ids', '')
    request_ids = []
    if request_ids_str:
        try:
            request_ids = [uuid.UUID(r.strip()) for r in request_ids_str.split(',') if r.strip()]
        except Exception:
            pass
    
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
        po = PurchaseRecord(
            organization_id=org_id, 
            po_number=form.po_number.data,
            supplier_id=uuid.UUID(form.supplier_id.data),
            project_id=uuid.UUID(form.project_id.data) if form.project_id.data != "0" else None,
            project_name=form.project_name.data, 
            company=form.company.data,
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
        if request.form.get('action') == 'send':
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
def view_purchase_order(po_id):
    po = PurchaseRecord.for_org(_oid()).filter_by(id=po_id).first_or_404()
    return render_template('purchasing/view_purchase_order.html', po=po,
                           items=json.loads(po.items_json) if po.items_json else [])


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
    form.supplier_id.choices  = [(str(v.id), v.name) for v in Supplier.for_org(org_id).all()]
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
        po.supplier_id = uuid.UUID(form.supplier_id.data)
        po.project_id = uuid.UUID(form.project_id.data) if form.project_id.data != "0" else None
        po.project_name = form.project_name.data; po.company = form.company.data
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
        PurchaseOrderItem.query.filter_by(purchase_record_id=po_id).delete()
        db.session.delete(po); db.session.commit()
        flash('Purchase order deleted.', 'success')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Error deleting PO {po_id}: {e}')
        flash('Error deleting purchase order.', 'danger')
    return redirect(url_for('purchasing.purchase_orders'))


@purchasing_bp.route('/purchase-orders/download/<uuid:po_id>')
@login_required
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
def cancel_purchase_order(po_id):
    po = PurchaseRecord.for_org(_oid()).filter_by(id=po_id).first_or_404()
    if po.status not in ('draft', 'submitted'):
        flash('Only draft or sent purchase orders can be cancelled.', 'warning')
        return redirect(url_for('purchasing.view_purchase_order', po_id=po_id))
    po.status = 'cancelled'
    db.session.commit()
    flash(f'Purchase order {po.po_number} has been cancelled.', 'info')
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
    po.status = 'received'; po.received_date = datetime.utcnow()
    po.received_by = current_user.id
    if po.items_json:
        for item_data in json.loads(po.items_json):
            item_id = item_data.get('item_id')
            if not item_id: continue
            inv = InventoryItem.for_org(org_id).filter_by(id=uuid.UUID(str(item_id))).first()
            if inv:
                qty = float(item_data.get('quantity', 0))
                inv.quantity += qty
                db.session.add(StockTransaction(
                    organization_id=org_id, inventory_item_id=inv.id, type='inbound', quantity=qty,
                    performed_by=current_user.id, reason=f'Received from PO #{po.po_number}',
                    approved=True, approved_by=current_user.id))
    db.session.commit()
    flash('Purchase order marked as received and inventory updated.', 'success')
    return redirect(url_for('purchasing.purchase_orders'))


@purchasing_bp.route('/purchase-orders/api')
@purchasing_bp.route('/get_purchase_orders')
@login_required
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
def bills():
    org_id = _oid()
    all_bills = Bill.for_org(org_id).order_by(Bill.date.desc()).all()
    pos = PurchaseRecord.for_org(org_id).all()

    paid_amount = 0.0
    pending_amount = 0.0
    for b in all_bills:
        total = float(b.total_amount or 0)
        status = (b.payment_status or 'pending').lower()
        if status == 'paid':
            paid_amount += total
        elif status == 'partial':
            p_paid = float(b.amount_paid or 0)
            if p_paid <= 0 or p_paid > total:
                p_paid = round(total / 2.0, 2)
            paid_amount += p_paid
            pending_amount += max(total - p_paid, 0.0)
        else:
            pending_amount += total

    # Include unbilled PO balances in pending amount
    for po in pos:
        po_tot = float(po.total_amount or 0)
        billed_on_po = sum(float(b.total_amount or 0) for b in all_bills if b.purchase_record_id == po.id)
        if po_tot > billed_on_po:
            pending_amount += (po_tot - billed_on_po)

    total_po_amount = sum(float(po.total_amount or 0) for po in pos)
    total_billed = sum(float(b.total_amount or 0) for b in all_bills)

    return render_template('purchasing/bills.html',
        bills=all_bills,
        vendors=Supplier.for_org(org_id).all(),
        pending_amount=pending_amount,
        paid_amount=paid_amount,
        total_po_amount=total_po_amount,
        total_billed=total_billed,
    )


@purchasing_bp.route('/bills/add', methods=['GET', 'POST'])
@login_required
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

    if form.validate_on_submit():
        subtotal_raw = request.form.get('subtotal')
        tax_val = float(form.tax.data or 0)
        shipping_val = float(form.shipping.data or 0)
        total_val = float(form.total_amount.data or 0)
        if subtotal_raw is not None and subtotal_raw.strip() != '':
            subtotal_val = float(subtotal_raw or 0)
            if total_val == subtotal_val or total_val == 0:
                total_val = subtotal_val + tax_val + shipping_val

        paid_val = 0.0
        if form.payment_status.data == 'paid':
            paid_val = total_val
        elif form.payment_status.data == 'partial':
            paid_val = float(form.amount_paid.data or 0)
            if paid_val <= 0:
                paid_val = round(total_val / 2.0, 2)

        db.session.add(Bill(
            organization_id=org_id, 
            supplier_id=uuid.UUID(form.supplier_id.data),
            purchase_record_id=uuid.UUID(form.purchase_record_id.data) if form.purchase_record_id.data and form.purchase_record_id.data != "0" else None,
            date=form.date.data, bill_number=form.bill_number.data,
            total_amount=total_val, tax=tax_val,
            shipping=shipping_val, payment_status=form.payment_status.data,
            amount_paid=paid_val,
            payment_method=form.payment_method.data if form.payment_status.data in ('paid', 'partial') else None,
            payment_date=form.payment_date.data if form.payment_status.data in ('paid', 'partial') else None,
            notes=form.notes.data, file_path=_save_bill_file(form.bill_file.data),
        ))
        db.session.commit(); flash('Bill added.', 'success')
        return redirect(url_for('purchasing.bills'))
    return render_template('purchasing/add_bill.html',
                           form=form, vendors=vendors, purchase_orders=pos)


@purchasing_bp.route('/bills/view/<uuid:bill_id>')
@login_required
def view_bill(bill_id):
    return render_template('purchasing/view_bill.html',
                           bill=Bill.for_org(_oid()).filter_by(id=bill_id).first_or_404())


@purchasing_bp.route('/bills/edit/<uuid:bill_id>', methods=['GET', 'POST'])
@login_required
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

    if form.validate_on_submit():
        if form.bill_file.data:
            from app.services.storage import StorageService
            if bill.file_path and '/' in bill.file_path:
                StorageService.delete_file('bills', bill.file_path)
            bill.file_path = _save_bill_file(form.bill_file.data)
        
        subtotal_raw = request.form.get('subtotal')
        tax_val = float(form.tax.data or 0)
        shipping_val = float(form.shipping.data or 0)
        total_val = float(form.total_amount.data or 0)
        if subtotal_raw is not None and subtotal_raw.strip() != '':
            subtotal_val = float(subtotal_raw or 0)
            if total_val == subtotal_val or total_val == 0:
                total_val = subtotal_val + tax_val + shipping_val

        paid_val = 0.0
        if form.payment_status.data == 'paid':
            paid_val = total_val
        elif form.payment_status.data == 'partial':
            paid_val = float(form.amount_paid.data or 0)
            if paid_val <= 0:
                paid_val = round(total_val / 2.0, 2)

        bill.supplier_id = uuid.UUID(form.supplier_id.data)
        bill.purchase_record_id = uuid.UUID(form.purchase_record_id.data) if form.purchase_record_id.data and form.purchase_record_id.data != "0" else None
        bill.date = form.date.data; bill.bill_number = form.bill_number.data
        bill.total_amount = total_val; bill.tax = tax_val
        bill.shipping = shipping_val; bill.payment_status = form.payment_status.data
        bill.amount_paid = paid_val
        bill.payment_method = (form.payment_method.data
                               if form.payment_status.data in ('paid', 'partial') else None)
        bill.payment_date   = (form.payment_date.data
                               if form.payment_status.data in ('paid', 'partial') else None)
        bill.notes = form.notes.data
        db.session.commit(); flash('Bill updated.', 'success')
        return redirect(url_for('purchasing.bills'))
    return render_template('purchasing/edit_bill.html', form=form, bill=bill, purchase_orders=pos)


@purchasing_bp.route('/bills/delete/<uuid:bill_id>', methods=['POST'])
@login_required
@roles_required('admin')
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
def financial_dashboard():
    org_id = _oid()
    all_bills = Bill.for_org(org_id).all()
    vendors   = Supplier.for_org(org_id).all()
    pos       = PurchaseRecord.for_org(org_id).all()

    paid_count = 0
    partial_count = 0
    pending_count = 0

    paid_amount = 0.0
    partial_paid_amount = 0.0
    partial_pending_amount = 0.0
    bills_pending_amount = 0.0

    for b in all_bills:
        total = float(b.total_amount or 0)
        status = (b.payment_status or 'pending').lower()
        if status == 'paid':
            paid_count += 1
            paid_amount += total
        elif status == 'partial':
            partial_count += 1
            p_paid = float(b.amount_paid or 0)
            if p_paid <= 0 or p_paid > total:
                p_paid = round(total / 2.0, 2)
            p_pending = max(total - p_paid, 0.0)
            partial_paid_amount += p_paid
            partial_pending_amount += p_pending
            paid_amount += p_paid
        else: # pending
            pending_count += 1
            bills_pending_amount += total

    # Add unbilled PO balances into pending amount
    po_unbilled_pending = 0.0
    for po in pos:
        po_tot = float(po.total_amount or 0)
        billed_on_po = sum(float(b.total_amount or 0) for b in all_bills if b.purchase_record_id == po.id)
        if po_tot > billed_on_po:
            po_unbilled_pending += (po_tot - billed_on_po)

    # Total pending amount = unpaid bills + unpaid remainder of partial bills + unbilled POs
    pending_amount = bills_pending_amount + partial_pending_amount + po_unbilled_pending

    # Total expenses = all payments made + all pending liabilities
    total_expenses = paid_amount + pending_amount
    payment_rate = int((paid_amount / total_expenses) * 100) if total_expenses > 0 else 0

    months, monthly_expenses = [], []
    now = datetime.now()
    for i in range(11, -1, -1):
        md  = (now.replace(day=1) - timedelta(days=i * 30)).replace(day=1)
        months.append(md.strftime('%b %Y'))
        me  = (md.replace(day=28) + timedelta(days=4)).replace(day=1)
        end = me - timedelta(days=1) if i > 0 else now
        monthly_expenses.append(sum(
            float(b.total_amount or 0) for b in all_bills if md.date() <= b.date <= end.date()))

    return render_template('reports/financial_dashboard.html',
        total_expenses=total_expenses,
        pending_amount=pending_amount,
        paid_amount=paid_amount,
        partial_paid_amount=partial_paid_amount,
        partial_pending_amount=partial_pending_amount,
        partial_count=partial_count,
        payment_rate=payment_rate,
        paid_count=paid_count,
        pending_count=pending_count,
        months=months, monthly_expenses=monthly_expenses,
        vendor_names=[v.name for v in vendors],
        vendor_expenses=[sum(float(po.total_amount or 0) for po in pos if po.supplier_id == v.id)
                         for v in vendors],
        recent_bills=Bill.for_org(org_id).order_by(Bill.date.desc()).limit(10).all(),
        vendors=vendors)


# ── Projects ──────────────────────────────────────────────────────────────────

@purchasing_bp.route('/projects', methods=['GET'])
@login_required
def projects():
    return jsonify([{'id': str(p.id), 'name': p.name}
                    for p in Project.for_org(_oid()).order_by(Project.name).all()])


@purchasing_bp.route('/projects/add', methods=['POST'])
@login_required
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
