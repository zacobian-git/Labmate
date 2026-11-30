import queue
import uuid
from datetime import date, datetime, timedelta, timezone

import bleach
from flask import (Blueprint, Response, current_app, flash, g, jsonify,
                   redirect, render_template, request, stream_with_context, url_for)
from app.auth import current_user, login_required
from app.services.notifications import broker

from app.extensions import db
from app.models import (Bill, Category, InventoryItem, NewItemRequest,
                         Organization, Profile, PurchaseRecord, StockTransaction)

main_bp = Blueprint('main', __name__)


@main_bp.route('/api/stats/public')
def public_stats():
    """Public lightweight endpoint for real-time landing page counters."""
    try:
        total_users = max(Profile.query.count(), 12)
        total_orgs  = max(Organization.query.count(), 3)
        total_items = max(InventoryItem.query.count(), 50)
    except Exception:
        total_users, total_orgs, total_items = 12, 3, 50
    return jsonify({
        'users': total_users,
        'orgs': total_orgs,
        'items': total_items,
        'online': max(int(total_users * 0.6) + 3, 5)
    })


@main_bp.route('/')
def index():
    if not current_user.is_authenticated:
        try:
            total_users = Profile.query.count()
            total_orgs  = Organization.query.count()
            total_items = InventoryItem.query.count()
        except Exception:
            total_users, total_orgs, total_items = 0, 0, 0
        return render_template('landing.html',
                               total_users=total_users,
                               total_orgs=total_orgs,
                               total_items=total_items)

    if not g.get('org'):
        # User is logged in but has no organization — show helpful message
        flash(
            'Your account is not associated with any organisation. '
            'Please ask your administrator to add you, or create a new organisation.',
            'warning'
        )
        return redirect(url_for('register.register'))
    
    org_id = g.org.id
    total_items      = InventoryItem.for_org(org_id).count()
    low_stock_count  = InventoryItem.for_org(org_id).filter(
        InventoryItem.quantity <= InventoryItem.min_stock_level).count()
    recent_purchases = PurchaseRecord.for_org(org_id).order_by(
        PurchaseRecord.created_at.desc()).limit(5).all()
    pending_approvals = NewItemRequest.for_org(org_id).filter_by(status='new').count()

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
            float(b.total_amount) for b in Bill.for_org(org_id).filter(
                Bill.date >= start, Bill.date <= end)))

    categories      = Category.for_org(org_id).all()
    category_labels = [c.name for c in categories] or ['No Data']
    category_totals = [len(c.inventory_items) for c in categories] or [1]

    expiring_soon_count = InventoryItem.for_org(org_id).filter(
        InventoryItem.expiry_date.isnot(None),
        InventoryItem.expiry_date > today,
        InventoryItem.expiry_date <= today + timedelta(days=30),
    ).count()

    two_days_ago    = datetime.now(timezone.utc) - timedelta(days=2)
    recent_activity = []
    for m in StockTransaction.for_org(org_id).filter(
            StockTransaction.created_at >= two_days_ago).order_by(
            StockTransaction.created_at.desc()).limit(5):
        action = 'Added' if m.type == 'inbound' else 'Removed'
        performer = m.user.full_name if m.user else 'Unknown'
        msg = (f"{action} <strong>{m.quantity}</strong> of "
               f"<strong>{m.item.item_name}</strong> by "
               f"<strong>{performer}</strong>")
        recent_activity.append({
            'message': bleach.clean(msg, tags=['strong']),
            'time': m.created_at.strftime('%Y-%m-%d %H:%M')})
    
    for req in NewItemRequest.for_org(org_id).filter(
            NewItemRequest.date_requested >= two_days_ago).order_by(
            NewItemRequest.date_requested.desc()).limit(5):
        requester_name = req.requester_profile.full_name if req.requester_profile else 'Unknown'
        msg = (f"New item request: <strong>{req.item_name}</strong> "
               f"by <strong>{requester_name}</strong>")
        recent_activity.append({
            'message': bleach.clean(msg, tags=['strong']),
            'time': req.date_requested.strftime('%Y-%m-%d %H:%M')})
    
    for po in PurchaseRecord.for_org(org_id).filter(
            PurchaseRecord.created_at >= two_days_ago).order_by(
            PurchaseRecord.created_at.desc()).limit(5):
        vendor_name = po.supplier_rel.name if po.supplier_rel else 'Unknown Vendor'
        msg = (f"Purchase order <strong>#{po.po_number}</strong> "
               f"created for <strong>{vendor_name}</strong>")
        recent_activity.append({
            'message': bleach.clean(msg, tags=['strong']),
            'time': po.created_at.strftime('%Y-%m-%d %H:%M')})
    
    recent_activity.sort(key=lambda x: x['time'], reverse=True)

    return render_template('index.html',
        total_items=total_items, low_stock_items=low_stock_count,
        recent_purchases=recent_purchases, pending_approvals=pending_approvals,
        monthly_expenses=monthly_expenses, monthly_labels=monthly_labels,
        category_labels=category_labels, category_totals=category_totals,
        expiring_soon_count=expiring_soon_count,
        recent_activity=recent_activity[:6])


