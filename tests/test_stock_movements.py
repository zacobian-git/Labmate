"""Stock movement ledger: arithmetic, validation, permissions and history."""
import os
import tempfile
import unittest
import uuid
from decimal import Decimal

from sqlalchemy.pool import StaticPool
from werkzeug.security import generate_password_hash

from app import create_app
from app.extensions import db
from app.models import (Category, InventoryItem, Membership, Organization, Profile,
                        StockTransaction, Supplier, SystemSettings)
from app.services import stock as stock_svc
from app.services.stock import StockError


class StockMovementTests(unittest.TestCase):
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
        self.user = self._member('u@example.com', 'user')
        self.item = InventoryItem(organization_id=self.org.id, name='Buffer',
                                  quantity=Decimal('10'), min_stock_level=Decimal('4'),
                                  unit_price=Decimal('2.5'))
        db.session.add(self.item)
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

    def _client(self, who):
        c = self.app.test_client()
        with c.session_transaction() as s:
            s['user_id'] = str(who.id)
            s['organization_id'] = str(self.org.id)
        return c

    def _post(self, who, **data):
        return self._client(who).post(f'/inventory/stock-movement/{self.item.id}', data=data)

    def _qty(self):
        db.session.expire_all()
        return db.session.get(InventoryItem, self.item.id).quantity

    # ── Service ──────────────────────────────────────────────────────────────
    def test_decimal_arithmetic_has_no_float_drift(self):
        for _ in range(3):
            stock_svc.record_movement(self.item, 'in', '0.1', reason='t')
        db.session.commit()
        self.assertEqual(self._qty(), Decimal('10.3'))

    def test_cannot_remove_more_than_on_hand(self):
        with self.assertRaises(StockError):
            stock_svc.record_movement(self.item, 'out', '10.01')

    def test_rejects_zero_negative_and_garbage(self):
        for kind, value in (('in', '0'), ('in', '-1'), ('out', 'abc'), ('count', '-2'), ('in', 'NaN')):
            with self.subTest(kind=kind, value=value), self.assertRaises(StockError):
                stock_svc.record_movement(self.item, kind, value)

    def test_count_records_signed_delta(self):
        r = stock_svc.record_movement(self.item, 'count', '7', reason='stocktake')
        db.session.commit()
        self.assertEqual(r.movement.type, 'adjustment')
        self.assertEqual(r.movement.quantity, Decimal('-3'))
        self.assertEqual(self._qty(), Decimal('7'))

    def test_count_equal_to_balance_is_rejected(self):
        with self.assertRaises(StockError):
            stock_svc.record_movement(self.item, 'count', '10')

    def test_low_stock_crossing_detected_once(self):
        first = stock_svc.record_movement(self.item, 'out', '6')   # 10 → 4 (= reorder)
        second = stock_svc.record_movement(self.item, 'out', '1')  # 4 → 3
        self.assertTrue(first.crossed_low_stock)
        self.assertFalse(second.crossed_low_stock)

    def test_running_balance_rebuilds_history(self):
        for kind, q in (('in', '5'), ('out', '3'), ('count', '20')):
            stock_svc.record_movement(self.item, kind, q, reason=kind)
            db.session.commit()
        moves = StockTransaction.query.order_by(StockTransaction.created_at.desc(),
                                                StockTransaction.id.desc()).all()
        rows = stock_svc.with_running_balance(self.item, moves)
        self.assertEqual(rows[0]['after'], Decimal('20'))
        # oldest row's balance-before must be the original 10
        self.assertEqual(rows[-1]['after'] - rows[-1]['delta'], Decimal('10'))

    # ── Route ────────────────────────────────────────────────────────────────
    def test_stock_out_with_reason_and_note(self):
        resp = self._post(self.user, movement_type='out', quantity='2.5',
                          reason_code='used', note='Assay 42')
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self._qty(), Decimal('7.5'))
        mv = StockTransaction.query.one()
        self.assertEqual(mv.reason, 'Used in experiment / analysis — Assay 42')

    def test_other_reason_requires_note(self):
        resp = self._post(self.user, movement_type='in', quantity='1', reason_code='other')
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(self._qty(), Decimal('10'))

    def test_overdraw_is_refused_and_nothing_saved(self):
        resp = self._post(self.user, movement_type='out', quantity='11', reason_code='used')
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(StockTransaction.query.count(), 0)

    def test_stock_count_needs_approve_permission(self):
        self.assertEqual(self._post(self.user, movement_type='count', quantity='3',
                                    reason_code='stocktake').status_code, 400)
        self.assertEqual(self._post(self.admin, movement_type='count', quantity='3',
                                    reason_code='stocktake').status_code, 302)
        self.assertEqual(self._qty(), Decimal('3'))

    def test_edit_form_quantity_change_is_logged(self):
        cat = Category(organization_id=self.org.id, name='C')
        sup = Supplier(organization_id=self.org.id, name='S')
        db.session.add_all([cat, sup])
        db.session.commit()
        resp = self._client(self.admin).post(f'/inventory/edit/{self.item.id}', data={
            'name': 'Buffer', 'category_id': str(cat.id), 'supplier_id': str(sup.id),
            'quantity': '12', 'min_stock_level': '4'})
        self.assertEqual(resp.status_code, 302, resp.get_data(as_text=True)[:500])
        self.assertEqual(self._qty(), Decimal('12'))
        mv = StockTransaction.query.one()
        self.assertEqual((mv.type, mv.quantity), ('adjustment', Decimal('2')))

    def test_item_page_shows_ledger_and_figures(self):
        stock_svc.record_movement(self.item, 'out', '4', user_id=self.user.id, reason='Used')
        db.session.commit()
        html = self._client(self.admin).get(f'/inventory/view/{self.item.id}').get_data(as_text=True)
        self.assertIn('Stock history', html)
        self.assertIn('₹15.00', html)          # 6 × 2.50
        self.assertIn('Days of cover', html)
        self.assertIn('−4', html)


    # ── Delete confirmation ──────────────────────────────────────────────────
    def test_delete_buttons_carry_confirmation(self):
        html = self._client(self.admin).get(f'/inventory/view/{self.item.id}').get_data(as_text=True)
        self.assertIn('data-confirm-title="Delete this item?"', html)
        self.assertIn('data-confirm-match="Buffer"', html)     # has stock → type the name
        self.assertIn('id="confirmModal"', html)
        listing = self._client(self.admin).get('/inventory/').get_data(as_text=True)
        self.assertIn('data-confirm-ok="Delete item"', listing)
        self.assertNotIn('return confirm(', listing)

    def test_user_without_delete_permission_sees_no_delete(self):
        html = self._client(self.user).get(f'/inventory/view/{self.item.id}').get_data(as_text=True)
        self.assertNotIn('Delete item', html)

    def test_delete_keeps_purchase_order_lines(self):
        from app.models import PurchaseOrderItem, PurchaseRecord
        sup = Supplier(organization_id=self.org.id, name='S')
        db.session.add(sup)
        db.session.flush()
        po = PurchaseRecord(organization_id=self.org.id, supplier_id=sup.id, po_number='PO-9')
        db.session.add(po)
        db.session.flush()
        db.session.add(PurchaseOrderItem(purchase_record_id=po.id, inventory_item_id=self.item.id,
                                         quantity=1, unit_price=1, total_price=1))
        stock_svc.record_movement(self.item, 'out', '1', reason='x')
        db.session.commit()
        resp = self._client(self.admin).post(f'/inventory/delete/{self.item.id}')
        self.assertEqual(resp.status_code, 302)
        db.session.expire_all()
        self.assertIsNone(db.session.get(InventoryItem, self.item.id))
        line = PurchaseOrderItem.query.one()
        self.assertIsNone(line.inventory_item_id)
        self.assertEqual(line.item_name, 'Buffer')
        self.assertEqual(StockTransaction.query.count(), 0)

    def test_category_delete_is_a_post_form(self):
        cat = Category(organization_id=self.org.id, name='Empty')
        db.session.add(cat)
        db.session.commit()
        html = self._client(self.admin).get(f'/inventory/categories/view/{cat.id}').get_data(as_text=True)
        self.assertIn('method="POST"', html)
        self.assertIn('data-confirm-title="Delete category?"', html)


if __name__ == '__main__':
    unittest.main()
