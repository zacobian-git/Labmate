"""Inventory blueprint — all queries scoped to g.org."""
import os
import uuid
import mimetypes
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO

import pandas as pd
from flask import (Blueprint, current_app, flash, g, jsonify,
                   redirect, render_template, request, send_file, url_for,
                   Response)
from app.auth import current_user, login_required
from werkzeug.utils import secure_filename

from app.billing.features import feature_required, has_feature
from app.decorators import permission_required
from app.extensions import db
from sqlalchemy import case, func
from sqlalchemy.orm import selectinload
from app.forms import CategoryForm, InventoryForm, StockMovementForm
from app.models import (Category, InventoryItem, InventoryLot, NewItemRequest,
                         Project, StockTransaction, Location, Supplier)
from app.rbac import P
from app.services import stock as stock_svc
from app.services.org_settings import default_reorder_level, expiry_days
from app.services.stock import StockError
from app.billing.access import user_can_add_inventory_item

inventory_bp = Blueprint('inventory', __name__, url_prefix='/inventory')


def _oid():
    return g.org.id


# ── Items ─────────────────────────────────────────────────────────────────────

@inventory_bp.route('/')
@login_required
@permission_required(P.INVENTORY_VIEW)
def inventory():
    org_id = _oid()
    items = (InventoryItem.for_org(org_id)
             .options(selectinload(InventoryItem.category), selectinload(InventoryItem.supplier),
                      selectinload(InventoryItem.location), selectinload(InventoryItem.lots))
             .order_by(InventoryItem.name).all())
    categories = Category.for_org(org_id).order_by(Category.name).all()
    today = date.today()
    window = expiry_days()
    summary = {'total': len(items), 'low': 0, 'out': 0, 'expiring': 0, 'expired': 0, 'value': Decimal('0')}
    for item in items:
        qty = Decimal(item.quantity or 0)
        reorder = Decimal(item.min_stock_level or 0)
        item.is_out_stock = qty <= 0
        item.is_low_stock = 0 < qty <= reorder
        item.is_expired = bool(item.expiry_date and item.expiry_date <= today)
        item.is_expiring = bool(item.expiry_date and not item.is_expired
                                and (item.expiry_date - today).days <= window)
        summary['out'] += item.is_out_stock
        summary['low'] += item.is_low_stock
        summary['expiring'] += item.is_expiring
        summary['expired'] += item.is_expired
        if item.unit_price and qty > 0:
            summary['value'] += qty * Decimal(item.unit_price)
    return render_template('inventory/inventory.html', inventory_items=items, categories=categories,
                           today=today, summary=summary, window=window)


@inventory_bp.route('/add', methods=['GET', 'POST'])
@login_required
@permission_required(P.INVENTORY_CREATE)
def add_inventory():
    form = _inventory_form()
    if request.method == 'GET':
        level = default_reorder_level()
        form.min_stock_level.data = int(level) if level == level.to_integral_value() else float(level)
    track_lots = bool(form.track_lots.data) and has_feature('lots')
    opening = form.quantity.data or 0
    if (form.validate_on_submit()
            and _lot_number_given(form, track_lots and opening > 0, 'Enter the lot number of the opening stock.')):
        if not user_can_add_inventory_item(_oid()):
            flash('Your organization has reached the inventory limit for your current plan. Please upgrade your subscription to add more items.', 'warning')
            return redirect(url_for('billing.pricing'))
        # Handle file upload for msds_file
        msds_path = None
        if 'msds_file' in request.files and request.files['msds_file'].filename:
            from app.services.storage import StorageService
            file = request.files['msds_file']
            problem = StorageService.upload_problem(file, 'msds')
            if problem:
                flash(f'The MSDS document was not attached: {problem}', 'warning')
            else:
                # Using org_id for structured pathing: msds/{org_id}/filename
                msds_path = StorageService.upload_file(file, 'msds', str(_oid()))
                if msds_path:
                    flash('MSDS document uploaded successfully.', 'info')
                else:
                    flash('Failed to upload MSDS document. Please try again.', 'warning')

        new_item = InventoryItem(
            id=uuid.uuid4(),
            organization_id=_oid(),
            name=form.item_name.data, 
            catalog_number=form.catalog_number.data,
            category_id=uuid.UUID(form.category_id.data), 
            supplier_id=uuid.UUID(form.supplier_id.data),
            quantity=0,
            pack_size=form.pack_size.data,
            location_id=uuid.UUID(form.location_id.data) if form.location_id.data else None, 
            unit_price=form.unit_price.data,
            expiry_date=form.expiry_date.data, 
            min_stock_level=form.min_stock_level.data,
            company=form.company.data,
            barcode=form.barcode.data,
            is_chemical=form.is_chemical.data,
            hazard_flags=form.hazard_flags.data,
            storage_reqs=form.storage_reqs.data,
            msds_file_path=msds_path,
            notes=(form.notes.data or '').strip() or None,
            track_lots=track_lots,
        )
        db.session.add(new_item)
        if opening and opening > 0:
            # Opening stock goes through the ledger so history starts complete.
            lot = None
            if track_lots:
                lot = stock_svc.open_lot(new_item, form.lot_number.data, expiry_date=form.expiry_date.data,
                                         user_id=current_user.id)
            stock_svc.record_movement(new_item, 'in', opening, user_id=current_user.id,
                                      reason='Opening balance', lock=False, lot=lot)
        db.session.commit()
        flash('Item added successfully.', 'success')
        return redirect(url_for('inventory.view_inventory', item_id=new_item.id))
    return render_template('inventory/add_inventory.html', form=form)


