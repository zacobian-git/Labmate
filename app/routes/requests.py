"""Item requests blueprint — all queries scoped to g.org."""
import json
import uuid
from datetime import date, datetime
from decimal import Decimal

from flask import (Blueprint, current_app, flash, g,
                   redirect, render_template, request, url_for)
from app.auth import current_user, login_required

from app.services.org_settings import next_po_number
from app.decorators import _access_denied, permission_required
from app.extensions import db
from app.forms import NewItemRequestForm, PurchaseOrderForm
from app.models import (Category, InventoryItem, NewItemRequest,
                        Project, PurchaseRecord, PurchaseOrderItem, Supplier, Profile, Location, Membership)
from app.rbac import P
from sqlalchemy.orm import selectinload
from app.services.mailer import notify_new_request, notify_status_change
from app.services.notifications import push_new_request, push_status_change

requests_bp = Blueprint('requests', __name__, url_prefix='/requests')


def _oid():
    return g.org.id


# ── List / view requests ──────────────────────────────────────────────────────

@requests_bp.route('/item-requests')
@login_required
@permission_required(P.REQUEST_VIEW)
def view_requests():
    org_id = _oid()
    approver = current_user.has_permission(P.REQUEST_APPROVE)
    q = (NewItemRequest.for_org(org_id)
         .options(selectinload(NewItemRequest.requester_profile),
                  selectinload(NewItemRequest.supplier_rel),
                  selectinload(NewItemRequest.project))
         .filter(NewItemRequest.status != 'completed'))
    if not approver:
        q = q.filter(NewItemRequest.requester_id == current_user.id)
    all_requests = q.order_by(NewItemRequest.date_requested.desc()).all()

    def _value(r):
        if r.unit_price is None or r.quantity is None:
            return None
        return (Decimal(str(r.unit_price)) * Decimal(str(r.quantity))
                * (1 + Decimal(str(r.tax or 0)) / 100))

    for r in all_requests:
        r.est_value = _value(r)
    counts = {s: sum(1 for r in all_requests if r.status == s)
              for s in ('new', 'approved', 'ordered', 'received', 'denied')}
    open_value = sum((r.est_value for r in all_requests
                      if r.est_value is not None and r.status in ('new', 'approved', 'ordered')),
                     Decimal('0'))
    summary = {
        'total': len(all_requests),
        'mine': sum(1 for r in all_requests if r.requester_id == current_user.id),
        'awaiting_po': sum(1 for r in all_requests if r.status == 'approved' and not r.purchase_record_id),
        'urgent': sum(1 for r in all_requests if r.status in ('new', 'approved')
                      and r.urgency in ('high', 'critical')),
        'open_value': open_value,
        **counts,
    }
    requesters = sorted({r.requester_profile for r in all_requests if r.requester_profile},
                        key=lambda p: (p.name or '').lower()) if approver else []

    return render_template('item_requests/view_requests.html',
        all_requests=all_requests, summary=summary, requesters=requesters,
        approver=approver,
        # kept for older templates/tests that read these names
        my_requests=[r for r in all_requests if r.requester_id == current_user.id],
        pending_requests=[r for r in all_requests if r.status == 'new'] if approver else [])


@requests_bp.route('/item-requests/<uuid:request_id>')
@login_required
@permission_required(P.REQUEST_VIEW)
def view_request(request_id):
    org_id = _oid()
    item_request = NewItemRequest.for_org(org_id).filter_by(
        id=request_id).first_or_404()
    # Same rule as the list: your own requests, or any request if you approve them.
    if (current_user.id != item_request.requester_id and
            not current_user.has_permission(P.REQUEST_APPROVE)):
        return _access_denied()
    estimated_total = None
    if item_request.unit_price is not None and item_request.quantity:
        tax_rate = Decimal(str(item_request.tax or 0))
        estimated_total = (
            Decimal(str(item_request.unit_price))
            * Decimal(str(item_request.quantity))
            * (Decimal('1') + tax_rate / Decimal('100'))
        )
    # What is already on the shelf helps the approver decide.
    stock_item = (InventoryItem.for_org(org_id)
                  .filter(db.func.lower(InventoryItem.name) == item_request.item_name.strip().lower())
                  .first()) if item_request.item_name else None
    return render_template('item_requests/view_request_details.html',
                           request=item_request,
                           estimated_total=estimated_total,
                           stock_item=stock_item)


# ── Create request ────────────────────────────────────────────────────────────

