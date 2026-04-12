"""Purchasing blueprint — all queries scoped to g.org."""
import json
import os
import uuid
from datetime import date, datetime, timedelta
from io import BytesIO

from flask import (Blueprint, current_app, flash, g, jsonify,
                   redirect, render_template, request, send_file, url_for)
from flask_login import current_user, login_required
from werkzeug.utils import secure_filename

from app.decorators import permission_required, roles_required
from app.extensions import db
from app.forms import BillForm, PurchaseOrderForm, VendorForm
from app.models import (Bill, Inventory, Project, PurchaseOrder,
                        PurchaseOrderItem, StockMovement, SystemSettings, Vendor)
from app.rbac import P

purchasing_bp = Blueprint('purchasing', __name__)


def _oid():
    return g.org.id


# ── Vendors ───────────────────────────────────────────────────────────────────

@purchasing_bp.route('/vendors')
@login_required
def vendors():
    return render_template('purchasing/vendors.html',
                           vendors=Vendor.for_org(_oid()).order_by(Vendor.name).all())


@purchasing_bp.route('/vendors/add', methods=['GET', 'POST'])
@login_required
@permission_required(P.VENDOR_CREATE)
def add_vendor():
    form = VendorForm()
    if form.validate_on_submit():
        if Vendor.for_org(_oid()).filter(
                db.func.lower(Vendor.name) == form.name.data.strip().lower()).first():
            flash('A vendor with this name already exists.', 'warning')
            return render_template('purchasing/add_vendor.html', form=form)
        db.session.add(Vendor(
            org_id=_oid(), name=form.name.data,
            contact_person=form.contact_person.data, email=form.email.data,
            phone=form.phone.data, address=form.address.data, gst_no=form.gst_no.data))
        db.session.commit(); flash('Vendor added.', 'success')
        return redirect(url_for('purchasing.vendors'))
    return render_template('purchasing/add_vendor.html', form=form)


@purchasing_bp.route('/vendors/view/<int:vendor_id>')
@login_required
def view_vendor(vendor_id):
    return render_template('purchasing/view_vendor.html',
                           vendor=Vendor.for_org(_oid()).filter_by(id=vendor_id).first_or_404())


@purchasing_bp.route('/vendors/items/<int:vendor_id>')
@login_required
def view_vendor_items(vendor_id):
    vendor = Vendor.for_org(_oid()).filter_by(id=vendor_id).first_or_404()
    return render_template('purchasing/vendor_items.html', vendor=vendor,
                           items=Inventory.for_org(_oid()).filter_by(vendor_id=vendor_id).all())


@purchasing_bp.route('/vendors/edit/<int:vendor_id>', methods=['GET', 'POST'])
@login_required
@permission_required(P.VENDOR_EDIT)
def edit_vendor(vendor_id):
    vendor = Vendor.for_org(_oid()).filter_by(id=vendor_id).first_or_404()
    form   = VendorForm(obj=vendor)
    if form.validate_on_submit():
        vendor.name = form.name.data; vendor.contact_person = form.contact_person.data
        vendor.email = form.email.data; vendor.phone = form.phone.data
        vendor.address = form.address.data; vendor.gst_no = form.gst_no.data
        db.session.commit(); flash('Vendor updated.', 'success')
        return redirect(url_for('purchasing.vendors'))
    return render_template('purchasing/edit_vendor.html', form=form, vendor=vendor)


@purchasing_bp.route('/vendors/delete/<int:vendor_id>', methods=['POST'])
@login_required
@permission_required(P.VENDOR_DELETE)
def delete_vendor(vendor_id):
    vendor = Vendor.for_org(_oid()).filter_by(id=vendor_id).first_or_404()
    db.session.delete(vendor); db.session.commit()
    flash('Vendor deleted.', 'success')
    return redirect(url_for('purchasing.vendors'))


# ── Purchase Orders ───────────────────────────────────────────────────────────

@purchasing_bp.route('/purchase-orders')
@login_required
def purchase_orders():
    return render_template('purchasing/purchase_order.html',
        purchase_orders=PurchaseOrder.for_org(_oid()).order_by(PurchaseOrder.date.desc()).all(),
        vendors=Vendor.for_org(_oid()).all())