@inventory_bp.route('/edit/<uuid:item_id>', methods=['GET', 'POST'])
@login_required
@permission_required(P.INVENTORY_EDIT)
def edit_inventory(item_id):
    org_id = _oid()
    item = InventoryItem.for_org(org_id).filter_by(id=item_id).first_or_404()
    form = _inventory_form(obj=item)
    
    if request.method == 'GET':
        form.name.data = item.name
        form.catalog_number.data = item.catalog_number or ''
        form.category_id.data = str(item.category_id) if item.category_id else ''
        form.supplier_id.data = str(item.supplier_id) if item.supplier_id else ''
        form.quantity.data = float(item.quantity) if item.quantity is not None else 0
        form.pack_size.data = item.pack_size or ''
        form.location_id.data = str(item.location_id) if item.location_id else ''
        form.unit_price.data = float(item.unit_price) if item.unit_price is not None else None
        form.expiry_date.data = item.expiry_date
        form.min_stock_level.data = float(item.min_stock_level) if item.min_stock_level is not None else 5
        form.company.data = item.company or ''
        form.barcode.data = item.barcode or ''
        form.is_chemical.data = bool(item.is_chemical)
        form.hazard_flags.data = item.hazard_flags or ''
        form.storage_reqs.data = item.storage_reqs or ''
        form.notes.data = item.notes or ''
        form.track_lots.data = bool(item.track_lots)

    if form.validate_on_submit():
        was_tracked = bool(item.track_lots)
        # Turning tracking on needs the plan; turning it off never does.
        wants_lots = bool(form.track_lots.data) and (was_tracked or has_feature('lots'))
        result = None
        # Apply any quantity change first, through the ledger: the row lock
        # re-reads the item, which would discard field edits made before it.
        # A tracked item's quantity is the sum of its lots, so it is not edited here.
        if not was_tracked:
            try:
                result = stock_svc.record_movement(
                    item, 'count', form.quantity.data if form.quantity.data is not None else 0,
                    user_id=current_user.id, reason='Quantity changed on the edit item form',
                    allow_noop=True)
            except StockError as e:
                form.quantity.errors.append(str(e))
                return render_template('inventory/edit_inventory.html', form=form, item=item)
            # Set before tracking starts: stock on hand becomes a lot with this expiry.
            item.expiry_date = form.expiry_date.data
        try:
            if wants_lots and not was_tracked:
                stock_svc.enable_lot_tracking(item, form.lot_number.data, user_id=current_user.id)
            elif was_tracked and not wants_lots:
                stock_svc.disable_lot_tracking(item)
        except StockError as e:
            db.session.rollback()
            form.lot_number.errors.append(str(e))
            return render_template('inventory/edit_inventory.html', form=form, item=item)
        item.name = form.name.data
        item.catalog_number = form.catalog_number.data
        item.category_id = uuid.UUID(form.category_id.data) if form.category_id.data else None
        item.supplier_id = uuid.UUID(form.supplier_id.data) if form.supplier_id.data else None
        item.pack_size = form.pack_size.data
        item.location_id = uuid.UUID(form.location_id.data) if form.location_id.data else None
        item.unit_price = form.unit_price.data
        item.min_stock_level = form.min_stock_level.data
        item.company = form.company.data
        item.barcode = form.barcode.data
        item.is_chemical = bool(form.is_chemical.data)
        item.hazard_flags = form.hazard_flags.data if form.is_chemical.data else None
        item.storage_reqs = form.storage_reqs.data
        item.notes = (form.notes.data or '').strip() or None

        if 'msds_file' in request.files and request.files['msds_file'].filename:
            from app.services.storage import StorageService
            file = request.files['msds_file']
            problem = StorageService.upload_problem(file, 'msds')
            msds_path = None if problem else StorageService.upload_file(file, 'msds', str(_oid()))
            if msds_path:
                # Remove the old MSDS only once the new one is stored.
                if item.msds_file_path and '/' in item.msds_file_path:
                    StorageService.delete_file('msds', item.msds_file_path)
                item.msds_file_path = msds_path
                flash('MSDS document updated successfully.', 'info')
            else:
                flash(f'The MSDS document was not replaced: {problem or "the upload failed. Please try again."}',
                      'warning')

        db.session.commit()
        if result is not None:
            stock_svc.notify_if_low(result, item)
        if wants_lots and not was_tracked:
            flash('Lot tracking is on. ' + ('The stock already on hand is in one lot; open it from the Lots panel to '
                                            'set its real lot number and certificate. ' if item.quantity else '')
                  + 'Name the lot each time stock comes in.', 'info')
        flash('Item updated successfully.', 'success')
        return redirect(url_for('inventory.view_inventory', item_id=item.id))
    return render_template('inventory/edit_inventory.html', form=form, item=item)


@inventory_bp.route('/view/<uuid:item_id>')
@login_required
@permission_required(P.INVENTORY_VIEW)
def view_inventory(item_id):
    org_id = _oid()
    item = InventoryItem.for_org(org_id).filter_by(id=item_id).first_or_404()
    base = StockTransaction.for_org(org_id).filter_by(inventory_item_id=item_id)
    history_limit = 100
    movements = (base.options(selectinload(StockTransaction.lot))
                 .order_by(StockTransaction.created_at.desc(), StockTransaction.id.desc())
                 .limit(history_limit).all())
    # One query for everyone named in the history, instead of one per row.
    people = {m.performed_by for m in movements if m.performed_by}
    if people:
        from app.models import Profile
        Profile.query.filter(Profile.id.in_(people)).all()

    stats = stock_svc.usage_stats(item)
    msds_preview_url = (url_for('inventory.msds_preview', item_id=item.id)
                        if item.msds_file_path else None)
    # Any lots are listed, even if tracking was turned off: they are the record
    # of which lot each past movement used.
    lots = stock_svc.all_lots(item)

    return render_template('inventory/view_inventory.html',
                           item=item,
                           history=stock_svc.with_running_balance(item, movements),
                           history_total=stats['movement_count'],
                           history_limit=history_limit,
                           stats=stats,
                           msds_preview_url=msds_preview_url,
                           lots=lots,
                           lots_feature=has_feature('lots'),
                           today=date.today())


@inventory_bp.route('/msds/<uuid:item_id>/preview')
@login_required
@permission_required(P.INVENTORY_VIEW)
def msds_preview(item_id):
    """Stream MSDS through Flask so private files can render inline."""
    org_id = _oid()
    item = InventoryItem.for_org(org_id).filter_by(id=item_id).first_or_404()

    if not item.msds_file_path:
        flash('No MSDS document is attached to this item.', 'warning')
        return redirect(url_for('inventory.view_inventory', item_id=item_id))

    from app.services.storage import StorageService
    file_bytes = StorageService.download_file('msds', item.msds_file_path)
    if not file_bytes:
        flash('Could not load the MSDS preview. Please try again.', 'danger')
        return redirect(url_for('inventory.view_inventory', item_id=item_id))

    filename = os.path.basename(item.msds_file_path)
    mimetype = mimetypes.guess_type(filename)[0] or 'application/pdf'
    return send_file(
        BytesIO(file_bytes),
        mimetype=mimetype,
        download_name=filename,
        as_attachment=False,
        max_age=0
    )


