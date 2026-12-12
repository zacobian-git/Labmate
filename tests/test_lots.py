"""Lot / batch tracking: per-lot stock, first-expired-first-out, plan gating,
receiving into lots and certificates of analysis."""
import io
import os
import tempfile
import unittest
import uuid
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy.pool import StaticPool
from werkzeug.security import generate_password_hash

from app import create_app
from app.extensions import db
from app.models import (Category, InventoryItem, InventoryLot, Membership, NewItemRequest, Organization,
                        Profile, StockTransaction, Supplier, SystemSettings)
from app.services import stock as stock_svc
from app.services.stock import StockError
from tests.plan_helpers import grant_plan

D = Decimal
SOON, LATER = date.today() + timedelta(days=40), date.today() + timedelta(days=400)


class LotTests(unittest.TestCase):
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
        self.admin = self._member('a@example.com', 'admin')
        self.cat = Category(organization_id=self.org.id, name='Reagents')
        self.sup = Supplier(organization_id=self.org.id, name='Sigma')
        db.session.add_all([self.cat, self.sup])
        self.item = InventoryItem(organization_id=self.org.id, name='Taq polymerase', quantity=D('0'),
                                  min_stock_level=D('1'), track_lots=True)
        db.session.add(self.item)
        db.session.commit()
        grant_plan(self.org, 2)   # Pro

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()
        self.tmp.cleanup()

    # ── helpers ──────────────────────────────────────────────────────────────
    def _member(self, email, role):
        p = Profile(id=uuid.uuid4(), email=email, full_name=role.title(),
                    password_hash=generate_password_hash('pw'), is_verified=True)
        db.session.add(p)
        db.session.flush()
        db.session.add(Membership(user_id=p.id, organization_id=self.org.id, role=role))
        return p

    def _client(self):
        c = self.app.test_client()
        with c.session_transaction() as s:
            s['user_id'] = str(self.admin.id)
            s['organization_id'] = str(self.org.id)
        return c

    def _receive(self, number, qty, expiry=None):
        lot = stock_svc.open_lot(self.item, number, expiry_date=expiry)
        stock_svc.record_movement(self.item, 'in', qty, reason='received', lot=lot)
        db.session.commit()
        return lot

    def _fresh(self, obj):
        db.session.expire_all()
        return db.session.get(type(obj), obj.id)

    # ── service ──────────────────────────────────────────────────────────────
    def test_tracked_item_needs_a_lot(self):
        with self.assertRaises(StockError):
            stock_svc.record_movement(self.item, 'in', '5')

    def test_item_total_is_sum_of_lots_and_expiry_is_earliest(self):
        self._receive('B-LATE', '3', LATER)
        self._receive('A-SOON', '2', SOON)
        item = self._fresh(self.item)
        self.assertEqual(item.quantity, D('5'))
        self.assertEqual(sum(l.quantity for l in item.lots), D('5'))
        self.assertEqual(item.expiry_date, SOON)

    def test_out_is_limited_by_the_lot_not_the_item(self):
        self._receive('A', '2', SOON)
        b = self._receive('B', '8', LATER)
        with self.assertRaisesRegex(StockError, 'lot A'):
            stock_svc.record_movement(self.item, 'out', '3', lot=stock_svc.find_lot(self.item, 'A'))
        stock_svc.record_movement(self.item, 'out', '3', lot=b)
        db.session.commit()
        self.assertEqual(self._fresh(b).quantity, D('5'))
        self.assertEqual(self._fresh(self.item).quantity, D('7'))

    def test_using_up_the_soonest_lot_moves_item_expiry_on(self):
        a = self._receive('A', '2', SOON)
        self._receive('B', '1', LATER)
        stock_svc.record_movement(self.item, 'out', '2', lot=a)
        db.session.commit()
        self.assertEqual(self._fresh(self.item).expiry_date, LATER)

    def test_count_is_per_lot(self):
        a = self._receive('A', '4', SOON)
        self._receive('B', '6', LATER)
        r = stock_svc.record_movement(self.item, 'count', '1', lot=a)
        db.session.commit()
        self.assertEqual(r.movement.quantity, D('-3'))
        self.assertEqual(r.movement.lot_id, a.id)
        self.assertEqual(self._fresh(self.item).quantity, D('7'))

    def test_first_expired_first_out_order(self):
        self._receive('NOEXP', '1')
        self._receive('LATE', '1', LATER)
        self._receive('SOON', '1', SOON)
        self.assertEqual([l.lot_number for l in stock_svc.lots_for_use(self.item)], ['SOON', 'LATE', 'NOEXP'])

    def test_lot_numbers_match_ignoring_case_and_expiry_must_agree(self):
        a = self._receive('ab 12', '1', SOON)
        self.assertEqual(stock_svc.open_lot(self.item, ' AB  12 ').id, a.id)
        with self.assertRaisesRegex(StockError, 'already recorded'):
            stock_svc.open_lot(self.item, 'AB 12', expiry_date=LATER)

    def test_lot_of_another_item_is_rejected(self):
        other = InventoryItem(organization_id=self.org.id, name='Other', quantity=D('0'), track_lots=True)
        db.session.add(other)
        db.session.flush()
        lot = stock_svc.open_lot(other, 'X')
        with self.assertRaises(StockError):
            stock_svc.record_movement(self.item, 'in', '1', lot=lot)

    def test_enabling_puts_stock_on_hand_into_one_lot_without_a_ledger_row(self):
        plain = InventoryItem(organization_id=self.org.id, name='NaCl', quantity=D('0'), expiry_date=LATER)
        db.session.add(plain)
        db.session.flush()
        stock_svc.record_movement(plain, 'in', '12', lock=False)
        db.session.commit()
        before = StockTransaction.query.count()
        lot = stock_svc.enable_lot_tracking(plain)
        db.session.commit()
        plain = self._fresh(plain)
        self.assertTrue(plain.track_lots)
        self.assertEqual(lot.lot_number, stock_svc.EXISTING_STOCK_LOT)
        self.assertEqual((lot.quantity, lot.expiry_date), (D('12'), LATER))
        self.assertEqual(plain.quantity, D('12'))
        self.assertEqual(StockTransaction.query.count(), before)

    def test_disabling_keeps_the_total_and_empties_lots(self):
        self._receive('A', '4', SOON)
        stock_svc.disable_lot_tracking(self.item)
        db.session.commit()
        item = self._fresh(self.item)
        self.assertFalse(item.track_lots)
        self.assertEqual(item.quantity, D('4'))
        self.assertTrue(all(l.quantity == 0 for l in item.lots))
        stock_svc.record_movement(item, 'out', '1')   # plain movements work again

    # ── pages ────────────────────────────────────────────────────────────────
    def _add_form(self, **extra):
        data = {'name': 'Anti-GFP', 'category_id': str(self.cat.id), 'supplier_id': str(self.sup.id),
                'quantity': '3', 'min_stock_level': '1', 'expiry_date': SOON.isoformat()}
        data.update(extra)
        return data

    def test_add_item_with_lots_puts_opening_stock_in_the_lot(self):
        r = self._client().post('/inventory/add', data=self._add_form(track_lots='y', lot_number='GFP-7'))
        self.assertEqual(r.status_code, 302)
        item = InventoryItem.query.filter_by(name='Anti-GFP').one()
        self.assertTrue(item.track_lots)
        (lot,) = item.lots
        self.assertEqual((lot.lot_number, lot.quantity, lot.expiry_date), ('GFP-7', D('3'), SOON))
        self.assertEqual(StockTransaction.query.filter_by(inventory_item_id=item.id).one().lot_id, lot.id)

    def test_add_item_with_lots_needs_a_lot_number(self):
        r = self._client().post('/inventory/add', data=self._add_form(track_lots='y'))
        self.assertEqual(r.status_code, 200)
        self.assertIn(b'Enter the lot number of the opening stock', r.data)
        self.assertIsNone(InventoryItem.query.filter_by(name='Anti-GFP').first())

    def test_free_plan_cannot_turn_lots_on(self):
        grant_plan(self.org, 0)
        r = self._client().post('/inventory/add', data=self._add_form(track_lots='y', lot_number='X'))
        self.assertEqual(r.status_code, 302)
        item = InventoryItem.query.filter_by(name='Anti-GFP').one()
        self.assertFalse(item.track_lots)
        self.assertEqual(item.lots, [])

    def test_stock_movement_page_receives_and_uses_lots(self):
        c = self._client()
        url = f'/inventory/stock-movement/{self.item.id}'
        r = c.post(url, data={'movement_type': 'in', 'quantity': '5', 'reason_code': 'received',
                              'lot_id': 'new', 'lot_number': 'L-1', 'lot_expiry': SOON.isoformat()})
        self.assertEqual(r.status_code, 302)
        lot = stock_svc.find_lot(self.item, 'L-1')
        self.assertEqual(lot.quantity, D('5'))
        r = c.post(url, data={'movement_type': 'out', 'quantity': '2', 'reason_code': 'used', 'lot_id': str(lot.id)})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self._fresh(lot).quantity, D('3'))
        r = c.post(url, data={'movement_type': 'out', 'quantity': '1', 'reason_code': 'used'})
        self.assertEqual(r.status_code, 400)
        self.assertIn(b'Choose the lot', r.data)

    def test_stock_movement_page_suggests_the_soonest_lot(self):
        self._receive('LATE', '1', LATER)
        soon = self._receive('SOON', '1', SOON)
        r = self._client().get(f'/inventory/stock-movement/{self.item.id}?type=out')
        self.assertEqual(r.status_code, 200)
        self.assertIn(f'data-use-first="{soon.id}"'.encode(), r.data)

    def test_item_and_lot_pages_render(self):
        lot = self._receive('L-9', '2', SOON)
        c = self._client()
        page = c.get(f'/inventory/view/{self.item.id}')
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'L-9', page.data)
        self.assertIn(b'Use first', page.data)
        page = c.get(f'/inventory/view/{self.item.id}/lots/{lot.id}')
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'Lot history', page.data)

    def test_editing_a_lot_updates_the_item_expiry_and_rejects_duplicates(self):
        a = self._receive('A', '1', LATER)
        self._receive('B', '1', LATER)
        c = self._client()
        url = f'/inventory/view/{self.item.id}/lots/{a.id}'
        r = c.post(url, data={'lot_number': 'A2', 'expiry_date': SOON.isoformat(), 'received_on': '', 'notes': 'ok'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self._fresh(a).lot_number, 'A2')
        self.assertEqual(self._fresh(self.item).expiry_date, SOON)
        r = c.post(url, data={'lot_number': 'b', 'expiry_date': SOON.isoformat()})
        self.assertEqual(r.status_code, 200)
        self.assertIn(b'already has a lot', r.data)
        self.assertEqual(self._fresh(a).lot_number, 'A2')

    def test_certificate_upload_and_download(self):
        lot = self._receive('C-1', '1', SOON)
        c = self._client()
        url = f'/inventory/view/{self.item.id}/lots/{lot.id}'
        r = c.post(url, data={'lot_number': 'C-1', 'coa_file': (io.BytesIO(b'%PDF-1.4 test'), 'coa.pdf')},
                   content_type='multipart/form-data')
        self.assertEqual(r.status_code, 302)
        path = self._fresh(lot).coa_file_path
        self.assertTrue(path and path.startswith('coa/'))
        # Kept out of the public uploads folder.
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, 'private', path)))
        r = c.get(url + '/coa')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data, b'%PDF-1.4 test')

    def test_edit_form_turns_tracking_on_and_leaves_tracked_quantity_alone(self):
        plain = InventoryItem(organization_id=self.org.id, name='Agarose', quantity=D('0'),
                              category_id=self.cat.id, supplier_id=self.sup.id)
        db.session.add(plain)
        db.session.flush()
        stock_svc.record_movement(plain, 'in', '4', lock=False)
        db.session.commit()
        c = self._client()
        form = {'name': 'Agarose', 'category_id': str(self.cat.id), 'supplier_id': str(self.sup.id),
                'quantity': '4', 'min_stock_level': '1', 'track_lots': 'y', 'lot_number': 'AG-1'}
        self.assertEqual(c.post(f'/inventory/edit/{plain.id}', data=form).status_code, 302)
        plain = self._fresh(plain)
        self.assertTrue(plain.track_lots)
        self.assertEqual([(l.lot_number, l.quantity) for l in plain.lots], [('AG-1', D('4'))])
        # Now tracked: a quantity posted to the edit form is ignored.
        form.update(quantity='99')
        self.assertEqual(c.post(f'/inventory/edit/{plain.id}', data=form).status_code, 302)
        self.assertEqual(self._fresh(plain).quantity, D('4'))

    def test_receiving_a_request_into_a_tracked_item_needs_a_lot(self):
        req = NewItemRequest(organization_id=self.org.id, item_name='Taq polymerase', quantity=D('2'),
                             status='received', requester_id=self.admin.id)
        db.session.add(req)
        db.session.commit()
        c = self._client()
        url = f'/requests/item-requests/{req.id}/add-to-inventory'
        r = c.post(url, data={'name': 'Taq polymerase', 'quantity': '2'})
        self.assertEqual(r.status_code, 200)
        self.assertIn(b'tracked by lot', r.data)
        r = c.post(url, data={'name': 'Taq polymerase', 'quantity': '2', 'lot_number': 'T-5',
                              'expiry_date': SOON.isoformat()})
        self.assertEqual(r.status_code, 302)
        lot = stock_svc.find_lot(self.item, 'T-5')
        self.assertEqual((lot.quantity, lot.expiry_date), (D('2'), SOON))
        self.assertEqual(self._fresh(self.item).quantity, D('2'))

    def test_item_forms_render_the_lot_switch(self):
        c = self._client()
        page = c.get('/inventory/add')
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'Track by lot', page.data)
        page = c.get(f'/inventory/edit/{self.item.id}')
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'Total of all lots', page.data)
        grant_plan(self.org, 0)
        page = c.get('/inventory/add')
        self.assertIn(b'Available on the Pro plan', page.data)

    def test_deleting_an_item_removes_its_lots(self):
        self._receive('A', '1', SOON)
        r = self._client().post(f'/inventory/delete/{self.item.id}')
        self.assertEqual(r.status_code, 302)
        self.assertEqual(InventoryLot.query.count(), 0)


if __name__ == '__main__':
    unittest.main()
