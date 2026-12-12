"""QR labels and scanning (Basic plan feature "scanning").

/q/<code>      the link inside every label; opens the record. Not plan-gated, so
               a printed label keeps working after a downgrade.
/scan          phone-camera / barcode-reader scan page
/scan/lookup   what a scanned or typed code points to (JSON)
/labels        printable label sheet for items, lots, samples, boxes, freezers
               and equipment
"""
from flask import Blueprint, flash, g, jsonify, redirect, render_template, request, url_for

from app.auth import current_user, login_required
from app.services import labels as svc

scan_bp = Blueprint('scan', __name__)

_GATED = {'scan.scan', 'scan.lookup', 'scan.labels'}


@scan_bp.before_request
def _require_plan():
    from app.billing.features import blocked_response, has_feature
    if (request.endpoint in _GATED and current_user.is_authenticated and g.get('org')
            and not has_feature('scanning')):
        return blocked_response('scanning')


@scan_bp.route('/q/<code>')
@login_required
def open_code(code):
    parsed = svc.parse_code(code)
    obj = svc.fetch(*parsed) if parsed else None
    if obj is None:
        flash(f'That label is not for anything in {g.org.name}. If you belong to another lab, switch to it and scan again.',
              'warning')
        return redirect(url_for('main.index'))
    return redirect(svc.page_for(obj))


@scan_bp.route('/scan')
@login_required
def scan():
    return render_template('scan/scan.html')


@scan_bp.route('/scan/lookup')
@login_required
def lookup():
    return jsonify(svc.lookup(request.args.get('code', '')))


@scan_bp.route('/labels', methods=['GET', 'POST'])
@login_required
def labels():
    """GET ?item=…&sample=…[&contents=1], or POST the same fields (long lists)."""
    source = request.form if request.method == 'POST' else request.args
    records = svc.collect(source)
    back = request.referrer if request.referrer and request.referrer.startswith(request.host_url) else None
    return render_template('scan/labels.html', labels=[svc.label_for(o) for o in records],
                           sizes=svc.SIZES, size=source.get('size') if source.get('size') in svc.SIZES else 'medium',
                           back=back, limit=svc.MAX_LABELS)