@inventory_bp.route('/msds/<uuid:item_id>')
@login_required
@permission_required(P.INVENTORY_VIEW)
def msds_download(item_id):
    """Download the MSDS file through Flask after access checks."""
    org_id = _oid()
    item = InventoryItem.for_org(org_id).filter_by(id=item_id).first_or_404()

    if not item.msds_file_path:
        flash('No MSDS document is attached to this item.', 'warning')
        return redirect(url_for('inventory.view_inventory', item_id=item_id))

    from app.services.storage import StorageService
    file_bytes = StorageService.download_file('msds', item.msds_file_path)

    if not file_bytes:
        flash('Could not load the MSDS file. Please try again.', 'danger')
        return redirect(url_for('inventory.view_inventory', item_id=item_id))

    filename = os.path.basename(item.msds_file_path)
    mimetype = mimetypes.guess_type(filename)[0] or 'application/octet-stream'
    return send_file(
        BytesIO(file_bytes),
        mimetype=mimetype,
        download_name=filename,
        as_attachment=True,
        max_age=0
    )


@inventory_bp.route('/qr/<uuid:item_id>.svg')
@login_required
@permission_required(P.INVENTORY_VIEW)
def inventory_qr(item_id):
    """Generate a local QR code for the inventory item detail link."""
    item = InventoryItem.for_org(_oid()).filter_by(id=item_id).first_or_404()
    from app.services.labels import link_for
    qr_data = link_for(item)     # short /q/ link: a smaller code that the scan page also reads

    try:
        from reportlab.graphics import renderSVG
        from reportlab.graphics.barcode.qr import QrCodeWidget
        from reportlab.graphics.shapes import Drawing

        qr = QrCodeWidget(qr_data)
        bounds = qr.getBounds()
        width = bounds[2] - bounds[0]
        height = bounds[3] - bounds[1]
        size = 180
        drawing = Drawing(size, size, transform=[
            size / width,
            0,
            0,
            size / height,
            0,
            0
        ])
        drawing.add(qr)
        svg = renderSVG.drawToString(drawing)
        return Response(
            svg,
            mimetype='image/svg+xml',
            headers={
                'Cache-Control': 'private, max-age=300',
                'X-QR-Data': qr_data,
            }
        )
    except Exception as e:
        current_app.logger.error(f'QR generation error for item {item.id}: {e}')
        return Response('QR code unavailable', status=500, mimetype='text/plain')


@inventory_bp.route('/delete/<uuid:item_id>', methods=['POST'])
@login_required
@permission_required(P.INVENTORY_DELETE)
def delete_inventory(item_id):
    from app.models import PurchaseOrderItem
    item = InventoryItem.for_org(_oid()).filter_by(id=item_id).first_or_404()
    name, msds_path = item.name, item.msds_file_path
    coa_paths = [lot.coa_file_path for lot in item.lots if lot.coa_file_path]
    try:
        # Purchase-order lines reference the item; keep them (with the name
        # copied onto the line) instead of failing on the foreign key.
        for line in PurchaseOrderItem.query.filter_by(inventory_item_id=item.id):
            line.item_name = line.item_name or name
            line.inventory_item_id = None
        StockTransaction.for_org(_oid()).filter_by(
            inventory_item_id=item.id
        ).delete(synchronize_session=False)
        db.session.delete(item)
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Failed to delete inventory item %s', item_id)
        flash(f'{name} could not be deleted because other records still use it.', 'danger')
        return redirect(url_for('inventory.view_inventory', item_id=item_id))
    from app.services.storage import StorageService
    for bucket, path in [('msds', msds_path)] + [('coa', p) for p in coa_paths]:
        if path and '/' in path:
            try:
                StorageService.delete_file(bucket, path)
            except Exception:
                current_app.logger.warning('Could not remove %s file for deleted item %s', bucket, item_id)
    flash('Item and its stock transaction history permanently deleted.', 'success')
    return redirect(url_for('inventory.inventory'))


@inventory_bp.route('/stock-movement/<uuid:item_id>', methods=['GET', 'POST'])
@login_required
@permission_required(P.STOCK_MOVE)
def stock_movement(item_id):
    org_id = _oid()
    item = InventoryItem.for_org(org_id).filter_by(id=item_id).first_or_404()
    can_count = current_user.can(P.STOCK_APPROVE)
    form = StockMovementForm(formdata=_movement_formdata() if request.method == 'POST' else None)
    if request.method == 'GET':
        requested = request.args.get('type')
        if requested in ('in', 'out') or (requested == 'count' and can_count):
            form.movement_type.data = requested
            # Links such as "write off expired stock" pre-select the reason and amount.
            reason = request.args.get('reason')
            if reason and stock_svc.reason_label(requested, reason):
                form.reason_code.data = reason
            try:
                amount = stock_svc.to_decimal(request.args.get('qty'))
                if amount > 0:
                    form.quantity.data = stock_svc._fmt(amount)
            except StockError:
                pass
        # Links from a lot's page pre-select that lot.
        form.lot_id.data = request.args.get('lot') or ''

    if form.validate_on_submit():
        kind = form.movement_type.data
        error = None
        lot = None
        if kind == 'count' and not can_count:
            error = 'Only users who can approve stock changes may record a stock count.'
        label = stock_svc.reason_label(kind, form.reason_code.data)
        note = (form.note.data or '').strip()
        if not error and not label:
            error = 'Choose a reason for this movement.'
        elif not error and form.reason_code.data == 'other' and not note:
            error = 'Add a note describing the reason.'
        if not error and item.track_lots:
            try:
                lot = _movement_lot(item, kind, form)
            except StockError as e:
                error = str(e)
        if not error:
            reason = label if not note else (note if form.reason_code.data == 'other'
                                             else f'{label} — {note}')
            try:
                result = stock_svc.record_movement(item, kind, form.quantity.data,
                                                   user_id=current_user.id, reason=reason, lot=lot)
                lot_number = lot.lot_number if lot is not None else None
                db.session.commit()
            except StockError as e:
                db.session.rollback()
                error = str(e)
            except Exception:
                db.session.rollback()
                current_app.logger.exception('Stock movement failed for item %s', item.id)
                error = 'The movement could not be saved. Please try again.'
        if error:
            flash(error, 'danger')
            return render_template('inventory/stock_movement.html', **_movement_context(item, form, can_count)), 400

        stock_svc.notify_if_low(result, item)
        verb = {'in': 'Added', 'out': 'Removed'}.get(kind)
        moved = stock_svc._fmt(abs(result.delta))
        where = {'in': ' to lot ', 'out': ' from lot '}.get(kind, ' in lot ') + lot_number if lot_number else ''
        msg = (f'{verb} {moved}{where} — stock is now {stock_svc._fmt(result.after)}.' if verb else
               f'Stock count recorded{where} ({"+" if result.delta > 0 else "−"}{moved}) — '
               f'stock is now {stock_svc._fmt(result.after)}.')
        flash(msg, 'success')
        if request.form.get('next') == 'again':
            return redirect(url_for('inventory.stock_movement', item_id=item_id, type=kind))
        return redirect(url_for('inventory.view_inventory', item_id=item_id))

    return render_template('inventory/stock_movement.html', **_movement_context(item, form, can_count))


