"""Item requests blueprint — all queries scoped to g.org."""
import json
import uuid
from datetime import date, datetime

from flask import (Blueprint, current_app, flash, g,
                   redirect, render_template, request, url_for)
from app.auth import current_user, login_required

from app.decorators import permission_required
from app.extensions import db
from app.forms import NewItemRequestForm, PurchaseOrderForm
from app.models import (Category, InventoryItem, NewItemRequest,
                        Project, PurchaseRecord, PurchaseOrderItem, Supplier, Profile, Location, Membership)
from app.rbac import P
from app.services.mailer import notify_new_request, notify_status_change
from app.services.notifications import push_new_request, push_status_change

requests_bp = Blueprint('requests', __name__, url_prefix='/requests')


def _oid():
    return g.org.id


# ── List / view requests ──────────────────────────────────────────────────────

@requests_bp.route('/item-requests')
@login_required
def view_requests():
    org_id = _oid()
    my_requests = NewItemRequest.for_org(org_id).filter_by(
        requester_id=current_user.id
    ).filter(NewItemRequest.status != 'completed').order_by(
        NewItemRequest.date_requested.desc()
    ).all()

    pending_requests = []
    all_requests     = []

    # Roles with approval power see all requests
    if current_user.has_permission(P.REQUEST_APPROVE):
        pending_requests = NewItemRequest.for_org(org_id).filter_by(
            status='new').order_by(NewItemRequest.date_requested.desc()).all()
        all_requests = NewItemRequest.for_org(org_id).filter(
            NewItemRequest.status != 'completed'
        ).order_by(NewItemRequest.date_requested.desc()).all()
    else:
        all_requests = my_requests

    requesters = (
        Profile.query
        .join(Membership, Membership.user_id == Profile.id)
        .filter(Membership.organization_id == org_id)
        .order_by(Profile.full_name)
        .all()
        if current_user.has_permission(P.REQUEST_APPROVE) else []
    )

    return render_template('item_requests/view_requests.html',
        my_requests=my_requests, pending_requests=pending_requests,
        all_requests=all_requests, requesters=requesters)


@requests_bp.route('/item-requests/<uuid:request_id>')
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
        item_indices_str = request.form.get('item_indices', '')
        if not item_indices_str:
            # Fallback for older form versions
            try:
                item_count = int(request.form.get('item_count', 1))
                indices = [str(i) for i in range(1, item_count + 1)]
            except ValueError:
                flash('Invalid number of items.', 'danger')
                return redirect(url_for('requests.create_request'))
        else:
            indices = [idx.strip() for idx in item_indices_str.split(',') if idx.strip()]

        created_requests = []
        for i in indices:
            item_name   = request.form.get(f'item_name_{i}')
            category_id = request.form.get(f'category_id_{i}')
            vendor_id   = request.form.get(f'vendor_id_{i}')
            quantity    = request.form.get(f'quantity_{i}')
            reason      = request.form.get(f'reason_{i}')
            if not all([item_name, category_id, vendor_id, quantity, reason]):
                continue
            try:
                new_req = NewItemRequest(
                    organization_id=_oid(),
                    item_name=item_name,
                    catalog_number=request.form.get(f'catalog_number_{i}'),
                    category_id=uuid.UUID(category_id), supplier_id=uuid.UUID(vendor_id),
                    quantity=float(quantity),
                    unit_price=float(request.form.get(f'unit_price_{i}') or 0) or None,
                    tax=float(request.form.get(f'tax_{i}', 0) or 0),
                    urgency=request.form.get(f'urgency_{i}', 'normal'),
                    reason=reason,
                    specifications=request.form.get(f'specifications_{i}'),
                    project_id=(uuid.UUID(request.form.get(f'project_id_{i}')))
                                if request.form.get(f'project_id_{i}') and request.form.get(f'project_id_{i}') != "0" else None,
                    company=request.form.get(f'company_{i}'),
                    requester_id=current_user.id, status='new',
                )
                db.session.add(new_req)
                created_requests.append(new_req)
            except Exception as e:
                current_app.logger.warning(f'Skipping request index {i}: {e}')
        
        db.session.commit()
        created = len(created_requests)
        
        if created > 0:
            flash(f'{created} item request(s) submitted.', 'success')
            notify_new_request(created_requests)
            for req in created_requests:
                push_new_request(req)
        else:
            flash('No items were submitted successfully. Please ensure all required fields are filled.', 'warning')
            
        return redirect(url_for('requests.view_requests'))
    return render_template('item_requests/batch_request.html', form=form)


# ── Approve / Deny (admin, lab_manager, purchase_manager hold REQUEST_APPROVE) ─

@requests_bp.route('/item-requests/<uuid:request_id>/approve', methods=['POST'])
@login_required
@permission_required(P.REQUEST_APPROVE)
def approve_request(request_id):
    item_request = NewItemRequest.for_org(_oid()).filter_by(
        id=request_id).first_or_404()
    if item_request.status != 'new':
        flash('This request has already been processed.', 'warning')
        return redirect(url_for('requests.view_request', request_id=request_id))
    item_request.status = 'approved'
    item_request.approved_by = current_user.id
    item_request.date_approved  = datetime.utcnow()
    db.session.commit(); flash('Request approved.', 'success')
    notify_status_change(item_request, old_status='new')
    push_status_change(item_request, new_status='approved')
    return redirect(url_for('requests.view_request', request_id=request_id))


