"""Regression tests for the security, permission and dashboard fixes."""
import os
import tempfile
import unittest
import uuid
from datetime import date, timedelta

from sqlalchemy.pool import StaticPool
from werkzeug.exceptions import Conflict
from werkzeug.security import generate_password_hash

from app import create_app
from app.extensions import db
from app.models import (Bill, Category, InventoryItem, Membership, NewItemRequest,
                        Organization, Profile, Supplier, SystemSettings)

XSS = '<img src=x onerror=alert(1)>'


class HardeningTests(unittest.TestCase):
    def setUp(self):
        self.upload_dir = tempfile.TemporaryDirectory()
        self.app = create_app({
            'TESTING': True,
            'WTF_CSRF_ENABLED': False,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'SQLALCHEMY_ENGINE_OPTIONS': {
                'poolclass': StaticPool,
                'connect_args': {'check_same_thread': False},
            },
            'UPLOAD_FOLDER': self.upload_dir.name,
            'PRIVATE_UPLOAD_FOLDER': os.path.join(self.upload_dir.name, 'private'),
            'STORAGE_BACKEND': 'local',
        })
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        from app.rbac import seed_permissions_to_db
        seed_permissions_to_db()

        self.org = Organization(name='Test Lab', slug='test-lab')
        db.session.add(self.org)
        db.session.flush()
        db.session.add(SystemSettings(organization_id=self.org.id, organization_slug='test-lab'))
        self.admin = self._member('admin@example.com', 'admin')
        self.user = self._member('user@example.com', 'user')

        cat = Category(organization_id=self.org.id, name='Chemicals')
        self.supplier = Supplier(organization_id=self.org.id, name='Acme')
        db.session.add_all([cat, self.supplier])
        db.session.flush()
        db.session.add_all([
            InventoryItem(organization_id=self.org.id, name=XSS, quantity=1, min_stock_level=5,
                          unit_price=10, category_id=cat.id,
                          expiry_date=date.today() + timedelta(days=5)),
            InventoryItem(organization_id=self.org.id, name='Ethanol', quantity=10,
                          unit_price=2, expiry_date=date.today() - timedelta(days=1)),
            NewItemRequest(organization_id=self.org.id, item_name=XSS, quantity=1,
                           requester_id=self.user.id, status='approved',
                           category_id=cat.id, supplier_id=self.supplier.id),
            Bill(organization_id=self.org.id, supplier_id=self.supplier.id,
                 date=date.today(), total_amount=100, bill_number='B-1'),
        ])
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()
        self.upload_dir.cleanup()

    def _member(self, email, role):
        profile = Profile(id=uuid.uuid4(), email=email, full_name=role.title(),
                          password_hash=generate_password_hash('pw'), is_verified=True)
        db.session.add(profile)
        db.session.flush()
        db.session.add(Membership(user_id=profile.id, organization_id=self.org.id, role=role))
        return profile

    def _client(self, profile):
        client = self.app.test_client()
        with client.session_transaction() as sess:
            sess['user_id'] = str(profile.id)
            sess['organization_id'] = str(self.org.id)
        return client

    # ── XSS ──────────────────────────────────────────────────────────────────
    def test_notifications_escape_user_entered_names(self):
        for profile in (self.admin, self.user):
            data = self._client(profile).get('/notifications').get_json()
            messages = ' '.join(n['message'] for n in data['notifications'])
            self.assertIn('&lt;img', messages)
            self.assertNotIn('<img', messages)

    def test_dashboard_never_renders_raw_payload(self):
        html = self._client(self.admin).get('/').get_data(as_text=True)
        self.assertNotIn(XSS, html)

    def test_nl2br_escapes_input(self):
        render = self.app.jinja_env.from_string('{{ v|nl2br }}').render
        self.assertEqual(render(v='<b>a</b>\nb'), '&lt;b&gt;a&lt;/b&gt;<br>\nb')

    # ── Permissions ──────────────────────────────────────────────────────────
    def test_user_role_cannot_reach_bills_or_register_equipment(self):
        client = self._client(self.user)
        for path in ('/purchasing/bills', '/purchasing/bills/add', '/equipment/add'):
            with self.subTest(path=path):
                self.assertEqual(client.get(path).status_code, 302)

    def test_admin_can_reach_bills_and_equipment(self):
        from tests.plan_helpers import grant_plan
        grant_plan(self.org)            # bills (Basic) and equipment (Pro) are paid-plan features
        client = self._client(self.admin)
        for path in ('/purchasing/bills', '/purchasing/bills/add', '/equipment/add'):
            with self.subTest(path=path):
                self.assertEqual(client.get(path).status_code, 200)

    def test_navigation_follows_permissions(self):
        user_html = self._client(self.user).get('/').get_data(as_text=True)
        admin_html = self._client(self.admin).get('/').get_data(as_text=True)
        self.assertNotIn('Bills &amp; payments', user_html)
        self.assertIn('Bills &amp; payments', admin_html)
        self.assertIn('Import from Excel', admin_html)
        self.assertIn('Team &amp; permissions', admin_html)
        self.assertNotIn('Team &amp; permissions', user_html)

    # ── Dashboard figures ────────────────────────────────────────────────────
    def test_dashboard_kpis(self):
        html = self._client(self.admin).get('/').get_data(as_text=True)
        self.assertIn('₹30', html)            # 1×10 + 10×2 inventory value
        self.assertIn('Expired items', html)  # Ethanol expired yesterday
        self.assertIn('₹100', html)           # this month's bill

    # ── Profile ──────────────────────────────────────────────────────────────
    def test_profile_rejects_email_owned_by_someone_else(self):
        resp = self._client(self.user).post('/profile', data={
            'name': 'User', 'email': 'ADMIN@example.com'})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(db.session.get(Profile, self.user.id).email, 'user@example.com')

    def test_profile_email_change_requires_reverification(self):
        resp = self._client(self.user).post('/profile', data={
            'name': 'User', 'email': 'New@Example.com'})
        self.assertEqual(resp.status_code, 302)
        profile = db.session.get(Profile, self.user.id)
        self.assertEqual(profile.email, 'new@example.com')
        self.assertFalse(profile.is_verified)

    def test_profile_requires_name(self):
        resp = self._client(self.user).post('/profile', data={
            'name': '  ', 'email': 'user@example.com'})
        self.assertEqual(resp.status_code, 400)

    # ── Feedback ─────────────────────────────────────────────────────────────
    def test_feedback_validates_and_keeps_input(self):
        client = self._client(self.user)
        short = client.post('/feedback', data={'feedback_type': 'bug', 'message': 'bad'})
        self.assertEqual(short.status_code, 400)
        self.assertIn('bad</textarea>', short.get_data(as_text=True))
        ok = client.post('/feedback', data={'feedback_type': 'bug',
                                            'message': 'The export button does nothing.'})
        self.assertEqual(ok.status_code, 302)

    # ── Error handling ───────────────────────────────────────────────────────
    def test_unhandled_http_errors_keep_their_status(self):
        @self.app.route('/__conflict')
        def _conflict():
            raise Conflict()
        self.assertEqual(self.app.test_client().get('/__conflict').status_code, 409)


    # ── Links must not point at POST-only routes (they 405) ──────────────────
    def test_no_template_links_to_post_only_routes(self):
        import pathlib, re
        get_ok = {r.endpoint for r in self.app.url_map.iter_rules() if 'GET' in r.methods}
        post_only = {r.endpoint for r in self.app.url_map.iter_rules()} - get_ok
        link = re.compile(r"""<a[^>]*href="\{\{\s*url_for\(['"]([\w.]+)['"]""")
        bad = []
        for f in pathlib.Path(self.app.template_folder).rglob('*.html'):
            for m in link.finditer(f.read_text(encoding='utf-8')):
                if m.group(1) in post_only:
                    bad.append(f'{f.name}: {m.group(1)}')
        self.assertEqual(bad, [])

    def test_requester_can_delete_own_request_via_post(self):
        cat = Category.query.first()
        req = NewItemRequest(organization_id=self.org.id, item_name="O'Brien's reagent", quantity=1,
                             requester_id=self.user.id, status='new',
                             category_id=cat.id, supplier_id=self.supplier.id)
        db.session.add(req)
        db.session.commit()
        client = self._client(self.user)
        page = client.get(f'/requests/item-requests/{req.id}').get_data(as_text=True)
        self.assertIn('data-confirm-title="Delete this request?"', page)
        self.assertNotIn("return confirm('Delete", page)
        resp = client.post(f'/requests/item-requests/{req.id}/delete')
        self.assertEqual(resp.status_code, 302)
        self.assertIsNone(db.session.get(NewItemRequest, req.id))

    def test_vendor_with_records_is_not_deleted(self):
        resp = self._client(self.admin).post(f'/purchasing/vendors/delete/{self.supplier.id}')
        self.assertEqual(resp.status_code, 302)
        self.assertIsNotNone(db.session.get(Supplier, self.supplier.id))  # has a bill


if __name__ == '__main__':
    unittest.main()