def _lot_number_given(form, required: bool, message: str) -> bool:
    """Flag a missing lot number on ``form`` when one is ``required``."""
    if required and not (form.lot_number.data or '').strip():
        form.lot_number.errors.append(message)
        return False
    return True


def _movement_lot(item, kind, form):
    """The lot a movement on a lot-tracked item applies to: one of its lots, or
    for stock in, a new lot named on the form."""
    choice = (form.lot_id.data or '').strip()
    if choice == 'new':
        if kind != 'in':
            raise StockError('A new lot can only be added when stock comes in.')
        if not (form.lot_number.data or '').strip():
            raise StockError('Enter the lot number of the stock you received.')
        return stock_svc.open_lot(item, form.lot_number.data, expiry_date=form.lot_expiry.data,
                                  user_id=current_user.id)
    try:
        lot_id = uuid.UUID(choice)
    except ValueError:
        raise StockError('Choose the lot this movement is for.')
    lot = InventoryLot.for_org(item.organization_id).filter_by(id=lot_id, inventory_item_id=item.id).first()
    if lot is None:
        raise StockError('That lot was not found. Choose another.')
    return lot


def _movement_formdata():
    """Accept the legacy field names (movement_type add/remove, free-text
    `reason`) alongside the current ones, so older forms and scripts keep working."""
    from werkzeug.datastructures import MultiDict
    data = MultiDict(request.form)
    data['movement_type'] = {'add': 'in', 'remove': 'out'}.get(
        data.get('movement_type'), data.get('movement_type'))
    if not data.get('reason_code') and data.get('reason'):
        data['reason_code'] = 'other'
        data['note'] = data.get('note') or data.get('reason')
    return data


def _movement_context(item, form, can_count):
    recent = StockTransaction.for_org(item.organization_id).filter_by(
        inventory_item_id=item.id).order_by(StockTransaction.created_at.desc(),
                                            StockTransaction.id.desc()).limit(8).all()
    lots = stock_svc.all_lots(item) if item.track_lots else []
    in_stock = [lot for lot in lots if lot.in_stock]
    return {'item': item, 'form': form, 'can_count': can_count,
            'reasons': stock_svc.REASONS,
            'recent': stock_svc.with_running_balance(item, recent),
            'lots': lots,
            # First expired, first out: the lot to suggest when stock is used.
            'use_first': in_stock[0] if in_stock else None}


# ── Categories ────────────────────────────────────────────────────────────────

@inventory_bp.route('/categories')
@login_required
@permission_required(P.CATEGORY_VIEW)
def categories():
    org_id = _oid()
    from app.services.org_defaults import seed_if_brand_new
    seed_if_brand_new(org_id)
    qty = func.coalesce(InventoryItem.quantity, 0)
    rows = dict(
        (cid, (n, value, low))
        for cid, n, value, low in db.session.query(
            InventoryItem.category_id,
            func.count(InventoryItem.id),
            func.coalesce(func.sum(qty * func.coalesce(InventoryItem.unit_price, 0)), 0),
            func.sum(case((qty <= func.coalesce(InventoryItem.min_stock_level, 0), 1), else_=0)),
        ).filter(InventoryItem.organization_id == org_id).group_by(InventoryItem.category_id))
    cats = []
    for c in Category.for_org(org_id).order_by(Category.name).all():
        n, value, low = rows.get(c.id, (0, 0, 0))
        cats.append({'category': c, 'items': n, 'value': Decimal(value or 0), 'low': int(low or 0)})
    uncategorised = rows.get(None, (0, 0, 0))[0]
    return render_template('inventory/categories.html', categories=cats, uncategorised=uncategorised,
                           total_items=sum(r['items'] for r in cats) + uncategorised)


def _unique_category_name(org_id, name, exclude_id=None):
    q = Category.for_org(org_id).filter(func.lower(Category.name) == name.lower())
    if exclude_id:
        q = q.filter(Category.id != exclude_id)
    return not db.session.query(q.exists()).scalar()


@inventory_bp.route('/categories/add', methods=['GET', 'POST'])
@login_required
@permission_required(P.CATEGORY_CREATE)
@feature_required('manage_categories')
def add_category():
    form = CategoryForm()
    if form.validate_on_submit():
        name = form.name.data.strip()
        if not _unique_category_name(_oid(), name):
            form.name.errors.append('A category with this name already exists.')
        else:
            db.session.add(Category(organization_id=_oid(), name=name,
                                    description=(form.description.data or '').strip() or None))
            db.session.commit()
            flash(f'Category "{name}" added.', 'success')
            return redirect(url_for('inventory.categories'))
    return render_template('inventory/add_category.html', form=form)


@inventory_bp.route('/categories/view/<uuid:category_id>')
@login_required
@permission_required(P.CATEGORY_VIEW)
def view_category(category_id):
    org_id = _oid()
    category = Category.for_org(org_id).filter_by(id=category_id).first_or_404()
    items = (InventoryItem.for_org(org_id).filter_by(category_id=category_id)
             .options(selectinload(InventoryItem.supplier), selectinload(InventoryItem.location))
             .order_by(InventoryItem.name).all())
    value = sum((Decimal(i.quantity or 0) * Decimal(i.unit_price or 0) for i in items), Decimal('0'))
    low = sum(1 for i in items if Decimal(i.quantity or 0) <= Decimal(i.min_stock_level or 0))
    return render_template('inventory/view_category.html', category=category, items=items,
                           value=value, low=low)


