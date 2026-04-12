"""Inventory blueprint — all queries scoped to g.org."""
import os
from datetime import date, datetime, timedelta
from io import BytesIO

import pandas as pd
from flask import (Blueprint, current_app, flash, g, jsonify,
                   redirect, render_template, request, send_file, url_for)
from flask_login import current_user, login_required
from werkzeug.utils import secure_filename

from app.decorators import permission_required
from app.extensions import db
from app.forms import CategoryForm, InventoryForm, StockMovementForm
from app.models import (Category, Inventory, NewItemRequest,
                        Project, StockMovement, StorageLocation)
from app.rbac import P

inventory_bp = Blueprint('inventory', __name__, url_prefix='/inventory')


def _oid():
    return g.org.id


# ── Items ─────────────────────────────────────────────────────────────────────

@inventory_bp.route('/')
@login_required
@permission_required(P.INVENTORY_VIEW)
def inventory():
    items      = Inventory.for_org(_oid()).all()
    categories = Category.for_org(_oid()).all()
    today      = date.today()
    for item in items:
        item.is_low_stock = 0 < item.quantity_in_stock <= item.min_stock_alert
        item.is_out_stock = item.quantity_in_stock == 0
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
    if request.method == 'POST':
        form.location.data = request.form.get('location', '').strip()
    if form.validate_on_submit():
        # Handle file upload for msds_file
        msds_filename = None
        if 'msds_file' in request.files and request.files['msds_file'].filename:
            file = request.files['msds_file']
            ext = file.filename.rsplit('.', 1)[-1].lower()
            if ext == 'pdf':
                import uuid as _uuid
                msds_filename = f'{_uuid.uuid4()}.pdf'
                msds_dir = os.path.join(current_app.config['UPLOAD_FOLDER'], 'msds')
                os.makedirs(msds_dir, exist_ok=True)
                file.save(os.path.join(msds_dir, msds_filename))

        db.session.add(Inventory(
            org_id=_oid(),
            item_name=form.item_name.data, catalog_number=form.catalog_number.data,
            category_id=form.category_id.data, vendor_id=form.vendor_id.data,
            quantity_in_stock=form.quantity_in_stock.data, pack_size=form.pack_size.data,
            location=form.location.data, unit_price=form.unit_price.data,
            expiry_date=form.expiry_date.data, min_stock_alert=form.min_stock_alert.data,
            company=form.company.data, barcode=form.barcode.data,
            is_chemical=form.is_chemical.data, hazard_flags=form.hazard_flags.data,
            storage_reqs=form.storage_reqs.data, msds_file_path=msds_filename
        ))
        db.session.commit()
        flash('Item added successfully.', 'success')
        return redirect(url_for('inventory.inventory'))
    return render_template('inventory/add_inventory.html', form=form)


@inventory_bp.route('/edit/<int:item_id>', methods=['GET', 'POST'])
@login_required
@permission_required(P.INVENTORY_EDIT)
def edit_inventory(item_id):
    item = Inventory.for_org(_oid()).filter_by(id=item_id).first_or_404()
    form = _inventory_form(obj=item)
    if request.method == 'POST':
        form.location.data = request.form.get('location', '').strip()
    if form.validate_on_submit():
        item.item_name = form.item_name.data; item.catalog_number = form.catalog_number.data
        item.category_id = form.category_id.data; item.vendor_id = form.vendor_id.data
        item.quantity_in_stock = form.quantity_in_stock.data; item.pack_size = form.pack_size.data
        item.location = form.location.data; item.unit_price = form.unit_price.data
        item.expiry_date = form.expiry_date.data; item.min_stock_alert = form.min_stock_alert.data
        item.company = form.company.data
        item.barcode = form.barcode.data
        item.is_chemical = form.is_chemical.data
        item.hazard_flags = form.hazard_flags.data
        item.storage_reqs = form.storage_reqs.data

        if 'msds_file' in request.files and request.files['msds_file'].filename:
            file = request.files['msds_file']
            ext = file.filename.rsplit('.', 1)[-1].lower()
            if ext == 'pdf':
                import uuid as _uuid
                msds_filename = f'{_uuid.uuid4()}.pdf'
                msds_dir = os.path.join(current_app.config['UPLOAD_FOLDER'], 'msds')
                os.makedirs(msds_dir, exist_ok=True)
                file.save(os.path.join(msds_dir, msds_filename))
                item.msds_file_path = msds_filename

        db.session.commit()
        flash('Item updated successfully.', 'success')
        return redirect(url_for('inventory.inventory'))
    return render_template('inventory/edit_inventory.html', form=form, item=item)


@inventory_bp.route('/view/<int:item_id>')
@login_required
@permission_required(P.INVENTORY_VIEW)
def view_inventory(item_id):
    item      = Inventory.for_org(_oid()).filter_by(id=item_id).first_or_404()
    movements = StockMovement.for_org(_oid()).filter_by(
        item_id=item_id).order_by(StockMovement.date.desc()).all()
    return render_template('inventory/view_inventory.html', item=item, movements=movements)


