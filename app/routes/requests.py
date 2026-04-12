"""Item requests blueprint — all queries scoped to g.org."""
import json
from datetime import date, datetime

from flask import (Blueprint, current_app, flash, g,
                   redirect, render_template, request, url_for)
from flask_login import current_user, login_required

from app.decorators import permission_required, roles_required
from app.extensions import db
from app.forms import NewItemRequestForm, PurchaseOrderForm
from app.models import (Category, Inventory, NewItemRequest,
                        Project, PurchaseOrder, PurchaseOrderItem, Vendor)
from app.rbac import P
from app.services.mailer import notify_new_request, notify_status_change

requests_bp = Blueprint('requests', __name__)


def _oid():
    return g.org.id


# ── List / view requests ──────────────────────────────────────────────────────

@requests_bp.route('/item-requests')
@login_required
def view_requests():
    my_requests = NewItemRequest.for_org(_oid()).filter_by(
        requester_id=current_user.id
    ).filter(NewItemRequest.status != 'completed').order_by(
        NewItemRequest.date_requested.desc()
    ).all()

    pending_requests = []
    all_requests     = []

    # Roles with approval power see all requests
    if current_user.has_permission(P.REQUEST_APPROVE):
        pending_requests = NewItemRequest.for_org(_oid()).filter_by(
            status='new').order_by(NewItemRequest.date_requested.desc()).all()
        all_requests = NewItemRequest.for_org(_oid()).filter(
            NewItemRequest.status != 'completed'
        ).order_by(NewItemRequest.date_requested.desc()).all()
    else:
        all_requests = my_requests

    from app.models import User
    requesters = (User.query.filter_by(org_id=_oid()).order_by(User.name).all()
                  if current_user.has_permission(P.REQUEST_APPROVE) else [])

    return render_template('item_requests/view_requests.html',
        my_requests=my_requests, pending_requests=pending_requests,
        all_requests=all_requests, requesters=requesters)


@requests_bp.route('/item-requests/<int:request_id>')
@login_required
def view_request(request_id):
    item_request = NewItemRequest.for_org(_oid()).filter_by(
        id=request_id).first_or_404()
    # Owner OR someone with approve/view permission
    if (current_user.id != item_request.requester_id and
            not current_user.has_any_permission(P.REQUEST_APPROVE, P.REQUEST_VIEW)):
        flash('Access denied.', 'danger')
        return redirect(url_for('requests.view_requests'))
    return render_template('item_requests/view_request_details.html',
                           request=item_request)


# ── Create request ────────────────────────────────────────────────────────────

@requests_bp.route('/item-requests/create', methods=['GET', 'POST'])
@login_required
@permission_required(P.REQUEST_CREATE)
def create_request():
    form = _request_form()
    if request.method == 'POST':
        try:
            item_count = int(request.form.get('item_count', 1))
        except ValueError:
            flash('Invalid number of items.', 'danger')
            return redirect(url_for('requests.create_request'))
        created = 0
        for i in range(1, item_count + 1):
            item_name   = request.form.get(f'item_name_{i}')
            category_id = request.form.get(f'category_id_{i}')
            vendor_id   = request.form.get(f'vendor_id_{i}')
            quantity    = request.form.get(f'quantity_{i}')
            reason      = request.form.get(f'reason_{i}')
            if not all([item_name, category_id, vendor_id, quantity, reason]):
                continue
            try:
                db.session.add(NewItemRequest(
                    org_id=_oid(),
                    item_name=item_name,
                    catalog_number=request.form.get(f'catalog_number_{i}'),
                    category_id=int(category_id), vendor_id=int(vendor_id),
                    quantity=float(quantity),
                    unit_price=float(request.form.get(f'unit_price_{i}') or 0) or None,
                    tax=float(request.form.get(f'tax_{i}', 0) or 0),
                    urgency=request.form.get(f'urgency_{i}', 'normal'),
                    reason=reason,
                    specifications=request.form.get(f'specifications_{i}'),
                    project_id=(int(request.form.get(f'project_id_{i}'))
                                if request.form.get(f'project_id_{i}') else None),
                    company=request.form.get(f'company_{i}'),
                    requester_id=current_user.id, status='new',
                ))
                created += 1
            except Exception as e:
                current_app.logger.warning(f'Skipping request #{i}: {e}')
        db.session.commit()
        flash(f'{created} item request(s) submitted.', 'success')
        for req in NewItemRequest.for_org(_oid()).filter_by(
                requester_id=current_user.id, status='new'
        ).order_by(NewItemRequest.id.desc()).limit(created).all():
            notify_new_request(req)
        return redirect(url_for('requests.view_requests'))
    return render_template('item_requests/batch_request.html', form=form)