@inventory_bp.route('/categories/edit/<uuid:category_id>', methods=['GET', 'POST'])
@login_required
@permission_required(P.CATEGORY_EDIT)
def edit_category(category_id):
    org_id = _oid()
    category = Category.for_org(org_id).filter_by(id=category_id).first_or_404()
    form = CategoryForm(obj=category)
    if form.validate_on_submit():
        name = form.name.data.strip()
        if not _unique_category_name(org_id, name, exclude_id=category.id):
            form.name.errors.append('A category with this name already exists.')
        else:
            category.name = name
            category.description = (form.description.data or '').strip() or None
            db.session.commit()
            flash('Category updated.', 'success')
            return redirect(url_for('inventory.view_category', category_id=category.id))
    return render_template('inventory/add_category.html', form=form, category=category)


@inventory_bp.route('/categories/delete/<uuid:category_id>', methods=['POST'])
@login_required
@permission_required(P.CATEGORY_DELETE)
def delete_category(category_id):
    category = Category.for_org(_oid()).filter_by(id=category_id).first_or_404()
    if category.inventory_items:
        flash('Cannot delete a category that has inventory items.', 'danger')
        return redirect(url_for('inventory.categories'))
    db.session.delete(category); db.session.commit()
    flash('Category deleted.', 'success')
    return redirect(url_for('inventory.categories'))


# ── Reports ───────────────────────────────────────────────────────────────────

@inventory_bp.route('/report')
@login_required
@permission_required(P.REPORT_INVENTORY)
def inventory_report():
    """Stock valuation: what is on hand, what it is worth, grouped by category."""
    org_id = _oid()
    items = (InventoryItem.for_org(org_id)
             .options(selectinload(InventoryItem.category), selectinload(InventoryItem.location))
             .order_by(InventoryItem.name).all())
    today = date.today()
    groups: dict = {}
    totals = {'items': 0, 'value': Decimal('0'), 'low': 0, 'expired': 0, 'unpriced': 0}
    for i in items:
        qty = Decimal(i.quantity or 0)
        value = qty * Decimal(i.unit_price) if i.unit_price else None
        row = {'item': i, 'qty': qty, 'value': value,
               'low': qty <= Decimal(i.min_stock_level or 0),
               'expired': bool(i.expiry_date and i.expiry_date <= today)}
        key = i.category.name if i.category else 'Uncategorised'
        g_ = groups.setdefault(key, {'name': key, 'rows': [], 'value': Decimal('0')})
        g_['rows'].append(row)
        if value:
            g_['value'] += value
            totals['value'] += value
        totals['items'] += 1
        totals['low'] += row['low']
        totals['expired'] += row['expired']
        totals['unpriced'] += value is None
    ordered = sorted(groups.values(), key=lambda g_: (-g_['value'], g_['name']))
    return render_template('inventory/report.html', groups=ordered, totals=totals, today=today)


USAGE_PERIODS = (30, 90, 365)


@inventory_bp.route('/usage-report')
@login_required
@permission_required(P.REPORT_USAGE)
@feature_required('usage_report')
def usage_report():
    """What was used, by item, over a chosen period (stock out movements only)."""
    from app.models import Profile
    org_id = _oid()
    days = request.args.get('days', type=int)
    days = days if days in USAGE_PERIODS else 30
    since = datetime.now(timezone.utc) - timedelta(days=days)

    out = (StockTransaction.query
           .join(InventoryItem, InventoryItem.id == StockTransaction.inventory_item_id)
           .filter(InventoryItem.organization_id == org_id, StockTransaction.type == 'outbound',
                   StockTransaction.created_at >= since))
    top = (out.with_entities(InventoryItem.id, InventoryItem.name, InventoryItem.unit_price,
                             InventoryItem.quantity,
                             func.sum(StockTransaction.quantity), func.count(StockTransaction.id),
                             func.max(StockTransaction.created_at))
           .group_by(InventoryItem.id, InventoryItem.name, InventoryItem.unit_price, InventoryItem.quantity)
           .order_by(func.sum(StockTransaction.quantity).desc()).limit(50).all())
    items = []
    for iid, name, price, on_hand, used, n, last in top:
        used = Decimal(used or 0)
        per_day = used / days
        items.append({'id': iid, 'name': name, 'used': used, 'count': n, 'last': last,
                      'value': used * Decimal(price) if price else None,
                      'on_hand': Decimal(on_hand or 0),
                      'cover': (Decimal(on_hand or 0) / per_day) if per_day > 0 else None})
    recent = (out.options(selectinload(StockTransaction.item))
              .order_by(StockTransaction.created_at.desc()).limit(100).all())
    people = {p.id: p for p in Profile.query.filter(
        Profile.id.in_({m.performed_by for m in recent if m.performed_by})).all()} if recent else {}
    return render_template('inventory/usage_report.html', days=days, periods=USAGE_PERIODS,
                           items=items, recent=recent, people=people,
                           total_moves=out.count(),
                           total_value=sum((r['value'] for r in items if r['value']), Decimal('0')))


@inventory_bp.route('/expiry-report')
@login_required
@permission_required(P.REPORT_EXPIRY)
def expiry_report():
    today = date.today()
    window = expiry_days()
    items = (InventoryItem.for_org(_oid())
             .filter(InventoryItem.expiry_date.isnot(None),
                     InventoryItem.expiry_date <= today + timedelta(days=window))
             .options(selectinload(InventoryItem.category), selectinload(InventoryItem.location))
             .order_by(InventoryItem.expiry_date, InventoryItem.name).all())
    rows = []
    for i in items:
        qty = Decimal(i.quantity or 0)
        days = (i.expiry_date - today).days
        if days <= 0 and qty <= 0:
            continue            # expired and already used up or disposed: nothing to act on
        rows.append({'item': i, 'days': days, 'qty': qty, 'expired': days <= 0,
                     'value': qty * Decimal(i.unit_price) if i.unit_price else None})
    return render_template('inventory/expiry_report.html', window=window, rows=rows, today=today)