@purchasing_bp.route('/purchase-orders/create', defaults={'vendor_id': None}, methods=['GET', 'POST'])
@purchasing_bp.route('/purchase-orders/create/<int:vendor_id>', methods=['GET', 'POST'])
@login_required
@permission_required(P.PO_CREATE)
def create_purchase_order(vendor_id=None):
    from app.models import NewItemRequest
    
    form = PurchaseOrderForm()
    if vendor_id:
        v = Vendor.for_org(_oid()).filter_by(id=vendor_id).first_or_404()
        form.vendor_id.choices = [(v.id, v.name)]; form.vendor_id.data = v.id
    else:
        form.vendor_id.choices = [(v.id, v.name)
                                  for v in Vendor.for_org(_oid()).order_by(Vendor.name).all()]
    form.project_id.choices = ([(0, 'Select Project')] +
                                [(p.id, p.name) for p in Project.for_org(_oid()).all()])
    if not form.po_number.data:
        now = datetime.now()
        form.po_number.data = (f'PO-{now.strftime("%Y%m")}-'
                               f'{PurchaseOrder.for_org(_oid()).count() + 1:04d}')
    
    # Get request_ids from query params (for batch PO creation)
    request_ids_str = request.args.get('request_ids', '')
    request_ids = []
    if request_ids_str:
        try:
            request_ids = [int(r) for r in request_ids_str.split(',') if r.strip().isdigit()]
        except Exception:
            pass
    
    if form.validate_on_submit():
        items_data, subtotal, tax = _parse_po_items(request.form)
        shipping  = float(form.shipping.data or 0)
        round_off = float(request.form.get('round_off', 0) or 0)
        db.session.add(PurchaseOrder(
            org_id=_oid(), po_number=form.po_number.data,
            vendor_id=form.vendor_id.data,
            project_id=form.project_id.data if form.project_id.data != 0 else None,
            project_name=form.project_name.data, company=form.company.data,
            date=form.date.data, approved_by_id=current_user.id,
            items_json=json.dumps(items_data), subtotal=subtotal, tax=tax,
            shipping=shipping, total=subtotal + tax + shipping + round_off,
            round_off=round_off, status='draft', notes=form.notes.data,
            catalog_number=form.catalog_number.data,
            quotation_number=form.quotation_number.data,
        ))
        db.session.commit()
        po = PurchaseOrder.for_org(_oid()).order_by(PurchaseOrder.id.desc()).first()
        
        # Link item requests to this PO
        if request_ids:
            item_requests = NewItemRequest.for_org(_oid()).filter(
                NewItemRequest.id.in_(request_ids)).all()
            for req in item_requests:
                req.purchase_order_id = po.id
                req.po_status = 'draft'
            db.session.commit()
        
        # If user clicked "Send PO", mark as sent and email admins
        if request.form.get('action') == 'send':
            po.status = 'sent'
            db.session.commit()
            
            # Update linked item requests to 'ordered' status
            from app.routes.requests import update_requests_on_po_submit
            update_requests_on_po_submit(po.id)
            
            from app.services.mailer import notify_po_sent
            notify_po_sent(po)
            flash(f'Purchase order {po.po_number} saved and sent. Admins have been notified.', 'success')
        else:
            flash('Purchase order saved as draft.', 'success')
        return redirect(url_for('purchasing.view_purchase_order', po_id=po.id))
    return render_template('purchasing/create_purchase_order.html',
                           form=form, inventory_items=Inventory.for_org(_oid()).all())


@purchasing_bp.route('/purchase-orders/view/<int:po_id>')
@login_required
def view_purchase_order(po_id):
    po = PurchaseOrder.for_org(_oid()).filter_by(id=po_id).first_or_404()
    return render_template('purchasing/view_purchase_order.html', po=po,
                           items=json.loads(po.items_json) if po.items_json else [])


