"""
Email notification service for LABMATE.

Two triggers:
  1. New item request submitted  → notify all admin users
  2. Request status changed      → notify the requester
"""
from __future__ import annotations

from flask import current_app, render_template_string
from flask_mail import Message

from app.extensions import mail


# ── HTML email templates ──────────────────────────────────────────────────────

_BASE = """
<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<style>
  body  {{ font-family: Arial, sans-serif; background:#f0f4f8; margin:0; padding:0; }}
  .wrap {{ max-width:600px; margin:32px auto; background:#fff;
           border-radius:12px; overflow:hidden;
           box-shadow:0 2px 12px rgba(0,0,0,.08); }}
  .hdr  {{ background:linear-gradient(120deg,{hdr_from} 0%,{hdr_to} 100%);
           padding:28px 32px; }}
  .hdr h1 {{ color:#fff; margin:0; font-size:1.3rem; }}
  .hdr p  {{ color:rgba(255,255,255,.8); margin:4px 0 0; font-size:.88rem; }}
  .body {{ padding:28px 32px; }}
  .field {{ display:flex; gap:12px; padding:8px 0;
            border-bottom:1px solid #f1f5f9; font-size:.88rem; }}
  .field:last-child {{ border-bottom:none; }}
  .lbl  {{ color:#94a3b8; font-weight:700; text-transform:uppercase;
           font-size:.72rem; letter-spacing:.5px; min-width:130px; padding-top:2px; }}
  .val  {{ color:#1e293b; font-weight:500; }}
  .badge {{ display:inline-block; padding:3px 10px; border-radius:50px;
            font-size:.75rem; font-weight:700; }}
  .btn  {{ display:inline-block; margin-top:20px; padding:10px 24px;
           background:{btn_color}; color:#fff; border-radius:50px;
           text-decoration:none; font-weight:700; font-size:.88rem; }}
  .footer {{ background:#f8fafc; padding:16px 32px; font-size:.78rem;
             color:#94a3b8; text-align:center; }}
</style>
</head>
<body>
<div class="wrap">
  <div class="hdr">
    <h1>{title}</h1>
    <p>{subtitle}</p>
  </div>
  <div class="body">
    {body}
  </div>
  <div class="footer">
    This is an automated notification from LABMATE &mdash; Lab Inventory System.<br>
    Please do not reply to this email.
  </div>
</div>
</body>
</html>
"""


def _render(title: str, subtitle: str, body: str,
            hdr_from='#1a237e', hdr_to='#1e88e5',
            btn_color='#1565c0') -> str:
    return _BASE.format(
        title=title, subtitle=subtitle, body=body,
        hdr_from=hdr_from, hdr_to=hdr_to, btn_color=btn_color,
    )


def _field(label: str, value: str) -> str:
    return f'<div class="field"><span class="lbl">{label}</span><span class="val">{value}</span></div>'


def _status_badge(status: str) -> str:
    colours = {
        'new':      ('background:#e3f2fd; color:#1565c0;', 'New'),
        'approved': ('background:#e8f5e9; color:#2e7d32;', 'Approved'),
        'ordered':  ('background:#fff3e0; color:#e65100;', 'Ordered'),
        'received': ('background:#dcfce7; color:#15803d;', 'Received'),
        'denied':   ('background:#fce4ec; color:#c62828;', 'Denied'),
    }
    style, label = colours.get(status, ('background:#f1f5f9; color:#475569;', status.capitalize()))
    return f'<span class="badge" style="{style}">{label}</span>'


# ── Public API ────────────────────────────────────────────────────────────────

