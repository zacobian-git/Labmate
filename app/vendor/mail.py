"""Emails for the vendor portal and the marketplace. Built on app.services.mailer."""
from __future__ import annotations

from flask import current_app, url_for
from markupsafe import escape

from app.services.mailer import _render
from app.services.mailer import _send as _deliver


def _send(subject: str, recipients, html: str) -> bool:
    """Send, except under tests: there messages go to app.extensions['vendor_outbox']."""
    if isinstance(recipients, str):
        recipients = [recipients]
    if current_app.testing:
        current_app.extensions.setdefault('vendor_outbox', []).append(
            {'subject': subject, 'to': list(recipients), 'html': html})
        return True
    return _deliver(subject, recipients, html)

_TEAL = dict(hdr_from='#0f766e', hdr_to='#14b8a6', btn_color='#0f766e')


def _button(href: str, label: str) -> str:
    return (f'<div class="btn-wrapper"><a href="{escape(href)}" class="btn" '
            f'style="color:#ffffff !important;">{escape(label)}</a></div>')


def _url(endpoint: str, **values) -> str:
    """Absolute link; works in a request and in background jobs (webhook thread, CLI sweep)."""
    from flask import has_request_context
    if has_request_context() and not current_app.config.get('APP_BASE_URL'):
        return url_for(endpoint, _external=True, **values)
    from app.services.mailer import _app_url
    with current_app.test_request_context(base_url=_app_url() or 'http://localhost'):
        return url_for(endpoint, _external=True, **values)


def send_vendor_verification(user, token: str) -> bool:
    link = _url('vendor.verify_email', token=token)
    body = (f'<p>Hi <strong>{escape(user.full_name)}</strong>,</p>'
            '<p>Confirm your email address to continue setting up your supplier account on LABCORE.</p>'
            + _button(link, 'Verify email address')
            + '<div class="note-box">This link expires in 24 hours. If you did not register, ignore this email.</div>')
    return _send('Verify your supplier account email — LABCORE', [user.email],
                 _render('Verify your email', 'One step to start your supplier account', body, **_TEAL))


def send_vendor_reset(user, token: str) -> bool:
    link = _url('vendor.reset_password', token=token)
    body = (f'<p>Hi <strong>{escape(user.full_name)}</strong>,</p>'
            '<p>We received a request to reset the password of your LABCORE supplier account.</p>'
            + _button(link, 'Choose a new password')
            + '<div class="note-box">This link expires in 1 hour and works once. '
              'If you did not ask for this, ignore this email; your password stays the same.</div>')
    return _send('Reset your supplier account password — LABCORE', [user.email],
                 _render('Reset your password', 'Supplier portal', body, **_TEAL))


def send_vendor_already_registered(email: str) -> bool:
    """Sent instead of revealing in the browser that an email is already registered."""
    body = ('<p>Someone tried to register a new LABCORE supplier account with this email address, '
            'but you already have one.</p>'
            + _button(_url('vendor.login'), 'Sign in')
            + f'<p>Forgot your password? <a href="{escape(_url("vendor.forgot_password"))}">Reset it here</a>.</p>')
    return _send('You already have a LABCORE supplier account', [email],
                 _render('You already have an account', 'Supplier portal', body, **_TEAL))


def send_vendor_status(vendor, status: str, reason: str | None = None) -> bool:
    owner = vendor.owner
    if not owner:
        return False
    texts = {
        'verified': ('Your supplier account is verified',
                     'Your business details were approved. Subscribe to appear in the LABCORE marketplace '
                     'and receive requests from labs.'),
        'rejected': ('We could not verify your supplier account',
                     'Please review the reason below, update your details or documents, and submit again.'),
        'suspended': ('Your supplier account is suspended',
                      'You can no longer sign in, and labs cannot find you in the marketplace.'),
        'reinstated': ('Your supplier account is active again', 'You can sign in to the supplier portal again.'),
    }
    title, text = texts[status]
    body = f'<p>Hi <strong>{escape(owner.full_name)}</strong>,</p><p>{escape(text)}</p>'
    if reason:
        body += f'<div class="note-box"><strong>Reason:</strong> {escape(reason)}</div>'
    if status != 'suspended':
        body += _button(_url('vendor.dashboard'), 'Open supplier portal')
    return _send(f'{title} — LABCORE', [owner.email], _render(title, vendor.business_name, body, **_TEAL))


