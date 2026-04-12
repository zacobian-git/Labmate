"""Main blueprint: dashboard, profile, notifications, health check."""
import os
import uuid
from datetime import date, datetime, timedelta

from flask import (Blueprint, current_app, flash, g, jsonify,
                   redirect, render_template, request, url_for)
from flask_login import current_user, login_required
from werkzeug.utils import secure_filename

from app.extensions import db
from app.models import (Bill, Category, Inventory, NewItemRequest,
                        PurchaseOrder, StockMovement, User)

main_bp = Blueprint('main', __name__)


@main_bp.route('/')
def index():
    if not current_user.is_authenticated:
        return redirect(url_for('auth.login'))
    if not g.get('org'):
        return redirect(url_for('auth.login'))
    total_items      = Inventory.for_org(g.org.id).count()
    low_stock_count  = Inventory.for_org(g.org.id).filter(
        Inventory.quantity_in_stock <= Inventory.min_stock_alert).count()
    recent_purchases = PurchaseOrder.for_org(g.org.id).order_by(
        PurchaseOrder.date.desc()).limit(5).all()
    pending_approvals = NewItemRequest.for_org(g.org.id).filter_by(status='new').count()

    monthly_expenses, monthly_labels = [], []
    today = date.today()
    for i in range(5, -1, -1):
        mo = (today.month - i - 1) % 12 + 1
        yr = today.year - (1 if today.month <= i else 0)
        start = date(yr, mo, 1)
        end   = (date(yr + 1, 1, 1) - timedelta(days=1) if mo == 12
                 else date(yr, mo + 1, 1) - timedelta(days=1))
        monthly_labels.append(start.strftime('%b'))
        monthly_expenses.append(sum(
            b.total_amount for b in Bill.for_org(g.org.id).filter(
                Bill.date >= start, Bill.date <= end)))

    categories      = Category.for_org(g.org.id).all()
    category_labels = [c.name for c in categories] or ['No Data']
    category_totals = [len(c.inventory_items) for c in categories] or [1]

    expiring_soon_count = Inventory.for_org(g.org.id).filter(
        Inventory.expiry_date.isnot(None),
        Inventory.expiry_date > today,
        Inventory.expiry_date <= today + timedelta(days=30),
    ).count()

    two_days_ago    = datetime.utcnow() - timedelta(days=2)
    recent_activity = []
    for m in StockMovement.for_org(g.org.id).filter(
            StockMovement.date >= two_days_ago).order_by(
            StockMovement.date.desc()).limit(5):
        action = 'Added' if m.change_type == 'add' else 'Removed'
        recent_activity.append({
            'message': f"{action} <strong>{m.quantity}</strong> of "
                       f"<strong>{m.item.item_name}</strong> by "
                       f"<strong>{m.user.name}</strong>",
            'time': m.date.strftime('%Y-%m-%d %H:%M')})
    for req in NewItemRequest.for_org(g.org.id).filter(
            NewItemRequest.date_requested >= two_days_ago).order_by(
            NewItemRequest.date_requested.desc()).limit(5):
        recent_activity.append({
            'message': f"New item request: <strong>{req.item_name}</strong> "
                       f"by <strong>{req.requester.name}</strong>",
            'time': req.date_requested.strftime('%Y-%m-%d %H:%M')})
    for po in PurchaseOrder.for_org(g.org.id).filter(
            PurchaseOrder.date >= two_days_ago).order_by(
            PurchaseOrder.date.desc()).limit(5):
        recent_activity.append({
            'message': f"Purchase order <strong>#{po.po_number}</strong> "
                       f"created for <strong>{po.vendor.name}</strong>",
            'time': po.date.strftime('%Y-%m-%d %H:%M')})
    recent_activity.sort(key=lambda x: x['time'], reverse=True)

    return render_template('index.html',
        total_items=total_items, low_stock_items=low_stock_count,
        recent_purchases=recent_purchases, pending_approvals=pending_approvals,
        monthly_expenses=monthly_expenses, monthly_labels=monthly_labels,
        category_labels=category_labels, category_totals=category_totals,
        expiring_soon_count=expiring_soon_count,
        recent_activity=recent_activity[:6])


@main_bp.route('/health')
def health_check():
    try:
        from sqlalchemy import text
        db.session.execute(text('SELECT 1'))
        return jsonify({'status': 'healthy', 'database': 'connected',
                        'timestamp': datetime.utcnow().isoformat()}), 200
    except Exception as e:
        current_app.logger.error(f'Health check failed: {e}')
        return jsonify({'status': 'unhealthy', 'error': str(e)}), 500