# ── Approve / Deny (admin, lab_manager, purchase_manager hold REQUEST_APPROVE) ─

@requests_bp.route('/item-requests/<int:request_id>/approve', methods=['POST'])
@login_required
@permission_required(P.REQUEST_APPROVE)
def approve_request(request_id):
    item_request = NewItemRequest.for_org(_oid()).filter_by(
        id=request_id).first_or_404()
    if item_request.status != 'new':
        flash('This request has already been processed.', 'warning')
        return redirect(url_for('requests.view_request', request_id=request_id))
    item_request.status = 'approved'
    item_request.approved_by_id = current_user.id
    item_request.date_approved  = datetime.utcnow()
    db.session.commit(); flash('Request approved.', 'success')
    notify_status_change(item_request, old_status='new')
    return redirect(url_for('requests.view_request', request_id=request_id))


@requests_bp.route('/item-requests/<int:request_id>/deny', methods=['POST'])
@login_required
@permission_required(P.REQUEST_APPROVE)
def deny_request(request_id):
    item_request = NewItemRequest.for_org(_oid()).filter_by(
        id=request_id).first_or_404()
    if item_request.status != 'new':
        flash('This request has already been processed.', 'warning')
        return redirect(url_for('requests.view_request', request_id=request_id))
    item_request.status = 'denied'
    item_request.approved_by_id = current_user.id
    item_request.date_approved  = datetime.utcnow()
    db.session.commit(); flash('Request denied.', 'success')
    notify_status_change(item_request, old_status='new')
    return redirect(url_for('requests.view_request', request_id=request_id))


# ── Edit / Delete request ─────────────────────────────────────────────────────

@requests_bp.route('/item-requests/<int:request_id>/edit', methods=['GET', 'POST'])
@login_required
def edit_request(request_id):
    item_request = NewItemRequest.for_org(_oid()).filter_by(
        id=request_id).first_or_404()
    is_owner = (current_user.id == item_request.requester_id)
    can_edit = current_user.has_any_permission(P.REQUEST_APPROVE, P.REQUEST_CREATE)
    if not (is_owner or can_edit):
        flash('Access denied.', 'danger')
        return redirect(url_for('requests.view_requests'))
    if item_request.status != 'new':
        flash('Only new requests can be edited.', 'warning')
        return redirect(url_for('requests.view_request', request_id=request_id))
    form = _request_form(obj=item_request)
    if form.validate_on_submit():
        item_request.item_name      = form.item_name.data
        item_request.catalog_number = form.catalog_number.data
        item_request.category_id    = form.category_id.data
        item_request.vendor_id      = form.vendor_id.data
        item_request.quantity       = form.quantity.data
        item_request.unit_price     = form.unit_price.data
        item_request.tax            = form.tax.data
        item_request.urgency        = form.urgency.data
        item_request.reason         = form.reason.data
        item_request.specifications = form.specifications.data
        db.session.commit(); flash('Request updated.', 'success')
        return redirect(url_for('requests.view_request', request_id=request_id))
    return render_template('item_requests/edit_request.html',
                           form=form, item_request=item_request)


@requests_bp.route('/item-requests/<int:request_id>/delete', methods=['POST'])
@login_required
def delete_request(request_id):
    item_request = NewItemRequest.for_org(_oid()).filter_by(
        id=request_id).first_or_404()
    is_owner = (current_user.id == item_request.requester_id)
    can_delete = current_user.has_permission(P.REQUEST_DELETE)
    if not (is_owner or can_delete):
        flash('Access denied.', 'danger')
        return redirect(url_for('requests.view_requests'))
    if item_request.status not in ('new', 'approved'):
        flash('This request cannot be deleted in its current state.', 'warning')
        return redirect(url_for('requests.view_request', request_id=request_id))
    db.session.delete(item_request); db.session.commit()
    flash('Request deleted.', 'success')
    return redirect(url_for('requests.view_requests'))


# ── PO creation from request ──────────────────────────────────────────────────

