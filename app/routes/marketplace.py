"""Purchasing → Vendors → Marketplace: find verified suppliers, request, disable, unlink, rate.

Routes live on the purchasing blueprint (``/purchasing/...``) and use the lab session.
Labs only ever see services.public_profile() fields of a vendor.
"""
from __future__ import annotations

import uuid

from flask import abort, current_app, flash, g, jsonify, redirect, render_template, request, url_for
from sqlalchemy.exc import IntegrityError

from app.auth import current_user, login_required
from app.billing.features import feature_required
from app.decorators import permission_required
from app.extensions import db
from app.models import LabVendorLink, Supplier, VendorAccount, VendorCategory, VendorRating
from app.rbac import P
from app.routes.purchasing import purchasing_bp
from app.vendor import services, throttle
from app.vendor.validation import GST_STATES, STATE_CHOICES

PER_PAGE = 24


def _oid():
    return g.org.id


def _wants_json() -> bool:
    return (request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
            or request.accept_mimetypes.best == 'application/json')


def _done(message, ok=True, status=200, target=None, **extra):
    if _wants_json():
        body = {'message': message, **extra} if ok else {'error': message, **extra}
        return jsonify(body), status
    flash(message, 'success' if ok else 'danger')
    return redirect(target or request.referrer or url_for('purchasing.vendors'))


def _listed_vendor_or_404(slug) -> VendorAccount:
    vendor = services.listed_vendors().filter(VendorAccount.slug == slug).first()
    if vendor is None:
        abort(404)
    return vendor


def _search_args():
    try:
        page = max(1, int(request.args.get('page', 1)))
    except ValueError:
        page = 1
    try:
        min_rating = float(request.args.get('min_rating') or 0) or None
    except ValueError:
        min_rating = None
    cats = [c for c in request.args.getlist('category') if c]
    state = request.args.get('state', '')
    return dict(q=(request.args.get('q') or '').strip()[:80], categories=cats,
                state=state if state in GST_STATES else '', city=(request.args.get('city') or '').strip()[:60],
                min_rating=min_rating, sort=request.args.get('sort', 'relevance'), page=page, per_page=PER_PAGE)


def _cards(rows):
    ids = [v.id for v in rows]
    links = services.lab_link_map(_oid(), ids)
    cooldowns = services.cooldown_map(_oid(), ids)
    return [services.public_profile(v, links.get(v.id), cooldowns.get(v.id)) for v in rows]


