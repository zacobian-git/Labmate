"""Inventory pages: list, categories, low stock, expiry, reports, import and the item form."""
import io
import os
import tempfile
import unittest
import uuid
from datetime import date, timedelta
from decimal import Decimal

import pandas as pd
from sqlalchemy.pool import StaticPool
from werkzeug.security import generate_password_hash

from app import create_app
from app.extensions import db
from app.models import (Category, InventoryItem, Membership, NewItemRequest, Organization, Profile,
                        Supplier, SystemSettings)
from app.services import stock as stock_svc


class InventoryPagesTests(unittest.TestCase):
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
        db.session.add(SystemSettings(organization_id=self.org.id, organization_slug='lab'))
        self.admin = self._member('a@lab.org', 'admin')
        self.user = self._member('u@lab.org', 'user')
        self.cat = Category(organization_id=self.org.id, name='Solvents')
        self.sup = Supplier(organization_id=self.org.id, name='Acme Chemicals')
        db.session.add_all([self.cat, self.sup])
        db.session.flush()
        today = date.today()
        self.ok = self._item('Acetone', 10, 2, 100, today + timedelta(days=200))
        self.low = self._item('Methanol', 1, 4, 250, today + timedelta(days=5))
        self.out = self._item('Ethanol', 0, 2, None, None)
        self.expired = self._item('Old buffer', 3, 1, 50, today - timedelta(days=4))
        stock_svc.record_movement(self.ok, 'out', 4, user_id=self.user.id, reason='Used in experiment', lock=False)
        db.session.commit()
        from tests.plan_helpers import grant_plan
        grant_plan(self.org)            # import and usage report are paid-plan features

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

    def _item(self, name, qty, reorder, price, expiry):
        it = InventoryItem(organization_id=self.org.id, name=name, quantity=0, min_stock_level=reorder,
                           unit_price=price, expiry_date=expiry, category_id=self.cat.id,
                           supplier_id=self.sup.id, catalog_number='C-' + name[:3])
        db.session.add(it)
        db.session.flush()
        if qty:
            stock_svc.record_movement(it, 'in', qty, reason='Opening balance', lock=False)
        return it

    def _client(self, who=None):
        c = self.app.test_client()
        with c.session_transaction() as s:
            s['user_id'] = str((who or self.admin).id)
            s['organization_id'] = str(self.org.id)
        return c

    def _get(self, url, who=None):
        resp = self._client(who).get(url)
        self.assertEqual(resp.status_code, 200, url)
        return resp.get_data(as_text=True)

    # ── List ─────────────────────────────────────────────────────────────────
    def test_list_summary_search_and_permissions(self):
        html = self._get('/inventory/')
        self.assertIn('acme chemicals', html)                    # vendor is searchable
        self.assertIn('₹1,000.00', html)                         # 6×100 + 1×250 + 3×50
        self.assertNotIn('Rs.', html)
        self.assertIn('data-confirm-ok="Delete item"', html)
        user_html = self._get('/inventory/', self.user)
        self.assertNotIn('data-confirm-ok="Delete item"', user_html)
        self.assertNotIn('/inventory/edit/', user_html)

    # ── Item form ────────────────────────────────────────────────────────────
    def test_notes_are_saved_and_shown(self):
        resp = self._client().post('/inventory/add', data={
            'name': 'Tips', 'category_id': str(self.cat.id), 'supplier_id': str(self.sup.id),
            'quantity': '5', 'min_stock_level': '1', 'notes': 'Use the blue box first'})
        self.assertEqual(resp.status_code, 302)
        item = InventoryItem.query.filter_by(name='Tips').one()
        self.assertEqual(item.notes, 'Use the blue box first')
        self.assertIn('Use the blue box first', self._get(f'/inventory/view/{item.id}'))
        self.assertIn('Use the blue box first', self._get(f'/inventory/edit/{item.id}'))

    # ── Categories ───────────────────────────────────────────────────────────
    def test_editing_a_category_does_not_create_another(self):
        html = self._get(f'/inventory/categories/edit/{self.cat.id}')
        self.assertIn(f'/inventory/categories/edit/{self.cat.id}', html)     # form posts to edit
        self._client().post(f'/inventory/categories/edit/{self.cat.id}', data={'name': 'Organic solvents'})
        db.session.expire_all()
        self.assertEqual(Category.query.count(), 1)
        self.assertEqual(Category.query.one().name, 'Organic solvents')

    def test_duplicate_category_name_rejected(self):
        resp = self._client().post('/inventory/categories/add', data={'name': 'solvents'})
        self.assertEqual(resp.status_code, 200)
        self.assertIn('already exists', resp.get_data(as_text=True))
        self.assertEqual(Category.query.count(), 1)

    def test_category_pages_render_with_unpriced_items(self):
        listing = self._get('/inventory/categories')
        self.assertIn('Solvents', listing)
        detail = self._get(f'/inventory/categories/view/{self.cat.id}')
        self.assertIn('Ethanol', detail)
        self.assertIn('Out of stock', detail)

    # ── Low stock ────────────────────────────────────────────────────────────
    def test_low_stock_shows_real_levels_and_open_requests(self):
        db.session.add(NewItemRequest(organization_id=self.org.id, item_name='Methanol', quantity=5,
                                      requester_id=self.user.id, status='new'))
        db.session.commit()
        html = self._get('/inventory/low-stock')
        self.assertIn('Methanol', html)
        self.assertIn('Ethanol', html)
        self.assertNotIn('>Acetone<', html)
        self.assertIn('Requested', html)
        self.assertIn('data-qty="7"', html)       # 2×4 − 1 for Methanol

    def test_low_stock_request_validates_and_follows_approval_setting(self):
        url = f'/inventory/request-low-stock/{self.low.id}'
        self._client(self.user).post(url, data={'item_name': 'Methanol', 'quantity': '-2', 'reason': 'x'})
        self.assertEqual(NewItemRequest.query.count(), 0)
        s = SystemSettings.query.filter_by(organization_id=self.org.id).one()
        s.require_new_item_approval = False
        db.session.commit()
        self._client(self.user).post(url, data={'item_name': 'Methanol', 'quantity': '6', 'reason': 'Restock'})
        req = NewItemRequest.query.one()
        self.assertEqual((req.status, req.quantity), ('approved', Decimal('6')))

    # ── Expiry ───────────────────────────────────────────────────────────────
    def test_expiry_report_lists_expired_stock_with_write_off(self):
        html = self._get('/inventory/expiry-report')
        self.assertIn('Old buffer', html)
        self.assertIn('Expired, still in stock', html)
        self.assertIn('reason=expired', html)
        self.assertIn('Methanol', html)
        self.assertNotIn('Acetone', html)
        form = self._get(f'/inventory/stock-movement/{self.expired.id}?type=out&reason=expired&qty=3')
        self.assertIn('data-selected="expired"', form)
        self.assertIn('value="3"', form)

    # ── Reports ──────────────────────────────────────────────────────────────
    def test_stock_report_values_by_category(self):
        html = self._get('/inventory/report')
        self.assertIn('Stock report', html)
        self.assertIn('₹600.00', html)         # Acetone: 6 × 100
        self.assertIn('Old buffer', html)

    def test_usage_report_counts_only_stock_out(self):
        html = self._get('/inventory/usage-report?days=90')
        self.assertIn('Acetone', html)
        self.assertIn('−4', html)
        self.assertNotIn('Opening balance', html)
        self.assertEqual(self._client().get('/inventory/usage-report?days=7').status_code, 200)

    # ── Import ───────────────────────────────────────────────────────────────
    def test_import_template_downloads(self):
        resp = self._client().get('/inventory/import/template')
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data.startswith(b'PK'))            # an .xlsx (zip) file

    def test_import_template_and_notes_round_trip(self):
        try:
            from pandas.compat._optional import import_optional_dependency
            import_optional_dependency('openpyxl')
        except ImportError as e:
            self.skipTest(f'Excel reading unavailable here: {e}')
        resp = self._client().get('/inventory/import/template')
        df = pd.read_excel(io.BytesIO(resp.data))
        self.assertIn('notes', df.columns)
        df.loc[0, 'item_name'] = 'Imported salt'
        buf = io.BytesIO()
        df.to_excel(buf, index=False)
        buf.seek(0)
        out = self._client().post('/inventory/import', data={'file': (buf, 'items.xlsx')},
                                  content_type='multipart/form-data')
        self.assertIn('Imported salt', out.get_data(as_text=True))
        item = InventoryItem.query.filter_by(name='Imported salt').one()
        self.assertEqual(item.notes, 'Keep tightly closed')


if __name__ == '__main__':
    unittest.main()