@requests_bp.route('/item-requests/<uuid:request_id>/deny', methods=['POST'])
@login_required
@permission_required(P.REQUEST_APPROVE)
def deny_request(request_id):
    item_request = NewItemRequest.for_org(_oid()).filter_by(
        id=request_id).first_or_404()
    if item_request.status != 'new':
        flash('This request has already been processed.', 'warning')
        return redirect(url_for('requests.view_request', request_id=request_id))
    item_request.status = 'denied'
    item_request.approved_by = current_user.id
    item_request.date_approved  = datetime.utcnow()
    db.session.commit(); flash('Request denied.', 'success')
    notify_status_change(item_request, old_status='new')
    push_status_change(item_request, new_status='denied')
    return redirect(url_for('requests.view_request', request_id=request_id))


# ── Edit / Delete request ─────────────────────────────────────────────────────

@requests_bp.route('/item-requests/<uuid:request_id>/edit', methods=['GET', 'POST'])
@login_required
def edit_request(request_id):
    org_id = _oid()
    item_request = NewItemRequest.for_org(org_id).filter_by(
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
    
    # Manual form population for select fields that were int or renamed
    if request.method == 'GET':
        form.category_id.data = str(item_request.category_id)
        form.supplier_id.data = str(item_request.supplier_id)
        form.project_id.data = str(item_request.project_id) if item_request.project_id else "0"

    if form.validate_on_submit():
        item_request.item_name      = form.item_name.data
        item_request.catalog_number = form.catalog_number.data
        item_request.category_id    = uuid.UUID(form.category_id.data)
        item_request.supplier_id    = uuid.UUID(form.supplier_id.data)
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


@requests_bp.route('/item-requests/<uuid:request_id>/delete', methods=['POST'])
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

@requests_bp.route('/item-requests/<uuid:request_id>/create-po')
@login_required
@permission_required(P.PO_CREATE)
def create_po_from_request(request_id):
    org_id = _oid()
    req = NewItemRequest.for_org(org_id).filter_by(id=request_id).first_or_404()
    if req.status != 'approved':
        flash('Only approved requests can be converted to purchase orders.', 'warning')
        return redirect(url_for('requests.view_request', request_id=request_id))
    try:
        unit_price = float(req.unit_price or 0)
        qty = float(req.quantity or 0)
        tax_rate = float(req.tax or 0)
        subtotal = unit_price * qty
        tax_amount = subtotal * tax_rate / 100
        total = subtotal + tax_amount
        po = PurchaseRecord(
            organization_id=org_id,
            po_number=(f'PO-{date.today().strftime("%Y%m")}-'
                       f'{PurchaseRecord.for_org(org_id).count() + 1:04d}'),
            supplier_id=req.supplier_id,
            created_at=datetime.utcnow(),
            status='draft',
            subtotal=subtotal,
            tax=tax_amount,
            total_amount=total, company=req.company,
        )
        db.session.add(po); db.session.flush()
        # Mark request with PO ID and set po_status to 'draft'
        req.purchase_record_id = po.id
        req.po_status = 'draft'
        # Keep status as 'approved' until PO is submitted
        existing = InventoryItem.for_org(org_id).filter_by(
            name=req.item_name).first()
        if not existing:
            existing = InventoryItem(
                organization_id=org_id, name=req.item_name,
                catalog_number=req.catalog_number,
                category_id=req.category_id, supplier_id=req.supplier_id,
                quantity=0, unit_price=unit_price)
            db.session.add(existing); db.session.flush()
        db.session.add(PurchaseOrderItem(
            purchase_record_id=po.id, inventory_item_id=existing.id, item_name=req.item_name,
            quantity=qty, unit_price=unit_price,
            total_price=unit_price * qty,
            notes=f'From item request #{req.id}'))
        po.items_json = json.dumps([{
            'item_name': req.item_name, 'catalog_number': req.catalog_number,
            'quantity': qty, 'unit_price': unit_price,
            'tax': tax_rate, 'total': total, 'item_id': str(existing.id)}])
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
    org_id = _oid()
    ids_str = request.args.get('request_ids', '')
    if not ids_str:
        flash('No item requests selected.', 'warning')
        return redirect(url_for('requests.view_requests'))
    try:
        ids = [uuid.UUID(r.strip()) for r in ids_str.split(',') if r.strip()]
    except Exception:
        flash('Invalid request IDs.', 'danger')
        return redirect(url_for('requests.view_requests'))
    item_requests = NewItemRequest.for_org(org_id).filter(
        NewItemRequest.id.in_(ids)).all()
    if not item_requests:
        flash('No valid item requests found.', 'warning')
        return redirect(url_for('requests.view_requests'))
    form = PurchaseOrderForm()
    form.supplier_id.choices  = [(str(v.id), v.name) for v in Supplier.for_org(org_id).all()]
    form.project_id.choices = ([("0", 'Select Project')] +
                                [(str(p.id), p.name) for p in Project.for_org(org_id).all()])
    now = datetime.now()
    form.po_number.data = (f'PO-{now.strftime("%Y%m")}-'
                           f'{PurchaseRecord.for_org(org_id).count() + 1:04d}')
    supplier_ids = {r.supplier_id for r in item_requests if r.supplier_id}
    if len(supplier_ids) == 1: form.supplier_id.data = str(next(iter(supplier_ids)))
    project_ids = {r.project_id for r in item_requests if r.project_id}
    if len(project_ids) == 1: form.project_id.data = str(next(iter(project_ids)))
    return render_template('item_requests/purchase_order_request.html',
                           item_requests=item_requests, form=form, request_ids=ids_str)


@requests_bp.route('/item-requests/<uuid:request_id>/update-status', methods=['POST'])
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
        item_request.approved_by = current_user.id
        item_request.date_approved  = datetime.utcnow()
    if new_status == 'received':
        item_request.date_received = datetime.utcnow()
    db.session.commit(); flash('Request status updated.', 'success')
    notify_status_change(item_request, old_status=old_status)
    push_status_change(item_request, new_status=new_status)
    if new_status == 'received':
        return redirect(url_for('requests.add_to_inventory_prompt',
                                request_id=request_id))
    return redirect(url_for('requests.view_request', request_id=request_id))


@requests_bp.route('/item-requests/<uuid:request_id>/mark-received', methods=['POST'])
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
    push_status_change(item_request, new_status='received')
    
    return redirect(url_for('requests.add_to_inventory_prompt', request_id=request_id))


def update_requests_on_po_submit(po_id):
    """
    Helper function to update all requests linked to a PO when it's submitted.
    Called from purchasing routes when PO status changes to 'sent' or 'submitted'.
    """
    requests = NewItemRequest.for_org(_oid()).filter_by(
        purchase_record_id=po_id, status='approved'
    ).all()
    
    for req in requests:
        req.status = 'ordered'
        req.po_status = 'submitted'
    
    db.session.commit()
    return len(requests)


@requests_bp.route('/item-requests/<uuid:request_id>/add-to-inventory',
                   methods=['GET', 'POST'])
@login_required
@permission_required(P.INVENTORY_CREATE)
def add_to_inventory_prompt(request_id):
    from app.forms import InventoryForm
    org_id = _oid()

    item_request = NewItemRequest.for_org(org_id).filter_by(
        id=request_id).first_or_404()
    if item_request.status != 'received':
        flash('Only received requests can be added to inventory.', 'warning')
        return redirect(url_for('requests.view_request', request_id=request_id))

    form = InventoryForm()
    form.category_id.choices = [(str(c.id), c.name)
                                for c in Category.for_org(org_id).all()]
    form.supplier_id.choices   = [(str(v.id), v.name)
                                for v in Supplier.for_org(org_id).order_by(Supplier.name).all()]
    form.location_id.choices    = [(str(l.id), l.path or l.name)
                                for l in Location.for_org(org_id).order_by(
                                    Location.name).all()]

    if request.method == 'GET':
        form.item_name.data         = item_request.item_name
        form.catalog_number.data    = item_request.catalog_number or ''
        form.category_id.data       = str(item_request.category_id)
        form.supplier_id.data         = str(item_request.supplier_id)
        form.quantity.data          = item_request.quantity
        form.unit_price.data        = item_request.unit_price
        form.company.data           = item_request.company or ''
        form.min_stock_level.data   = 5

    if form.validate_on_submit():
        existing = InventoryItem.for_org(org_id).filter_by(
            name=form.item_name.data).first()
        if existing:
            existing.quantity += form.quantity.data
            db.session.commit()
            flash(f'"{existing.name}" already exists. '
                  f'Quantity updated to {existing.quantity}.', 'success')
        else:
            db.session.add(InventoryItem(
                organization_id=org_id,
                name=form.item_name.data,
                catalog_number=form.catalog_number.data,
                category_id=uuid.UUID(form.category_id.data),
                supplier_id=uuid.UUID(form.supplier_id.data),
                quantity=form.quantity.data,
                pack_size=form.pack_size.data,
                location_id=uuid.UUID(form.location_id.data) if form.location_id.data else None,
                unit_price=form.unit_price.data,
                expiry_date=form.expiry_date.data,
                min_stock_level=form.min_stock_level.data,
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
    org_id = _oid()
    form = NewItemRequestForm(**kwargs)
    form.category_id.choices = [(str(c.id), c.name) for c in Category.for_org(org_id).all()]
    form.supplier_id.choices   = [(str(v.id), v.name) for v in Supplier.for_org(org_id).all()]
    form.project_id.choices  = ([("0", "Select Project")] + 
                                [(str(p.id), p.name) for p in Project.for_org(org_id).all()])
    return form
