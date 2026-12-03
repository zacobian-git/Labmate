"""Organisation settings: validation, saving, and the behaviour each option controls."""
import io
import os
import tempfile
import time
import unittest
import uuid
from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from sqlalchemy.pool import StaticPool
from werkzeug.security import generate_password_hash

from app import create_app
from app.extensions import db
from app.models import (AuditLog, Category, InventoryItem, Membership, NewItemRequest, Organization,
                        Profile, PurchaseRecord, Supplier, SystemSettings)
from app.services import org_settings as osvc


class OrgSettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app({
            'TESTING': True, 'WTF_CSRF_ENABLED': False,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'SQLALCHEMY_ENGINE_OPTIONS': {'poolclass': StaticPool,
                                          'connect_args': {'check_same_thread': False}},
            'UPLOAD_FOLDER': self.tmp.name,
            'PRIVATE_UPLOAD_FOLDER': os.path.join(self.tmp.name, 'private'),
            'STORAGE_BACKEND': 'local',
        })
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        from app.rbac import seed_permissions_to_db
        seed_permissions_to_db()
        self.org = Organization(name='Lab', slug='lab')
        db.session.add(self.org)
        db.session.flush()
        self.settings = SystemSettings(organization_id=self.org.id, organization_slug='lab')
        db.session.add(self.settings)
        self.admin = self._member('admin@lab.org', 'admin')
        self.user = self._member('user@lab.org', 'user')
        self.cat = Category(organization_id=self.org.id, name='Reagents')
        self.sup = Supplier(organization_id=self.org.id, name='Acme')
        db.session.add_all([self.cat, self.sup])
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()
        self.tmp.cleanup()

    def _member(self, email, role):
        p = Profile(id=uuid.uuid4(), email=email, full_name=role.title(),
                    password_hash=generate_password_hash('pw'), is_verified=True)
        db.session.add(p)
        db.session.flush()
        db.session.add(Membership(user_id=p.id, organization_id=self.org.id, role=role))
        return p

    def _client(self, who=None):
        c = self.app.test_client()
        with c.session_transaction() as s:
            s['user_id'] = str((who or self.admin).id)
            s['organization_id'] = str(self.org.id)
        return c

    def _form(self, **changes):
        data = {'organization_name': 'Lab', 'currency_code': 'INR', 'expiry_warning_days': '30',
                'default_reorder_level': '5', 'po_prefix': 'PO', 'session_timeout_minutes': '0',
                'same_as_shipping': 'on', 'require_new_item_approval': 'on', 'low_stock_alerts': 'on',
                'notify_admins_on_new_request': 'on', 'notify_requesters_on_status_change': 'on',
                'enable_push_notifications': 'on'}
        data.update(changes)
        return {k: v for k, v in data.items() if v is not None}

    def _save(self, **changes):
        return self._client().post('/admin/settings', data=self._form(**changes),
                                   content_type='multipart/form-data')

    def _settings(self):
        db.session.expire_all()
        return SystemSettings.query.filter_by(organization_id=self.org.id).one()

    # ── Page ─────────────────────────────────────────────────────────────────
    def test_page_renders_all_sections(self):
        html = self._client().get('/admin/settings').get_data(as_text=True)
        for section in ('id="general"', 'id="regional"', 'id="inventory"', 'id="requests"',
                        'id="notifications"', 'id="purchasing"', 'id="addresses"', 'id="security"'):
            self.assertIn(section, html)
        self.assertIn('PO-' + date.today().strftime('%Y%m') + '-0001', html)

    def test_user_needs_settings_permission(self):
        self.assertEqual(self._client(self.user).get('/admin/settings').status_code, 302)
        from app.rbac import P, member_preset, set_member_permissions
        set_member_permissions(self.org.id, self.user.id, 'user', member_preset('standard') | {P.SYSTEM_SETTINGS})
        db.session.commit()
        self.assertEqual(self._client(self.user).get('/admin/settings').status_code, 200)

    # ── Saving & validation ──────────────────────────────────────────────────
    def test_save_is_audited(self):
        resp = self._save(contact_email='Buy@Lab.org', website='lab.org', po_prefix='lab-po')
        self.assertEqual(resp.status_code, 302)
        s = self._settings()
        self.assertEqual((s.contact_email, s.website, s.po_prefix),
                         ('buy@lab.org', 'https://lab.org', 'LAB-PO'))
        self.assertEqual(s.updated_by, self.admin.id)
        self.assertTrue(AuditLog.query.filter_by(action='SETTINGS').count())

    def test_invalid_values_save_nothing(self):
        resp = self._save(organization_name='Renamed', contact_email='not-an-email',
                          allowed_email_domains='lab.org, bad_domain', po_prefix='P O')
        self.assertEqual(resp.status_code, 400)
        html = resp.get_data(as_text=True)
        self.assertIn('Enter a valid email address.', html)
        self.assertIn('bad_domain', html)
        self.assertIn('value="Renamed"', html)           # user's input is kept
        db.session.expire_all()
        self.assertEqual(db.session.get(Organization, self.org.id).name, 'Lab')
        self.assertIsNone(self._settings().contact_email)

    def test_cannot_lock_yourself_out_with_domain_list(self):
        resp = self._save(allowed_email_domains='other.edu')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('Your own address', resp.get_data(as_text=True))

    def test_logo_must_be_an_image(self):
        data = self._form()
        data['organization_logo'] = (io.BytesIO(b'<svg onload=alert(1)>'), 'logo.svg')
        resp = self._client().post('/admin/settings', data=data, content_type='multipart/form-data')
        self.assertEqual(resp.status_code, 400)
        self.assertIsNone(self._settings().organization_logo)

    # ── Behaviour each option controls ───────────────────────────────────────
    def test_currency_applies_across_the_app(self):
        self._save(currency_code='USD')
        html = self._client().get('/inventory/add').get_data(as_text=True)
        self.assertIn('<span class="input-group-text">$</span>', html)
        with self.app.test_request_context():
            self.assertEqual(osvc.pdf_currency(self._settings()), '$')

    def test_expiry_window_controls_report(self):
        db.session.add(InventoryItem(organization_id=self.org.id, name='Buffer', quantity=1,
                                     expiry_date=date.today() + timedelta(days=45)))
        db.session.commit()
        self.assertNotIn('Buffer', self._client().get('/inventory/expiry-report').get_data(as_text=True))
        self._save(expiry_warning_days='60')
        html = self._client().get('/inventory/expiry-report').get_data(as_text=True)
        self.assertIn('Buffer', html)
        self.assertIn('within the next 60 days', html)

    def test_default_reorder_level_prefills_new_items(self):
        self._save(default_reorder_level='12.5')
        html = self._client().get('/inventory/add').get_data(as_text=True)
        self.assertIn('value="12.5"', html)

    def test_po_numbers_use_prefix_and_never_repeat(self):
        self._save(po_prefix='CHEM')
        stem = f'CHEM-{date.today():%Y%m}-'
        for n in ('0001', '0003'):
            db.session.add(PurchaseRecord(organization_id=self.org.id, supplier_id=self.sup.id,
                                          po_number=stem + n))
        db.session.commit()
        self.assertEqual(osvc.next_po_number(self.org.id, self._settings()), stem + '0004')

    def test_turning_off_approval_auto_approves_requests(self):
        self._save(require_new_item_approval=None)
        resp = self._client(self.user).post('/requests/item-requests/create', data={
            'item_indices': '1', 'item_name_1': 'Gloves', 'category_id_1': str(self.cat.id),
            'vendor_id_1': str(self.sup.id), 'quantity_1': '2', 'reason_1': 'Run out'})
        self.assertEqual(resp.status_code, 302)
        req = NewItemRequest.query.one()
        self.assertEqual((req.status, req.approved_by), ('approved', self.user.id))

    def test_low_stock_alerts_can_be_switched_off(self):
        from app.services import stock
        item = InventoryItem(organization_id=self.org.id, name='Tips', quantity=Decimal('5'),
                             min_stock_level=Decimal('4'))
        db.session.add(item)
        db.session.commit()
        self._save(low_stock_alerts=None)
        with self.app.test_request_context(), \
                mock.patch('app.services.notifications.push_low_stock') as push:
            from flask import g
            g.settings = self._settings()
            result = stock.record_movement(item, 'out', '2', lock=False)
            stock.notify_if_low(result, item)
            push.assert_not_called()

    def test_allowed_domains_restrict_new_members(self):
        self._save(allowed_email_domains='lab.org')
        resp = self._client().post('/admin/users/add', data={
            'name': 'Eve', 'email': 'eve@gmail.com', 'password': 'Passw0rd!x', 'confirm_password': 'Passw0rd!x'})
        self.assertIn('Only addresses at @lab.org', resp.get_data(as_text=True))
        self.assertIsNone(Profile.query.filter_by(email='eve@gmail.com').first())
        self.assertTrue(osvc.email_domain_allowed('a@chem.lab.org', domains=['lab.org']))

    def test_idle_timeout_signs_out(self):
        self._save(session_timeout_minutes='15')
        c = self._client()
        with c.session_transaction() as s:
            s['_seen'] = int(time.time()) - 16 * 60
        resp = c.get('/inventory/')
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/login', resp.headers['Location'])
        with c.session_transaction() as s:
            self.assertNotIn('user_id', s)
        # an active session is kept
        c2 = self._client()
        with c2.session_transaction() as s:
            s['_seen'] = int(time.time()) - 60
        self.assertEqual(c2.get('/inventory/').status_code, 200)


if __name__ == '__main__':
    unittest.main()
