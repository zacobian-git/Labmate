"""Vendor marketplace rules: entitlement, listing, lab links, data scope, ratings.

Everything that decides who can see or do what lives here, so routes stay thin
and the rules are tested in one place.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from flask import current_app
from sqlalchemy import func, or_

from app.extensions import db
from app.models import (LabVendorLink, Organization, PurchaseRecord, Supplier, VendorAccount,
                        VendorCategory, VendorRating, VendorSubscription)

REQUEST_TTL = timedelta(days=14)
DECLINE_COOLDOWN = timedelta(days=30)
LIVE_STATES = ('active', 'pending', 'halted')


class LinkError(Exception):
    """A link action that cannot be done; carries an HTTP status and a message for people."""

    def __init__(self, status: int, message: str, code: str | None = None):
        super().__init__(message)
        self.status, self.message, self.code = status, message, code

    def as_json(self):
        body = {'error': self.message}
        if self.code:
            body['code'] = self.code
        return body


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def aware(dt):
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def grace_days() -> int:
    try:
        return max(0, int(current_app.config.get('VENDOR_GRACE_DAYS', 3)))
    except (TypeError, ValueError):
        return 3


# ── Subscription entitlement ──────────────────────────────────────────────────

@dataclass
class Entitlement:
    state: str                     # active | grace | lapsed | none
    paid_through: date | None = None
    grace_until: date | None = None
    subscription: VendorSubscription | None = None

    @property
    def entitled(self) -> bool:
        return self.state in ('active', 'grace')


def entitlement(vendor: VendorAccount, today: date | None = None) -> Entitlement:
    """Paid access comes from paid_through (a verified charge), never from a status string."""
    today = today or date.today()
    subs = VendorSubscription.query.filter(VendorSubscription.vendor_id == vendor.id,
                                           VendorSubscription.paid_through.isnot(None)) \
        .order_by(VendorSubscription.paid_through.desc()).all()
    live = VendorSubscription.query.filter(VendorSubscription.vendor_id == vendor.id,
                                           VendorSubscription.status.in_(LIVE_STATES)).first()
    if not subs:
        return Entitlement('none', subscription=live)
    best = subs[0]
    grace_until = best.paid_through + timedelta(days=grace_days())
    if today <= best.paid_through:
        return Entitlement('active', best.paid_through, grace_until, live or best)
    if today <= grace_until:
        return Entitlement('grace', best.paid_through, grace_until, live or best)
    return Entitlement('lapsed', best.paid_through, grace_until, live or best)


def _entitled_vendor_ids(today: date | None = None):
    cutoff = (today or date.today()) - timedelta(days=grace_days())
    return (db.session.query(VendorSubscription.vendor_id)
            .filter(VendorSubscription.paid_through >= cutoff))


def is_listed(vendor: VendorAccount, today: date | None = None) -> bool:
    return (vendor.status == 'verified' and vendor.listed and vendor.deleted_at is None
            and entitlement(vendor, today).entitled)


def can_accept_requests(vendor: VendorAccount) -> tuple[bool, str | None]:
    if vendor.status != 'verified':
        return False, 'Your account must be verified before you can accept labs.'
    if not entitlement(vendor).entitled:
        return False, 'Renew your subscription to accept new labs.'
    return True, None


# ── Marketplace ───────────────────────────────────────────────────────────────

def listed_vendors(today: date | None = None):
    """Verified, listed, not deleted, and paid (or within grace)."""
    return VendorAccount.query.filter(
        VendorAccount.status == 'verified', VendorAccount.listed.is_(True),
        VendorAccount.deleted_at.is_(None),
        VendorAccount.id.in_(_entitled_vendor_ids(today)))


def search_marketplace(q: str = '', categories=(), state: str = '', city: str = '', min_rating=None,
                       sort: str = 'relevance', page: int = 1, per_page: int = 24):
    query = listed_vendors()
    if q:
        like = f'%{q.strip()[:80]}%'
        cat_match = VendorAccount.categories.any(VendorCategory.name.ilike(like))
        query = query.filter(or_(VendorAccount.business_name.ilike(like),
                                 VendorAccount.description.ilike(like), cat_match))
    if categories:
        query = query.filter(VendorAccount.categories.any(VendorCategory.slug.in_(list(categories))))
    if state:
        query = query.filter(VendorAccount.state_code == state)
    if city:
        query = query.filter(VendorAccount.city.ilike(f'%{city.strip()[:60]}%'))
    if min_rating:
        query = query.filter(VendorAccount.rating_avg >= min_rating)
    order = {
        'rating': (VendorAccount.rating_avg.desc().nullslast(), VendorAccount.rating_count.desc()),
        'newest': (VendorAccount.verified_at.desc(),),
        'name': (func.lower(VendorAccount.business_name),),
    }.get(sort, (VendorAccount.rating_count.desc(), func.lower(VendorAccount.business_name)))
    total = query.count()
    rows = query.order_by(*order, VendorAccount.id).offset((page - 1) * per_page).limit(per_page).all()
    return rows, total


def mask_id(value: str | None, keep_start: int = 2, keep_end: int = 4) -> str:
    if not value:
        return ''
    if len(value) <= keep_start + keep_end:
        return value
    return value[:keep_start] + '•' * (len(value) - keep_start - keep_end) + value[-keep_end:]


def public_profile(vendor: VendorAccount, link: LabVendorLink | None = None, cooldown_until=None) -> dict:
    """The only vendor fields a lab may see. Add fields here deliberately; nothing else leaves."""
    from app.vendor.validation import GST_STATES
    return {
        'slug': vendor.slug,
        'name': vendor.business_name,
        'city': vendor.city or '',
        'state': GST_STATES.get(vendor.state_code or '', ''),
        'description': vendor.description or '',
        'website': vendor.website or '',
        'categories': [c.name for c in vendor.categories],
        'service_states': [GST_STATES.get(s, s) for s in (vendor.service_states or '').split(',') if s],
        'gstin_masked': mask_id(vendor.gstin) if vendor.gstin else '',
        'rating': float(vendor.rating_avg) if vendor.rating_avg is not None else None,
        'rating_count': vendor.rating_count or 0,
        'verified': vendor.status == 'verified',
        'member_since': vendor.verified_at.strftime('%b %Y') if vendor.verified_at else '',
        'logo_url': vendor.logo_url,
        'link': link_state(link, cooldown_until),
    }


def link_state(link: LabVendorLink | None, cooldown_until=None) -> dict:
    if cooldown_until:
        return {'status': 'cooldown', 'until': cooldown_until.date().isoformat()}
    if link is None:
        return {'status': 'none'}
    out = {'status': link.status, 'link_id': str(link.id)}
    if link.status == 'requested':
        out['expires_at'] = aware(link.expires_at).date().isoformat()
    return out


def lab_link_map(org_id, vendor_ids) -> dict:
    """vendor_id → this lab's open link (requested/accepted), for marketplace cards."""
    if not vendor_ids:
        return {}
    rows = LabVendorLink.query.filter(LabVendorLink.organization_id == org_id,
                                      LabVendorLink.vendor_id.in_(list(vendor_ids)),
                                      LabVendorLink.status.in_(('requested', 'accepted'))).all()
    return {r.vendor_id: r for r in rows}


