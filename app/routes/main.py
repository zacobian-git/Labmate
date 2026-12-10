import queue
import re
import time
import uuid
from datetime import date, datetime, timedelta, timezone

from flask import (Blueprint, Response, current_app, flash, g, jsonify,
                   redirect, render_template, request, stream_with_context, url_for)
from markupsafe import Markup
from app.services.org_settings import expiry_days as _expiry_days
from sqlalchemy import and_, case, func
from sqlalchemy.orm import selectinload
from app.auth import current_user, login_required
from app.rbac import P
from app.services.notifications import broker

from app.extensions import db
from app.models import (Bill, Category, InventoryItem, NewItemRequest,
                         Organization, Profile, PurchaseRecord, StockTransaction)

_EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
_LANDING_STATS_TTL = 120  # seconds


def _platform_counts(max_age: float = _LANDING_STATS_TTL) -> dict:
    """Platform-wide counters, cached for `max_age` seconds.

    Three full-table counts across every tenant; the anonymous landing page
    is the most-hit page, so it reuses a recent result instead of recounting.
    """
    _public_stats_cache = current_app.extensions.setdefault(
        'labcore_public_stats', {'at': 0.0, 'data': None})
    now = time.monotonic()
    if _public_stats_cache['data'] is None or now - _public_stats_cache['at'] >= max_age:
        try:
            _public_stats_cache['data'] = {
                'users': Profile.query.count(),
                'orgs': Organization.query.count(),
                'items': InventoryItem.query.count(),
            }
        except Exception:
            db.session.rollback()
            return _public_stats_cache['data'] or {'users': 0, 'orgs': 0, 'items': 0}
        _public_stats_cache['at'] = now
    return _public_stats_cache['data']


def _aware(dt):
    """Treat naive datetimes (SQLite) as UTC so they compare with aware ones."""
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _month_starts(today: date, months: int) -> list[date]:
    """First day of each of the last `months` months, oldest first."""
    starts = []
    y, m = today.year, today.month
    for _ in range(months):
        starts.append(date(y, m, 1))
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return starts[::-1]

main_bp = Blueprint('main', __name__)


@main_bp.route('/api/stats/public')
def public_stats():
    """Public lightweight endpoint for real-time landing page counters."""
    return jsonify(_platform_counts(max_age=0))


