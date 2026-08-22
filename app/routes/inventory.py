"""Inventory blueprint — all queries scoped to g.org."""
import os
import uuid
import mimetypes
from datetime import date, datetime, timedelta
from io import BytesIO

import pandas as pd
from flask import (Blueprint, current_app, flash, g, jsonify,
                   redirect, render_template, request, send_file, url_for,
                   Response)
from app.auth import current_user, login_required
from werkzeug.utils import secure_filename

from app.decorators import permission_required
from app.extensions import db
from app.forms import CategoryForm, InventoryForm, StockMovementForm
from app.models import (Category, InventoryItem, NewItemRequest,
                         Project, StockTransaction, Location, Supplier)
from app.rbac import P
from app.services.mailer import notify_low_stock
from app.services.notifications import push_low_stock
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
    items      = InventoryItem.for_org(org_id).all()
    categories = Category.for_org(org_id).all()
    today      = date.today()
    for item in items:
        item.is_low_stock = 0 < item.quantity <= item.min_stock_level
        item.is_out_stock = item.quantity == 0
        item.is_expiring  = bool(
            item.expiry_date and item.expiry_date > today
            and (item.expiry_date - today).days <= 30)
    return render_template('inventory/inventory.html',
                           inventory_items=items, categories=categories, today=today)


@inventory_bp.route('/add', methods=['GET', 'POST'])
@login_required
@permission_required(P.INVENTORY_CREATE)
def add_inventory():
    form = _inventory_form()
    if form.validate_on_submit():
        if not user_can_add_inventory_item(_oid()):
            flash('Your organization has reached the inventory limit for your current plan. Please upgrade your subscription to add more items.', 'warning')
            return redirect(url_for('billing.pricing'))
        # Handle file upload for msds_file
        msds_path = None
        if 'msds_file' in request.files and request.files['msds_file'].filename:
            from app.services.storage import StorageService
            file = request.files['msds_file']
            # Using org_id for structured pathing as requested: msds/{org_id}/filename
            msds_path = StorageService.upload_file(file, 'msds', str(_oid()))
            if msds_path:
                flash('MSDS document uploaded successfully.', 'info')
            else:
                flash('Failed to upload MSDS document. Please try again.', 'warning')

        new_item = InventoryItem(
            organization_id=_oid(),
            name=form.item_name.data, 
            catalog_number=form.catalog_number.data,
            category_id=uuid.UUID(form.category_id.data), 
            supplier_id=uuid.UUID(form.supplier_id.data),
            quantity=float(form.quantity.data), 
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
            msds_file_path=msds_path
        )
        db.session.add(new_item)
        db.session.commit()
        flash('Item added successfully.', 'success')
        return redirect(url_for('inventory.inventory'))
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

    if form.validate_on_submit():
        item.name = form.name.data
        item.catalog_number = form.catalog_number.data
        item.category_id = uuid.UUID(form.category_id.data) if form.category_id.data else None
        item.supplier_id = uuid.UUID(form.supplier_id.data) if form.supplier_id.data else None
        item.quantity = float(form.quantity.data) if form.quantity.data is not None else 0
        item.pack_size = form.pack_size.data
        item.location_id = uuid.UUID(form.location_id.data) if form.location_id.data else None
        item.unit_price = form.unit_price.data
        item.expiry_date = form.expiry_date.data
        item.min_stock_level = form.min_stock_level.data
        item.company = form.company.data
        item.barcode = form.barcode.data
        item.is_chemical = bool(form.is_chemical.data)
        item.hazard_flags = form.hazard_flags.data if form.is_chemical.data else None
        item.storage_reqs = form.storage_reqs.data

        if 'msds_file' in request.files and request.files['msds_file'].filename:
            from app.services.storage import StorageService
            file = request.files['msds_file']
            
            # Delete the old MSDS file if it exists
            if item.msds_file_path and '/' in item.msds_file_path:
                StorageService.delete_file('msds', item.msds_file_path)
            
            # Upload new MSDS
            msds_path = StorageService.upload_file(file, 'msds', str(_oid()))
            if msds_path:
                item.msds_file_path = msds_path
                flash('MSDS document updated successfully.', 'info')
            else:
                flash('Failed to update MSDS document. Please try again.', 'warning')

        db.session.commit()
        flash('Item updated successfully.', 'success')
        return redirect(url_for('inventory.inventory'))
    return render_template('inventory/edit_inventory.html', form=form, item=item)


