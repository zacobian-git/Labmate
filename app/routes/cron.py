"""Scheduled jobs over HTTP, for hosts without a long-running worker (Vercel Cron).

Vercel calls ``GET /internal/cron/daily`` on the schedule in ``vercel.json`` and
sends ``Authorization: Bearer <CRON_SECRET>``. Without ``CRON_SECRET`` the
endpoint does not exist (404), so it can never run unauthenticated.

To run the same jobs by hand: ``flask billing reconcile`` and ``flask vendors sweep``.
The Enterprise expiry digest (app.services.mailer.send_expiry_digests) only sends on Mondays.
"""
from __future__ import annotations

import hmac

from flask import Blueprint, abort, current_app, jsonify, request

from app.extensions import db

cron_bp = Blueprint('cron', __name__, url_prefix='/internal/cron')


def _authorised() -> bool:
    secret = current_app.config.get('CRON_SECRET') or ''
    if not secret:
        abort(404)
    supplied = request.headers.get('Authorization', '')
    return hmac.compare_digest(supplied.encode(), f'Bearer {secret}'.encode())


@cron_bp.route('/daily', methods=['GET'])
def daily():
    if not _authorised():
        return jsonify(error='unauthorised'), 401
    from app.billing.cli import reconcile_all
    from app.vendor.billing import sweep
    from app.vendor.throttle import purge
    from app.services.mailer import send_expiry_digests

    limit = int(current_app.config.get('CRON_BATCH_LIMIT', 50))   # stays inside the function time limit
    results, failed = {}, False
    for name, job in (('billing_reconcile', lambda: reconcile_all(limit, report=current_app.logger.warning)),
                      ('vendor_sweep', sweep),
                      ('rate_limit_purge', purge),
                      ('expiry_digest', send_expiry_digests)):        # Mondays only, Enterprise plans
        try:
            results[name] = job()
        except Exception:                      # one failing job must not stop the other
            db.session.rollback()
            current_app.logger.exception('Cron job %s failed', name)
            results[name] = 'failed'
            failed = True
    current_app.logger.info('Daily cron: %s', results)
    return jsonify(ok=not failed, results=results), (500 if failed else 200)