@main_bp.route('/')
def index():
    if not current_user.is_authenticated:
        counts = _platform_counts()
        from app.billing.features import LEVEL_NAMES, features_by_level
        return render_template('landing.html',
                               landing_features=features_by_level(('module', 'limit')),
                               email_features=[f for lvl in features_by_level('email').values() for f in lvl],
                               level_names=LEVEL_NAMES,
                               total_users=counts['users'],
                               total_orgs=counts['orgs'],
                               total_items=counts['items'])

    if not g.get('org'):
        # User is logged in but has no organization — show helpful message
        flash(
            'Your account is not associated with any organisation. '
            'Please ask your administrator to add you, or create a new organisation.',
            'warning'
        )
        return redirect(url_for('register.register'))

    org_id = g.org.id
    today = date.today()
    from app.services.org_settings import expiry_days
    soon = today + timedelta(days=expiry_days())

    # ── Inventory KPIs: one aggregate query instead of four counts ──────────
    qty = func.coalesce(InventoryItem.quantity, 0)
    inv = db.session.query(
        func.count(InventoryItem.id),
        func.sum(case((qty <= func.coalesce(InventoryItem.min_stock_level, 5), 1), else_=0)),
        func.sum(case((and_(InventoryItem.expiry_date > today,
                            InventoryItem.expiry_date <= soon), 1), else_=0)),
        func.sum(case((InventoryItem.expiry_date <= today, 1), else_=0)),
        func.sum(qty * func.coalesce(InventoryItem.unit_price, 0)),
    ).filter(InventoryItem.organization_id == org_id).one()
    total_items         = int(inv[0] or 0)
    low_stock_count     = int(inv[1] or 0)
    expiring_soon_count = int(inv[2] or 0)
    expired_count       = int(inv[3] or 0)
    inventory_value     = float(inv[4] or 0)

    # ── Purchasing / requests KPIs ───────────────────────────────────────────
    open_pos = PurchaseRecord.for_org(org_id).filter(
        PurchaseRecord.status.in_(('draft', 'submitted'))).count()
    pending_approvals = NewItemRequest.for_org(org_id).filter_by(status='new').count()
    recent_purchases = PurchaseRecord.for_org(org_id).options(
        selectinload(PurchaseRecord.delivery_updates),
        selectinload(PurchaseRecord.supplier),
    ).order_by(PurchaseRecord.created_at.desc()).limit(5).all()

    # ── Monthly spend (bills): fetch only two columns for the 6-month window ─
    months = _month_starts(today, 6)
    month_totals = {(m.year, m.month): 0.0 for m in months}
    for bill_date, amount in db.session.query(Bill.date, Bill.total_amount).filter(
            Bill.organization_id == org_id, Bill.date >= months[0]):
        key = (bill_date.year, bill_date.month)
        if key in month_totals:
            month_totals[key] += float(amount or 0)
    monthly_labels   = [m.strftime('%b') for m in months]
    monthly_expenses = [round(month_totals[(m.year, m.month)], 2) for m in months]
    spend_this_month = monthly_expenses[-1]
    spend_last_month = monthly_expenses[-2]
    spend_change = (None if not spend_last_month
                    else round((spend_this_month - spend_last_month) / spend_last_month * 100, 1))

    # ── Items per category: grouped count, no item rows loaded ──────────────
    category_rows = (
        db.session.query(Category.name, func.count(InventoryItem.id))
        .outerjoin(InventoryItem, InventoryItem.category_id == Category.id)
        .filter(Category.organization_id == org_id)
        .group_by(Category.id, Category.name)
        .order_by(func.count(InventoryItem.id).desc())
        .all()
    )
    category_labels = [name for name, _ in category_rows] or ['No Data']
    category_totals = [int(n) for _, n in category_rows] or [0]

    # ── Recent activity (last 48h) ───────────────────────────────────────────
    since = datetime.now(timezone.utc) - timedelta(days=2)
    recent_activity = []
    for m in StockTransaction.for_org(org_id).options(
            selectinload(StockTransaction.item)).filter(
            StockTransaction.created_at >= since).order_by(
            StockTransaction.created_at.desc()).limit(5):
        performer = m.user.full_name if m.user else 'Unknown'
        verb = {'inbound': 'Added', 'outbound': 'Removed'}.get(m.type, 'Adjusted')
        item_name = m.item.item_name if m.item else 'an item'
        recent_activity.append({
            'icon': 'fa-arrow-down' if m.type == 'inbound' else 'fa-arrow-up',
            'tone': 'success' if m.type == 'inbound' else 'warning',
            'message': Markup('{} <strong>{}</strong> of <strong>{}</strong> by {}').format(
                verb, f'{float(m.quantity):g}', item_name, performer),
            'at': _aware(m.created_at)})

    for req in NewItemRequest.for_org(org_id).options(
            selectinload(NewItemRequest.requester_profile)).filter(
            NewItemRequest.date_requested >= since).order_by(
            NewItemRequest.date_requested.desc()).limit(5):
        requester = req.requester_profile.full_name if req.requester_profile else 'Unknown'
        recent_activity.append({
            'icon': 'fa-clipboard-list', 'tone': 'info',
            'message': Markup('Item request <strong>{}</strong> by {}').format(
                req.item_name, requester),
            'url': url_for('requests.view_request', request_id=req.id),
            'at': _aware(req.date_requested)})

    for po in PurchaseRecord.for_org(org_id).options(
            selectinload(PurchaseRecord.supplier)).filter(
            PurchaseRecord.created_at >= since).order_by(
            PurchaseRecord.created_at.desc()).limit(5):
        vendor = po.supplier.name if po.supplier else 'Unknown vendor'
        recent_activity.append({
            'icon': 'fa-file-invoice', 'tone': 'primary',
            'message': Markup('PO <strong>#{}</strong> created for {}').format(
                po.po_number or '—', vendor),
            'url': url_for('purchasing.view_purchase_order', po_id=po.id),
            'at': _aware(po.created_at)})

    epoch = datetime.min.replace(tzinfo=timezone.utc)
    recent_activity.sort(key=lambda a: a['at'] or epoch, reverse=True)

    return render_template('index.html',
        total_items=total_items, low_stock_items=low_stock_count,
        inventory_value=inventory_value, expired_count=expired_count,
        open_pos=open_pos, recent_purchases=recent_purchases,
        pending_approvals=pending_approvals,
        monthly_expenses=monthly_expenses, monthly_labels=monthly_labels,
        spend_this_month=spend_this_month, spend_change=spend_change,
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


_PROFILE_LIMITS = {'name': 120, 'phone': 30, 'department': 120,
                   'designation': 120, 'bio': 1000}


# Image signatures accepted for profile photos (the avatars bucket takes PNG, JPG and GIF).
_AVATAR_SIGNATURES = (b'\x89PNG\r\n\x1a\n', b'\xff\xd8\xff', b'GIF87a', b'GIF89a')


def photo_rules() -> dict:
    """What the profile photo picker accepts; the page checks the same before uploading."""
    from app.services.storage import BUCKET_MIME_TYPES, MAX_UPLOAD_BYTES, MAX_UPLOAD_LABEL
    return {'max_bytes': MAX_UPLOAD_BYTES, 'max_label': MAX_UPLOAD_LABEL,
            'types': sorted(BUCKET_MIME_TYPES['avatars']), 'extensions': ['gif', 'jpeg', 'jpg', 'png'],
            'type_label': 'PNG, JPG or GIF'}


def _avatar_src(user) -> str | None:
    pic = user.profile_picture
    if not pic:
        return None
    return pic if pic.startswith(('http', '/')) else url_for('static', filename='uploads/' + pic)


def _store_avatar(file) -> str | None:
    """Save ``file`` as the current user's photo. Returns a problem for the user, or None."""
    from app.services.storage import StorageService
    problem = StorageService.upload_problem(file, 'avatars')
    if problem:
        return problem
    head = file.stream.read(8)
    file.stream.seek(0)
    if not head.startswith(_AVATAR_SIGNATURES):
        return f'This file is not a valid {photo_rules()["type_label"]} image.'
    path = StorageService.upload_file(file, 'avatars', str(current_user.id))
    if not path:
        return 'The photo could not be uploaded. Please try again.'
    old = current_user.avatar_url
    current_user.avatar_url = path
    db.session.commit()
    # Remove the old photo only once the new one is stored.
    if old and '/' in old:
        StorageService.delete_file('avatars', old)
    return None


@main_bp.route('/profile/photo', methods=['POST'])
@login_required
def profile_photo():
    file = request.files.get('photo')
    if not file or not file.filename:
        return jsonify(ok=False, error='Choose a photo to upload.'), 400
    problem = _store_avatar(file)
    if problem:
        return jsonify(ok=False, error=problem), 400
    return jsonify(ok=True, url=_avatar_src(current_user), message='Profile photo updated.')


@main_bp.route('/profile/photo/remove', methods=['POST'])
@login_required
def remove_profile_photo():
    from app.services.storage import StorageService
    old = current_user.avatar_url
    if old:
        current_user.avatar_url = None
        db.session.commit()
        if '/' in old:
            StorageService.delete_file('avatars', old)
    if request.accept_mimetypes.accept_json and not request.accept_mimetypes.accept_html:
        return jsonify(ok=True, message='Profile photo removed.')
    flash('Profile photo removed.', 'success')
    return redirect(url_for('main.profile'))


@main_bp.route('/profile', methods=['GET', 'POST'])
@login_required
def profile():
    if request.method == 'POST':
        form = {k: (request.form.get(k) or '').strip() for k in
                ('name', 'email', 'phone', 'department', 'designation', 'bio')}

        errors = []
        if not form['name']:
            errors.append('Name is required.')
        for field, limit in _PROFILE_LIMITS.items():
            if len(form[field]) > limit:
                errors.append(f'{field.title()} must be {limit} characters or fewer.')
        new_email = form['email'].lower()
        if not _EMAIL_RE.match(new_email):
            errors.append('Enter a valid email address.')
        email_changed = new_email != (current_user.email or '').lower()
        if email_changed and not errors and Profile.query.filter(
                func.lower(Profile.email) == new_email,
                Profile.id != current_user.id).first():
            errors.append('That email address is already used by another account.')
        if errors:
            for msg in errors:
                flash(msg, 'danger')
            return render_template('profile.html', user=current_user, photo=photo_rules(),
                                   avatar_src=_avatar_src(current_user)), 400

        # The page uploads the photo on its own (profile_photo); this keeps a
        # plain form post with a file working too.
        file = request.files.get('profile_picture')
        if file and file.filename:
            problem = _store_avatar(file)
            if problem:
                flash(f'Your profile photo was not changed. {problem}', 'upload_error')

        current_user.full_name   = form['name']
        current_user.phone       = form['phone'] or None
        current_user.department  = form['department'] or None
        current_user.designation = form['designation'] or None
        current_user.bio         = form['bio'] or None
        if email_changed:
            # A new address must be proven before it is trusted again.
            current_user.email = new_email
            current_user.is_verified = False
            current_user.verified_at = None
        db.session.commit()

        if email_changed:
            from app.auth import generate_verification_token
            from app.services.mailer import send_verification_email
            email_sent = False
            try:
                email_sent = send_verification_email(
                    current_user, generate_verification_token(new_email))
            except Exception:
                current_app.logger.exception('Verification email failed after email change')
            flash('Profile updated. We sent a verification link to your new email address.'
                  if email_sent else
                  'Profile updated. Verify your new email address from the banner above.',
                  'info')
        else:
            flash('Profile updated successfully.', 'success')
        return redirect(url_for('main.profile'))
    return render_template('profile.html', user=current_user, photo=photo_rules(),
                           avatar_src=_avatar_src(current_user))


def _notif(template: str, *args, url: str, when, kind: str) -> dict:
    """One notification; user-entered values are HTML-escaped."""
    return {
        'message': str(Markup(template).format(*args)),
        'url': url,
        'time': when.strftime('%b %d, %H:%M') if when else '',
        'type': kind,
    }


@main_bp.route('/notifications')
@login_required
def notifications():
    if not g.get('org'):
        return jsonify({'notifications': []})

    now, today, items = datetime.now(timezone.utc), date.today(), []
    org_id = g.org.id
    reqs = NewItemRequest.for_org(org_id)

    if current_user.can(P.REQUEST_APPROVE):
        for req in reqs.options(selectinload(NewItemRequest.requester_profile)).filter_by(
                status='new').order_by(NewItemRequest.date_requested.desc()).limit(20):
            requester = req.requester_profile.full_name if req.requester_profile else 'Unknown'
            items.append(_notif('New item request: <strong>{}</strong> by {}',
                                req.item_name, requester,
                                url=url_for('requests.view_request', request_id=req.id),
                                when=req.date_requested, kind='request'))

    # The current user's own requests that changed state: one query, not three.
    own_status = {
        'approved': ('Your request <strong>{}</strong> was approved', 'date_approved'),
        'denied':   ('Your request <strong>{}</strong> was denied', 'date_approved'),
        'received': ('Your request <strong>{}</strong> has been received', 'date_received'),
    }
    own = reqs.filter(NewItemRequest.requester_id == current_user.id,
                      NewItemRequest.status.in_(tuple(own_status))).order_by(
        NewItemRequest.date_requested.desc()).limit(30).all()
    for req in own:
        template, when_attr = own_status[req.status]
        items.append(_notif(template, req.item_name,
                            url=url_for('requests.view_request', request_id=req.id),
                            when=getattr(req, when_attr), kind=req.status))

    if current_user.can(P.INVENTORY_VIEW):
        for item in InventoryItem.for_org(org_id).filter(
                func.coalesce(InventoryItem.quantity, 0)
                <= func.coalesce(InventoryItem.min_stock_level, 5)).limit(15):
            items.append(_notif('Low stock: <strong>{}</strong> ({} left)',
                                item.item_name, f'{float(item.quantity or 0):g}',
                                url=url_for('inventory.low_stock'), when=now,
                                kind='low_stock'))

        for item in InventoryItem.for_org(org_id).filter(
                InventoryItem.expiry_date > today,
                InventoryItem.expiry_date <= today + timedelta(days=_expiry_days())).order_by(
                InventoryItem.expiry_date).limit(15):
            items.append(_notif('Expiring soon: <strong>{}</strong> ({})',
                                item.item_name, item.expiry_date.strftime('%d %b %Y'),
                                url=url_for('inventory.expiry_report'),
                                when=None, kind='expiry'))
            items[-1]['time'] = item.expiry_date.strftime('%b %d')

    resp = jsonify({'notifications': items})
    resp.headers['Cache-Control'] = 'private, no-store'
    return resp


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
        kind = request.form.get('feedback_type', 'other')
        if kind not in _FEEDBACK_TYPES:
            kind = 'other'
        message = (request.form.get('message') or '').strip()
        if len(message) < 10:
            flash('Please write at least a sentence so we can act on your feedback.', 'warning')
            return render_template('settings/feedback.html',
                                   feedback_type=kind, message=message), 400
        message = message[:5000]
        page = (request.form.get('page') or '').strip()[:300]

        current_app.logger.info('Feedback (%s) from %s [org=%s]: %s',
                                kind, current_user.email, g.org.id if g.get('org') else '-',
                                message.replace('\n', ' ')[:500])
        delivered = _deliver_feedback(kind, message, page)
        flash('Thank you — your feedback has been sent to the LABCORE team.'
              if delivered else
              'Thank you — your feedback has been recorded.', 'success')
        return redirect(url_for('main.feedback'))
    return render_template('settings/feedback.html',
                           page=request.args.get('from', ''))


_FEEDBACK_TYPES = {
    'suggestion': 'General suggestion',
    'bug': 'Bug report',
    'feature': 'Feature request',
    'other': 'Other',
}


def _deliver_feedback(kind: str, message: str, page: str) -> bool:
    """Email feedback to FEEDBACK_EMAIL (or the mail sender) when mail is set up."""
    from markupsafe import escape
    from app.services import mailer

    recipient = (current_app.config.get('FEEDBACK_EMAIL')
                 or current_app.config.get('MAIL_DEFAULT_SENDER'))
    if not recipient or not mailer._mail_configured():
        return False
    org_name = g.org.name if g.get('org') else '—'
    body = ''.join([
        mailer._field('Type', escape(_FEEDBACK_TYPES[kind])),
        mailer._field('From', escape(f'{current_user.name} <{current_user.email}>')),
        mailer._field('Organisation', escape(org_name)),
        mailer._field('Page', escape(page or '—')),
        f'<p style="white-space:pre-wrap;margin-top:16px;">{escape(message)}</p>',
    ])
    try:
        return mailer._send(
            subject=f'[LABCORE feedback] {_FEEDBACK_TYPES[kind]} — {org_name}',
            recipients=[recipient],
            html=mailer._render('New feedback', _FEEDBACK_TYPES[kind], body),
        )
    except Exception:
        current_app.logger.exception('Feedback email failed')
        return False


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