@purchasing_bp.route('/purchase-orders/edit/<int:po_id>', methods=['GET', 'POST'])
@login_required
@permission_required(P.PO_EDIT)
def edit_purchase_order(po_id):
    po = PurchaseOrder.for_org(_oid()).filter_by(id=po_id).first_or_404()
    if po.status != 'draft':
        flash('Only draft purchase orders can be edited.', 'danger')
        return redirect(url_for('purchasing.view_purchase_order', po_id=po_id))
    form = PurchaseOrderForm(obj=po)
    form.vendor_id.choices  = [(v.id, v.name) for v in Vendor.for_org(_oid()).all()]
    form.project_id.choices = ([(0, 'Select Project')] +
                                [(p.id, p.name) for p in Project.for_org(_oid()).all()])
    po_items = json.loads(po.items_json) if po.items_json else []
    if form.validate_on_submit():
        items_data, subtotal, tax = _parse_po_items(request.form)
        shipping  = float(form.shipping.data or 0)
        round_off = float(request.form.get('round_off', 0) or 0)
        po.vendor_id = form.vendor_id.data
        po.project_id = form.project_id.data if form.project_id.data != 0 else None
        po.project_name = form.project_name.data; po.company = form.company.data
        po.date = form.date.data; po.catalog_number = form.catalog_number.data
        po.quotation_number = form.quotation_number.data; po.shipping = shipping
        po.notes = form.notes.data  # status stays 'draft' — changed via send/cancel actions
        po.items_json = json.dumps(items_data); po.subtotal = subtotal; po.tax = tax
        po.total = subtotal + tax + shipping + round_off
        db.session.commit(); flash('Purchase order updated.', 'success')
        return redirect(url_for('purchasing.view_purchase_order', po_id=po_id))
    return render_template('purchasing/edit_purchase_order.html',
                           form=form, po=po, po_items=po_items)


@purchasing_bp.route('/purchase-orders/delete/<int:po_id>', methods=['POST'])
@login_required
@permission_required(P.PO_DELETE)
def delete_purchase_order(po_id):
    po = PurchaseOrder.for_org(_oid()).filter_by(id=po_id).first_or_404()
    if po.status != 'draft':
        flash('Only draft purchase orders can be deleted.', 'danger')
        return redirect(url_for('purchasing.purchase_orders'))
    if po.bills:
        flash('Cannot delete — purchase order has associated bills.', 'danger')
        return redirect(url_for('purchasing.purchase_orders'))
    try:
        PurchaseOrderItem.query.filter_by(po_id=po_id).delete()
        db.session.delete(po); db.session.commit()
        flash('Purchase order deleted.', 'success')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Error deleting PO {po_id}: {e}')
        flash('Error deleting purchase order.', 'danger')
    return redirect(url_for('purchasing.purchase_orders'))


@purchasing_bp.route('/purchase-orders/download/<int:po_id>')
@login_required
def download_po_pdf(po_id):
    po       = PurchaseOrder.for_org(_oid()).filter_by(id=po_id).first_or_404()
    settings = SystemSettings.query.filter_by(org_id=_oid()).first()
    from app.services.pdf import generate_enhanced_po_pdf
    buffer = generate_enhanced_po_pdf(po, settings, return_data=True)
    return send_file(buffer, as_attachment=True,
                     download_name=f'PO_{po.po_number}.pdf', mimetype='application/pdf')


@purchasing_bp.route('/purchase-orders/send/<int:po_id>', methods=['POST'])
@login_required
@permission_required(P.PO_EDIT)
def send_purchase_order(po_id):
    po = PurchaseOrder.for_org(_oid()).filter_by(id=po_id).first_or_404()
    if po.status != 'draft':
        flash('Only draft purchase orders can be sent.', 'warning')
        return redirect(url_for('purchasing.view_purchase_order', po_id=po_id))
    po.status = 'sent'
    db.session.commit()
    
    # Update linked item requests to 'ordered' status
    from app.routes.requests import update_requests_on_po_submit
    updated_count = update_requests_on_po_submit(po_id)
    
    # Email the admin(s)
    from app.services.mailer import notify_po_sent
    notify_po_sent(po)
    flash(f'Purchase order {po.po_number} has been sent and admins notified.', 'success')
    return redirect(url_for('purchasing.view_purchase_order', po_id=po_id))