def cooldown_until(org_id, vendor_id):
    last = (LabVendorLink.query.filter_by(organization_id=org_id, vendor_id=vendor_id, status='declined')
            .order_by(LabVendorLink.responded_at.desc()).first())
    if last and last.responded_at:
        until = aware(last.responded_at) + DECLINE_COOLDOWN
        if until > utcnow():
            return until
    return None


def cooldown_map(org_id, vendor_ids) -> dict:
    out = {}
    for vid in vendor_ids:
        until = cooldown_until(org_id, vid)
        if until:
            out[vid] = until
    return out


# ── Lab ↔ vendor links ────────────────────────────────────────────────────────

def matching_suppliers(org_id, vendor: VendorAccount):
    """The lab's unlinked suppliers, best guesses for this vendor first."""
    rows = Supplier.for_org(org_id).filter(Supplier.vendor_id.is_(None)).order_by(Supplier.name).all()
    gstin = (vendor.gstin or '').upper()
    domain = (vendor.email or '').split('@')[-1].lower()
    name = (vendor.business_name or '').strip().lower()

    def score(s):
        if gstin and (s.gst_no or '').replace(' ', '').upper() == gstin:
            return 0
        if domain and (s.email or '').lower().endswith('@' + domain):
            return 1
        if name and (s.name or '').strip().lower() == name:
            return 2
        return 3
    return sorted(rows, key=score), {s.id: score(s) < 3 for s in rows}