@inventory_bp.route('/delete/<int:item_id>', methods=['POST'])
@login_required
@permission_required(P.INVENTORY_DELETE)
def delete_inventory(item_id):
    item = Inventory.for_org(_oid()).filter_by(id=item_id).first_or_404()
    db.session.delete(item); db.session.commit()
    flash('Item deleted.', 'success')
    return redirect(url_for('inventory.inventory'))


@inventory_bp.route('/stock-movement/<int:item_id>', methods=['GET', 'POST'])
@login_required
@permission_required(P.STOCK_MOVE)
def stock_movement(item_id):
    item = Inventory.for_org(_oid()).filter_by(id=item_id).first_or_404()
    form = StockMovementForm()
    if form.validate_on_submit():
        mv_type = request.form.get('movement_type')
        if mv_type not in ('add', 'remove'):
            flash('Invalid movement type.', 'danger')
            return redirect(url_for('inventory.stock_movement', item_id=item_id))
        if mv_type == 'remove' and form.quantity.data > item.quantity_in_stock:
            flash(f'Cannot remove more than available stock ({item.quantity_in_stock}).', 'danger')
            return redirect(url_for('inventory.stock_movement', item_id=item_id))
        mv = StockMovement(
            org_id=_oid(), item_id=item.id, change_type=mv_type,
            quantity=form.quantity.data, user_id=current_user.id, reason=form.reason.data)
        # Roles with STOCK_APPROVE can immediately update stock; others queue for approval
        if current_user.has_permission(P.STOCK_APPROVE):
            mv.approved = True; mv.approved_by_id = current_user.id
            item.quantity_in_stock += form.quantity.data if mv_type == 'add' else -form.quantity.data
            flash('Stock movement recorded and inventory updated.', 'success')
        else:
            flash('Stock movement request submitted for approval.', 'success')
        db.session.add(mv); db.session.commit()
        return redirect(url_for('inventory.inventory'))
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
        db.session.add(Category(org_id=_oid(),
                                name=form.name.data, description=form.description.data))
        db.session.commit()
        flash('Category added.', 'success')
        return redirect(url_for('inventory.categories'))
    return render_template('inventory/add_category.html', form=form)


@inventory_bp.route('/categories/view/<int:category_id>')
@login_required
@permission_required(P.CATEGORY_VIEW)
def view_category(category_id):
    category = Category.for_org(_oid()).filter_by(id=category_id).first_or_404()
    return render_template('inventory/view_category.html', category=category,
                           items=Inventory.for_org(_oid()).filter_by(
                               category_id=category_id).all())


@inventory_bp.route('/categories/edit/<int:category_id>', methods=['GET', 'POST'])
@login_required
@permission_required(P.CATEGORY_EDIT)
def edit_category(category_id):
    category = Category.for_org(_oid()).filter_by(id=category_id).first_or_404()
    form = CategoryForm(obj=category)
    if form.validate_on_submit():
        category.name = form.name.data; category.description = form.description.data
        db.session.commit(); flash('Category updated.', 'success')
        return redirect(url_for('inventory.categories'))
    return render_template('inventory/add_category.html', form=form, category=category)


@inventory_bp.route('/categories/delete/<int:category_id>', methods=['POST'])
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
    items = Inventory.for_org(_oid()).all(); today = date.today()
    return render_template('inventory/report.html', inventory_items=items,
        total_items=len(items),
        low_stock_count=sum(1 for i in items if i.quantity_in_stock <= i.min_stock_alert),
        expired_count=sum(1 for i in items if i.expiry_date and i.expiry_date < today),
        today=today)


@inventory_bp.route('/usage-report')
@login_required
@permission_required(P.REPORT_USAGE)
def usage_report():
    return render_template('inventory/usage_report.html',
        usage_data=StockMovement.for_org(_oid()).order_by(
            StockMovement.date.desc()).all())


@inventory_bp.route('/expiry-report')
@login_required
@permission_required(P.REPORT_EXPIRY)
def expiry_report():
    today = date.today()
    upcoming = Inventory.for_org(_oid()).filter(
        Inventory.expiry_date.isnot(None), Inventory.expiry_date > today,
        Inventory.expiry_date <= today + timedelta(days=30),
    ).order_by(Inventory.expiry_date).all()
    return render_template('inventory/expiry_report.html',
        items=[{'item': i, 'days_remaining': (i.expiry_date - today).days}
               for i in upcoming])


@inventory_bp.route('/low-stock')
@login_required
@permission_required(P.INVENTORY_VIEW)
def low_stock():
    return render_template('inventory/low_stock.html',
        inventory_items=Inventory.for_org(_oid()).filter(
            Inventory.quantity_in_stock <= Inventory.min_stock_alert).all(),
        projects=Project.for_org(_oid()).all())