@purchasing_bp.route('/marketplace')
@login_required
@permission_required(P.VENDOR_MARKETPLACE)
@feature_required('marketplace')
def marketplace():
    args = _search_args()
    rows, total = services.search_marketplace(**args)
    open_requests = (LabVendorLink.query.filter_by(organization_id=_oid(), status='requested')
                     .order_by(LabVendorLink.requested_at.desc()).all())
    return render_template('purchasing/marketplace.html', results=_cards(rows), total=total, args=args,
                           pages=max(1, -(-total // PER_PAGE)),
                           categories=VendorCategory.query.order_by(VendorCategory.name).all(),
                           states=STATE_CHOICES, open_requests=open_requests)


@purchasing_bp.route('/marketplace/search')
@login_required
@permission_required(P.VENDOR_MARKETPLACE)
@feature_required('marketplace')
def marketplace_search():
    args = _search_args()
    rows, total = services.search_marketplace(**args)
    pages = max(1, -(-total // PER_PAGE))
    return jsonify(results=_cards(rows), total=total, page=args['page'], pages=pages,
                   next_page=args['page'] + 1 if args['page'] < pages else None)


@purchasing_bp.route('/marketplace/<slug>')
@login_required
@permission_required(P.VENDOR_MARKETPLACE)
@feature_required('marketplace')
def marketplace_profile(slug):
    vendor = _listed_vendor_or_404(slug)
    link = services.lab_link_map(_oid(), [vendor.id]).get(vendor.id)
    profile = services.public_profile(vendor, link, services.cooldown_until(_oid(), vendor.id))
    candidates, likely = services.matching_suppliers(_oid(), vendor)
    template = 'purchasing/_marketplace_profile.html'
    if request.args.get('full') == '1':
        template = 'purchasing/marketplace_profile.html'
    return render_template(template, p=profile, candidates=candidates, likely=likely)


@purchasing_bp.route('/marketplace/<slug>/request', methods=['POST'])
@login_required
@permission_required(P.VENDOR_REQUEST)
@feature_required('marketplace')
def marketplace_request(slug):
    vendor = services.listed_vendors().filter(VendorAccount.slug == slug).first()
    if vendor is None:
        return _done('This vendor is not available in the marketplace.', False, 404)
    if not throttle.allow('lab_request', str(_oid())):
        return _done('Your lab has sent many requests today. Try again tomorrow.', False, 429)
    data = request.get_json(silent=True) if request.is_json else request.form
    data = data or {}
    try:
        link = services.request_link(g.org, vendor, current_user, data.get('message'),
                                     data.get('link_supplier_id') or None)
        db.session.commit()
    except services.LinkError as exc:
        db.session.rollback()
        return _done(exc.message, False, exc.status, **({'code': exc.code} if exc.code else {}))
    except IntegrityError:
        db.session.rollback()
        return _done('You already have a pending request to this vendor.', False, 409)
    try:
        from app.vendor.mail import send_lab_request
        send_lab_request(link)
    except Exception:
        current_app.logger.exception('Lab request email failed')
    expires = services.aware(link.expires_at).date().isoformat()
    if _wants_json():
        return jsonify(status='requested', link_id=str(link.id), expires_at=expires), 201
    flash(f'Request sent to {vendor.business_name}. They have 14 days to reply.', 'success')
    return redirect(url_for('purchasing.marketplace'))


@purchasing_bp.route('/vendor-links/<link_id>/withdraw', methods=['POST'])
@login_required
@permission_required(P.VENDOR_REQUEST)
def withdraw_vendor_link(link_id):
    try:
        link = db.session.get(LabVendorLink, uuid.UUID(str(link_id)))
    except (TypeError, ValueError):
        link = None
    if link is None:
        return _done('Request not found.', False, 404)
    try:
        services.withdraw_link(link, _oid())
        db.session.commit()
    except services.LinkError as exc:
        db.session.rollback()
        return _done(exc.message, False, exc.status)
    return _done('Request withdrawn.', target=url_for('purchasing.marketplace'))


def _supplier_or_404(supplier_id) -> Supplier:
    return Supplier.for_org(_oid()).filter_by(id=supplier_id).first_or_404()


@purchasing_bp.route('/vendors/<uuid:supplier_id>/disable', methods=['POST'])
@login_required
@permission_required(P.VENDOR_EDIT)
def disable_vendor(supplier_id):
    supplier = _supplier_or_404(supplier_id)
    if not supplier.is_active:
        return _done(f'{supplier.name} is already disabled.', target=url_for('purchasing.view_vendor', vendor_id=supplier.id))
    supplier.is_active = False
    supplier.disabled_at = services.utcnow()
    supplier.disabled_by = current_user.id
    db.session.commit()
    return _done(f'{supplier.name} is disabled. It no longer appears when you create purchase orders; '
                 'existing orders are unchanged.', target=url_for('purchasing.view_vendor', vendor_id=supplier.id))


@purchasing_bp.route('/vendors/<uuid:supplier_id>/enable', methods=['POST'])
@login_required
@permission_required(P.VENDOR_EDIT)
def enable_vendor(supplier_id):
    supplier = _supplier_or_404(supplier_id)
    supplier.is_active = True
    supplier.disabled_at = supplier.disabled_by = None
    db.session.commit()
    return _done(f'{supplier.name} is enabled again.', target=url_for('purchasing.view_vendor', vendor_id=supplier.id))


@purchasing_bp.route('/vendors/<uuid:supplier_id>/unlink', methods=['POST'])
@login_required
@permission_required(P.VENDOR_DELETE)
def unlink_vendor(supplier_id):
    supplier = _supplier_or_404(supplier_id)
    if not supplier.vendor_id:
        return _done('This vendor is not linked to a marketplace account.', False, 400,
                     target=url_for('purchasing.view_vendor', vendor_id=supplier.id))
    services.remove_link(supplier, current_user)
    db.session.commit()
    return _done(f'{supplier.name} was unlinked. The supplier can no longer see your orders; your records stay '
                 'as a disabled vendor you can edit or enable.',
                 target=url_for('purchasing.view_vendor', vendor_id=supplier.id))


@purchasing_bp.route('/vendors/<uuid:supplier_id>/rating', methods=['POST'])
@login_required
@permission_required(P.PO_RECEIVE)
def rate_vendor(supplier_id):
    supplier = _supplier_or_404(supplier_id)
    data = (request.get_json(silent=True) if request.is_json else request.form) or {}
    try:
        score = int(data.get('score', 0))
    except (TypeError, ValueError):
        score = 0
    try:
        services.rate_vendor(_oid(), supplier, current_user, score, data.get('comment'))
        db.session.commit()
    except services.LinkError as exc:
        db.session.rollback()
        return _done(exc.message, False, exc.status, target=url_for('purchasing.view_vendor', vendor_id=supplier.id))
    return _done('Thanks, your rating was saved.', target=url_for('purchasing.view_vendor', vendor_id=supplier.id))


def vendor_link_context(supplier: Supplier) -> dict:
    """Extra data for purchasing/view_vendor.html."""
    link = None
    rating = None
    if supplier.vendor_id:
        link = LabVendorLink.query.filter_by(organization_id=supplier.organization_id, supplier_id=supplier.id,
                                             status='accepted').first()
        rating = VendorRating.query.filter_by(vendor_id=supplier.vendor_id,
                                              organization_id=supplier.organization_id).first()
    return {'vendor_link': link, 'marketplace_vendor': supplier.vendor if supplier.vendor_id else None,
            'can_rate': services.can_rate(supplier.organization_id, supplier), 'my_rating': rating}
