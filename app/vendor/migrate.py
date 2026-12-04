"""One-off move from invitation-portal suppliers (lab profiles) to vendor accounts.

Idempotent: a supplier already linked to a vendor, or a profile already
migrated (vendor_users.legacy_profile_id), is skipped. Runs in one transaction;
emails are sent only after the commit.
"""
from __future__ import annotations

import secrets
import uuid
from datetime import timedelta

from flask import current_app

from app.extensions import db
from app.models import (LabVendorLink, Membership, Profile, Supplier, SupplierDeliveryUpdate, SupplierInvitation,
                        SupplierInvoice, VendorAccount, VendorEvent, VendorUser)
from app.vendor import services
from app.vendor import validation as v

DEADLINE = timedelta(days=30)


def _identity_from_gst(raw: str | None):
    number = v.normalise(raw or '')
    if number and not v.gstin_error(number):
        return 'gstin', number
    return None, None


def migrate_portal_accounts(dry_run: bool = False) -> dict:
    now = services.utcnow()
    stats = {'vendors': 0, 'links': 0, 'merged': 0, 'skipped': 0, 'profiles_removed': 0,
             'profiles_disabled': 0, 'invitations_discarded': 0}
    welcome, lab_notices = [], {}

    suppliers = Supplier.query.filter(Supplier.portal_user_id.isnot(None)).order_by(Supplier.created_at).all()
    by_profile = {}
    for sup in suppliers:
        by_profile.setdefault(sup.portal_user_id, []).append(sup)

    for profile_id, rows in by_profile.items():
        profile = db.session.get(Profile, profile_id)
        if profile is None:
            stats['skipped'] += len(rows)
            continue
        user = VendorUser.query.filter_by(legacy_profile_id=profile.id).first()
        if user is None:
            user = VendorUser.query.filter(db.func.lower(VendorUser.email) == profile.email.lower()).first()
        if user is not None:
            vendor = user.vendor
        else:
            first = rows[0]
            id_type, number = _identity_from_gst(first.gst_no)
            if id_type and services.id_taken(id_type, number):
                id_type = number = None              # the business already registered itself
            vendor = VendorAccount(
                id=uuid.uuid4(), business_name=first.name, slug=services.unique_slug(first.name),
                contact_person=first.contact_person or profile.full_name or first.name,
                email=(first.email or profile.email).lower(), phone=v.normalise_mobile(first.phone) or first.phone or '',
                address_line=first.address, id_type=id_type, id_number=number,
                gstin=number if id_type == 'gstin' else None, pan=v.pan_from(id_type, number) if id_type else None,
                state_code=number[:2] if number else None, status='pending', legacy=True, listed=False,
                verification_due_at=now + DEADLINE)
            vendor.add_flag('legacy')
            db.session.add(vendor)
            db.session.flush()
            user = VendorUser(id=uuid.uuid4(), vendor_id=vendor.id, email=profile.email.lower(),
                              full_name=profile.full_name or first.contact_person or profile.email,
                              password_hash=profile.password_hash or '!', is_owner=True,
                              email_verified_at=profile.verified_at or now, legacy_profile_id=profile.id)
            db.session.add(user)
            db.session.add(VendorEvent(vendor_id=vendor.id, actor_kind='system', action='migrated',
                                       new_status='pending', reason='Moved from the invitation portal.'))
            stats['vendors'] += 1
            welcome.append(vendor.id)
        if len(rows) > 1:
            stats['merged'] += len(rows) - 1

        for sup in rows:
            if sup.vendor_id is None:
                clash = Supplier.query.filter(Supplier.organization_id == sup.organization_id,
                                              Supplier.vendor_id == vendor.id).first()
                if clash is None:
                    sup.vendor_id = vendor.id
            if not LabVendorLink.query.filter_by(organization_id=sup.organization_id, vendor_id=vendor.id,
                                                 status='accepted').first():
                db.session.add(LabVendorLink(organization_id=sup.organization_id, vendor_id=vendor.id,
                                             supplier_id=sup.id, status='accepted', requested_at=now,
                                             responded_at=now, responded_by=user.id, expires_at=now,
                                             message='Migrated from the invitation portal.'))
                stats['links'] += 1
            SupplierDeliveryUpdate.query.filter(SupplierDeliveryUpdate.updated_by == profile.id,
                                                SupplierDeliveryUpdate.vendor_user_id.is_(None)) \
                .update({'vendor_user_id': user.id}, synchronize_session=False)
            SupplierInvoice.query.filter(SupplierInvoice.uploaded_by == profile.id,
                                         SupplierInvoice.vendor_user_id.is_(None)) \
                .update({'vendor_user_id': user.id}, synchronize_session=False)
            sup.portal_user_id = None
        db.session.flush()

        # The lab profile can no longer be used to sign in to the lab app.
        has_membership = Membership.query.filter_by(user_id=profile.id).first() is not None
        if has_membership:
            continue                                  # a real lab user too: leave it alone
        profile.is_verified = False
        profile.password_hash = 'disabled:' + secrets.token_hex(24)
        stats['profiles_disabled'] += 1

    for inv in SupplierInvitation.query.filter(SupplierInvitation.accepted_at.is_(None)).all():
        sup = db.session.get(Supplier, inv.supplier_id)
        if sup is not None:
            lab_notices.setdefault(sup.organization_id, []).append(sup.name)
        db.session.delete(inv)
        stats['invitations_discarded'] += 1

    if dry_run:
        db.session.rollback()
        return stats
    db.session.commit()

    for vendor_id in welcome:
        try:
            _send_welcome(db.session.get(VendorAccount, vendor_id))
        except Exception:
            current_app.logger.exception('Migration welcome email failed for %s', vendor_id)
    for org_id, names in lab_notices.items():
        try:
            _send_lab_notice(org_id, names)
        except Exception:
            current_app.logger.exception('Migration lab notice failed for %s', org_id)
    return stats