def request_link(org: Organization, vendor: VendorAccount, profile, message: str | None = None,
                 link_supplier_id=None) -> LabVendorLink:
    if not is_listed(vendor):
        raise LinkError(404, 'This vendor is not available in the marketplace.')
    if LabVendorLink.query.filter_by(organization_id=org.id, vendor_id=vendor.id, status='requested').first():
        raise LinkError(409, 'You already have a pending request to this vendor.')
    if LabVendorLink.query.filter_by(organization_id=org.id, vendor_id=vendor.id, status='accepted').first():
        raise LinkError(409, 'This vendor is already linked to your lab.')
    until = cooldown_until(org.id, vendor.id)
    if until:
        raise LinkError(429, f'You can request this vendor again on {until.strftime("%d %b %Y")}.', 'cooldown')
    link_supplier = None
    if link_supplier_id:
        try:
            link_supplier = Supplier.for_org(org.id).filter_by(id=uuid.UUID(str(link_supplier_id))).first()
        except (ValueError, TypeError):
            link_supplier = None
        if link_supplier is None or link_supplier.vendor_id is not None:
            raise LinkError(400, 'Choose one of your unlinked supplier records, or create a new one.')
    link = LabVendorLink(organization_id=org.id, vendor_id=vendor.id, status='requested',
                         message=(message or '').strip()[:1000] or None,
                         requested_by=profile.id, link_supplier_id=link_supplier.id if link_supplier else None,
                         requested_at=utcnow(), expires_at=utcnow() + REQUEST_TTL)
    db.session.add(link)
    return link


def withdraw_link(link: LabVendorLink, org_id) -> None:
    if link.organization_id != org_id:
        raise LinkError(404, 'Request not found.')
    if link.status != 'requested':
        raise LinkError(409, 'This request has already been answered.')
    link.status = 'withdrawn'
    link.responded_at = utcnow()


def _open_request_for_vendor(link_id, vendor: VendorAccount) -> LabVendorLink:
    try:
        link = db.session.get(LabVendorLink, uuid.UUID(str(link_id)))
    except (ValueError, TypeError):
        link = None
    if link is None or link.vendor_id != vendor.id:
        raise LinkError(404, 'Request not found.')
    if link.status == 'withdrawn':
        raise LinkError(409, 'This request was withdrawn by the lab.')
    if link.status != 'requested':
        raise LinkError(409, 'This request has already been answered.')
    if aware(link.expires_at) < utcnow():
        link.status = 'expired'
        raise LinkError(409, 'This request has expired. The lab can send a new one.')
    return link


def supplier_fields_from_vendor(vendor: VendorAccount) -> dict:
    from app.vendor.validation import GST_STATES
    place = ', '.join(p for p in (vendor.city, GST_STATES.get(vendor.state_code or ''), vendor.pincode) if p)
    address = '\n'.join(p for p in (vendor.address_line, place) if p)
    return {'name': vendor.business_name, 'contact_person': vendor.contact_person, 'email': vendor.email,
            'phone': vendor.phone, 'address': address or None, 'gst_no': vendor.gstin}


