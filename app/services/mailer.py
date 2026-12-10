"""
Email service for LABCORE.

Handles:
  1. Transactional Auth Emails:
     - Email verification link
     - Password reset link
     - User invitation with temporary credentials / setup link
  2. Business Notifications, by plan (see app/billing/features.py):
     - Basic+:      new item request (admins), request status changed (requester)
     - Pro+:        purchase order sent (admins), low stock alert (admins)
     - Enterprise:  weekly expiry digest (admins)
     Account emails (section 1) and billing emails are sent on every plan.
  3. Diagnostic / Test Emails
"""
from __future__ import annotations

import json
import logging
from html import escape
from urllib import error as urllib_error, request as urllib_request

from flask import current_app
from flask_mail import Message

from app.extensions import mail

logger = logging.getLogger(__name__)


def _plan_allows(org_id, feature_key: str) -> bool:
    """Business emails depend on the organisation's plan; account emails never do."""
    from app.billing.features import has_feature
    try:
        allowed = has_feature(feature_key, org_id)
    except Exception:                       # never let a plan lookup break the caller
        logger.exception('Plan lookup failed for %s; not sending %s', org_id, feature_key)
        return False
    if not allowed:
        logger.info('Skipping %s email: not included in the plan of org %s', feature_key, org_id)
    return allowed


# ── Base HTML Template ────────────────────────────────────────────────────────

_BASE_TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{title}</title>
<style>
  body {{
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
    background-color: #f1f5f9;
    margin: 0;
    padding: 0;
    color: #1e293b;
    -webkit-font-smoothing: antialiased;
  }}
  .container {{
    max-width: 580px;
    margin: 36px auto;
    background: #ffffff;
    border-radius: 16px;
    overflow: hidden;
    box-shadow: 0 4px 20px rgba(15, 23, 42, 0.08);
    border: 1px solid #e2e8f0;
  }}
  .header {{
    background: linear-gradient(135deg, {hdr_from} 0%, {hdr_to} 100%);
    padding: 32px 32px 28px 32px;
    color: #ffffff;
    text-align: left;
  }}
  .brand-badge {{
    display: inline-block;
    background: rgba(255, 255, 255, 0.2);
    backdrop-filter: blur(4px);
    color: #ffffff;
    font-size: 0.75rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 1px;
    padding: 4px 10px;
    border-radius: 6px;
    margin-bottom: 12px;
  }}
  .header h1 {{
    margin: 0;
    font-size: 1.4rem;
    font-weight: 700;
    color: #ffffff;
    line-height: 1.3;
  }}
  .header p {{
    margin: 6px 0 0 0;
    color: rgba(255, 255, 255, 0.88);
    font-size: 0.92rem;
    line-height: 1.4;
  }}
  .content {{
    padding: 32px;
    font-size: 0.95rem;
    line-height: 1.6;
    color: #334155;
  }}
  .field {{
    display: flex;
    justify-content: space-between;
    padding: 10px 0;
    border-bottom: 1px solid #f1f5f9;
    font-size: 0.9rem;
  }}
  .field:last-child {{
    border-bottom: none;
  }}
  .lbl {{
    color: #64748b;
    font-weight: 600;
    font-size: 0.8rem;
    text-transform: uppercase;
    letter-spacing: 0.5px;
    min-width: 130px;
  }}
  .val {{
    color: #0f172a;
    font-weight: 500;
    text-align: right;
  }}
  .badge {{
    display: inline-block;
    padding: 3px 10px;
    border-radius: 9999px;
    font-size: 0.78rem;
    font-weight: 600;
  }}
  .btn-wrapper {{
    text-align: center;
    margin: 28px 0 20px 0;
  }}
  .btn {{
    display: inline-block;
    padding: 12px 28px;
    background: {btn_color};
    color: #ffffff !important;
    border-radius: 8px;
    text-decoration: none;
    font-weight: 600;
    font-size: 0.92rem;
    box-shadow: 0 2px 8px rgba(37, 99, 235, 0.25);
  }}
  .note-box {{
    background: #f8fafc;
    border-left: 4px solid #94a3b8;
    padding: 12px 16px;
    border-radius: 0 8px 8px 0;
    font-size: 0.86rem;
    color: #475569;
    margin: 20px 0;
  }}
  .footer {{
    background: #f8fafc;
    padding: 20px 32px;
    font-size: 0.78rem;
    color: #94a3b8;
    text-align: center;
    border-top: 1px solid #f1f5f9;
    line-height: 1.5;
  }}