def notify_new_request(item_request) -> None:
    """Send email to all admin users when a new item request is submitted."""
    if not _mail_configured():
        return

    from app.models import Membership, Profile, SystemSettings
    
    if not item_request:
        return
        
    # Ensure it's a list even if passed a single object
    if not isinstance(item_request, list):
        item_requests = [item_request]
    else:
        item_requests = item_request
        
    first_req = item_requests[0]

    admins = (
        Profile.query
        .join(Membership, Membership.user_id == Profile.id)
        .filter(Membership.organization_id == first_req.organization_id)
        .filter(Membership.role.in_(('admin', 'super_admin')))
        .all()
    )
    if not admins:
        return

    settings = SystemSettings.query.filter_by(
        organization_id=first_req.organization_id
    ).first()
    org = settings.organization_name if settings else 'LABMATE'

    body = ''
    app_url = _app_url()
    
    for req in item_requests:
        body += ''.join([
            f'<h3 style="margin-top: 15px; margin-bottom: 5px; color: #1a237e;">{req.item_name}</h3>',
            _field('Catalog No.',  req.catalog_number or '—'),
            _field('Quantity',     str(req.quantity)),
            _field('Urgency',      req.urgency.capitalize()),
            _field('Requested By', req.requester_profile.full_name if req.requester_profile else '—'),
            _field('Reason',       (req.reason or '—')[:200]),
            _field('Vendor',       req.supplier_rel.name if req.supplier_rel else '—'),
        ])
        link = f'{app_url}/requests/item-requests/{req.id}'
        body += f'<a href="{link}" class="btn" style="margin-bottom: 25px;">View Request</a><hr style="border: 0; border-top: 1px solid #eee; margin: 20px 0;">'

    # Remove the last hr
    if body.endswith('<hr style="border: 0; border-top: 1px solid #eee; margin: 20px 0;">'):
        body = body[:-69]

    count = len(item_requests)
    title = 'New Item Request Submitted' if count == 1 else f'{count} New Item Requests Submitted'
    subtitle = f'{first_req.requester_profile.full_name if first_req.requester_profile else "A user"} has submitted {count} new item request{"s" if count > 1 else ""}'

    html = _render(
        title=title,
        subtitle=subtitle,
        body=body,
        hdr_from='#1a237e', hdr_to='#1e88e5',
        btn_color='#1565c0',
    )

    recipients = [a.email for a in admins if a.email]
    
    subject = f'[{org}] New Item Request: {first_req.item_name}'
    if count > 1:
        subject = f'[{org}] {count} New Item Requests from {first_req.requester_profile.full_name if first_req.requester_profile else "User"}'
        
    _send(
        subject=subject,
        recipients=recipients,
        html=html,
    )


def notify_po_sent(po) -> None:
    """Email all admin users when a purchase order is sent."""
    if not _mail_configured():
        return

    from app.models import Membership, Profile, SystemSettings
    admins = (
        Profile.query
        .join(Membership, Membership.user_id == Profile.id)
        .filter(Membership.organization_id == po.organization_id)
        .filter(Membership.role.in_(('admin', 'super_admin')))
        .all()
    )
    if not admins:
        return

    settings = SystemSettings.query.filter_by(
        organization_id=po.organization_id
    ).first()
    org = settings.organization_name if settings else 'LABMATE'

    import json as _json
    items_html = ''
    if po.items_json:
        for item in _json.loads(po.items_json):
            items_html += _field(item.get('item_name') or '—',
                                 f"Qty: {item.get('quantity')}  |  "
                                 f"Unit: Rs.{item.get('unit_price', 0):.2f}  |  "
                                 f"Total: Rs.{item.get('total', 0):.2f}")

    vendor_name = po.supplier.name if po.supplier else '—'
    creator_name = po.approved_by_profile.full_name if po.approved_by_profile else '—'

    body = ''.join([
        _field('PO Number',  po.po_number),
        _field('Vendor',     vendor_name),
        _field('Date',       po.created_at.strftime('%d %b %Y')),
        _field('Project',    po.project.name if po.project else '—'),
        _field('Created By', creator_name),
        '<hr style="border:none;border-top:1px solid #f1f5f9;margin:8px 0;">',
        items_html,
        '<hr style="border:none;border-top:1px solid #f1f5f9;margin:8px 0;">',
        _field('Grand Total', f'Rs. {po.total_amount:.2f}'),
    ])

    app_url = _app_url()
    link = f'{app_url}/purchasing/purchase-orders/view/{po.id}'
    body += f'<a href="{link}" class="btn">View Purchase Order</a>'

    html = _render(
        title=f'Purchase Order {po.po_number} Sent',
        subtitle=f'A purchase order has been submitted for your review',
        body=body,
        hdr_from='#0d47a1', hdr_to='#0288d1',
        btn_color='#1565c0',
    )

    recipients = [a.email for a in admins if a.email]
    _send(
        subject=f'[{org}] PO Sent for Review: {po.po_number} — {vendor_name if vendor_name != "—" else ""}',
        recipients=recipients,
        html=html,
    )