def sync_linked_suppliers(vendor: VendorAccount) -> int:
    """Copy the vendor's identity fields onto every lab supplier record linked to it."""
    fields = supplier_fields_from_vendor(vendor)
    rows = Supplier.query.filter(Supplier.vendor_id == vendor.id).all()
    for s in rows:
        for key, value in fields.items():
            setattr(s, key, value)
    return len(rows)


def accept_link(link_id, vendor: VendorAccount, vendor_user) -> LabVendorLink:
    link = _open_request_for_vendor(link_id, vendor)
    ok, why = can_accept_requests(vendor)
    if not ok:
        raise LinkError(403, why, 'subscription_inactive' if vendor.status == 'verified' else 'not_verified')
    org_id = link.organization_id
    supplier = link.link_supplier if (link.link_supplier and link.link_supplier.vendor_id is None) else None
    if supplier is None:
        supplier = Supplier.for_org(org_id).filter_by(vendor_id=vendor.id).first()
    if supplier is None:
        candidates, likely = matching_suppliers(org_id, vendor)
        supplier = next((s for s in candidates if likely.get(s.id)
                         and ((s.gst_no or '').replace(' ', '').upper() == (vendor.gstin or '#')
                              or (s.name or '').strip().lower() == vendor.business_name.strip().lower())), None)
    if supplier is None:
        supplier = Supplier(organization_id=org_id, name=vendor.business_name)
        db.session.add(supplier)
    for key, value in supplier_fields_from_vendor(vendor).items():
        setattr(supplier, key, value)
    supplier.vendor_id = vendor.id
    supplier.is_active = True
    supplier.disabled_at = supplier.disabled_by = None
    db.session.flush()
    link.supplier_id = supplier.id
    link.status = 'accepted'
    link.responded_by = vendor_user.id
    link.responded_at = utcnow()
    return link


def decline_link(link_id, vendor: VendorAccount, vendor_user, reason: str | None = None) -> LabVendorLink:
    link = _open_request_for_vendor(link_id, vendor)
    link.status = 'declined'
    link.decline_reason = (reason or '').strip()[:500] or None
    link.responded_by = vendor_user.id
    link.responded_at = utcnow()
    return link


def remove_link(supplier: Supplier, profile) -> LabVendorLink | None:
    """Lab ends the relationship: vendor loses access now; the lab keeps a disabled manual record."""
    link = LabVendorLink.query.filter_by(organization_id=supplier.organization_id, supplier_id=supplier.id,
                                         status='accepted').first()
    if link:
        link.status = 'removed'
        link.removed_by = profile.id
        link.removed_at = utcnow()
    supplier.vendor_id = None
    supplier.is_active = False
    supplier.disabled_at = utcnow()
    supplier.disabled_by = profile.id
    return link


def close_vendor_relationships(vendor: VendorAccount, reason: str) -> None:
    """Suspension or deletion: pending requests are declined; on deletion, accepted links end."""
    for link in LabVendorLink.query.filter_by(vendor_id=vendor.id, status='requested').all():
        link.status = 'declined'
        link.decline_reason = reason
        link.responded_at = utcnow()
    if vendor.deleted_at:
        for link in LabVendorLink.query.filter_by(vendor_id=vendor.id, status='accepted').all():
            link.status = 'removed'
            link.removed_at = utcnow()
        for s in Supplier.query.filter_by(vendor_id=vendor.id).all():
            s.vendor_id = None


def expire_stale_requests(now: datetime | None = None) -> int:
    now = now or utcnow()
    rows = LabVendorLink.query.filter(LabVendorLink.status == 'requested',
                                      LabVendorLink.expires_at < now).all()
    for link in rows:
        link.status = 'expired'
    return len(rows)


def supplier_link_map(org_id) -> dict:
    """supplier_id → accepted link, for the lab's vendor list badges."""
    rows = LabVendorLink.query.filter_by(organization_id=org_id, status='accepted').all()
    return {r.supplier_id: r for r in rows if r.supplier_id}


# ── Vendor data scope ─────────────────────────────────────────────────────────