@purchasing_bp.route('/purchase-orders/cancel/<int:po_id>', methods=['POST'])
@login_required
def cancel_purchase_order(po_id):
    po = PurchaseOrder.for_org(_oid()).filter_by(id=po_id).first_or_404()
    if po.status not in ('draft', 'sent'):
        flash('Only draft or sent purchase orders can be cancelled.', 'warning')
        return redirect(url_for('purchasing.view_purchase_order', po_id=po_id))
    po.status = 'cancelled'
    db.session.commit()
    flash(f'Purchase order {po.po_number} has been cancelled.', 'info')
    return redirect(url_for('purchasing.view_purchase_order', po_id=po_id))


@purchasing_bp.route('/purchase-orders/receive/<int:po_id>')
@login_required
@permission_required(P.PO_RECEIVE)
def mark_po_received(po_id):
    po = PurchaseOrder.for_org(_oid()).filter_by(id=po_id).first_or_404()
    if po.status != 'sent':
        flash('Only sent purchase orders can be marked as received.', 'warning')
        return redirect(url_for('purchasing.purchase_orders'))
    po.status = 'received'; po.received_date = datetime.utcnow()
    po.received_by_id = current_user.id
    if po.items_json:
        for item_data in json.loads(po.items_json):
            inv = Inventory.for_org(_oid()).filter_by(
                id=item_data.get('item_id')).first()
            if inv:
                qty = float(item_data.get('quantity', 0))
                inv.quantity_in_stock += qty
                db.session.add(StockMovement(
                    org_id=_oid(), item_id=inv.id, change_type='add', quantity=qty,
                    user_id=current_user.id, reason=f'Received from PO #{po.po_number}',
                    approved=True, approved_by_id=current_user.id))
    db.session.commit()
    flash('Purchase order marked as received and inventory updated.', 'success')
    return redirect(url_for('purchasing.purchase_orders'))


@purchasing_bp.route('/purchase-orders/api')
@login_required
def get_purchase_orders_api():
    vendor_id = request.args.get('vendor_id')
    if not vendor_id:
        return jsonify([])
    pos = PurchaseOrder.for_org(_oid()).filter_by(vendor_id=vendor_id).order_by(
        PurchaseOrder.date.desc()).all()
    return jsonify([{'id': po.id, 'po_number': po.po_number,
                     'date': po.date.strftime('%Y-%m-%d')} for po in pos])


# ── Bills ─────────────────────────────────────────────────────────────────────

@purchasing_bp.route('/bills')
@login_required
def bills():
    all_bills = Bill.for_org(_oid()).order_by(Bill.date.desc()).all()

    # Pending = sum of (PO total - bill amount) for bills linked to a PO
    # Falls back to bill amount for bills with no linked PO and pending payment status
    po_pending = sum(
        max(b.purchase_order.total - b.total_amount, 0)
        for b in all_bills if b.purchase_order
    )
    non_po_pending = sum(
        b.total_amount for b in all_bills
        if not b.purchase_order and b.payment_status == 'pending'
    )
    total_po_amount   = sum(b.purchase_order.total for b in all_bills if b.purchase_order)
    total_billed      = sum(b.total_amount for b in all_bills if b.purchase_order)

    return render_template('purchasing/bills.html',
        bills=all_bills,
        vendors=Vendor.for_org(_oid()).all(),
        pending_amount=po_pending + non_po_pending,
        paid_amount=sum(b.total_amount for b in all_bills if b.payment_status == 'paid'),
        total_po_amount=total_po_amount,
        total_billed=total_billed,
    )


@purchasing_bp.route('/bills/add', methods=['GET', 'POST'])
@login_required
def add_bill():
    form    = BillForm()
    vendors = Vendor.for_org(_oid()).order_by(Vendor.name).all()
    pos     = PurchaseOrder.for_org(_oid()).order_by(PurchaseOrder.date.desc()).all()
    form.vendor_id.choices = [(v.id, v.name) for v in vendors]
    form.po_id.choices     = ([(0, 'None')] +
                               [(po.id, f'{po.po_number} - {po.vendor.name}') for po in pos])
    if form.validate_on_submit():
        db.session.add(Bill(
            org_id=_oid(), vendor_id=form.vendor_id.data,
            po_id=form.po_id.data if form.po_id.data and form.po_id.data > 0 else None,
            date=form.date.data, bill_number=form.bill_number.data,
            total_amount=form.total_amount.data, tax=form.tax.data,
            shipping=form.shipping.data, payment_status=form.payment_status.data,
            payment_method=form.payment_method.data if form.payment_status.data == 'paid' else None,
            payment_date=form.payment_date.data if form.payment_status.data == 'paid' else None,
            notes=form.notes.data, file_path=_save_bill_file(form.bill_file.data),
        ))
        db.session.commit(); flash('Bill added.', 'success')
        return redirect(url_for('purchasing.bills'))
    return render_template('purchasing/add_bill.html',
                           form=form, vendors=vendors, purchase_orders=pos)