@inventory_bp.route('/low-stock')
@login_required
@permission_required(P.INVENTORY_VIEW)
def low_stock():
    org_id = _oid()
    items = (InventoryItem.for_org(org_id)
             .filter(func.coalesce(InventoryItem.quantity, 0) <= func.coalesce(InventoryItem.min_stock_level, 0))
             .options(selectinload(InventoryItem.supplier), selectinload(InventoryItem.category))
             .order_by(InventoryItem.quantity, InventoryItem.name).all())
    # Requests already raised for these items and not yet received, so nobody orders twice.
    open_requests = {}
    if items:
        for r in (NewItemRequest.for_org(org_id)
                  .filter(NewItemRequest.status.in_(('new', 'approved')))
                  .with_entities(NewItemRequest.item_name, NewItemRequest.catalog_number,
                                 NewItemRequest.status, NewItemRequest.quantity)):
            open_requests.setdefault(('n', (r.item_name or '').strip().lower()), r)
            if r.catalog_number:
                open_requests.setdefault(('c', r.catalog_number.strip().lower()), r)
    rows = []
    for item in items:
        qty = Decimal(item.quantity or 0)
        reorder = Decimal(item.min_stock_level or 0)
        # Bring stock back to twice the reorder level (at least one unit).
        suggested = max(reorder * 2 - qty, Decimal('1'))
        pending = (open_requests.get(('c', (item.catalog_number or '').strip().lower()))
                   if item.catalog_number else None) or open_requests.get(('n', item.name.strip().lower()))
        rows.append({'item': item, 'qty': qty, 'reorder': reorder, 'out': qty <= 0,
                     'shortfall': max(reorder - qty, Decimal('0')),
                     'suggested': suggested.to_integral_value(rounding='ROUND_CEILING'),
                     'cost': (suggested * Decimal(item.unit_price)) if item.unit_price else None,
                     'pending': pending})
    return render_template('inventory/low_stock.html', rows=rows,
                           projects=Project.for_org(org_id).order_by(Project.name).all())


@inventory_bp.route('/request-low-stock/<uuid:item_id>', methods=['POST'])
@login_required
@permission_required(P.REQUEST_CREATE)
def request_low_stock_item(item_id):
    from app.services.mailer import notify_new_request
    from app.services.notifications import push_new_request
    from app.services.org_settings import approval_required

    org_id = _oid()
    item = InventoryItem.for_org(org_id).filter_by(id=item_id).first_or_404()
    item_name = (request.form.get('item_name') or '').strip()
    reason = (request.form.get('reason') or '').strip()
    try:
        quantity = Decimal(request.form.get('quantity') or '0')
        if not quantity.is_finite() or quantity <= 0:
            raise ValueError
    except (ArithmeticError, ValueError):
        quantity = None
    if not item_name or not reason or quantity is None:
        flash('Enter the item name, a quantity above zero and a reason.', 'danger')
        return redirect(url_for('inventory.low_stock'))
    from app.billing.features import quota_allows, quota_message
    if not quota_allows('requests'):
        flash(quota_message('requests'), 'warning')
        return redirect(url_for('inventory.low_stock'))
    try:
        project_id = uuid.UUID(request.form['project_id']) if request.form.get('project_id') else None
        if project_id and not Project.for_org(org_id).filter_by(id=project_id).first():
            project_id = None
        req = NewItemRequest(
            organization_id=org_id, item_name=item_name,
            catalog_number=request.form.get('catalog_number') or item.catalog_number,
            category_id=item.category_id, supplier_id=item.supplier_id,
            quantity=quantity,
            unit_price=Decimal(request.form.get('unit_price')) if request.form.get('unit_price') else None,
            tax=0, urgency=request.form.get('urgency', 'normal'), reason=reason,
            specifications=request.form.get('specifications', ''),
            project_id=project_id, company=request.form.get('company') or item.company,
            requester_id=current_user.id, status='new')
        auto = not approval_required()
        if auto:
            req.status, req.approved_by, req.date_approved = 'approved', current_user.id, datetime.utcnow()
        db.session.add(req)
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Low-stock request error')
        flash('Could not create the request. Please try again.', 'danger')
        return redirect(url_for('inventory.low_stock'))
    for send in (notify_new_request, push_new_request):
        try:
            send(req)
        except Exception:
            current_app.logger.exception('Request notification failed')
    flash(f'Request for {item_name} submitted' + (' and approved automatically.' if auto else '.'), 'success')
    return redirect(url_for('inventory.low_stock'))


@inventory_bp.route('/search')
@login_required
@permission_required(P.INVENTORY_VIEW)
def search_items():
    term  = request.args.get('term', '')
    items = InventoryItem.for_org(_oid()).filter(
        InventoryItem.name.ilike(f'%{term}%')).limit(20).all()
    return jsonify([{'id': str(i.id), 'name': i.name,
                     'catalog_number': i.catalog_number, 'price': float(i.unit_price or 0)}
                    for i in items])


# ── Import / Export ───────────────────────────────────────────────────────────

