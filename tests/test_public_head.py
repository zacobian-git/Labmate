"""Link previews (Open Graph) and Google Analytics on public pages."""
import os
import re
import unittest

from sqlalchemy.pool import StaticPool

os.environ['DATABASE_URL'] = 'sqlite:///:memory:'
os.environ['AUTO_INIT_DB'] = 'false'
os.environ['SECRET_KEY'] = 'test-secret-key'

from app import create_app
from app.config import _ga_measurement_id
from app.extensions import db
from app.models import Membership, Organization, Profile, SystemSettings
import uuid
from werkzeug.security import generate_password_hash

PUBLIC_PAGES = ['/', '/login', '/register', '/billing/pricing', '/vendor/login']


def make_app(**extra):
    return create_app({
        'TESTING': True,
        'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
        'SQLALCHEMY_ENGINE_OPTIONS': {'poolclass': StaticPool, 'connect_args': {'check_same_thread': False}},
        'WTF_CSRF_ENABLED': False,
        'SECRET_KEY': 'test-secret-key',
        'RATELIMIT_ENABLED': False,
        **extra,
    })


class PublicHeadTests(unittest.TestCase):
    def get(self, app, path):
        with app.app_context():
            db.create_all()
            return app.test_client().get(path, base_url='https://labcore.example')

    def test_link_preview_tags_on_public_pages(self):
        app = make_app()
        for path in PUBLIC_PAGES:
            html = self.get(app, path).get_data(as_text=True)
            self.assertIn('property="og:title"', html, path)
            self.assertIn('content="https://labcore.example/static/img/og-image.png', html, path)
            self.assertIn('name="twitter:card" content="summary_large_image"', html, path)
            self.assertEqual(len(re.findall(r'property="og:title"', html)), 1, path)

    def test_preview_image_is_served(self):
        app = make_app()
        with app.app_context():
            self.assertEqual(app.test_client().get('/static/img/og-image.png').status_code, 200)

    def test_analytics_off_without_id(self):
        app = make_app(GA_MEASUREMENT_ID='')
        response = self.get(app, '/')
        self.assertNotIn('googletagmanager.com/gtag', response.get_data(as_text=True))
        self.assertNotIn('googletagmanager', response.headers['Content-Security-Policy'])

    def test_analytics_on_with_id_and_allowed_by_csp(self):
        app = make_app(GA_MEASUREMENT_ID='G-TEST1234')
        for path in PUBLIC_PAGES:
            response = self.get(app, path)
            self.assertIn('googletagmanager.com/gtag/js?id=G-TEST1234', response.get_data(as_text=True), path)
            csp = response.headers['Content-Security-Policy']
            self.assertRegex(csp, r"script-src [^;]*https://www\.googletagmanager\.com")
            self.assertRegex(csp, r"connect-src [^;]*https://\*\.google-analytics\.com")

    def test_no_analytics_for_signed_in_users(self):
        app = make_app(GA_MEASUREMENT_ID='G-TEST1234')
        with app.app_context():
            db.create_all()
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
            client = app.test_client()
            with client.session_transaction() as sess:
                sess['user_id'] = str(profile.id)
                sess['organization_id'] = str(org.id)
            response = client.get('/')
            self.assertEqual(response.status_code, 200)
            self.assertNotIn('<title>LABCORE | Lab inventory', response.get_data(as_text=True))  # the dashboard, not the landing page
            self.assertNotIn('googletagmanager.com/gtag', response.get_data(as_text=True))

    def test_measurement_id_is_validated(self):
        for value, expected in [('G-AB12CD34', 'G-AB12CD34'), (' g-ab12cd34 ', 'G-AB12CD34'),
                                ('UA-1234-1', ''), ('G-1"><script>', ''), ('', '')]:
            os.environ['GA_MEASUREMENT_ID'] = value
            self.assertEqual(_ga_measurement_id(), expected, value)
        os.environ.pop('GA_MEASUREMENT_ID', None)


if __name__ == '__main__':
    unittest.main()