@purchasing_bp.route('/bills/view/<int:bill_id>')
@login_required
def view_bill(bill_id):
    return render_template('purchasing/view_bill.html',
                           bill=Bill.for_org(_oid()).filter_by(id=bill_id).first_or_404())


@purchasing_bp.route('/bills/edit/<int:bill_id>', methods=['GET', 'POST'])
@login_required
def edit_bill(bill_id):
    bill = Bill.for_org(_oid()).filter_by(id=bill_id).first_or_404()
    form = BillForm(obj=bill)
    form.vendor_id.choices = [(v.id, v.name) for v in Vendor.for_org(_oid()).all()]
    form.po_id.choices     = ([(0, 'None')] +
                               [(po.id, f'PO-{po.po_number} ({po.date.strftime("%Y-%m-%d")})')
                                for po in PurchaseOrder.for_org(_oid()).order_by(
                                    PurchaseOrder.date.desc()).all()])
    if form.validate_on_submit():
        if form.bill_file.data:
            if bill.file_path and os.path.exists(bill.file_path):
                os.remove(bill.file_path)
            bill.file_path = _save_bill_file(form.bill_file.data)
        bill.vendor_id = form.vendor_id.data
        bill.po_id = form.po_id.data if form.po_id.data and form.po_id.data > 0 else None
        bill.date = form.date.data; bill.bill_number = form.bill_number.data
        bill.total_amount = form.total_amount.data; bill.tax = form.tax.data
        bill.shipping = form.shipping.data; bill.payment_status = form.payment_status.data
        bill.payment_method = (form.payment_method.data
                               if form.payment_status.data == 'paid' else None)
        bill.payment_date   = (form.payment_date.data
                               if form.payment_status.data == 'paid' else None)
        bill.notes = form.notes.data
        db.session.commit(); flash('Bill updated.', 'success')
        return redirect(url_for('purchasing.bills'))
    return render_template('purchasing/edit_bill.html', form=form, bill=bill)


@purchasing_bp.route('/bills/delete/<int:bill_id>', methods=['POST'])
@login_required
@roles_required('admin')
def delete_bill(bill_id):
    bill = Bill.for_org(_oid()).filter_by(id=bill_id).first_or_404()
    if bill.file_path and os.path.exists(bill.file_path):
        os.remove(bill.file_path)
    db.session.delete(bill); db.session.commit()
    flash('Bill deleted.', 'success')
    return redirect(url_for('purchasing.bills'))


@purchasing_bp.route('/bills/download/<int:bill_id>')
@login_required
def download_bill_file(bill_id):
    bill = Bill.for_org(_oid()).filter_by(id=bill_id).first_or_404()
    if not bill.file_path or not os.path.exists(bill.file_path):
        flash('Bill file not found.', 'danger')
        return redirect(request.referrer or url_for('purchasing.bills'))
    return send_file(bill.file_path, as_attachment=True,
                     download_name=os.path.basename(bill.file_path))


# ── Financial Dashboard ───────────────────────────────────────────────────────