@main_bp.route('/profile', methods=['GET', 'POST'])
@login_required
def profile():
    if request.method == 'POST':
        if 'profile_picture' in request.files:
            file = request.files['profile_picture']
            if file and file.filename:
                upload_dir = os.path.join(current_app.root_path, 'static', 'profile_pics')
                os.makedirs(upload_dir, exist_ok=True)
                filename = (str(uuid.uuid4()) +
                            os.path.splitext(secure_filename(file.filename))[1])
                if current_user.profile_picture:
                    old = os.path.join(upload_dir, current_user.profile_picture)
                    if os.path.exists(old):
                        os.remove(old)
                file.save(os.path.join(upload_dir, filename))
                current_user.profile_picture = filename
        current_user.name        = request.form.get('name', current_user.name)
        current_user.email       = request.form.get('email', current_user.email)
        current_user.phone       = request.form.get('phone')
        current_user.department  = request.form.get('department')
        current_user.designation = request.form.get('designation')
        current_user.bio         = request.form.get('bio')
        db.session.commit()
        flash('Profile updated successfully.', 'success')
        return redirect(url_for('main.profile'))
    return render_template('profile.html', user=current_user)


@main_bp.route('/notifications')
@login_required
def notifications():
    now, today, items = datetime.utcnow(), date.today(), []

    if current_user.role in ('admin', 'purchase_manager'):
        for req in NewItemRequest.for_org(g.org.id).filter_by(status='new').order_by(
                NewItemRequest.date_requested.desc()).limit(20):
            items.append({
                'message': f'New item request: <strong>{req.item_name}</strong>'
                           f' by {req.requester.name}',
                'url':  url_for('requests.view_request', request_id=req.id),
                'time': req.date_requested.strftime('%b %d, %H:%M'),
                'type': 'request',
            })

    for req in NewItemRequest.for_org(g.org.id).filter_by(
            requester_id=current_user.id, status='approved').order_by(
            NewItemRequest.date_approved.desc()).limit(10):
        items.append({
            'message': f'Your request <strong>{req.item_name}</strong> was approved',
            'url':  url_for('requests.view_request', request_id=req.id),
            'time': req.date_approved.strftime('%b %d, %H:%M') if req.date_approved else '',
            'type': 'approved',
        })

    for req in NewItemRequest.for_org(g.org.id).filter_by(
            requester_id=current_user.id, status='denied').order_by(
            NewItemRequest.date_approved.desc()).limit(10):
        items.append({
            'message': f'Your request <strong>{req.item_name}</strong> was denied',
            'url':  url_for('requests.view_request', request_id=req.id),
            'time': req.date_approved.strftime('%b %d, %H:%M') if req.date_approved else '',
            'type': 'denied',
        })

    for req in NewItemRequest.for_org(g.org.id).filter_by(
            requester_id=current_user.id, status='received').order_by(
            NewItemRequest.date_received.desc()).limit(10):
        items.append({
            'message': f'Your request <strong>{req.item_name}</strong> has been received',
            'url':  url_for('requests.view_request', request_id=req.id),
            'time': req.date_received.strftime('%b %d, %H:%M') if req.date_received else '',
            'type': 'received',
        })

    if current_user.role in ('admin', 'staff', 'purchase_manager'):
        for item in Inventory.for_org(g.org.id).filter(
                Inventory.quantity_in_stock <= Inventory.min_stock_alert).limit(15):
            items.append({
                'message': f'Low stock: <strong>{item.item_name}</strong>'
                           f' ({item.quantity_in_stock} left)',
                'url':  url_for('inventory.low_stock'),
                'time': now.strftime('%b %d, %H:%M'),
                'type': 'low_stock',
            })

    for item in Inventory.for_org(g.org.id).filter(
            Inventory.expiry_date.isnot(None),
            Inventory.expiry_date > today,
            Inventory.expiry_date <= today + timedelta(days=30)).limit(15):
        items.append({
            'message': f'Expiring soon: <strong>{item.item_name}</strong>'
                       f' ({item.expiry_date.strftime("%d %b %Y")})',
            'url':  url_for('inventory.expiry_report'),
            'time': item.expiry_date.strftime('%b %d'),
            'type': 'expiry',
        })

    return jsonify({'notifications': items})

@main_bp.route('/about')
@login_required
def about():
    """Information about the LABMATE application."""
    return render_template('settings/about.html')

@main_bp.route('/help')
@login_required
def help_support():
    """Help and documentation for the user."""
    return render_template('settings/help.html')

@main_bp.route('/feedback', methods=['GET', 'POST'])
@login_required
def feedback():
    """Allow users to submit feedback."""
    if request.method == 'POST':
        # Here you could save feedback to the database or send an email.
        # For now, we simulate success.
        flash('Thank you for your feedback! It has been submitted to our team.', 'success')
        return redirect(url_for('main.feedback'))
    return render_template('settings/feedback.html')