def _send_welcome(vendor):
    from markupsafe import escape
    from app.vendor.mail import _TEAL, _button, _render, _send, _url
    owner = vendor.owner
    due = vendor.verification_due_at.strftime('%d %b %Y')
    body = (f'<p>Hi <strong>{escape(owner.full_name)}</strong>,</p>'
            '<p>The LABCORE supplier portal has moved. Sign in at the new supplier address with the same '
            'email and password you used before.</p>' + _button(_url('vendor.login'), 'Sign in to the supplier portal')
            + f'<p>Please add your business ID (GSTIN, PAN or Udyam) and a supporting document by '
              f'<strong>{due}</strong> so we can verify your account. The labs you already work with stay '
              'linked; the ₹100/month subscription is only needed to be listed in the marketplace and '
              'accept new labs.</p>')
    return _send('Your LABCORE supplier portal has moved', [owner.email],
                 _render('Supplier portal has moved', vendor.business_name, body, **_TEAL))


def _send_lab_notice(org_id, names):
    from markupsafe import escape
    from app.vendor.mail import _render, _send, _url
    admins = (Profile.query.join(Membership, Membership.user_id == Profile.id)
              .filter(Membership.organization_id == org_id, Membership.role.in_(('admin', 'super_admin'))).all())
    emails = sorted({p.email for p in admins if p.email})
    if not emails:
        return False
    listed = ''.join(f'<li>{escape(n)}</li>' for n in sorted(set(names)))
    body = ('<p>Supplier portal invitations have been replaced by the vendor marketplace. These invitations '
            f'were not accepted and have been closed:</p><ul>{listed}</ul>'
            f'<p>Ask each supplier to register at <a href="{escape(_url("vendor.landing"))}">the supplier portal</a>, '
            'then send them a request from Purchasing → Vendors → Marketplace.</p>')
    return _send('Supplier invitations have been replaced — LABCORE', emails,
                 _render('Supplier invitations replaced', 'Vendor marketplace', body))