</style>
</head>
<body>
<div class="container">
  <div class="header">
    <div class="brand-badge">LABCORE</div>
    <h1>{title}</h1>
    <p>{subtitle}</p>
  </div>
  <div class="content">
    {body}
  </div>
  <div class="footer">
    Sent by <strong>LABCORE</strong> &mdash; Smart Laboratory Inventory Management.<br>
    Please do not reply directly to this automated email.
  </div>
</div>
</body>
</html>
"""


def _render(title: str, subtitle: str, body: str,
            hdr_from='#1e293b', hdr_to='#334155',
            btn_color='#2563eb') -> str:
    return _BASE_TEMPLATE.format(
        title=title,
        subtitle=subtitle,
        body=body,
        hdr_from=hdr_from,
        hdr_to=hdr_to,
        btn_color=btn_color,
    )


def _field(label: str, value: str) -> str:
    return f'<div class="field"><span class="lbl">{label}</span><span class="val">{value}</span></div>'


def _status_badge(status: str) -> str:
    colours = {
        'new':      ('background:#e0f2fe; color:#0369a1;', 'New'),
        'approved': ('background:#dcfce7; color:#15803d;', 'Approved'),
        'ordered':  ('background:#ffedd5; color:#c2410c;', 'Ordered'),
        'received': ('background:#ecfdf5; color:#047857;', 'Received'),
        'denied':   ('background:#fee2e2; color:#b91c1c;', 'Denied'),
    }
    style, label = colours.get(status, ('background:#f1f5f9; color:#475569;', status.capitalize()))
    return f'<span class="badge" style="{style}">{label}</span>'


# ── Verification & Auth Emails ────────────────────────────────────────────────

def send_verification_email(profile, token: str) -> bool:
    """Send an email verification link to a user."""
    if not profile or not profile.email:
        return False

    app_url = _app_url()
    verify_url = f"{app_url}/verify-email/{token}" if app_url else f"/verify-email/{token}"
    name = profile.full_name or profile.email.split('@')[0].title()

    body = f"""
    <p>Hi <strong>{name}</strong>,</p>
    <p>Thank you for joining LABCORE! Please verify your email address to confirm your account and access all laboratory inventory tools.</p>
    <div class="btn-wrapper">
      <a href="{verify_url}" class="btn" style="color:#ffffff !important;">Verify Email Address</a>
    </div>
    <div class="note-box">
      <strong>Link expires in 24 hours.</strong><br>
      If you did not register for LABCORE, you can safely ignore this email.
    </div>
    <p style="font-size:0.82rem; color:#94a3b8; word-break:break-all;">
      Or copy and paste this link into your browser:<br>
      <a href="{verify_url}" style="color:#2563eb;">{verify_url}</a>
    </p>
    """

    html = _render(
        title="Verify Your Email Address",
        subtitle="Confirm your email to complete your LABCORE account setup",
        body=body,
        hdr_from="#1e40af",
        hdr_to="#3b82f6",
        btn_color="#2563eb",
    )

    return _send(
        subject="Verify your email address — LABCORE",
        recipients=[profile.email],
        html=html,
    )


def send_password_reset_email(profile, token: str) -> bool:
    """Send a secure password reset link to a user."""
    if not profile or not profile.email:
        return False

    app_url = _app_url()
    reset_url = f"{app_url}/reset-password?token={token}" if app_url else f"/reset-password?token={token}"
    name = profile.full_name or profile.email.split('@')[0].title()

    body = f"""
    <p>Hi <strong>{name}</strong>,</p>
    <p>We received a request to reset the password for your LABCORE account.</p>
    <div class="btn-wrapper">
      <a href="{reset_url}" class="btn" style="color:#ffffff !important;">Reset My Password</a>
    </div>
    <div class="note-box">
      <strong>Security notice:</strong><br>
      This reset link is valid for <strong>1 hour</strong>. If you did not request a password reset, no changes have been made to your account.
    </div>
    <p style="font-size:0.82rem; color:#94a3b8; word-break:break-all;">
      Or copy and paste this link into your browser:<br>
      <a href="{reset_url}" style="color:#2563eb;">{reset_url}</a>
    </p>
    """

    html = _render(
        title="Reset Your Password",
        subtitle="Secure password recovery request for your LABCORE account",
        body=body,
        hdr_from="#0f172a",
        hdr_to="#334155",
        btn_color="#2563eb",
    )

    return _send(
        subject="Reset your LABCORE password",
        recipients=[profile.email],
        html=html,
    )


def notify_user_invited(email: str, inviter_name: str, org_name: str, temp_password: str | None = None, token: str | None = None) -> bool:
    """Send an invitation email to a newly added user with login credentials or verification token."""
    if not email:
        return False

    app_url = _app_url()
    login_url = f"{app_url}/login" if app_url else "/login"

    body = f"""
    <p>Hello,</p>
    <p><strong>{inviter_name}</strong> has invited you to join the <strong>{org_name}</strong> team on <strong>LABCORE</strong>.</p>
    <p>LABCORE helps your lab track inventory, chemicals, equipment, and streamline purchase orders effortlessly.</p>
    """

    if temp_password:
        body += f"""
        <div class="note-box" style="border-left-color:#3b82f6; background:#eff6ff;">
          <strong>Your Temporary Login Credentials:</strong><br>
          Email: <strong>{email}</strong><br>
          Temporary Password: <strong style="font-family:monospace; font-size:1.05rem; letter-spacing:1px;">{temp_password}</strong><br>
          <span style="font-size:0.8rem; color:#64748b;">Please change your password after signing in.</span>
        </div>
        """

    if token:
        verify_url = f"{app_url}/verify-email/{token}" if app_url else f"/verify-email/{token}"
        body += f"""
        <div class="btn-wrapper">
          <a href="{verify_url}" class="btn" style="color:#ffffff !important;">Accept Invite & Verify Email</a>
        </div>
        """
    else:
        body += f"""
        <div class="btn-wrapper">
          <a href="{login_url}" class="btn" style="color:#ffffff !important;">Sign In to LABCORE</a>
        </div>
        """

    html = _render(
        title="Welcome to LABCORE",
        subtitle=f"You have been invited to join {org_name}",
        body=body,
        hdr_from="#4338ca",
        hdr_to="#6366f1",
        btn_color="#4f46e5",
    )

    return _send(
        subject=f"You're invited to join {org_name} on LABCORE",
        recipients=[email],
        html=html,
    )


def notify_new_request(item_request) -> bool:
    """Send email to all admin users when a new item request is submitted."""
    if not item_request:
        return False

    from app.models import Membership, Profile, SystemSettings

    # Ensure list format
    item_requests = item_request if isinstance(item_request, list) else [item_request]
    first_req = item_requests[0]
    org_id = first_req.organization_id
    if not _plan_allows(org_id, 'email_requests'):
        return False

    # Check org notification setting
    settings = SystemSettings.query.filter_by(organization_id=org_id).first()
    if settings and not settings.notify_admins_on_new_request:
        logger.info(f"Skipping new request notification (disabled in settings for org {org_id})")
        return False

    admins = (
        Profile.query
        .join(Membership, Membership.user_id == Profile.id)
        .filter(Membership.organization_id == org_id)
        .filter(Membership.role.in_(('admin', 'super_admin')))
        .all()
    )
    recipients = [a.email for a in admins if a.email]
    if not recipients:
        return False

    org_name = settings.organization_name if (settings and settings.organization_name) else 'LABCORE'
    app_url = _app_url()

    body = ""
    for req in item_requests:
        requester_name = req.requester_profile.full_name if req.requester_profile else '—'
        vendor_name = req.supplier_rel.name if req.supplier_rel else '—'
        link = f"{app_url}/requests/item-requests/{req.id}" if app_url else f"/requests/item-requests/{req.id}"

        body += f"""
        <div style="background:#f8fafc; border-radius:8px; padding:14px; margin-bottom:14px; border:1px solid #e2e8f0;">
          <h3 style="margin:0 0 8px 0; color:#0f172a; font-size:1.05rem;">{req.item_name}</h3>
          {_field('Catalog No.', req.catalog_number or '—')}
          {_field('Quantity', str(req.quantity))}
          {_field('Urgency', (req.urgency or 'normal').capitalize())}
          {_field('Requested By', requester_name)}
          {_field('Vendor', vendor_name)}
          {_field('Reason', (req.reason or '—')[:160])}
          <div style="margin-top:12px; text-align:right;">
            <a href="{link}" style="font-size:0.85rem; font-weight:600; color:#2563eb; text-decoration:none;">View Request &rarr;</a>
          </div>
        </div>
        """

    count = len(item_requests)
    title = 'New Item Request Submitted' if count == 1 else f'{count} New Item Requests Submitted'
    requester = first_req.requester_profile.full_name if first_req.requester_profile else 'A team member'
    subtitle = f'{requester} submitted {count} new request{"s" if count > 1 else ""}'

    html = _render(
        title=title,
        subtitle=subtitle,
        body=body,
        hdr_from="#1e293b",
        hdr_to="#0f172a",
        btn_color="#2563eb",
    )

    subject = f"[{org_name}] New Request: {first_req.item_name}" if count == 1 else f"[{org_name}] {count} New Item Requests"
    return _send(subject=subject, recipients=recipients, html=html)


def notify_status_change(item_request, old_status: str) -> bool:
    """Send email to the requester when their item request status changes."""
    if not item_request:
        return False

    requester = item_request.requester_profile
    if not requester or not requester.email:
        return False

    from app.models import SystemSettings
    org_id = item_request.organization_id
    if not _plan_allows(org_id, 'email_requests'):
        return False
    settings = SystemSettings.query.filter_by(organization_id=org_id).first()

    if settings and not settings.notify_requesters_on_status_change:
        logger.info(f"Skipping status change notification (disabled in settings for org {org_id})")
        return False

    org_name = settings.organization_name if (settings and settings.organization_name) else 'LABCORE'
    new_status = item_request.status

    themes = {
        'approved': ('#14532d', '#16a34a', '#15803d'),
        'denied':   ('#7f1d1d', '#dc2626', '#b91c1c'),
        'ordered':  ('#7c2d12', '#ea580c', '#c2410c'),
        'received': ('#064e3b', '#059669', '#047857'),
    }
    hdr_from, hdr_to, btn_color = themes.get(new_status, ('#1e293b', '#334155', '#2563eb'))

    status_messages = {
        'approved': 'Your item request has been approved by your lab administrator.',
        'denied':   'Your item request was not approved.',
        'ordered':  'A purchase order has been placed for your requested item.',
        'received': 'Your requested item has arrived at the laboratory.',
    }
    subtitle = status_messages.get(new_status, f'Your request status has been updated to {new_status}.')

    body = f"""
    <div style="background:#f8fafc; border-radius:8px; padding:16px; margin-bottom:20px; border:1px solid #e2e8f0;">
      {_field('Item Name', item_request.item_name)}
      {_field('Catalog No.', item_request.catalog_number or '—')}
      {_field('Quantity', str(item_request.quantity))}
      {_field('Previous Status', _status_badge(old_status))}
      {_field('Updated Status', _status_badge(new_status))}
    """

    if item_request.approver_profile and new_status in ('approved', 'denied'):
        body += _field('Reviewed By', item_request.approver_profile.full_name or 'Admin')

    if item_request.purchase_record and new_status == 'ordered':
        body += _field('PO Number', item_request.purchase_record.po_number or '—')

    body += "</div>"

    app_url = _app_url()
    link = f"{app_url}/requests/item-requests/{item_request.id}" if app_url else f"/requests/item-requests/{item_request.id}"
    body += f"""
    <div class="btn-wrapper">
      <a href="{link}" class="btn" style="color:#ffffff !important;">View Request Details</a>
    </div>
    """

    html = _render(
        title=f"Request Status: {new_status.capitalize()}",
        subtitle=subtitle,
        body=body,
        hdr_from=hdr_from,
        hdr_to=hdr_to,
        btn_color=btn_color,
    )

    return _send(
        subject=f"[{org_name}] Request Update: {item_request.item_name} ({new_status.capitalize()})",
        recipients=[requester.email],
        html=html,
    )


def notify_po_sent(po) -> bool:
    """Email all admin users when a purchase order is submitted / sent."""
    if not po:
        return False

    from app.models import Membership, Profile, SystemSettings
    org_id = po.organization_id
    if not _plan_allows(org_id, 'email_purchase_orders'):
        return False

    admins = (
        Profile.query
        .join(Membership, Membership.user_id == Profile.id)
        .filter(Membership.organization_id == org_id)
        .filter(Membership.role.in_(('admin', 'super_admin')))
        .all()
    )
    recipients = [a.email for a in admins if a.email]
    if not recipients:
        return False

    settings = SystemSettings.query.filter_by(organization_id=org_id).first()
    org_name = settings.organization_name if (settings and settings.organization_name) else 'LABCORE'
    from app.services.org_settings import currency_symbol
    cur = currency_symbol(settings) if settings is not None else '₹'

    items_html = ""
    if po.items_json:
        try:
            items_data = json.loads(po.items_json)
            for item in items_data:
                items_html += _field(
                    item.get('item_name') or 'Item',
                    f"Qty: {item.get('quantity', 1)} | {cur}{float(item.get('total', 0)):.2f}"
                )
        except Exception:
            pass

    vendor_name = po.supplier.name if po.supplier else '—'
    creator_name = po.approved_by_profile.full_name if po.approved_by_profile else '—'
    app_url = _app_url()
    link = f"{app_url}/purchasing/purchase-orders/view/{po.id}" if app_url else f"/purchasing/purchase-orders/view/{po.id}"

    body = f"""
    <div style="background:#f8fafc; border-radius:8px; padding:16px; margin-bottom:16px; border:1px solid #e2e8f0;">
      {_field('PO Number', po.po_number or '—')}
      {_field('Vendor', vendor_name)}
      {_field('Date', po.created_at.strftime('%d %b %Y') if po.created_at else '—')}
      {_field('Created By', creator_name)}
      {_field('Grand Total', f'{cur}{float(po.total_amount or 0):,.2f}')}
    </div>
    """

    if items_html:
        body += f"""
        <div style="margin:16px 0;">
          <h4 style="margin:0 0 8px 0; font-size:0.88rem; text-transform:uppercase; color:#64748b;">Items Breakdown</h4>
          {items_html}
        </div>
        """

    body += f"""
    <div class="btn-wrapper">
      <a href="{link}" class="btn" style="color:#ffffff !important;">View Purchase Order</a>
    </div>
    """

    html = _render(
        title=f"Purchase Order {po.po_number}",
        subtitle=f"PO issued to {vendor_name}",
        body=body,
        hdr_from="#0f172a",
        hdr_to="#1e293b",
        btn_color="#2563eb",
    )

    return _send(
        subject=f"[{org_name}] PO Sent: {po.po_number} ({vendor_name})",
        recipients=recipients,
        html=html,
    )


def notify_low_stock(item) -> bool:
    """Send alert email to admins when inventory item falls below minimum threshold."""
    if not item:
        return False

    from app.models import Membership, Profile, SystemSettings
    org_id = item.organization_id
    if not _plan_allows(org_id, 'email_low_stock'):
        return False

    admins = (
        Profile.query
        .join(Membership, Membership.user_id == Profile.id)
        .filter(Membership.organization_id == org_id)
        .filter(Membership.role.in_(('admin', 'super_admin')))
        .all()
    )
    recipients = [a.email for a in admins if a.email]
    if not recipients:
        return False

    settings = SystemSettings.query.filter_by(organization_id=org_id).first()
    org_name = settings.organization_name if (settings and settings.organization_name) else 'LABCORE'
    app_url = _app_url()
    link = f"{app_url}/inventory/view/{item.id}" if app_url else f"/inventory/view/{item.id}"

    body = f"""
    <div style="background:#fff1f2; border:1px solid #fecdd3; border-radius:8px; padding:16px; margin-bottom:16px;">
      {_field('Item Name', item.name)}
      {_field('Catalog No.', item.catalog_number or '—')}
      {_field('Current Qty', f'<span style=\"color:#e11d48; font-weight:700;\">{item.quantity}</span>')}
      {_field('Min Required Qty', str(item.min_stock_level))}
      {_field('Category', item.category.name if item.category else '—')}
      {_field('Location', item.location.name if item.location else '—')}
    </div>
    <div class="btn-wrapper">
      <a href="{link}" class="btn" style="background:#e11d48; color:#ffffff !important;">Restock Item</a>
    </div>
    """

    html = _render(
        title="Low Stock Alert",
        subtitle=f"Item stock is below minimum threshold",
        body=body,
        hdr_from="#881337",
        hdr_to="#e11d48",
        btn_color="#e11d48",
    )

    return _send(
        subject=f"[{org_name}] Low Stock Alert: {item.name}",
        recipients=recipients,
        html=html,
    )


def send_expiry_digest(org_id, today=None) -> bool:
    """Enterprise: email admins the items that have expired or expire within the warning window."""
    from datetime import date, timedelta
    from decimal import Decimal
    from app.models import InventoryItem, Membership, Profile, SystemSettings
    from app.services.org_settings import expiry_days

    if not _plan_allows(org_id, 'email_expiry_digest'):
        return False
    today = today or date.today()
    settings = SystemSettings.query.filter_by(organization_id=org_id).first()
    window = expiry_days(settings)
    items = (InventoryItem.for_org(org_id)
             .filter(InventoryItem.expiry_date.isnot(None),
                     InventoryItem.expiry_date <= today + timedelta(days=window))
             .order_by(InventoryItem.expiry_date, InventoryItem.name).all())
    # Expired stock that is already used up needs no action.
    items = [i for i in items if i.expiry_date > today or Decimal(i.quantity or 0) > 0]
    if not items:
        return False
    recipients = [p.email for p in (Profile.query.join(Membership, Membership.user_id == Profile.id)
                                    .filter(Membership.organization_id == org_id,
                                            Membership.role.in_(('admin', 'super_admin'))).all()) if p.email]
    if not recipients:
        return False

    org_name = settings.organization_name if (settings and settings.organization_name) else 'LABCORE'
    app_url = _app_url()
    expired = sum(1 for i in items if i.expiry_date <= today)
    rows = ''.join(
        f'<tr><td style="padding:6px 8px;border-bottom:1px solid #e2e8f0;">{escape(i.name or "")}</td>'
        f'<td style="padding:6px 8px;border-bottom:1px solid #e2e8f0;">{escape(i.catalog_number or "—")}</td>'
        f'<td style="padding:6px 8px;border-bottom:1px solid #e2e8f0;white-space:nowrap;'
        f'{"color:#e11d48;font-weight:700;" if i.expiry_date <= today else ""}">{i.expiry_date.strftime("%d %b %Y")}</td>'
        f'<td style="padding:6px 8px;border-bottom:1px solid #e2e8f0;text-align:right;">{i.quantity or 0}</td></tr>'
        for i in items[:50])
    more = f'<p style="font-size:13px;color:#64748b;">…and {len(items) - 50} more.</p>' if len(items) > 50 else ''
    body = f"""
    <p>{expired} item{'s' if expired != 1 else ''} expired and {len(items) - expired} expiring in the next {window} days.</p>
    <table style="width:100%;border-collapse:collapse;font-size:13px;margin-bottom:12px;">
      <thead><tr style="background:#f1f5f9;text-align:left;">
        <th style="padding:6px 8px;">Item</th><th style="padding:6px 8px;">Catalog no.</th>
        <th style="padding:6px 8px;">Expires</th><th style="padding:6px 8px;text-align:right;">Qty</th></tr></thead>
      <tbody>{rows}</tbody>
    </table>{more}
    <div class="btn-wrapper"><a href="{app_url}/inventory/expiry-report" class="btn">Open expiry tracking</a></div>
    """
    html = _render(title='Weekly expiry digest', subtitle=f'{org_name} · week of {today.strftime("%d %b %Y")}',
                   body=body)
    return _send(subject=f'[{org_name}] Expiry digest: {len(items)} item{"s" if len(items) != 1 else ""} need attention',
                 recipients=recipients, html=html)


def send_expiry_digests(today=None, limit: int = 200) -> dict:
    """Run on Mondays from the daily cron: one digest per Enterprise organisation with expiring stock."""
    from datetime import date, timedelta
    from app.models import InventoryItem
    from app.extensions import db

    today = today or date.today()
    if today.weekday() != 0:
        return {'skipped': 'not Monday'}
    org_ids = [r[0] for r in (db.session.query(InventoryItem.organization_id)
                              .filter(InventoryItem.expiry_date.isnot(None),
                                      InventoryItem.expiry_date <= today + timedelta(days=365))
                              .distinct().limit(limit).all())]
    sent = 0
    for org_id in org_ids:
        try:
            sent += bool(send_expiry_digest(org_id, today))
        except Exception:
            logger.exception('Expiry digest failed for org %s', org_id)
    return {'orgs_checked': len(org_ids), 'sent': sent}


def send_test_email(recipient: str) -> bool:
    """Send a diagnostic test email to verify mail delivery configuration."""
    if not recipient:
        return False

    body = """
    <p>Congratulations! Your LABCORE email delivery system is functioning correctly.</p>
    <div class="note-box" style="border-left-color:#10b981; background:#ecfdf5;">
      <strong>System Verification Successful:</strong><br>
      Transactional emails (verification links, password resets) and notifications are ready for your lab.
    </div>
    """

    html = _render(
        title="Email Test Successful",
        subtitle="LABCORE email system verification",
        body=body,
        hdr_from="#065f46",
        hdr_to="#059669",
        btn_color="#10b981",
    )

    return _send(
        subject="LABCORE Email Test — Delivery Confirmed",
        recipients=[recipient],
        html=html,
    )


# ── Delivery Engine ───────────────────────────────────────────────────────────

def _mail_configured() -> bool:
    """Return True if email service credentials are configured."""
    return bool(
        current_app.config.get('MAIL_PASSWORD') or
        current_app.config.get('MAIL_SERVER')
    )


def _app_url() -> str:
    """Base URL for links in emails: APP_BASE_URL when set, else the current request's host."""
    configured = (current_app.config.get('APP_BASE_URL') or '').rstrip('/')
    if configured:
        return configured
    from flask import request as flask_request
    try:
        if flask_request and flask_request.host_url:
            return flask_request.host_url.rstrip('/')
    except RuntimeError:
        pass
    return current_app.config.get('APP_BASE_URL', '')