_URGENCIES = ('low', 'normal', 'high', 'critical')
_ROW_FIELDS = ('item_name', 'catalog_number', 'category_id', 'vendor_id', 'quantity', 'unit_price',
               'tax', 'urgency', 'reason', 'specifications', 'project_id', 'company')


def _dec(value, *, positive=False, maximum=None):
    """Parse a form number; returns (Decimal|None, error|None)."""
    value = (value or '').strip()
    if not value:
        return None, None
    try:
        d = Decimal(value)
    except Exception:
        return None, 'Enter a number.'
    if not d.is_finite() or d < 0 or (positive and d == 0):
        return None, 'Must be greater than zero.' if positive else 'Cannot be negative.'
    if maximum is not None and d > maximum:
        return None, f'Cannot be more than {maximum}.'
    return d, None


def _org_uuid(model, raw, org_id):
    """UUID of a row of `model` in this organisation, or None."""
    try:
        oid = uuid.UUID(str(raw))
    except (TypeError, ValueError):
        return None
    return oid if model.for_org(org_id).filter_by(id=oid).first() else None


def _parse_request_row(form, i, org_id):
    """Read item row `i` of the batch form. Returns (row dict, values for the model, errors)."""
    row = {f: (form.get(f'{f}_{i}') or '').strip() for f in _ROW_FIELDS}
    row['index'] = i
    errors = {}
    if not row['item_name']:
        errors['item_name'] = 'Enter the item name.'
    category_id = _org_uuid(Category, row['category_id'], org_id)
    if not category_id:
        errors['category_id'] = 'Choose a category.'
    supplier_id = _org_uuid(Supplier, row['vendor_id'], org_id)
    if not supplier_id:
        errors['vendor_id'] = 'Choose a vendor.'
    qty, err = _dec(row['quantity'], positive=True)
    if err or qty is None:
        errors['quantity'] = err or 'Enter the quantity.'
    price, err = _dec(row['unit_price'])
    if err:
        errors['unit_price'] = err
    tax, err = _dec(row['tax'], maximum=100)
    if err:
        errors['tax'] = err
    if not row['reason']:
        errors['reason'] = 'Say why it is needed.'
    project_id = None
    if row['project_id'] and row['project_id'] != '0':
        project_id = _org_uuid(Project, row['project_id'], org_id)
    urgency = row['urgency'] if row['urgency'] in _URGENCIES else 'normal'
    values = dict(item_name=row['item_name'][:255], catalog_number=row['catalog_number'] or None,
                  category_id=category_id, supplier_id=supplier_id, quantity=qty,
                  unit_price=price, tax=tax or Decimal('0'), urgency=urgency,
                  reason=row['reason'], specifications=row['specifications'] or None,
                  project_id=project_id, company=row['company'] or None)
    return row, values, errors


@requests_bp.route('/item-requests/create', methods=['GET', 'POST'])
@login_required
@permission_required(P.REQUEST_CREATE)
def create_request():
    form = _request_form()
    org_id = _oid()
    if request.method == 'POST':
        indices = [idx.strip() for idx in request.form.get('item_indices', '').split(',') if idx.strip()]
        if not indices:
            try:
                indices = [str(i) for i in range(1, int(request.form.get('item_count', 1)) + 1)]
            except ValueError:
                indices = ['1']
        rows, parsed, has_errors = [], [], False
        for i in indices[:50]:
            row, values, errors = _parse_request_row(request.form, i, org_id)
            # A completely blank extra row is ignored rather than reported.
            if len(indices) > 1 and not any(row[f] for f in ('item_name', 'quantity', 'reason', 'catalog_number')):
                continue
            row['errors'] = errors
            rows.append(row)
            parsed.append(values)
            has_errors = has_errors or bool(errors)
        if has_errors or not rows:
            flash('Some items need attention. Nothing was submitted yet.' if rows
                  else 'Add at least one item.', 'warning')
            return render_template('item_requests/batch_request.html', form=form,
                                   rows=rows or [{'index': '1', 'errors': {}}],
                                   **_batch_context(org_id)), 400

        from app.billing.features import quota_allows, quota_message
        if not quota_allows('requests', len(parsed)):
            flash(quota_message('requests'), 'warning')
            return render_template('item_requests/batch_request.html', form=form, rows=rows,
                                   **_batch_context(org_id)), 402

        from app.services.org_settings import approval_required
        auto_approve = not approval_required()
        created_requests = []
        for values in parsed:
            new_req = NewItemRequest(organization_id=org_id, requester_id=current_user.id,
                                     status='new', **values)
            if auto_approve:
                new_req.status = 'approved'
                new_req.approved_by = current_user.id
                new_req.date_approved = datetime.utcnow()
            db.session.add(new_req)
            created_requests.append(new_req)
        db.session.commit()
        flash(f'{len(created_requests)} item request(s) submitted'
              + (' and approved automatically (approval is turned off in organisation settings).'
                 if auto_approve else '.'), 'success')
        notify_new_request(created_requests)
        for req in created_requests:
            push_new_request(req)
        return redirect(url_for('requests.view_requests'))

    # Prefill from a query string, e.g. "Request again" links.
    prefill = {f: request.args.get(f, '') for f in _ROW_FIELDS}
    prefill.update(index='1', errors={})
    return render_template('item_requests/batch_request.html', form=form, rows=[prefill],
                           **_batch_context(org_id))


