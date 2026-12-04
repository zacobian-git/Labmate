"""The invitation-based supplier portal was replaced by the vendor portal (/vendor).

Old links (invitation emails, bookmarks) land on the right vendor page.
"""
from flask import Blueprint, redirect, url_for

supplier_portal_bp = Blueprint('supplier_portal', __name__, url_prefix='/supplier')


@supplier_portal_bp.route('/register/<path:_token>')
def register(_token):
    return redirect(url_for('vendor.register'), code=301)


@supplier_portal_bp.route('/', defaults={'_rest': ''})
@supplier_portal_bp.route('/<path:_rest>')
def moved(_rest):
    return redirect(url_for('vendor.login'), code=301)