@requests_bp.route('/item-requests/<int:request_id>/create-po')
@login_required
@permission_required(P.PO_CREATE)
def create_po_from_request(request_id):
    req = NewItemRequest.for_org(_oid()).filter_by(id=request_id).first_or_404()
    if req.status != 'approved':
        flash('Only approved requests can be converted to purchase orders.', 'warning')
        return redirect(url_for('requests.view_request', request_id=request_id))
    try:
        unit_price = req.unit_price or 0; tax = req.tax or 0
        subtotal = unit_price * req.quantity
        total    = subtotal * (1 + tax / 100)
        po = PurchaseOrder(
            org_id=_oid(),
            po_number=(f'PO-{date.today().strftime("%Y%m")}-'
                       f'{PurchaseOrder.for_org(_oid()).count() + 1:04d}'),
            vendor_id=req.vendor_id, date=date.today(), status='draft',
            subtotal=subtotal, tax=tax * subtotal / 100,
            total=total, company=req.company,
        )
        db.session.add(po); db.session.flush()
        # Mark request with PO ID and set po_status to 'draft'
        req.purchase_order_id = po.id
        req.po_status = 'draft'
        # Keep status as 'approved' until PO is submitted
        existing = Inventory.for_org(_oid()).filter_by(
            item_name=req.item_name).first()
        if not existing:
            existing = Inventory(
                org_id=_oid(), item_name=req.item_name,
                catalog_number=req.catalog_number,
                category_id=req.category_id, vendor_id=req.vendor_id,
                quantity_in_stock=0, unit_price=unit_price)
            db.session.add(existing); db.session.flush()
        db.session.add(PurchaseOrderItem(
            po_id=po.id, item_id=existing.id, item_name=req.item_name,
            quantity=req.quantity, unit_price=unit_price,
            total_price=unit_price * req.quantity,
            notes=f'From item request #{req.id}'))
        po.items_json = json.dumps([{
            'item_name': req.item_name, 'catalog_number': req.catalog_number,
            'quantity': req.quantity, 'unit_price': unit_price,
            'tax': tax, 'total': total}])
        db.session.commit()
        flash('Purchase order created as draft from request.', 'success')
        return redirect(url_for('purchasing.view_purchase_order', po_id=po.id))
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'PO from request error: {e}')
        flash('Error creating purchase order.', 'danger')
        return redirect(url_for('requests.view_requests'))


@requests_bp.route('/item-requests/purchase-order-request')
@login_required
def purchase_order_request():
    ids_str = request.args.get('request_ids', '')
    if not ids_str:
        flash('No item requests selected.', 'warning')
        return redirect(url_for('requests.view_requests'))
    try:
        ids = [int(r) for r in ids_str.split(',') if r.strip().isdigit()]
    except Exception:
        flash('Invalid request IDs.', 'danger')
        return redirect(url_for('requests.view_requests'))
    item_requests = NewItemRequest.for_org(_oid()).filter(
        NewItemRequest.id.in_(ids)).all()
    if not item_requests:
        flash('No valid item requests found.', 'warning')
        return redirect(url_for('requests.view_requests'))
    form = PurchaseOrderForm()
    form.vendor_id.choices  = [(v.id, v.name) for v in Vendor.for_org(_oid()).all()]
    form.project_id.choices = ([(0, 'Select Project')] +
                                [(p.id, p.name) for p in Project.for_org(_oid()).all()])
    now = datetime.now()
    form.po_number.data = (f'PO-{now.strftime("%Y%m")}-'
                           f'{PurchaseOrder.for_org(_oid()).count() + 1:04d}')
    vendor_ids = {r.vendor_id for r in item_requests if r.vendor_id}
    if len(vendor_ids) == 1: form.vendor_id.data = next(iter(vendor_ids))
    project_ids = {r.project_id for r in item_requests if r.project_id}
    if len(project_ids) == 1: form.project_id.data = next(iter(project_ids))
    return render_template('item_requests/purchase_order_request.html',
                           item_requests=item_requests, form=form, request_ids=ids_str)


@requests_bp.route('/item-requests/<int:request_id>/update-status', methods=['POST'])
@login_required
@permission_required(P.REQUEST_APPROVE)
def update_request_status(request_id):
    item_request = NewItemRequest.for_org(_oid()).filter_by(
        id=request_id).first_or_404()
    new_status = request.form.get('status')
    if new_status not in ('new', 'approved', 'ordered', 'received', 'denied'):
        flash('Invalid status.', 'danger')
        return redirect(url_for('requests.view_request', request_id=request_id))
    old_status = item_request.status
    item_request.status = new_status
    if new_status in ('approved', 'denied'):
        item_request.approved_by_id = current_user.id
        item_request.date_approved  = datetime.utcnow()
    if new_status == 'received':
        item_request.date_received = datetime.utcnow()
    db.session.commit(); flash('Request status updated.', 'success')
    notify_status_change(item_request, old_status=old_status)
    if new_status == 'received':
        return redirect(url_for('requests.add_to_inventory_prompt',
                                request_id=request_id))
    return redirect(url_for('requests.view_request', request_id=request_id))