def notify_status_change(item_request, old_status: str) -> None:
    """Send email to the requester when their request status changes."""
    if not _mail_configured():
        return

    requester = item_request.requester_profile
    if not requester or not requester.email:
        return

    from app.models import SystemSettings
    settings = SystemSettings.query.filter_by(
        organization_id=item_request.organization_id
    ).first()
    org = settings.organization_name if settings else 'LABMATE'

    new_status = item_request.status

    # Colour theme per new status
    themes = {
        'approved': ('#1b5e20', '#43a047', '#2e7d32'),
        'denied':   ('#b71c1c', '#e53935', '#c62828'),
        'ordered':  ('#e65100', '#fb8c00', '#e65100'),
        'received': ('#1b5e20', '#00897b', '#00695c'),
    }
    hdr_from, hdr_to, btn_color = themes.get(new_status, ('#1a237e', '#1e88e5', '#1565c0'))

    status_messages = {
        'approved': 'Your item request has been approved.',
        'denied':   'Your item request has been denied.',
        'ordered':  'A purchase order has been created for your request.',
        'received': 'Your requested item has been received.',
    }
    subtitle = status_messages.get(new_status, f'Your request status changed to {new_status}.')

    body = ''.join([
        _field('Item Name',   item_request.item_name),
        _field('Catalog No.', item_request.catalog_number or '—'),
        _field('Quantity',    str(item_request.quantity)),
        _field('Old Status',  _status_badge(old_status)),
        _field('New Status',  _status_badge(new_status)),
    ])

    if item_request.approver_profile and new_status in ('approved', 'denied'):
        body += _field('Reviewed By', item_request.approver_profile.full_name)

    if item_request.purchase_record_id and new_status == 'ordered':
        body += _field('Purchase Order', item_request.purchase_record.po_number)

    app_url = _app_url()
    link = f'{app_url}/requests/item-requests/{item_request.id}'
    body += f'<a href="{link}" class="btn">View Request</a>'

    html = _render(
        title=f'Request Status Updated: {new_status.capitalize()}',
        subtitle=subtitle,
        body=body,
        hdr_from=hdr_from, hdr_to=hdr_to, btn_color=btn_color,
    )

    _send(
        subject=f'[{org}] Request Update: {item_request.item_name} — {new_status.capitalize()}',
        recipients=[requester.email],
        html=html,
    )


def notify_low_stock(item) -> None:
    """Send email to all admin users when an item's stock falls below its minimum level."""
    if not _mail_configured():
        return

    from app.models import Membership, Profile, SystemSettings
    admins = (
        Profile.query
        .join(Membership, Membership.user_id == Profile.id)
        .filter(Membership.organization_id == item.organization_id)
        .filter(Membership.role.in_(('admin', 'super_admin')))
        .all()
    )
    if not admins:
        return

    settings = SystemSettings.query.filter_by(
        organization_id=item.organization_id
    ).first()
    org = settings.organization_name if settings else 'LABMATE'

    body = ''.join([
        _field('Item Name',      item.name),
        _field('Catalog No.',    item.catalog_number or '—'),
        _field('Current Qty',    f'<span style="color:#d32f2f; font-weight:700;">{item.quantity}</span>'),
        _field('Min Stock Level', str(item.min_stock_level)),
        _field('Category',       item.category.name if item.category else '—'),
        _field('Location',       item.location.name if item.location else '—'),
    ])

    app_url = _app_url()
    link = f'{app_url}/inventory/view/{item.id}'
    body += f'<a href="{link}" class="btn">View Item in Inventory</a>'

    html = _render(
        title='Low Stock Alert',
        subtitle=f'An item in your inventory is running low',
        body=body,
        hdr_from='#c62828', hdr_to='#ef5350',
        btn_color='#d32f2f',
    )

    recipients = [a.email for a in admins if a.email]
    _send(
        subject=f'[{org}] Low Stock Alert: {item.name}',
        recipients=recipients,
        html=html,
    )


