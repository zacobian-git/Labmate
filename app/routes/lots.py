"""Lot (batch) pages: a lot's details, history and certificate of analysis.

Stock moves through the stock movement page (app.routes.inventory), which
picks the lot; this blueprint only shows and edits the lots themselves.
Viewing and editing lots stays available after a downgrade, because the lots
are the record of which batch each past movement used; turning tracking on is
what the plan gates (on the item form).
"""
import mimetypes
import os
from datetime import date
from io import BytesIO

from flask import Blueprint, current_app, flash, g, redirect, render_template, request, send_file, url_for

from app.auth import current_user, login_required
from app.decorators import permission_required
from app.extensions import db
from app.models import InventoryItem, InventoryLot, StockTransaction
from app.rbac import P
from app.services import stock as stock_svc
from app.services.stock import StockError

lots_bp = Blueprint('lots', __name__, url_prefix='/inventory')

HISTORY_LIMIT = 200


def _lot_or_404(item_id, lot_id):
    item = InventoryItem.for_org(g.org.id).filter_by(id=item_id).first_or_404()
    lot = InventoryLot.for_org(g.org.id).filter_by(id=lot_id, inventory_item_id=item.id).first_or_404()
    return item, lot


@lots_bp.route('/view/<uuid:item_id>/lots/<uuid:lot_id>', methods=['GET', 'POST'])
@login_required
@permission_required(P.INVENTORY_VIEW)
def view_lot(item_id, lot_id):
    item, lot = _lot_or_404(item_id, lot_id)
    errors = {}
    if request.method == 'POST':
        if not current_user.can(P.INVENTORY_EDIT):
            flash('You do not have permission to edit lots.', 'danger')
            return redirect(url_for('lots.view_lot', item_id=item.id, lot_id=lot.id))
        errors = _save_lot(item, lot)
        if not errors:
            flash(f'Lot {lot.lot_number} saved.', 'success')
            return redirect(url_for('lots.view_lot', item_id=item.id, lot_id=lot.id))
        db.session.rollback()
        item, lot = _lot_or_404(item_id, lot_id)

    movements = (StockTransaction.for_org(g.org.id).filter_by(lot_id=lot.id)
                 .order_by(StockTransaction.created_at.desc(), StockTransaction.id.desc())
                 .limit(HISTORY_LIMIT).all())
    total = StockTransaction.for_org(g.org.id).filter_by(lot_id=lot.id).count()
    in_stock = stock_svc.lots_for_use(item) if item.track_lots else []
    return render_template('inventory/view_lot.html', item=item, lot=lot, errors=errors,
                           form_values=request.form if errors else None,
                           history=stock_svc.with_running_balance(lot, movements),
                           history_total=total, history_limit=HISTORY_LIMIT,
                           use_first=in_stock[0] if in_stock else None,
                           today=date.today())


def _save_lot(item, lot) -> dict:
    """Apply the edit form to ``lot``; return {field: message} for anything wrong."""
    errors = {}
    form = request.form
    try:
        number = stock_svc.clean_lot_number(form.get('lot_number'))
        other = stock_svc.find_lot(item, number)
        if other is not None and other.id != lot.id:
            errors['lot_number'] = f'This item already has a lot {other.lot_number}.'
        else:
            lot.lot_number = number
    except StockError as e:
        errors['lot_number'] = str(e)

    for field in ('expiry_date', 'received_on'):
        raw = (form.get(field) or '').strip()
        try:
            setattr(lot, field, date.fromisoformat(raw) if raw else None)
        except ValueError:
            errors[field] = 'Enter a valid date.'
    lot.notes = (form.get('notes') or '').strip()[:2000] or None

    upload = request.files.get('coa_file')
    if upload and upload.filename and not errors:
        from app.services.storage import StorageService
        problem = StorageService.upload_problem(upload, 'coa')
        path = None if problem else StorageService.upload_file(upload, 'coa', str(g.org.id))
        if not path:
            errors['coa_file'] = problem or 'The certificate could not be uploaded. Please try again.'
        else:
            old = lot.coa_file_path
            lot.coa_file_path = path
            if old and '/' in old:
                try:
                    StorageService.delete_file('coa', old)
                except Exception:
                    current_app.logger.warning('Could not remove the old certificate for lot %s', lot.id)
    if errors:
        return errors
    if item.track_lots:
        stock_svc.sync_item_expiry(item)
    db.session.commit()
    return {}


@lots_bp.route('/view/<uuid:item_id>/lots/<uuid:lot_id>/coa')
@login_required
@permission_required(P.INVENTORY_VIEW)
def lot_coa(item_id, lot_id):
    """Stream the certificate of analysis (inline, or as a download with ?download=1)."""
    item, lot = _lot_or_404(item_id, lot_id)
    if not lot.coa_file_path:
        flash('No certificate of analysis is attached to this lot.', 'warning')
        return redirect(url_for('lots.view_lot', item_id=item.id, lot_id=lot.id))
    from app.services.storage import StorageService
    data = StorageService.download_file('coa', lot.coa_file_path)
    if not data:
        flash('The certificate could not be loaded. Please try again.', 'danger')
        return redirect(url_for('lots.view_lot', item_id=item.id, lot_id=lot.id))
    ext = os.path.splitext(lot.coa_file_path)[1]
    name = f'CoA {item.name} lot {lot.lot_number}{ext}'.replace('/', '-')
    return send_file(BytesIO(data), mimetype=mimetypes.guess_type(lot.coa_file_path)[0] or 'application/octet-stream',
                     download_name=name, as_attachment=request.args.get('download') == '1', max_age=0)