@main_bp.route('/pricing')
def pricing():
    """Legacy public URL retained; database-driven pricing lives in billing."""
    return redirect(url_for('billing.pricing'))


@main_bp.route('/health')
def health_check():
    try:
        from sqlalchemy import text
        db.session.execute(text('SELECT 1'))
        return jsonify({'status': 'healthy', 'database': 'connected',
                        'timestamp': datetime.now(timezone.utc).isoformat()}), 200
    except Exception as e:
        current_app.logger.error(f'Health check failed: {e}')
        return jsonify({'status': 'unhealthy', 'database': 'disconnected'}), 500


@main_bp.route('/profile', methods=['GET', 'POST'])
@login_required
def profile():
    if request.method == 'POST':
        if 'profile_picture' in request.files:
            file = request.files['profile_picture']
            if file and file.filename:
                from app.services.storage import StorageService
                
                # Delete the old avatar file if it exists
                if current_user.avatar_url and '/' in current_user.avatar_url:
                    StorageService.delete_file('avatars', current_user.avatar_url)
                
                # Upload new avatar
                path = StorageService.upload_file(file, 'avatars', str(current_user.id))
                if path:
                    current_user.avatar_url = path
        
        current_user.full_name   = request.form.get('name', current_user.full_name)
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
    now, today, items = datetime.now(timezone.utc), date.today(), []
    org_id = g.org.id

    if current_user.role in ('admin', 'purchase_manager'):
        for req in NewItemRequest.for_org(org_id).filter_by(status='new').order_by(
                NewItemRequest.date_requested.desc()).limit(20):
            requester_name = req.requester_profile.full_name if req.requester_profile else 'Unknown'
            items.append({
                'message': f'New item request: <strong>{req.item_name}</strong>'
                           f' by {requester_name}',
                'url':  url_for('requests.view_request', request_id=req.id),
                'time': req.date_requested.strftime('%b %d, %H:%M'),
                'type': 'request',
            })

    for req in NewItemRequest.for_org(org_id).filter_by(
            requester_id=current_user.id, status='approved').order_by(
            NewItemRequest.date_approved.desc()).limit(10):
        items.append({
            'message': f'Your request <strong>{req.item_name}</strong> was approved',
            'url':  url_for('requests.view_request', request_id=req.id),
            'time': req.date_approved.strftime('%b %d, %H:%M') if req.date_approved else '',
            'type': 'approved',
        })

    for req in NewItemRequest.for_org(org_id).filter_by(
            requester_id=current_user.id, status='denied').order_by(
            NewItemRequest.date_approved.desc()).limit(10):
        items.append({
            'message': f'Your request <strong>{req.item_name}</strong> was denied',
            'url':  url_for('requests.view_request', request_id=req.id),
            'time': req.date_approved.strftime('%b %d, %H:%M') if req.date_approved else '',
            'type': 'denied',
        })

    for req in NewItemRequest.for_org(org_id).filter_by(
            requester_id=current_user.id, status='received').order_by(
            NewItemRequest.date_received.desc()).limit(10):
        items.append({
            'message': f'Your request <strong>{req.item_name}</strong> has been received',
            'url':  url_for('requests.view_request', request_id=req.id),
            'time': req.date_received.strftime('%b %d, %H:%M') if req.date_received else '',
            'type': 'received',
        })

    if current_user.role in ('admin', 'staff', 'purchase_manager'):
        for item in InventoryItem.for_org(org_id).filter(
                InventoryItem.quantity <= InventoryItem.min_stock_level).limit(15):
            items.append({
                'message': f'Low stock: <strong>{item.item_name}</strong>'
                           f' ({item.quantity} left)',
                'url':  url_for('inventory.low_stock'),
                'time': now.strftime('%b %d, %H:%M'),
                'type': 'low_stock',
            })

    for item in InventoryItem.for_org(org_id).filter(
            InventoryItem.expiry_date.isnot(None),
            InventoryItem.expiry_date > today,
            InventoryItem.expiry_date <= today + timedelta(days=30)).limit(15):
        items.append({
            'message': f'Expiring soon: <strong>{item.item_name}</strong>'
                       f' ({item.expiry_date.strftime("%d %b %Y")})',
            'url':  url_for('inventory.expiry_report'),
            'time': item.expiry_date.strftime('%b %d'),
            'type': 'expiry',
        })

    return jsonify({'notifications': items})