def notify_user_invited(email: str, inviter_name: str, org_name: str) -> None:
    """Send an invitation email to a newly added user."""
    if not _mail_configured():
        return

    body = (
        f'<p>Hello,</p>'
        f'<p><strong>{inviter_name}</strong> has added you to the '
        f'<strong>{org_name}</strong> organization on LABMATE.</p>'
        f'<p>LABMATE is a smart laboratory inventory management system that '
        f'helps your team track reagents, manage purchase orders, and monitor stock levels.</p>'
    )

    app_url = _app_url()
    body += f'<a href="{app_url}/login" class="btn">Access LABMATE</a>'

    html = _render(
        title='Welcome to LABMATE',
        subtitle=f'You have been added to {org_name}',
        body=body,
        hdr_from='#4527a0', hdr_to='#7e57c2',
        btn_color='#5e35b1',
    )

    _send(
        subject=f'Welcome to LABMATE — You have been added to {org_name}',
        recipients=[email],
        html=html,
    )


# ── Helpers ───────────────────────────────────────────────────────────────────

def _mail_configured() -> bool:
    """Return True only if MAIL credentials are set (used as Resend API key)."""
    return bool(
        current_app.config.get('MAIL_PASSWORD') and
        current_app.config.get('MAIL_DEFAULT_SENDER')
    )


def _app_url() -> str:
    """Best-effort base URL for links in emails."""
    from flask import request as flask_request
    try:
        return flask_request.host_url.rstrip('/')
    except RuntimeError:
        return ''


def _send(subject: str, recipients: list[str], html: str) -> None:
    """
    Send an email via the Resend HTTP API.

    Uses MAIL_PASSWORD as the Resend API key (same value) and
    MAIL_DEFAULT_SENDER as the sender address.

    Falls back to Flask-Mail SMTP if the API call fails.
    """
    if not recipients:
        return

    api_key = current_app.config.get('MAIL_PASSWORD')
    sender  = current_app.config.get('MAIL_DEFAULT_SENDER')

    # ── Primary: Resend HTTP API (reliable, with tracking) ────────────
    try:
        import json
        import urllib.request
        import urllib.error

        payload = json.dumps({
            'from': sender,
            'to': recipients,
            'subject': subject,
            'html': html,
        }).encode()

        req = urllib.request.Request(
            'https://api.resend.com/emails',
            data=payload,
            headers={
                'Authorization': f'Bearer {api_key}',
                'Content-Type': 'application/json',
                'User-Agent': 'labmate/1.0',
            },
            method='POST',
        )

        with urllib.request.urlopen(req, timeout=10) as resp:
            body = json.loads(resp.read())
            email_id = body.get('id', '?')
            current_app.logger.info(
                f'Email sent via Resend API: "{subject}" → {recipients}  [id={email_id}]'
            )
            return  # success — no need to fall through

    except Exception as api_err:
        current_app.logger.warning(
            f'Resend API failed, falling back to SMTP: {api_err}'
        )

    # ── Fallback: Flask-Mail SMTP ─────────────────────────────────────
    try:
        msg = Message(
            subject=subject,
            recipients=recipients,
            html=html,
            sender=sender,
        )
        mail.send(msg)
        current_app.logger.info(f'Email sent via SMTP: "{subject}" → {recipients}')
    except Exception as e:
        current_app.logger.error(f'Email failed (SMTP): "{subject}" → {recipients} | {e}')