def _batch_context(org_id):
    from app.services.org_settings import approval_required
    names = [n for (n,) in db.session.query(InventoryItem.name)
             .filter(InventoryItem.organization_id == org_id)
             .order_by(InventoryItem.name).limit(1000)]
    return {'approval_required': approval_required(), 'stock_names': names}


# ── Approve / Deny (admin only) ───────────────────────────────────────────────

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
    # Owners edit their own requests; approvers may edit anyone's.
    can_edit = current_user.has_permission(P.REQUEST_APPROVE)
    if not (is_owner or can_edit):
        return _access_denied()
    if item_request.status != 'new':
        flash('Only new requests can be edited.', 'warning')
        return redirect(url_for('requests.view_request', request_id=request_id))
    form = _request_form(obj=item_request)
    
    # Manual form population for select fields that were int or renamed
    if request.method == 'GET':
        form.name.data = item_request.item_name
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
        item_request.company        = (form.company.data or '').strip() or None
        project = form.project_id.data
        item_request.project_id = (_org_uuid(Project, project, org_id)
                                   if project and project != '0' else None)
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
        return _access_denied()
    if item_request.status not in ('new', 'approved') or item_request.purchase_record_id:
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
    if req.purchase_record_id:
        # A second click (or two tabs) must not create a duplicate PO.
        flash('This request already has a purchase order.', 'info')
        return redirect(url_for('purchasing.view_purchase_order', po_id=req.purchase_record_id))
    from app.billing.features import quota_allows, quota_message
    if not quota_allows('purchase_orders'):
        flash(quota_message('purchase_orders'), 'warning')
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
            po_number=next_po_number(org_id),
            supplier_id=req.supplier_id,
            project_id=req.project_id,
            project_name=req.project.name if req.project else None,
            created_at=datetime.utcnow(),
            status='draft',
            approved_by=req.approved_by,
            subtotal=subtotal,
            tax=tax_amount,
            total_amount=total,
            total=total,
            quantity=qty,
            company=req.company,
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
            'tax': tax_rate, 'total': total, 'item_id': str(existing.id),
            'company': req.company or ''}])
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
@permission_required(P.PO_CREATE)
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
    skipped = [r for r in item_requests if r.status != 'approved' or r.purchase_record_id]
    item_requests = [r for r in item_requests if r not in skipped]
    if skipped:
        flash(f'{len(skipped)} request(s) skipped: only approved requests without a purchase order '
              'can be ordered.', 'warning')
    if not item_requests:
        if not skipped:
            flash('No valid item requests found.', 'warning')
        return redirect(url_for('requests.view_requests'))
    from app.billing.features import quota_allows, quota_message
    if not quota_allows('purchase_orders'):
        flash(quota_message('purchase_orders'), 'warning')
        return redirect(url_for('requests.view_requests'))
    form = PurchaseOrderForm()
    form.supplier_id.choices  = [(str(v.id), v.name) for v in Supplier.selectable_for(org_id).all()]
    form.project_id.choices = ([("0", 'Select Project')] +
                                [(str(p.id), p.name) for p in Project.for_org(org_id).all()])
    now = datetime.now()
    form.po_number.data = next_po_number(org_id)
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
    from app.services import stock as stock_svc
    from app.services.org_settings import default_reorder_level
    org_id = _oid()

    item_request = NewItemRequest.for_org(org_id).filter_by(
        id=request_id).first_or_404()
    if item_request.status != 'received':
        flash('Only received requests can be added to inventory.', 'warning')
        return redirect(url_for('requests.view_request', request_id=request_id))

    if request.method == 'POST' and request.form.get('action') == 'skip':
        item_request.status = 'completed'
        db.session.commit()
        flash(f'"{item_request.item_name}" closed without adding stock.', 'info')
        return redirect(url_for('requests.view_requests'))

    form = InventoryForm()
    form.category_id.choices = [(str(c.id), c.name)
                                for c in Category.for_org(org_id).order_by(Category.name).all()]
    form.supplier_id.choices = [(str(v.id), v.name) for v in Supplier.selectable_for(org_id).all()]
    form.location_id.choices = [('', 'Unassigned')] + [
        (str(l.id), l.path or l.name)
        for l in Location.for_org(org_id).order_by(Location.name).all()]

    def _match(name):
        name = (name or '').strip().lower()
        return InventoryItem.for_org(org_id).filter(
            db.func.lower(InventoryItem.name) == name).first() if name else None

    if request.method == 'GET':
        form.name.data            = item_request.item_name
        form.catalog_number.data  = item_request.catalog_number or ''
        form.category_id.data     = str(item_request.category_id) if item_request.category_id else ''
        form.supplier_id.data     = str(item_request.supplier_id) if item_request.supplier_id else ''
        form.quantity.data        = float(item_request.quantity or 0)
        form.unit_price.data      = float(item_request.unit_price) if item_request.unit_price is not None else None
        form.company.data         = item_request.company or ''
        form.min_stock_level.data = float(default_reorder_level())

    existing = _match(form.name.data or item_request.item_name)
    if existing:
        # Stock goes onto the existing item; the new-item fields are not shown or needed.
        for f in ('category_id', 'supplier_id', 'location_id'):
            del form[f]
    tracked = bool(existing and existing.track_lots)
    if form.validate_on_submit():
        qty = Decimal(str(form.quantity.data or 0))
        if qty <= 0:
            form.quantity.errors.append('Enter the quantity received.')
        elif tracked and not (form.lot_number.data or '').strip():
            form.lot_number.errors.append('This item is tracked by lot. Enter the lot number on the label.')
        else:
            reason = f'Received from supplier — request by {item_request.requester.name if item_request.requester else "unknown"}'
            try:
                lot = None
                if existing:
                    item = existing
                    if form.unit_price.data is not None:
                        item.unit_price = form.unit_price.data
                    if tracked:
                        lot = stock_svc.open_lot(item, form.lot_number.data, expiry_date=form.expiry_date.data,
                                                 user_id=current_user.id)
                    elif form.expiry_date.data:
                        item.expiry_date = form.expiry_date.data
                    msg = (f'{stock_svc._fmt(qty)} added to "{item.name}"'
                           + (f', lot {lot.lot_number}.' if lot is not None else '.'))
                else:
                    item = InventoryItem(
                        organization_id=org_id, name=form.name.data.strip(),
                        catalog_number=form.catalog_number.data or None,
                        category_id=uuid.UUID(form.category_id.data),
                        supplier_id=uuid.UUID(form.supplier_id.data),
                        quantity=0, pack_size=form.pack_size.data or None,
                        location_id=uuid.UUID(form.location_id.data) if form.location_id.data else None,
                        unit_price=form.unit_price.data, expiry_date=form.expiry_date.data,
                        min_stock_level=form.min_stock_level.data,
                        company=form.company.data or None, notes=form.notes.data or None)
                    db.session.add(item)
                    db.session.flush()
                    msg = f'"{item.name}" added to inventory.'
                # Through the ledger, so the receipt shows in the item history.
                result = stock_svc.record_movement(item, 'in', qty, user_id=current_user.id,
                                                   reason=reason, lock=bool(existing), lot=lot)
                item_request.status = 'completed'
                db.session.commit()
                stock_svc.notify_if_low(result, item)
                flash(msg, 'success')
                return redirect(url_for('inventory.view_inventory', item_id=item.id)
                                if current_user.has_permission(P.INVENTORY_VIEW)
                                else url_for('requests.view_requests'))
            except stock_svc.StockError as e:
                db.session.rollback()
                (form.lot_number if tracked and 'lot' in str(e).lower() else form.quantity).errors.append(str(e))

    return render_template('item_requests/add_to_inventory.html',
                           form=form, item_request=item_request, existing=existing, tracked=tracked)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _request_form(**kwargs):
    org_id = _oid()
    form = NewItemRequestForm(**kwargs)
    form.category_id.choices = [(str(c.id), c.name) for c in Category.for_org(org_id).all()]
    keep = getattr(kwargs.get('obj'), 'supplier_id', None)
    form.supplier_id.choices   = [(str(v.id), v.name) for v in Supplier.selectable_for(org_id, keep_id=keep).all()]
    form.project_id.choices  = ([("0", "Select Project")] + 
                                [(str(p.id), p.name) for p in Project.for_org(org_id).all()])
    return form