@purchasing_bp.route('/reports/financial')
@login_required
@permission_required(P.REPORT_FINANCIAL)
def financial_dashboard():
    all_bills = Bill.for_org(_oid()).all()
    vendors   = Vendor.for_org(_oid()).all()
    pos       = PurchaseOrder.for_org(_oid()).all()
    paid_count = sum(1 for b in all_bills if b.payment_status == 'paid')

    # Correct pending: PO total - bill amount (per bill with a linked PO)
    po_pending     = sum(max(b.purchase_order.total - b.total_amount, 0)
                         for b in all_bills if b.purchase_order)
    non_po_pending = sum(b.total_amount for b in all_bills
                         if not b.purchase_order and b.payment_status == 'pending')
    pending_amount = po_pending + non_po_pending
    paid_amount    = sum(b.total_amount for b in all_bills if b.payment_status == 'paid')
    total_expenses = sum(b.total_amount for b in all_bills)

    months, monthly_expenses = [], []
    now = datetime.now()
    for i in range(11, -1, -1):
        md  = (now.replace(day=1) - timedelta(days=i * 30)).replace(day=1)
        months.append(md.strftime('%b %Y'))
        me  = (md.replace(day=28) + timedelta(days=4)).replace(day=1)
        end = me - timedelta(days=1) if i > 0 else now
        monthly_expenses.append(sum(
            b.total_amount for b in all_bills if md.date() <= b.date <= end.date()))

    return render_template('reports/financial_dashboard.html',
        total_expenses=total_expenses,
        pending_amount=pending_amount,
        paid_amount=paid_amount,
        payment_rate=int((paid_count / len(all_bills)) * 100) if all_bills else 0,
        paid_count=paid_count, pending_count=len(all_bills) - paid_count,
        months=months, monthly_expenses=monthly_expenses,
        vendor_names=[v.name for v in vendors],
        vendor_expenses=[sum(po.total for po in pos if po.vendor_id == v.id)
                         for v in vendors],
        recent_bills=Bill.for_org(_oid()).order_by(Bill.date.desc()).limit(10).all(),
        vendors=vendors)


# ── Projects ──────────────────────────────────────────────────────────────────

@purchasing_bp.route('/projects', methods=['GET'])
@login_required
def projects():
    return jsonify([{'id': p.id, 'name': p.name}
                    for p in Project.for_org(_oid()).order_by(Project.name).all()])


@purchasing_bp.route('/projects/add', methods=['POST'])
@login_required
def add_project():
    data = request.json if request.is_json else request.form
    name = data.get('name', '').strip()
    if not name:
        return jsonify({'success': False, 'message': 'Project name required'}), 400
    if Project.for_org(_oid()).filter_by(name=name).first():
        return jsonify({'success': False, 'message': 'Project already exists'}), 400
    project = Project(org_id=_oid(), name=name,
                      description=data.get('description', ''))
    db.session.add(project); db.session.commit()
    return jsonify({'success': True, 'id': project.id, 'name': project.name})

@purchasing_bp.route('/api/vendors/add', methods=['POST'])
@login_required
@permission_required(P.VENDOR_CREATE)
def api_add_vendor():
    data = request.get_json()
    name = (data.get('name') or '').strip()
    if not name:
        return jsonify({'status': 'error', 'message': 'Vendor name required'}), 400
        
    existing = Vendor.for_org(_oid()).filter_by(name=name).first()
    if existing:
        return jsonify({'status': 'error', 'message': 'Vendor already exists'}), 400
        
    vendor = Vendor(
        org_id=_oid(), name=name,
        contact_person=data.get('contact_person'),
        email=data.get('email'), phone=data.get('phone')
    )
    db.session.add(vendor)
    db.session.commit()
    
    return jsonify({
        'status': 'success',
        'vendor': {'id': vendor.id, 'name': vendor.name}
    })

# ── Helpers ───────────────────────────────────────────────────────────────────

def _parse_po_items(form_data):
    items_data, subtotal, tax_total = [], 0.0, 0.0
    for key in form_data:
        if key.startswith('items[') and key.endswith('][item_id]'):
            idx   = key.split('[')[1].split(']')[0]
            qty   = float(form_data.get(f'items[{idx}][quantity]', 0))
            price = float(form_data.get(f'items[{idx}][unit_price]', 0))
            tax_r = float(form_data.get(f'items[{idx}][tax]', 0))
            sub   = qty * price; item_tax = sub * tax_r / 100
            subtotal += sub; tax_total += item_tax
            items_data.append({
                'item_id':       form_data.get(f'items[{idx}][item_id]'),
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
    upload_dir = os.path.join(current_app.config['UPLOAD_FOLDER'], 'bills')
    os.makedirs(upload_dir, exist_ok=True)
    path = os.path.join(upload_dir,
                        f'{uuid.uuid4()}_{secure_filename(file_field.filename)}')
    file_field.save(path)
    return path