def scoped_supplier_ids(vendor_id):
    """Supplier records (one per lab) this vendor may act on: accepted links only."""
    return (db.session.query(LabVendorLink.supplier_id)
            .filter(LabVendorLink.vendor_id == vendor_id, LabVendorLink.status == 'accepted',
                    LabVendorLink.supplier_id.isnot(None)))


def vendor_orders(vendor_id):
    """POs a vendor may see: sent (never drafts) to a supplier record it is linked through."""
    return PurchaseRecord.query.filter(PurchaseRecord.supplier_id.in_(scoped_supplier_ids(vendor_id)),
                                       PurchaseRecord.status != 'draft')


def vendor_order(vendor_id, po_id):
    try:
        pid = uuid.UUID(str(po_id))
    except (ValueError, TypeError):
        return None
    return vendor_orders(vendor_id).filter(PurchaseRecord.id == pid).first()


def linked_labs(vendor_id):
    return (LabVendorLink.query.filter_by(vendor_id=vendor_id, status='accepted')
            .order_by(LabVendorLink.responded_at.desc()).all())


# ── Ratings ───────────────────────────────────────────────────────────────────

def can_rate(org_id, supplier: Supplier) -> bool:
    return bool(supplier.vendor_id) and PurchaseRecord.for_org(org_id).filter_by(
        supplier_id=supplier.id, status='received').first() is not None


def rate_vendor(org_id, supplier: Supplier, profile, score: int, comment: str | None = None) -> VendorRating:
    if not can_rate(org_id, supplier):
        raise LinkError(403, 'You can rate a vendor after receiving an order from them.')
    if score not in (1, 2, 3, 4, 5):
        raise LinkError(400, 'Choose a rating from 1 to 5.')
    rating = VendorRating.query.filter_by(vendor_id=supplier.vendor_id, organization_id=org_id).first()
    if rating is None:
        rating = VendorRating(vendor_id=supplier.vendor_id, organization_id=org_id)
        db.session.add(rating)
    rating.score, rating.comment, rating.rated_by = score, (comment or '').strip()[:500] or None, profile.id
    db.session.flush()
    refresh_rating(supplier.vendor_id)
    return rating


def refresh_rating(vendor_id) -> None:
    avg, count = db.session.query(func.avg(VendorRating.score), func.count(VendorRating.id)) \
        .filter(VendorRating.vendor_id == vendor_id).one()
    vendor = db.session.get(VendorAccount, vendor_id)
    vendor.rating_count = count or 0
    vendor.rating_avg = round(float(avg), 2) if avg is not None else None


# ── Registration helpers ──────────────────────────────────────────────────────

def unique_slug(name: str) -> str:
    from app.vendor.validation import slugify
    base = slugify(name)
    slug, n = base, 2
    while VendorAccount.query.filter_by(slug=slug).first():
        slug = f'{base}-{n}'
        n += 1
    return slug


def id_taken(id_type: str, id_number: str, exclude_id=None) -> bool:
    q = VendorAccount.query.filter(VendorAccount.id_type == id_type, VendorAccount.id_number == id_number,
                                   VendorAccount.status != 'rejected', VendorAccount.deleted_at.is_(None))
    if exclude_id:
        q = q.filter(VendorAccount.id != exclude_id)
    return db.session.query(q.exists()).scalar()


def pan_reused(pan: str | None, exclude_id=None) -> bool:
    if not pan:
        return False
    q = VendorAccount.query.filter(VendorAccount.pan == pan, VendorAccount.deleted_at.is_(None))
    if exclude_id:
        q = q.filter(VendorAccount.id != exclude_id)
    return db.session.query(q.exists()).scalar()


# ── Dashboard ─────────────────────────────────────────────────────────────────

PIPELINE = (('awaiting', 'Awaiting your first update', 'fa-hourglass-start'),
            ('processing', 'Processing', 'fa-gears'),
            ('partial', 'Partly shipped or delivered', 'fa-boxes-packing'),
            ('shipped', 'Shipped', 'fa-truck-fast'),
            ('delayed', 'Delayed', 'fa-clock'),
            ('delivered', 'Delivered, waiting for the lab to receive', 'fa-box-open'))