@inventory_bp.route('/import', methods=['GET', 'POST'])
@login_required
@permission_required(P.INVENTORY_IMPORT)
@feature_required('bulk_import')
def import_inventory():
    if request.method == 'POST':
        file = request.files.get('file')
        if not file or not file.filename:
            flash('No file selected.', 'danger')
            return redirect(request.url)
        allowed_ext = {'xlsx', 'xls'}
        ext = file.filename.rsplit('.', 1)[-1].lower() if '.' in file.filename else ''
        if ext not in allowed_ext:
            flash('Invalid file type. Only .xlsx and .xls files are accepted.', 'danger')
            return redirect(request.url)
        overwrite = 'overwrite' in request.form
        filepath  = os.path.join(current_app.config['UPLOAD_FOLDER'],
                                 secure_filename(file.filename))
        file.save(filepath)
        try:
            df = pd.read_excel(filepath)
        except Exception as e:
            flash(f'Error reading Excel file: {e}', 'danger')
            return redirect(request.url)
        finally:
            if os.path.exists(filepath):
                os.remove(filepath)
        added = skipped = overwritten = 0
        details = []
        df.columns = [str(c).strip().lower().replace(' ', '_') for c in df.columns]

        def get_val(r, *keys, default=None):
            val = None
            found = False
            for key in keys:
                if key in r:
                    val = r.get(key)
                    found = True
                    break
            if not found:
                return default
            if pd.isna(val):
                return default
            if isinstance(val, str) and not val.strip() and default is not None:
                return default
            return val

        def parse_date_cell(value):
            if value is None or pd.isna(value):
                return None
            if isinstance(value, datetime):
                return value.date()
            if isinstance(value, date):
                return value
            parsed = pd.to_datetime(value, errors='coerce')
            if pd.isna(parsed):
                return None
            return parsed.date()

        def parse_float_cell(value, default=0):
            if value is None or pd.isna(value):
                return default
            try:
                return float(value)
            except (TypeError, ValueError):
                return default

        def clean_text(value):
            if value is None or pd.isna(value):
                return None
            text = str(value).strip()
            return text or None

        def parse_bool_cell(value, default=False):
            if value is None or pd.isna(value):
                return default
            if isinstance(value, bool):
                return value
            text = str(value).strip().lower()
            if text in ('1', 'true', 'yes', 'y', 'hazardous', 'chemical'):
                return True
            if text in ('0', 'false', 'no', 'n', 'none', ''):
                return False
            return default

        def get_or_create_category(name_value):
            category_name = clean_text(name_value)
            if not category_name:
                return None
            category = Category.for_org(org_id).filter(
                db.func.lower(Category.name) == category_name.lower()
            ).first()
            if not category:
                category = Category(organization_id=org_id, name=category_name)
                db.session.add(category)
                db.session.flush()
            return category

        def get_or_create_supplier(name_value):
            supplier_name = clean_text(name_value)
            if not supplier_name:
                return None
            supplier = Supplier.for_org(org_id).filter(
                db.func.lower(Supplier.name) == supplier_name.lower()
            ).first()
            if not supplier:
                supplier = Supplier(organization_id=org_id, name=supplier_name)
                db.session.add(supplier)
                db.session.flush()
            return supplier

        def get_or_create_location(name_value):
            location_name = clean_text(name_value)
            if not location_name:
                return None
            location = Location.for_org(org_id).filter(
                db.func.lower(Location.path) == location_name.lower()
            ).first()
            if not location:
                location = Location.for_org(org_id).filter(
                    db.func.lower(Location.name) == location_name.lower()
                ).first()
            if not location:
                location = Location(
                    organization_id=org_id,
                    name=location_name,
                    path=location_name,
                    is_active=True
                )
                db.session.add(location)
                db.session.flush()
            return location

        org_id = _oid()
        for idx, row in df.iterrows():
            name_val = get_val(row, 'item_name', 'name', default='')
            name = str(name_val).strip()
            if not name:
                details.append({'row': idx+2, 'name': '', 'action': 'Skipped',
                                 'reason': 'No item name'})
                skipped += 1; continue
            quantity = parse_float_cell(get_val(row, 'quantity_in_stock', 'quantity', default=0), 0)
            unit_price = parse_float_cell(get_val(row, 'unit_price', 'price', default=0), 0)
            min_stock_level = parse_float_cell(get_val(row, 'min_stock_alert', 'min_stock_level', default=5), 5)
            expiry_date = parse_date_cell(get_val(row, 'expiry_date', 'expiry', default=None))
            category = get_or_create_category(get_val(row, 'category', 'category_name', default=None))
            supplier = get_or_create_supplier(get_val(row, 'supplier', 'vendor', 'supplier_name', 'vendor_name', default=None))
            location = get_or_create_location(get_val(row, 'location', 'storage_location', 'storage', default=None))
            company = get_val(
                row,
                'company',
                'company_name',
                'manufacturer',
                'manufacturer_name',
                'brand',
                'make',
                default=None
            )
            
            existing = InventoryItem.for_org(org_id).filter_by(name=name).first()
            if existing:
                if overwrite:
                    existing.catalog_number    = get_val(row, 'catalog_number', default=existing.catalog_number)
                    existing.category_id       = category.id if category else existing.category_id
                    existing.supplier_id       = supplier.id if supplier else existing.supplier_id
                    existing.location_id       = location.id if location else existing.location_id
                    imported_qty = Decimal(str(quantity or 0))
                    # A lot-tracked item's quantity and expiry come from its lots.
                    if (not existing.track_lots and imported_qty >= 0
                            and imported_qty != Decimal(str(existing.quantity or 0))):
                        stock_svc.record_movement(existing, 'count', imported_qty,
                                                  user_id=current_user.id, lock=False,
                                                  reason='Quantity set by spreadsheet import')
                    existing.unit_price        = unit_price
                    existing.pack_size         = get_val(row, 'pack_size', default=existing.pack_size)
                    if not existing.track_lots:
                        existing.expiry_date   = expiry_date
                    existing.min_stock_level   = min_stock_level
                    existing.company           = company if company is not None else existing.company
                    existing.barcode           = get_val(row, 'barcode', 'qr', 'qr_code', default=existing.barcode)
                    existing.is_chemical       = parse_bool_cell(get_val(row, 'is_chemical', 'chemical', default=existing.is_chemical), existing.is_chemical)
                    existing.hazard_flags      = get_val(row, 'hazard_flags', 'hazard', default=existing.hazard_flags)
                    existing.storage_reqs      = get_val(row, 'storage_reqs', 'storage_requirements', default=existing.storage_reqs)
                    existing.notes             = clean_text(get_val(row, 'notes', 'note', default=None)) or existing.notes
                    overwritten += 1
                    details.append({'row': idx+2, 'name': name, 'action': 'Overwritten',
                                    'reason': ('Quantity and expiry kept: this item is tracked by lot'
                                               if existing.track_lots else '')})
                else:
                    skipped += 1
                    details.append({'row': idx+2, 'name': name, 'action': 'Skipped',
                                    'reason': 'Already in inventory (tick "overwrite" to update it)'})
                continue
            
            new_item = InventoryItem(
                id=uuid.uuid4(),
                organization_id=org_id, 
                name=name,
                catalog_number=get_val(row, 'catalog_number', default=None),
                category_id=category.id if category else None,
                supplier_id=supplier.id if supplier else None,
                location_id=location.id if location else None,
                quantity=0,
                unit_price=unit_price,
                pack_size=get_val(row, 'pack_size', default=None),
                expiry_date=expiry_date,
                min_stock_level=min_stock_level,
                company=company,
                barcode=get_val(row, 'barcode', 'qr', 'qr_code', default=None),
                is_chemical=parse_bool_cell(get_val(row, 'is_chemical', 'chemical', default=False), False),
                hazard_flags=get_val(row, 'hazard_flags', 'hazard', default=None),
                storage_reqs=get_val(row, 'storage_reqs', 'storage_requirements', default=None),
                notes=clean_text(get_val(row, 'notes', 'note', default=None)))
            db.session.add(new_item)
            if quantity and quantity > 0:
                stock_svc.record_movement(new_item, 'in', quantity, user_id=current_user.id,
                                          lock=False, reason='Opening balance (spreadsheet import)')
            added += 1
            details.append({'row': idx+2, 'name': name, 'action': 'Added', 'reason': ''})
        db.session.commit()
        return render_template('inventory/import_result.html',
                               added=added, skipped=skipped,
                               overwritten=overwritten, details=details)
    return render_template('inventory/import_inventory.html')