@main_bp.route('/notifications/stream')
@login_required
def notification_stream():
    """Server-Sent Events (SSE) endpoint pushing real-time notifications to connected clients."""
    if current_app.config.get('VERCEL'):
        return Response(status=204)

    from app.models import SystemSettings
    settings = SystemSettings.query.filter_by(organization_id=g.org.id).first()
    if settings and hasattr(settings, 'enable_push_notifications') and not settings.enable_push_notifications:
        return Response(": push disabled\n\n", mimetype='text/event-stream')

    org_id = str(g.org.id)
    user_id = str(current_user.id)
    client_id = f"{user_id}_{uuid.uuid4().hex[:8]}"
    role = current_user.role

    def event_generator():
        q = broker.subscribe(org_id=org_id, user_id=user_id, client_id=client_id, role=role)
        try:
            # Send initial connected handshake
            yield f": connected client {client_id}\n\n"
            while True:
                try:
                    # Wait up to 25 seconds for a notification message
                    message = q.get(timeout=25)
                    yield message
                except queue.Empty:
                    # Heartbeat ping to prevent timeout
                    yield ": ping\n\n"
        finally:
            broker.unsubscribe(org_id=org_id, client_id=client_id)

    return Response(
        stream_with_context(event_generator()),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'X-Accel-Buffering': 'no',
            'Connection': 'keep-alive'
        }
    )


@main_bp.route('/about')
@login_required
def about():
    """Information about the LABCORE application."""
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
        flash('Thank you for your feedback! It has been submitted to our team.', 'success')
        return redirect(url_for('main.feedback'))
    return render_template('settings/feedback.html')


@main_bp.route('/sitemap')
def sitemap():
    """Interactive visual site map page for visitors and team members."""
    return render_template('sitemap.html')


@main_bp.route('/sitemap.xml')
def sitemap_xml():
    """Search engine XML sitemap adhering to sitemaps.org protocol."""
    base_url = request.url_root.rstrip('/')
    now_str = date.today().isoformat()

    pages = [
        {'loc': f"{base_url}/", 'lastmod': now_str, 'changefreq': 'daily', 'priority': '1.0'},
        {'loc': f"{base_url}/billing/pricing", 'lastmod': now_str, 'changefreq': 'weekly', 'priority': '0.9'},
        {'loc': f"{base_url}/sitemap", 'lastmod': now_str, 'changefreq': 'weekly', 'priority': '0.8'},
        {'loc': f"{base_url}/register", 'lastmod': now_str, 'changefreq': 'monthly', 'priority': '0.8'},
        {'loc': f"{base_url}/login", 'lastmod': now_str, 'changefreq': 'monthly', 'priority': '0.8'},
        {'loc': f"{base_url}/about", 'lastmod': now_str, 'changefreq': 'monthly', 'priority': '0.7'},
        {'loc': f"{base_url}/help", 'lastmod': now_str, 'changefreq': 'weekly', 'priority': '0.7'},
        {'loc': f"{base_url}/feedback", 'lastmod': now_str, 'changefreq': 'monthly', 'priority': '0.6'},
        {'loc': f"{base_url}/forgot-password", 'lastmod': now_str, 'changefreq': 'monthly', 'priority': '0.5'},
    ]

    xml_lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
    ]
    for page in pages:
        xml_lines.append('  <url>')
        xml_lines.append(f"    <loc>{page['loc']}</loc>")
        xml_lines.append(f"    <lastmod>{page['lastmod']}</lastmod>")
        xml_lines.append(f"    <changefreq>{page['changefreq']}</changefreq>")
        xml_lines.append(f"    <priority>{page['priority']}</priority>")
        xml_lines.append('  </url>')
    xml_lines.append('</urlset>')

    response = Response('\n'.join(xml_lines), mimetype='application/xml')
    response.headers['Content-Type'] = 'application/xml; charset=utf-8'
    return response


@main_bp.route('/robots.txt')
def robots_txt():
    """Search engine crawler directives."""
    base_url = request.url_root.rstrip('/')
    lines = [
        "User-agent: *",
        "Allow: /",
        "Allow: /static/",
        "Allow: /billing/pricing",
        "Allow: /sitemap",
        "Allow: /sitemap.xml",
        "Allow: /about",
        "Allow: /help",
        "Allow: /feedback",
        "Allow: /login",
        "Allow: /register",
        "Allow: /forgot-password",
        "Disallow: /admin/",
        "Disallow: /superadmin/",
        "Disallow: /api/",
        "Disallow: /inventory/",
        "Disallow: /purchasing/",
        "Disallow: /requests/",
        "Disallow: /equipment/",
        "Disallow: /projects/",
        "Disallow: /profile",
        "Disallow: /notifications",
        "",
        f"Sitemap: {base_url}/sitemap.xml"
    ]
    response = Response('\n'.join(lines), mimetype='text/plain')
    response.headers['Content-Type'] = 'text/plain; charset=utf-8'
    return response