def _month_start(d: date, back: int = 0) -> date:
    y, m = d.year, d.month - back
    while m <= 0:
        y, m = y - 1, m + 12
    return date(y, m, 1)


def _nice_ceiling(value: float) -> float:
    """Smallest 1/2/2.5/5 × 10^n at or above value (chart axis top)."""
    if value <= 0:
        return 0
    scale = 1.0
    while scale * 10 <= value:
        scale *= 10
    for step in (1, 2, 2.5, 5, 10):
        if step * scale >= value:
            return step * scale
    return 10 * scale


def dashboard_overview(vendor: VendorAccount, open_orders: list, today: date | None = None) -> dict:
    """Figures for the supplier dashboard. ``open_orders`` are the vendor's unclosed POs."""
    from app.models import SupplierInvoice
    today = today or date.today()

    # Delivery pipeline of open orders.
    pipeline = {key: 0 for key, _, _ in PIPELINE}
    for po in open_orders:
        ds = po.delivery_summary
        pipeline['awaiting' if ds is None else (ds.status if ds.status in pipeline else 'processing')] += 1

    # Order value per month (last 6 months), from sent, non-cancelled orders.
    months = [_month_start(today, back) for back in range(5, -1, -1)]
    series = {m: {'month': m, 'value': 0.0, 'count': 0} for m in months}
    rows = (db.session.query(PurchaseRecord.created_at, PurchaseRecord.total, PurchaseRecord.total_amount)
            .filter(PurchaseRecord.supplier_id.in_(scoped_supplier_ids(vendor.id)),
                    PurchaseRecord.status.notin_(('draft', 'cancelled'))).all())
    lifetime_value, lifetime_count = 0.0, 0
    for created_at, total, total_amount in rows:
        value = float(total or total_amount or 0)
        lifetime_value += value
        lifetime_count += 1
        if created_at is None:
            continue
        key = date(created_at.year, created_at.month, 1)
        if key in series:
            series[key]['value'] += value
            series[key]['count'] += 1
    monthly = [series[m] for m in months]

    # Invoices sent to labs.
    invoices = (SupplierInvoice.query.filter(SupplierInvoice.supplier_id.in_(scoped_supplier_ids(vendor.id)))
                .with_entities(SupplierInvoice.status, func.count(), func.coalesce(func.sum(SupplierInvoice.amount), 0))
                .group_by(SupplierInvoice.status).all())
    inv = {status: (count, float(amount or 0)) for status, count, amount in invoices}
    awaiting = inv.get('submitted', (0, 0.0))

    # Profile completeness: what labs see in the marketplace.
    checklist = [('Logo', bool(vendor.logo_path)),
                 ('About your business', bool((vendor.description or '').strip())),
                 ('Website', bool((vendor.website or '').strip())),
                 ('Categories you supply', bool(vendor.categories)),
                 ('Shown in the marketplace', bool(vendor.listed))]
    done = sum(1 for _, ok in checklist if ok)

    return {
        'pipeline': [(key, label, icon, pipeline[key]) for key, label, icon in PIPELINE],
        'monthly': monthly,
        'chart_top': _nice_ceiling(max((m['value'] for m in monthly), default=0)),
        'this_month': monthly[-1],
        'last_month': monthly[-2],
        'lifetime_value': lifetime_value,
        'lifetime_count': lifetime_count,
        'invoices_awaiting': awaiting[0],
        'invoices_awaiting_amount': awaiting[1],
        'invoices_rejected': inv.get('rejected', (0, 0.0))[0],
        'checklist': checklist,
        'profile_pct': round(done * 100 / len(checklist)),
        'listed': is_listed(vendor, today),
        'rating_avg': float(vendor.rating_avg) if vendor.rating_avg is not None else None,
        'rating_count': vendor.rating_count or 0,
    }
