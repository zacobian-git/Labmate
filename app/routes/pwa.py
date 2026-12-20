"""LABCORE as an installable phone app (PWA): the manifest, the service worker and the Phone app page."""
import json
import os

from flask import Blueprint, current_app, render_template, url_for

from app.auth import login_required

pwa_bp = Blueprint('pwa', __name__)

THEME = '#0b1220'
# Served without loading the user, organisation or settings (see before_request_hooks in app/__init__.py),
# so they also load in maintenance mode and for super admins.
SHELL_ENDPOINTS = ('pwa.manifest', 'pwa.service_worker')


@pwa_bp.route('/manifest.webmanifest')
def manifest():
    icon = lambda name: url_for('static', filename=f'pwa/{name}')
    data = {
        'id': '/',
        'name': 'LABCORE',
        'short_name': 'LABCORE',
        'description': 'Lab inventory, purchasing, equipment and samples.',
        'start_url': url_for('main.index', source='app'),
        'scope': '/',
        'display': 'standalone',
        'orientation': 'any',
        'background_color': THEME,
        'theme_color': THEME,
        'categories': ['productivity', 'business', 'education'],
        'icons': [
            {'src': icon('icon-192.png'), 'sizes': '192x192', 'type': 'image/png', 'purpose': 'any'},
            {'src': icon('icon-512.png'), 'sizes': '512x512', 'type': 'image/png', 'purpose': 'any'},
            {'src': icon('icon-maskable-512.png'), 'sizes': '512x512', 'type': 'image/png', 'purpose': 'maskable'},
        ],
        'shortcuts': [
            {'name': 'Scan a label', 'short_name': 'Scan', 'url': url_for('scan.scan', source='app'),
             'icons': [{'src': icon('icon-192.png'), 'sizes': '192x192'}]},
        ],
    }
    response = current_app.response_class(json.dumps(data), mimetype='application/manifest+json')
    response.headers['Cache-Control'] = 'public, max-age=3600'
    return response


@pwa_bp.route('/sw.js')
def service_worker():
    """Served from the site root so it controls every page (a worker under /static/ would only see /static/)."""
    with open(os.path.join(current_app.static_folder, 'pwa', 'sw.js'), encoding='utf-8') as fh:
        body = fh.read()
    response = current_app.response_class(body, mimetype='application/javascript')
    response.headers['Cache-Control'] = 'no-cache'          # browsers must see a new version right after a deploy
    response.headers['Service-Worker-Allowed'] = '/'
    return response


@pwa_bp.route('/app')
@login_required
def app_page():
    return render_template('pwa/app.html')
