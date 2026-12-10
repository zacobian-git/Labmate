"""Production plumbing: the Vercel cron endpoint and the shared rate limiter."""
import unittest
from datetime import datetime, timedelta, timezone

from sqlalchemy.pool import StaticPool

from app import create_app
from app.extensions import db
from app.models import RateLimitHit
from app.vendor import throttle


def make_app(**extra):
    return create_app({'TESTING': True, 'WTF_CSRF_ENABLED': False, 'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
                       'SQLALCHEMY_ENGINE_OPTIONS': {'poolclass': StaticPool,
                                                     'connect_args': {'check_same_thread': False}},
                       'STORAGE_BACKEND': 'local', **extra})


class CronEndpointTests(unittest.TestCase):
    def setUp(self):
        self.app = make_app(CRON_SECRET='s3cret-value')
        self.ctx = self.app.app_context(); self.ctx.push()
        db.create_all()
        self.c = self.app.test_client()

    def tearDown(self):
        db.session.remove(); db.drop_all(); self.ctx.pop()

    def test_requires_the_bearer_secret(self):
        self.assertEqual(self.c.get('/internal/cron/daily').status_code, 401)
        self.assertEqual(self.c.get('/internal/cron/daily', headers={'Authorization': 'Bearer nope'}).status_code, 401)

    def test_runs_every_job(self):
        db.session.add(RateLimitHit(key='old', hit_at=datetime.now(timezone.utc) - timedelta(days=3)))
        db.session.commit()
        r = self.c.get('/internal/cron/daily', headers={'Authorization': 'Bearer s3cret-value'})
        self.assertEqual(r.status_code, 200, r.get_json())
        body = r.get_json()
        self.assertTrue(body['ok'])
        self.assertEqual(set(body['results']), {'billing_reconcile', 'vendor_sweep', 'rate_limit_purge', 'expiry_digest'})
        self.assertEqual(body['results']['rate_limit_purge'], 1)

    def test_absent_without_a_configured_secret(self):
        app = make_app(CRON_SECRET='')
        with app.app_context():
            self.assertEqual(app.test_client().get('/internal/cron/daily').status_code, 404)


class SharedRateLimitTests(unittest.TestCase):
    def setUp(self):
        self.app = make_app(RATE_LIMIT_STORE='database')
        self.ctx = self.app.app_context(); self.ctx.push()
        db.create_all()
        throttle.reset()

    def tearDown(self):
        throttle.reset(); db.session.remove(); db.drop_all(); self.ctx.pop()

    def test_limit_holds_across_instances(self):
        limit, _ = throttle.LIMITS['lab_totp']
        with self.app.test_request_context('/'):
            for _ in range(limit):
                self.assertTrue(throttle.allow('lab_totp', 'user-1'))
                throttle.reset()                   # a fresh instance has no memory of earlier hits
            self.assertFalse(throttle.allow('lab_totp', 'user-1'))
            self.assertTrue(throttle.allow('lab_totp', 'user-2'))
        self.assertEqual(RateLimitHit.query.count(), limit + 1)

    def test_does_not_commit_the_request_transaction(self):
        from app.models import Organization
        with self.app.test_request_context('/'):
            db.session.add(Organization(name='Pending org', slug='pending-org'))
            throttle.allow('login', '1.2.3.4', 'a@b.example.com')
            db.session.rollback()
        self.assertEqual(Organization.query.filter_by(slug='pending-org').count(), 0)

    def test_falls_back_to_memory_when_the_table_is_missing(self):
        RateLimitHit.__table__.drop(db.engine)
        with self.app.test_request_context('/'):
            self.assertTrue(throttle.allow('lab_totp', 'user-9'))
        RateLimitHit.__table__.create(db.engine)


class EmailLinkTests(unittest.TestCase):
    def test_links_use_app_base_url_even_inside_a_request(self):
        app = make_app(APP_BASE_URL='https://app.labcore.example.com')
        from app.services.mailer import _app_url
        from app.vendor.mail import _url
        with app.test_request_context('/', base_url='https://labcore-abc123.vercel.app'):
            self.assertEqual(_app_url(), 'https://app.labcore.example.com')
            self.assertTrue(_url('vendor.login').startswith('https://app.labcore.example.com/vendor/login'))

    def test_falls_back_to_the_request_host(self):
        app = make_app(APP_BASE_URL='')
        from app.services.mailer import _app_url
        with app.test_request_context('/', base_url='https://labs.example.com'):
            self.assertEqual(_app_url(), 'https://labs.example.com')


if __name__ == '__main__':
    unittest.main()