def send_lab_request(link) -> bool:
    owner = link.vendor.owner
    if not owner:
        return False
    lab = link.organization.name if link.organization else 'A laboratory'
    body = (f'<p>Hi <strong>{escape(owner.full_name)}</strong>,</p>'
            f'<p><strong>{escape(lab)}</strong> wants to add <strong>{escape(link.vendor.business_name)}</strong> '
            'as a supplier on LABCORE. Once you accept, they can send you purchase orders and you can '
            'post delivery updates and invoices.</p>')
    if link.message:
        body += f'<div class="note-box"><strong>Their message:</strong> {escape(link.message)}</div>'
    body += _button(_url('vendor.requests'), 'Review request')
    return _send(f'{lab} wants to add you as a supplier — LABCORE', [owner.email],
                 _render('New lab request', lab, body, **_TEAL))


def send_link_response(link, accepted: bool) -> bool:
    """Tell the requesting lab user (and lab admins) that the vendor answered."""
    from app.models import Membership, Profile
    recipients = set()
    if link.requester and link.requester.email:
        recipients.add(link.requester.email)
    admins = (Profile.query.join(Membership, Membership.user_id == Profile.id)
              .filter(Membership.organization_id == link.organization_id,
                      Membership.role.in_(('admin', 'super_admin'))).all())
    recipients.update(p.email for p in admins if p.email)
    if not recipients:
        return False
    name = link.vendor.business_name
    if accepted:
        title = f'{name} accepted your request'
        text = f'{escape(name)} is now linked to your lab. You can choose them when you create a purchase order.'
        cta = _button(_url('purchasing.vendors'), 'Open vendors')
    else:
        title = f'{name} declined your request'
        text = f'{escape(name)} declined the request to join your lab.'
        if link.decline_reason:
            text += f'</p><div class="note-box"><strong>Reason:</strong> {escape(link.decline_reason)}</div><p>'
        cta = ''
    body = f'<p>{text}</p>{cta}'
    return _send(f'{title} — LABCORE', sorted(recipients), _render(title, 'Vendor marketplace', body, **_TEAL))


def send_billing_notice(vendor, kind: str, **info) -> bool:
    owner = vendor.owner
    if not owner:
        return False
    texts = {
        'activated': ('Subscription active', 'Thanks! Your supplier subscription is active and your business is '
                      'listed in the LABCORE marketplace.'),
        'charged': ('Payment received', f"We received ₹{info.get('amount', '100.00')} for your supplier "
                    'subscription. Your invoice is in Billing history.'),
        'renewal': ('Renewal coming up', f"Your supplier subscription renews on {info.get('date', '')}; "
                    '₹100 will be charged to your saved payment method.'),
        'failed': ('Payment failed', 'We could not charge your payment method. Razorpay will retry '
                   'automatically; you can also update your payment method now.'),
        'halted': ('Subscription on hold', 'Payments failed repeatedly, so your subscription is on hold. '
                   'Update your payment method to stay listed.'),
        'lapsed': ('Your marketplace listing is hidden', 'Your subscription is no longer paid, so labs can no '
                   'longer find you in the marketplace. Labs you already work with are not affected. '
                   'Renew to be listed again.'),
        'cancelled': ('Subscription cancelled', 'Your subscription is cancelled. You stay listed until the end of '
                      'the paid period.'),
    }
    title, text = texts[kind]
    body = (f'<p>Hi <strong>{escape(owner.full_name)}</strong>,</p><p>{escape(text)}</p>'
            + _button(_url('vendor.subscription'), 'Manage subscription'))
    return _send(f'{title} — LABCORE', [owner.email], _render(title, vendor.business_name, body, **_TEAL))