@inventory_bp.route('/request-low-stock/<int:item_id>', methods=['POST'])
@login_required
@permission_required(P.REQUEST_CREATE)
def request_low_stock_item(item_id):
    item = Inventory.for_org(_oid()).filter_by(id=item_id).first_or_404()
    item_name = request.form.get('item_name')
    quantity  = request.form.get('quantity')
    reason    = request.form.get('reason')
    if not all([item_name, quantity, reason]):
        flash('Please fill in all required fields.', 'danger')
        return redirect(url_for('inventory.low_stock'))
    try:
        db.session.add(NewItemRequest(
            org_id=_oid(),
            item_name=item_name, catalog_number=request.form.get('catalog_number'),
            category_id=item.category_id, vendor_id=item.vendor_id,
            quantity=float(quantity),
            unit_price=float(request.form.get('unit_price') or 0) or None,
            tax=0, urgency=request.form.get('urgency', 'normal'), reason=reason,
            specifications=request.form.get('specifications', ''),
            project_id=int(request.form.get('project_id'))
                if request.form.get('project_id') else None,
            company=request.form.get('company'),
            requester_id=current_user.id, status='new',
        ))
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
    items = Inventory.for_org(_oid()).filter(
        Inventory.item_name.ilike(f'%{term}%')).limit(20).all()
    return jsonify([{'id': i.id, 'name': i.item_name,
                     'catalog_number': i.catalog_number, 'price': i.unit_price}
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

        def get_val(r, key, default=None):
            val = r.get(key)
            if pd.isna(val):
                return default
            # Handle empty strings that pandas might read
            if isinstance(val, str) and not val.strip() and default is not None:
                return default
            return val

        for idx, row in df.iterrows():
            name_val = get_val(row, 'item_name', '')
            name = str(name_val).strip()
            if not name:
                details.append({'row': idx+2, 'action': 'Skipped',
                                 'reason': 'Missing item_name'})
                skipped += 1; continue
            
            existing = Inventory.for_org(_oid()).filter_by(item_name=name).first()
            if existing:
                if overwrite:
                    existing.catalog_number    = get_val(row, 'catalog_number')
                    existing.quantity_in_stock = get_val(row, 'quantity_in_stock', 0)
                    existing.unit_price        = get_val(row, 'unit_price', 0)
                    existing.pack_size         = get_val(row, 'pack_size')
                    existing.location          = get_val(row, 'location')
                    existing.expiry_date       = get_val(row, 'expiry_date')
                    existing.min_stock_alert   = get_val(row, 'min_stock_alert', 5)
                    overwritten += 1
                    details.append({'row': idx+2, 'action': 'Overwritten', 'reason': ''})
                else:
                    skipped += 1
                    details.append({'row': idx+2, 'action': 'Skipped',
                                    'reason': 'Duplicate'})
                continue
            
            db.session.add(Inventory(
                org_id=_oid(), item_name=name,
                catalog_number=get_val(row, 'catalog_number'),
                quantity_in_stock=get_val(row, 'quantity_in_stock', 0),
                unit_price=get_val(row, 'unit_price', 0),
                pack_size=get_val(row, 'pack_size'), location=get_val(row, 'location'),
                expiry_date=get_val(row, 'expiry_date'),
                min_stock_alert=get_val(row, 'min_stock_alert', 5)))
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
    items  = Inventory.for_org(_oid()).all()
    output = BytesIO()
    with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
        pd.DataFrame([{
            'item_name': i.item_name, 'catalog_number': i.catalog_number,
            'category': i.category.name if i.category else '',
            'vendor': i.vendor.name if i.vendor else '',
            'quantity_in_stock': i.quantity_in_stock, 'unit_price': i.unit_price,
            'pack_size': i.pack_size, 'location': i.location,
            'expiry_date': i.expiry_date.strftime('%Y-%m-%d') if i.expiry_date else '',
            'min_stock_alert': i.min_stock_alert,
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
        
    new_cat = Category(org_id=_oid(), name=name, description=data.get('description'))
    db.session.add(new_cat)
    db.session.commit()
    
    return jsonify({
        'status': 'success',
        'category': {'id': new_cat.id, 'name': new_cat.name}
    })


# ── Helpers ───────────────────────────────────────────────────────────────────

def _inventory_form(**kwargs):
    from app.models import Vendor
    form = InventoryForm(**kwargs)
    form.category_id.choices = [(c.id, c.name)
                                for c in Category.for_org(_oid()).all()]
    form.vendor_id.choices   = [(v.id, v.name)
                                for v in Vendor.for_org(_oid()).order_by(
                                    Vendor.name).all()]
    form.location.choices    = [(l.name, l.name)
                                for l in StorageLocation.for_org(_oid()).order_by(
                                    StorageLocation.name).all()]
    return form