@requests_bp.route('/item-requests/<int:request_id>/mark-received', methods=['POST'])
@login_required
@permission_required(P.INVENTORY_CREATE)
def mark_request_received(request_id):
    """Mark a request as received and redirect to add to inventory."""
    item_request = NewItemRequest.for_org(_oid()).filter_by(
        id=request_id).first_or_404()
    
    if item_request.status != 'ordered':
        flash('Only ordered requests can be marked as received.', 'warning')
        return redirect(url_for('requests.view_request', request_id=request_id))
    
    old_status = item_request.status
    item_request.status = 'received'
    item_request.date_received = datetime.utcnow()
    db.session.commit()
    
    flash('Request marked as received. Please add to inventory.', 'success')
    notify_status_change(item_request, old_status=old_status)
    
    return redirect(url_for('requests.add_to_inventory_prompt', request_id=request_id))


def update_requests_on_po_submit(po_id):
    """
    Helper function to update all requests linked to a PO when it's submitted.
    Called from purchasing routes when PO status changes to 'sent' or 'submitted'.
    """
    requests = NewItemRequest.for_org(_oid()).filter_by(
        purchase_order_id=po_id, status='approved'
    ).all()
    
    for req in requests:
        req.status = 'ordered'
        req.po_status = 'submitted'
    
    db.session.commit()
    return len(requests)


@requests_bp.route('/item-requests/<int:request_id>/add-to-inventory',
                   methods=['GET', 'POST'])
@login_required
@permission_required(P.INVENTORY_CREATE)
def add_to_inventory_prompt(request_id):
    from app.forms import InventoryForm
    from app.models import StorageLocation

    item_request = NewItemRequest.for_org(_oid()).filter_by(
        id=request_id).first_or_404()
    if item_request.status != 'received':
        flash('Only received requests can be added to inventory.', 'warning')
        return redirect(url_for('requests.view_request', request_id=request_id))

    form = InventoryForm()
    form.category_id.choices = [(c.id, c.name)
                                for c in Category.for_org(_oid()).all()]
    form.vendor_id.choices   = [(v.id, v.name)
                                for v in Vendor.for_org(_oid()).order_by(Vendor.name).all()]
    form.location.choices    = [(l.name, l.name)
                                for l in StorageLocation.for_org(_oid()).order_by(
                                    StorageLocation.name).all()]

    if request.method == 'GET':
        form.item_name.data         = item_request.item_name
        form.catalog_number.data    = item_request.catalog_number or ''
        form.category_id.data       = item_request.category_id
        form.vendor_id.data         = item_request.vendor_id
        form.quantity_in_stock.data = item_request.quantity
        form.unit_price.data        = item_request.unit_price
        form.company.data           = item_request.company or ''
        form.min_stock_alert.data   = 5

    if form.validate_on_submit():
        location_val = request.form.get('location', '').strip()
        existing = Inventory.for_org(_oid()).filter_by(
            item_name=form.item_name.data).first()
        if existing:
            existing.quantity_in_stock += form.quantity_in_stock.data
            db.session.commit()
            flash(f'"{existing.item_name}" already exists. '
                  f'Quantity updated to {existing.quantity_in_stock}.', 'success')
        else:
            db.session.add(Inventory(
                org_id=_oid(),
                item_name=form.item_name.data,
                catalog_number=form.catalog_number.data,
                category_id=form.category_id.data,
                vendor_id=form.vendor_id.data,
                quantity_in_stock=form.quantity_in_stock.data,
                pack_size=form.pack_size.data,
                location=location_val,
                unit_price=form.unit_price.data,
                expiry_date=form.expiry_date.data,
                min_stock_alert=form.min_stock_alert.data,
                company=form.company.data,
            ))
            db.session.commit()
            flash(f'"{form.item_name.data}" added to inventory.', 'success')
        
        # Mark request as completed and remove from active list
        item_request.status = 'completed'
        db.session.commit()
        
        return redirect(url_for('requests.view_requests'))

    return render_template('item_requests/add_to_inventory.html',
                           form=form, item_request=item_request)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _request_form(**kwargs):
    form = NewItemRequestForm(**kwargs)
    form.category_id.choices = [(c.id, c.name) for c in Category.for_org(_oid()).all()]
    form.vendor_id.choices   = [(v.id, v.name) for v in Vendor.for_org(_oid()).all()]
    form.project_id.choices  = [(p.id, p.name) for p in Project.for_org(_oid()).all()]
    return form