@inventory_bp.route('/view/<uuid:item_id>')
@login_required
@permission_required(P.INVENTORY_VIEW)
def view_inventory(item_id):
    org_id = _oid()
    item      = InventoryItem.for_org(org_id).filter_by(id=item_id).first_or_404()
    movements = StockTransaction.for_org(org_id).filter_by(
        inventory_item_id=item_id).order_by(StockTransaction.created_at.desc()).all()

    # Use a local preview route so private MSDS files render reliably.
    msds_preview_url = None
    if item.msds_file_path:
        msds_preview_url = url_for('inventory.msds_preview', item_id=item.id)

    return render_template('inventory/view_inventory.html',
                           item=item, movements=movements,
                           msds_preview_url=msds_preview_url,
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
    qr_data = url_for('inventory.view_inventory', item_id=item.id, _external=True)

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
    item = InventoryItem.for_org(_oid()).filter_by(id=item_id).first_or_404()
    db.session.delete(item); db.session.commit()
    flash('Item deleted.', 'success')
    return redirect(url_for('inventory.inventory'))


@inventory_bp.route('/stock-movement/<uuid:item_id>', methods=['GET', 'POST'])
@login_required
@permission_required(P.STOCK_MOVE)
def stock_movement(item_id):
    org_id = _oid()
    item = InventoryItem.for_org(org_id).filter_by(id=item_id).first_or_404()
    form = StockMovementForm()
    if form.validate_on_submit():
        mv_type = request.form.get('movement_type')
        db_type = 'inbound' if mv_type == 'add' else 'outbound'
        
        if mv_type not in ('add', 'remove'):
            flash('Invalid movement type.', 'danger')
            return redirect(url_for('inventory.stock_movement', item_id=item_id))
        
        current_quantity = float(item.quantity or 0)
        form_quantity = float(form.quantity.data)
        
        if mv_type == 'remove' and form_quantity > current_quantity:
            flash(f'Cannot remove more than available stock ({current_quantity}).', 'danger')
            return redirect(url_for('inventory.stock_movement', item_id=item_id))
        
        mv = StockTransaction(
            organization_id=org_id, 
            inventory_item_id=item.id, 
            type=db_type,
            quantity=form_quantity, 
            performed_by=current_user.id, 
            reason=form.reason.data
        )
        
        if current_user.can(P.STOCK_APPROVE):
            mv.approved = True
            mv.approved_by = current_user.id
            old_qty = current_quantity
            item.quantity = current_quantity + form_quantity if mv_type == 'add' else current_quantity - form_quantity
            
            # Trigger low stock alert if it just dropped below min level
            if mv_type == 'remove' and float(item.quantity) <= float(item.min_stock_level or 0) < old_qty:
                notify_low_stock(item)
                push_low_stock(item)
                
            flash('Stock movement recorded and inventory updated.', 'success')
        else:
            flash('Stock movement request submitted for approval.', 'success')
        
        db.session.add(mv)
        db.session.commit()
        return redirect(url_for('inventory.view_inventory', item_id=item_id))
    return render_template('inventory/stock_movement.html', form=form, item=item)


# ── Categories ────────────────────────────────────────────────────────────────

@inventory_bp.route('/categories')
@login_required
@permission_required(P.CATEGORY_VIEW)
def categories():
    return render_template('inventory/categories.html',
                           categories=Category.for_org(_oid()).all())


@inventory_bp.route('/categories/add', methods=['GET', 'POST'])
@login_required
@permission_required(P.CATEGORY_CREATE)
def add_category():
    form = CategoryForm()
    if form.validate_on_submit():
        db.session.add(Category(organization_id=_oid(),
                                 name=form.name.data, description=form.description.data))
        db.session.commit()
        flash('Category added.', 'success')
        return redirect(url_for('inventory.categories'))
    return render_template('inventory/add_category.html', form=form)


@inventory_bp.route('/categories/view/<uuid:category_id>')
@login_required
@permission_required(P.CATEGORY_VIEW)
def view_category(category_id):
    org_id = _oid()
    category = Category.for_org(org_id).filter_by(id=category_id).first_or_404()
    return render_template('inventory/view_category.html', category=category,
                           items=InventoryItem.for_org(org_id).filter_by(
                               category_id=category_id).all())


@inventory_bp.route('/categories/edit/<uuid:category_id>', methods=['GET', 'POST'])
@login_required
@permission_required(P.CATEGORY_EDIT)
def edit_category(category_id):
    org_id = _oid()
    category = Category.for_org(org_id).filter_by(id=category_id).first_or_404()
    form = CategoryForm(obj=category)
    if form.validate_on_submit():
        category.name = form.name.data; category.description = form.description.data
        db.session.commit(); flash('Category updated.', 'success')
        return redirect(url_for('inventory.categories'))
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
    org_id = _oid()
    items = InventoryItem.for_org(org_id).all(); today = date.today()
    return render_template('inventory/report.html', inventory_items=items,
        total_items=len(items),
        low_stock_count=sum(1 for i in items if i.quantity <= i.min_stock_level),
        expired_count=sum(1 for i in items if i.expiry_date and i.expiry_date < today),
        today=today)


@inventory_bp.route('/usage-report')
@login_required
@permission_required(P.REPORT_USAGE)
def usage_report():
    return render_template('inventory/usage_report.html',
        usage_data=StockTransaction.for_org(_oid()).order_by(
            StockTransaction.created_at.desc()).all())


@inventory_bp.route('/expiry-report')
@login_required
@permission_required(P.REPORT_EXPIRY)
def expiry_report():
    today = date.today()
    upcoming = InventoryItem.for_org(_oid()).filter(
        InventoryItem.expiry_date.isnot(None), InventoryItem.expiry_date > today,
        InventoryItem.expiry_date <= today + timedelta(days=30),
    ).order_by(InventoryItem.expiry_date).all()
    return render_template('inventory/expiry_report.html',
        items=[{'item': i, 'days_remaining': (i.expiry_date - today).days}
               for i in upcoming])


@inventory_bp.route('/low-stock')
@login_required
@permission_required(P.INVENTORY_VIEW)
def low_stock():
    org_id = _oid()
    return render_template('inventory/low_stock.html',
        inventory_items=InventoryItem.for_org(org_id).filter(
            InventoryItem.quantity <= InventoryItem.min_stock_level).all(),
        projects=Project.for_org(org_id).all())


@inventory_bp.route('/request-low-stock/<uuid:item_id>', methods=['POST'])
@login_required
@permission_required(P.REQUEST_CREATE)
def request_low_stock_item(item_id):
    org_id = _oid()
    item = InventoryItem.for_org(org_id).filter_by(id=item_id).first_or_404()
    item_name = request.form.get('item_name')
    quantity  = request.form.get('quantity')
    reason    = request.form.get('reason')
    if not all([item_name, quantity, reason]):
        flash('Please fill in all required fields.', 'danger')
        return redirect(url_for('inventory.low_stock'))
    try:
        req = NewItemRequest(
            organization_id=org_id,
            item_name=item_name, 
            catalog_number=request.form.get('catalog_number'),
            category_id=item.category_id, 
            supplier_id=item.supplier_id,
            quantity=float(quantity),
            unit_price=float(request.form.get('unit_price') or 0) or None,
            tax=0, urgency=request.form.get('urgency', 'normal'), reason=reason,
            specifications=request.form.get('specifications', ''),
            project_id=uuid.UUID(request.form.get('project_id')) if request.form.get('project_id') else None,
            company=request.form.get('company'),
            requester_id=current_user.id, 
            status='new'
        )
        db.session.add(req)
        db.session.commit()
        flash('Item request submitted successfully.', 'success')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Low-stock request error: {e}')
        flash('Error creating request.', 'danger')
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
                details.append({'row': idx+2, 'action': 'Skipped',
                                 'reason': 'Missing item_name/name'})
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
                    existing.quantity          = quantity
                    existing.unit_price        = unit_price
                    existing.pack_size         = get_val(row, 'pack_size', default=existing.pack_size)
                    existing.expiry_date       = expiry_date
                    existing.min_stock_level   = min_stock_level
                    existing.company           = company if company is not None else existing.company
                    existing.barcode           = get_val(row, 'barcode', 'qr', 'qr_code', default=existing.barcode)
                    existing.is_chemical       = parse_bool_cell(get_val(row, 'is_chemical', 'chemical', default=existing.is_chemical), existing.is_chemical)
                    existing.hazard_flags      = get_val(row, 'hazard_flags', 'hazard', default=existing.hazard_flags)
                    existing.storage_reqs      = get_val(row, 'storage_reqs', 'storage_requirements', default=existing.storage_reqs)
                    overwritten += 1
                    details.append({'row': idx+2, 'action': 'Overwritten', 'reason': ''})
                else:
                    skipped += 1
                    details.append({'row': idx+2, 'action': 'Skipped',
                                    'reason': 'Duplicate'})
                continue
            
            db.session.add(InventoryItem(
                organization_id=org_id, 
                name=name,
                catalog_number=get_val(row, 'catalog_number', default=None),
                category_id=category.id if category else None,
                supplier_id=supplier.id if supplier else None,
                location_id=location.id if location else None,
                quantity=quantity,
                unit_price=unit_price,
                pack_size=get_val(row, 'pack_size', default=None),
                expiry_date=expiry_date,
                min_stock_level=min_stock_level,
                company=company,
                barcode=get_val(row, 'barcode', 'qr', 'qr_code', default=None),
                is_chemical=parse_bool_cell(get_val(row, 'is_chemical', 'chemical', default=False), False),
                hazard_flags=get_val(row, 'hazard_flags', 'hazard', default=None),
                storage_reqs=get_val(row, 'storage_reqs', 'storage_requirements', default=None)))
            added += 1
            details.append({'row': idx+2, 'action': 'Added', 'reason': ''})
        db.session.commit()
        return render_template('inventory/import_result.html',
                               added=added, skipped=skipped,
                               overwritten=overwritten, details=details)
    return render_template('inventory/import_inventory.html')


@inventory_bp.route('/export')
@login_required
@permission_required(P.INVENTORY_EXPORT)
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
@permission_required(P.INVENTORY_CREATE)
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
@permission_required(P.INVENTORY_CREATE)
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
    form = InventoryForm(**kwargs)
    form.category_id.choices = [(str(c.id), c.name)
                                for c in Category.for_org(org_id).all()]
    form.supplier_id.choices = [(str(v.id), v.name)
                                for v in Supplier.for_org(org_id).order_by(
                                    Supplier.name).all()]
    form.location_id.choices = [('', 'Unassigned')] + [
        (str(l.id), l.path or l.name)
        for l in Location.for_org(org_id).order_by(Location.name).all()
    ]
    return form