def _send(subject: str, recipients: list[str] | str, html: str) -> bool:
    """
    Unified dual-mode email dispatcher.

    Primary: Direct Resend HTTP REST API (fast, TLS verified, tracking enabled).
    Fallback: Standard Flask-Mail SMTP.
    """
    if isinstance(recipients, str):
        recipients = [recipients]

    recipients = [r.strip() for r in recipients if r and r.strip()]
    if not recipients:
        return False

    api_key = current_app.config.get('MAIL_PASSWORD') or ''
    sender = current_app.config.get('MAIL_DEFAULT_SENDER') or 'support@itslabu.click'

    # Format sender if simple email is provided
    if '@' in sender and '<' not in sender:
        sender_formatted = f"LABCORE <{sender}>"
    else:
        sender_formatted = sender

    # 1. Primary Attempt: Resend HTTP REST API
    if api_key.startswith('re_') or 'resend' in (current_app.config.get('MAIL_SERVER') or '').lower():
        try:
            payload = json.dumps({
                'from': sender_formatted,
                'to': recipients,
                'subject': subject,
                'html': html,
            }).encode('utf-8')

            req = urllib_request.Request(
                'https://api.resend.com/emails',
                data=payload,
                headers={
                    'Authorization': f'Bearer {api_key}',
                    'Content-Type': 'application/json',
                    'User-Agent': 'LABCORE-Email-Service/2.0',
                },
                method='POST',
            )

            with urllib_request.urlopen(req, timeout=12) as resp:
                resp_body = json.loads(resp.read().decode('utf-8'))
                email_id = resp_body.get('id', 'ok')
                current_app.logger.info(
                    f"Email delivered via Resend API: '{subject}' -> {recipients} [id={email_id}]"
                )
                return True

        except urllib_error.HTTPError as he:
            err_msg = he.read().decode('utf-8', errors='ignore')
            current_app.logger.warning(
                f"Resend API HTTPError ({he.code}): {err_msg}. Attempting SMTP fallback..."
            )
        except Exception as api_err:
            current_app.logger.warning(
                f"Resend API error: {api_err}. Attempting SMTP fallback..."
            )

    # 2. Secondary Fallback: Flask-Mail SMTP
    try:
        msg = Message(
            subject=subject,
            recipients=recipients,
            html=html,
            sender=sender_formatted,
        )
        mail.send(msg)
        current_app.logger.info(f"Email delivered via SMTP: '{subject}' -> {recipients}")
        return True
    except Exception as smtp_err:
        current_app.logger.error(
            f"Email delivery failed (SMTP): '{subject}' -> {recipients} | Error: {smtp_err}"
        )
        return False
