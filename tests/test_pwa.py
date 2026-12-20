"""LABCORE as a phone app (PWA): manifest, service worker, offline page and the Phone app page."""
import json
import os
import unittest
import uuid

os.environ['DATABASE_URL'] = 'sqlite:///:memory:'
os.environ['AUTO_INIT_DB'] = 'false'
os.environ['SECRET_KEY'] = 'test-secret-key'

from unittest import mock

from werkzeug.security import generate_password_hash

from app.extensions import db
from app.models import Membership, Organization, Profile, SystemSettings
from tests.test_public_head import PUBLIC_PAGES, make_app

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, 'app', 'static')


class PwaTests(unittest.TestCase):
    def setUp(self):
        self.app = make_app()
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        self.client = self.app.test_client()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def sign_in(self):
        org = Organization(name='Test Lab', slug='test-lab')
        db.session.add(org)
        db.session.flush()
        db.session.add(SystemSettings(organization_id=org.id, organization_slug='test-lab'))
        profile = Profile(id=uuid.uuid4(), email='a@example.com', full_name='A',
                          password_hash=generate_password_hash('pw'), is_verified=True)
        db.session.add(profile)
        db.session.flush()
        db.session.add(Membership(user_id=profile.id, organization_id=org.id, role='admin'))
        db.session.commit()
        with self.client.session_transaction() as sess:
            sess['user_id'] = str(profile.id)
            sess['organization_id'] = str(org.id)

    def test_manifest_describes_an_installable_app(self):
        r = self.client.get('/manifest.webmanifest')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.mimetype, 'application/manifest+json')
        data = json.loads(r.data)
        self.assertEqual(data['display'], 'standalone')
        self.assertEqual(data['scope'], '/')
        self.assertTrue(data['start_url'].startswith('/?'))
        sizes = {(i['sizes'], i.get('purpose')) for i in data['icons']}
        self.assertTrue({('192x192', 'any'), ('512x512', 'any'), ('512x512', 'maskable')} <= sizes)
        for icon in data['icons']:
            path = icon['src'].split('?')[0]                   # url_for adds ?v=<hash> for caching
            self.assertTrue(os.path.isfile(os.path.join(ROOT, 'app', path.lstrip('/'))), icon['src'])
        self.assertTrue(data['shortcuts'][0]['url'].startswith('/scan'))

    def test_service_worker_is_served_from_the_root_and_never_cached(self):
        r = self.client.get('/sw.js')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.mimetype, 'application/javascript')
        self.assertEqual(r.headers['Cache-Control'], 'no-cache')
        self.assertEqual(r.headers['Service-Worker-Allowed'], '/')

    def test_service_worker_never_caches_pages_or_personal_files(self):
        with open(os.path.join(STATIC, 'pwa', 'sw.js'), encoding='utf-8') as fh:
            sw = fh.read()
        self.assertIn("request.method !== 'GET'", sw)
        self.assertIn("'/static/uploads/'", sw)
        self.assertIn("'/static/profile_pics/'", sw)
        navigate = sw[sw.index("request.mode === 'navigate'"):sw.index('if (isAsset(url))')]
        self.assertNotIn('cache.put', navigate)

    def test_offline_page_and_precached_files_exist(self):
        with open(os.path.join(STATIC, 'pwa', 'sw.js'), encoding='utf-8') as fh:
            sw = fh.read()
        for path in ('/static/pwa/offline.html', '/static/pwa/offline.js', '/static/pwa/icon-192.png'):
            self.assertIn(f"'{path}'", sw)
            self.assertEqual(self.client.get(path).status_code, 200, path)
        self.assertIn(b'You are offline', self.client.get('/static/pwa/offline.html').data)

    def test_public_pages_link_the_manifest_and_register_the_worker(self):
        # The supplier portal is for vendors, not lab staff: it does not offer the lab app
        for path in [p for p in PUBLIC_PAGES if not p.startswith('/vendor')]:
            html = self.client.get(path).get_data(as_text=True)
            self.assertIn('rel="manifest"', html, path)
            self.assertIn("register('/sw.js'", html, path)

    def test_signed_in_pages_link_the_manifest_and_the_phone_app_page(self):
        self.sign_in()
        html = self.client.get('/').get_data(as_text=True)
        self.assertIn('rel="manifest"', html)
        self.assertIn('href="/app"', html)
        r = self.client.get('/app')
        self.assertEqual(r.status_code, 200)
        self.assertIn('Install the app', r.get_data(as_text=True))

    def test_phone_app_page_needs_sign_in(self):
        self.assertEqual(self.client.get('/app').status_code, 302)

    def test_app_shell_skips_user_and_maintenance_checks(self):
        page = ('<html>maintenance</html>', 503)
        with mock.patch('app.services.platform_settings.maintenance_response', return_value=page):
            self.assertEqual(self.client.get('/').status_code, 503)                  # pages are closed
            for path in ('/sw.js', '/manifest.webmanifest'):
                self.assertEqual(self.client.get(path).status_code, 200, path)       # the app shell still loads

    def test_csp_allows_the_worker_and_manifest(self):
        csp = self.client.get('/').headers['Content-Security-Policy']
        self.assertIn("default-src 'self'", csp)                # worker-src and manifest-src fall back to it
        self.assertNotIn('worker-src', csp)
        self.assertNotIn('manifest-src', csp)

    def test_worker_leaves_other_sites_to_the_browser(self):
        # A worker fetch of Bootstrap or Font Awesome would be blocked by the CSP's connect-src and break every page
        with open(os.path.join(STATIC, 'pwa', 'sw.js'), encoding='utf-8') as fh:
            sw = fh.read()
        guard = "if (url.origin !== self.location.origin) return;"
        self.assertIn(guard, sw)
        self.assertLess(sw.index(guard), sw.index("request.mode === 'navigate'"))
        for host in ('cdn.jsdelivr.net', 'cdnjs.cloudflare.com', 'fonts.g'):
            self.assertNotIn(host, sw)
        self.assertNotIn('Content-Security-Policy', self.client.get('/sw.js').headers)


if __name__ == '__main__':
    unittest.main()