IMPORT_TEMPLATE_COLUMNS = [
    ('item_name', 'Sodium chloride, ACS grade'), ('catalog_number', 'S7653'), ('category', 'Salts'),
    ('supplier', 'Sigma-Aldrich'), ('company', 'Merck'), ('quantity', 3), ('pack_size', '500 g'),
    ('unit_price', 1450), ('min_stock_level', 1), ('location', 'Store room / Shelf B2'),
    ('expiry_date', '2027-06-30'), ('barcode', ''), ('is_chemical', 'no'), ('hazard_flags', ''),
    ('storage_reqs', ''), ('notes', 'Keep tightly closed'),
]


@inventory_bp.route('/import/template')
@login_required
@permission_required(P.INVENTORY_IMPORT)
def import_template():
    """An Excel file with the expected columns and one example row."""
    df = pd.DataFrame([{k: v for k, v in IMPORT_TEMPLATE_COLUMNS}])
    buf = BytesIO()
    with pd.ExcelWriter(buf, engine='xlsxwriter') as writer:
        df.to_excel(writer, index=False, sheet_name='Inventory')
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name='labcore_inventory_template.xlsx',
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


@inventory_bp.route('/export')
@login_required
@permission_required(P.INVENTORY_EXPORT)
@feature_required('excel_export')
def export_inventory():
    items  = InventoryItem.for_org(_oid()).all()
    output = BytesIO()
    with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
        pd.DataFrame([{
            'item_name': i.name, 'catalog_number': i.catalog_number,
            'category': i.category.name if i.category else '',
            'vendor': i.supplier.name if i.supplier else '',
            'quantity_in_stock': float(i.quantity or 0), 'unit_price': float(i.unit_price or 0),
            'pack_size': i.pack_size, 'location': (i.location.path or i.location.name) if i.location else '',
            'expiry_date': i.expiry_date.strftime('%Y-%m-%d') if i.expiry_date else '',
            'min_stock_alert': float(i.min_stock_level or 0),
        } for i in items]).to_excel(writer, index=False)
    output.seek(0)
    return send_file(output, download_name='inventory_export.xlsx', as_attachment=True)


@inventory_bp.route('/api/categories/add', methods=['POST'])
@login_required
@permission_required(P.CATEGORY_CREATE)
@feature_required('manage_categories')
def api_add_category():
    data = request.get_json()
    name = (data.get('name') or '').strip()
    if not name:
        return jsonify({'status': 'error', 'message': 'Name is required'}), 400
    
    existing = Category.for_org(_oid()).filter_by(name=name).first()
    if existing:
        return jsonify({'status': 'error', 'message': 'Category already exists.'}), 400
        
    new_cat = Category(organization_id=_oid(), name=name, description=data.get('description'))
    db.session.add(new_cat)
    db.session.commit()
    
    return jsonify({
        'status': 'success',
        'category': {'id': str(new_cat.id), 'name': new_cat.name}
    })


@inventory_bp.route('/api/locations/add', methods=['POST'])
@login_required
@permission_required(P.CATEGORY_CREATE)
@feature_required('manage_categories')
def api_add_location():
    data = request.get_json() or {}
    name = (data.get('name') or '').strip()
    loc_type = (data.get('type') or '').strip() or None
    parent_id = data.get('parent_id') or None

    if not name:
        return jsonify({'status': 'error', 'message': 'Location name is required'}), 400

    org_id = _oid()
    parent = None
    if parent_id:
        try:
            parent_uuid = uuid.UUID(parent_id)
        except (TypeError, ValueError):
            return jsonify({'status': 'error', 'message': 'Invalid parent location'}), 400
        parent = Location.for_org(org_id).filter_by(id=parent_uuid).first()
        if not parent:
            return jsonify({'status': 'error', 'message': 'Parent location not found'}), 404

    path = f"{parent.path or parent.name} > {name}" if parent else name
    existing = Location.for_org(org_id).filter_by(path=path).first()
    if existing:
        return jsonify({'status': 'error', 'message': 'Location already exists.'}), 400

    location = Location(
        organization_id=org_id,
        name=name,
        type=loc_type,
        parent_id=parent.id if parent else None,
        path=path,
        is_active=True
    )
    db.session.add(location)
    db.session.commit()

    return jsonify({
        'status': 'success',
        'location': {
            'id': str(location.id),
            'name': location.path or location.name
        }
    }), 201


# ── Helpers ───────────────────────────────────────────────────────────────────

def _inventory_form(**kwargs):
    org_id = _oid()
    from app.services.org_defaults import seed_if_brand_new
    seed_if_brand_new(org_id)
    form = InventoryForm(**kwargs)
    form.category_id.choices = [(str(c.id), c.name)
                                for c in Category.for_org(org_id).all()]
    keep = getattr(kwargs.get('obj'), 'supplier_id', None)
    form.supplier_id.choices = [(str(v.id), v.name)
                                for v in Supplier.selectable_for(org_id, keep_id=keep).all()]
    form.location_id.choices = [('', 'Unassigned')] + [
        (str(l.id), l.path or l.name)
        for l in Location.for_org(org_id).order_by(Location.name).all()
    ]
    return form
