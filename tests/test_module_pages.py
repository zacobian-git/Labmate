"""Requests, purchasing, projects, equipment and report pages: rendering, permissions and the bugs fixed on them."""
import json
import os
import tempfile
import unittest
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy.pool import StaticPool
from werkzeug.security import generate_password_hash

from app import create_app
from app.extensions import db
from app.models import (Category, InventoryItem, Membership, NewItemRequest, Organization, Profile,
                        PurchaseRecord, StockTransaction, Supplier, SystemSettings)


def datetime_now():
    return datetime.utcnow()


class ModulePagesBase(unittest.TestCase):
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
        self.admin = self._member('a@lab.org', 'admin', 'Ada Admin')
        self.user = self._member('u@lab.org', 'user', 'Uma User')
        self.other = self._member('o@lab.org', 'user', 'Oscar Other')
        self.cat = Category(organization_id=self.org.id, name='Solvents')
        self.sup = Supplier(organization_id=self.org.id, name='Acme Chemicals')
        self.sup2 = Supplier(organization_id=self.org.id, name='Beta Labs')
        db.session.add_all([self.cat, self.sup, self.sup2])
        db.session.commit()
        from tests.plan_helpers import grant_plan
        grant_plan(self.org)            # task boards and financial reports are paid-plan features

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()
        self.tmp.cleanup()

    def _member(self, email, role, name):
        p = Profile(id=uuid.uuid4(), email=email, full_name=name,
                    password_hash=generate_password_hash('pw'), is_verified=True)
        db.session.add(p)
        db.session.flush()
        db.session.add(Membership(user_id=p.id, organization_id=self.org.id, role=role))
        return p

    def _req(self, name, who, status='new', qty=2, price=10, sup=None, urgency='normal'):
        r = NewItemRequest(organization_id=self.org.id, item_name=name, quantity=qty, unit_price=price,
                           tax=0, requester_id=who.id, status=status, category_id=self.cat.id,
                           supplier_id=(sup or self.sup).id, urgency=urgency, reason='Need it')
        db.session.add(r)
        db.session.commit()
        return r

    def _client(self, who=None):
        c = self.app.test_client()
        with c.session_transaction() as s:
            s['user_id'] = str((who or self.admin).id)
            s['organization_id'] = str(self.org.id)
        return c

    def _get(self, url, who=None, status=200):
        resp = self._client(who).get(url)
        self.assertEqual(resp.status_code, status, url)
        return resp.get_data(as_text=True)


class RequestPagesTests(ModulePagesBase):
    def test_list_summary_and_actions_for_approver(self):
        self._req('Acetone', self.user, urgency='critical')
        self._req('Gloves', self.other, status='approved', qty=4, price=25)
        html = self._get('/requests/item-requests')
        self.assertIn('Acetone', html)
        self.assertIn('Gloves', html)
        self.assertIn('₹120.00', html)                        # 2×10 + 4×25 open value
        self.assertIn('Approve Acetone', html)                 # inline approve
        self.assertIn('class="form-check-input req-check"', html)   # approved rows selectable for a PO
        self.assertIn('data-list-field="requester"', html)
        self.assertNotIn('<style', html.split('<main')[-1])    # no page-level CSS

    def test_requester_sees_only_own_requests(self):
        mine = self._req('Acetone', self.user)
        theirs = self._req('Gloves', self.other)
        html = self._get('/requests/item-requests', self.user)
        self.assertIn('Acetone', html)
        self.assertNotIn('Gloves', html)
        self.assertNotIn('Approve Acetone', html)
        self._get(f'/requests/item-requests/{mine.id}', self.user)
        self.assertEqual(self._client(self.user).get(f'/requests/item-requests/{theirs.id}').status_code, 302)

    def test_detail_page_shows_cost_stock_and_decision(self):
        db.session.add(InventoryItem(organization_id=self.org.id, name='acetone', quantity=Decimal('7')))
        db.session.commit()
        r = self._req('Acetone', self.user, qty=3, price=Decimal('10.25'))
        html = self._get(f'/requests/item-requests/{r.id}')
        self.assertIn('This request needs a decision', html)
        self.assertIn('₹30.75', html)
        self.assertIn('7 already in stock', html)
        self.assertNotIn('Rs.', html)

    def test_create_validates_and_keeps_input(self):
        resp = self._client(self.user).post('/requests/item-requests/create', data={
            'item_indices': '1,2',
            'item_name_1': 'Gloves', 'category_id_1': str(self.cat.id), 'vendor_id_1': str(self.sup.id),
            'quantity_1': '-3', 'reason_1': 'Run out',
            'item_name_2': 'Tips', 'category_id_2': str(self.cat.id), 'vendor_id_2': str(uuid.uuid4()),
            'quantity_2': '5', 'reason_2': 'Run out'})
        self.assertEqual(resp.status_code, 400)
        html = resp.get_data(as_text=True)
        self.assertIn('Must be greater than zero.', html)
        self.assertIn('Choose a vendor.', html)
        self.assertIn('value="Gloves"', html)
        self.assertEqual(NewItemRequest.query.count(), 0)

    def test_create_batch_and_ignore_blank_rows(self):
        resp = self._client(self.user).post('/requests/item-requests/create', data={
            'item_indices': '1,3',
            'item_name_1': 'Gloves', 'category_id_1': str(self.cat.id), 'vendor_id_1': str(self.sup.id),
            'quantity_1': '2.5', 'unit_price_1': '4', 'tax_1': '18', 'urgency_1': 'high',
            'reason_1': 'Run out', 'project_id_1': '0'})
        self.assertEqual(resp.status_code, 302)
        req = NewItemRequest.query.one()
        self.assertEqual((req.quantity, req.urgency, req.tax), (Decimal('2.5'), 'high', Decimal('18')))

    def test_create_rejects_vendor_from_another_org(self):
        org2 = Organization(name='Other', slug='other')
        db.session.add(org2)
        db.session.flush()
        foreign = Supplier(organization_id=org2.id, name='Elsewhere')
        db.session.add(foreign)
        db.session.commit()
        resp = self._client(self.user).post('/requests/item-requests/create', data={
            'item_indices': '1', 'item_name_1': 'Gloves', 'category_id_1': str(self.cat.id),
            'vendor_id_1': str(foreign.id), 'quantity_1': '1', 'reason_1': 'x'})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(NewItemRequest.query.count(), 0)

    def test_edit_form_loads_name_and_saves_project_and_company(self):
        r = self._req('Acetone', self.user)
        html = self._get(f'/requests/item-requests/{r.id}/edit', self.user)
        self.assertIn('value="Acetone"', html)
        resp = self._client(self.user).post(f'/requests/item-requests/{r.id}/edit', data={
            'name': 'Acetone HPLC', 'category_id': str(self.cat.id), 'supplier_id': str(self.sup.id),
            'quantity': '3', 'urgency': 'normal', 'reason': 'More', 'company': 'Sigma', 'project_id': '0'})
        self.assertEqual(resp.status_code, 302)
        db.session.expire_all()
        r = db.session.get(NewItemRequest, r.id)
        self.assertEqual((r.item_name, r.company), ('Acetone HPLC', 'Sigma'))

    def test_po_from_request_is_not_duplicated(self):
        r = self._req('Acetone', self.user, status='approved')
        c = self._client()
        c.get(f'/requests/item-requests/{r.id}/create-po')
        c.get(f'/requests/item-requests/{r.id}/create-po')
        self.assertEqual(PurchaseRecord.query.count(), 1)
        # …and a request with a PO can no longer be deleted
        c.post(f'/requests/item-requests/{r.id}/delete')
        self.assertIsNotNone(db.session.get(NewItemRequest, r.id))

    def test_bulk_po_skips_requests_that_are_not_approved(self):
        a = self._req('Acetone', self.user, status='approved')
        n = self._req('Gloves', self.user, status='new')
        resp = self._client().get(f'/requests/item-requests/purchase-order-request?request_ids={a.id},{n.id}')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn('Acetone', html)
        self.assertIn('1 request(s) skipped', html)

    def test_add_to_inventory_goes_through_the_ledger(self):
        r = self._req('Acetone', self.user, status='received', qty=4, price=12)
        html = self._get(f'/requests/item-requests/{r.id}/add-to-inventory')
        self.assertIn('value="Acetone"', html)
        resp = self._client().post(f'/requests/item-requests/{r.id}/add-to-inventory', data={
            'name': 'Acetone', 'category_id': str(self.cat.id), 'supplier_id': str(self.sup.id),
            'location_id': '', 'quantity': '4', 'unit_price': '12', 'min_stock_level': '1'})
        self.assertEqual(resp.status_code, 302)
        item = InventoryItem.query.filter_by(name='Acetone').one()
        self.assertEqual(item.quantity, Decimal('4'))
        self.assertEqual(StockTransaction.query.filter_by(inventory_item_id=item.id).count(), 1)
        self.assertEqual(db.session.get(NewItemRequest, r.id).status, 'completed')

    def test_add_to_existing_item_adds_stock(self):
        from app.services import stock as stock_svc
        item = InventoryItem(organization_id=self.org.id, name='Acetone', quantity=0)
        db.session.add(item)
        db.session.flush()
        stock_svc.record_movement(item, 'in', 3, reason='Opening balance', lock=False)
        db.session.commit()
        r = self._req('acetone', self.user, status='received', qty=2)
        self.assertIn('Already in inventory', self._get(f'/requests/item-requests/{r.id}/add-to-inventory'))
        self._client().post(f'/requests/item-requests/{r.id}/add-to-inventory',
                            data={'name': 'acetone', 'quantity': '2', 'min_stock_level': '1'})
        db.session.expire_all()
        self.assertEqual(db.session.get(InventoryItem, item.id).quantity, Decimal('5'))
        self.assertEqual(InventoryItem.query.count(), 1)

    def test_close_received_request_without_stock(self):
        r = self._req('Acetone', self.user, status='received')
        self._client().post(f'/requests/item-requests/{r.id}/add-to-inventory', data={'action': 'skip'})
        self.assertEqual(db.session.get(NewItemRequest, r.id).status, 'completed')
        self.assertEqual(InventoryItem.query.count(), 0)


class PurchasingPagesTests(ModulePagesBase):
    def _po(self, status='draft', total=100, number='PO-1', sup=None):
        po = PurchaseRecord(organization_id=self.org.id, supplier_id=(sup or self.sup).id, po_number=number,
                            status=status, total=total, total_amount=total, subtotal=total)
        db.session.add(po)
        db.session.commit()
        return po

    def _bill(self, po=None, total=100, status='pending', paid=0, number='B-1'):
        from app.models import Bill
        b = Bill(organization_id=self.org.id, supplier_id=self.sup.id, purchase_record_id=po.id if po else None,
                 date=date.today(), bill_number=number, total_amount=total, payment_status=status, amount_paid=paid)
        db.session.add(b)
        db.session.commit()
        return b

    def test_po_list_summary_and_filters(self):
        self._po('submitted', 250, 'PO-OPEN')
        self._po('draft', 40, 'PO-DRAFT')
        rec = self._po('received', 60, 'PO-REC')
        html = self._get('/purchasing/purchase-orders')
        self.assertIn('₹250.00 outstanding', html)
        self.assertIn('Needs a bill', html)                         # received without a bill
        self.assertIn(f'/purchasing/bills/add?po_id={rec.id}', html)
        self.assertNotIn('Rs.', html)

    def test_cancelling_a_po_releases_its_requests(self):
        r = self._req('Acetone', self.user, status='approved')
        self._client().get(f'/requests/item-requests/{r.id}/create-po')
        po = PurchaseRecord.query.one()
        self._client().post(f'/purchasing/purchase-orders/send/{po.id}')
        db.session.expire_all()
        self.assertEqual(db.session.get(NewItemRequest, r.id).status, 'ordered')
        self._client().post(f'/purchasing/purchase-orders/cancel/{po.id}')
        db.session.expire_all()
        r = db.session.get(NewItemRequest, r.id)
        self.assertEqual((r.status, r.purchase_record_id), ('approved', None))

    def test_deleting_a_draft_po_releases_its_requests(self):
        r = self._req('Acetone', self.user, status='approved')
        self._client().get(f'/requests/item-requests/{r.id}/create-po')
        po = PurchaseRecord.query.one()
        self._client().post(f'/purchasing/purchase-orders/delete/{po.id}')
        db.session.expire_all()
        self.assertEqual(PurchaseRecord.query.count(), 0)
        self.assertIsNone(db.session.get(NewItemRequest, r.id).purchase_record_id)

    def test_po_detail_shows_requests_bills_and_quotation(self):
        r = self._req('Acetone', self.user, status='approved')
        self._client().get(f'/requests/item-requests/{r.id}/create-po')
        po = PurchaseRecord.query.one()
        po.quotation_number = 'Q-778'
        db.session.commit()
        self._bill(po, total=Decimal('20.00'), status='partial', paid=5)
        html = self._get(f'/purchasing/purchase-orders/view/{po.id}')
        self.assertIn('Q-778', html)
        self.assertIn('Requests on this order', html)
        self.assertIn('₹15.00', html)                                # outstanding on the bill

    def test_po_pdf_figures_add_up(self):
        from decimal import Decimal as D
        from app.services.pdf import compute_po
        fig = compute_po([{'quantity': 1.5, 'unit_price': 89.99, 'tax': 12},     # 134.985 → 134.99, tax 16.20
                          {'quantity': 3, 'unit_price': 333.33, 'tax': 0},
                          {'quantity': 2, 'unit_price': 1234.5, 'tax': 18}], shipping=450, round_off=-0.4)
        self.assertEqual([l['taxable'] for l in fig['lines']], [D('134.99'), D('999.99'), D('2469.00')])
        self.assertEqual(fig['tax'], D('16.20') + D('444.42'))
        self.assertEqual(fig['grand'], fig['taxable'] + fig['tax'] + D('450') - D('0.4'))
        self.assertEqual(sum(l['amount'] for l in fig['lines']), fig['taxable'] + fig['tax'])

    def test_po_pdf_tax_split_and_words(self):
        from app.services.pdf import amount_in_words, tax_mode, _group, _split
        from decimal import Decimal as D
        self.assertEqual(tax_mode('INR', '36AAACA9876K1Z2', '36AABCC1234F1Z5'), 'intra')
        self.assertEqual(tax_mode('INR', '27AAACA9876K1Z2', '36AABCC1234F1Z5'), 'inter')
        self.assertEqual(tax_mode('INR', 'not-a-gstin', '36AABCC1234F1Z5'), 'gst')
        self.assertEqual(tax_mode('USD', '27AAACA9876K1Z2', '36AABCC1234F1Z5'), 'tax')
        self.assertEqual(sum(_split(D('0.05'))), D('0.05'))
        self.assertEqual(_group(D('1234567.5'), True), '12,34,567.50')
        self.assertEqual(_group(D('1234567.5'), False), '1,234,567.50')
        self.assertEqual(amount_in_words(D('804359.19')),
                         'Rupees Eight Lakh Four Thousand Three Hundred Fifty-Nine and Nineteen Paise Only')
        self.assertEqual(amount_in_words(D('1000000'), 'USD'), 'US Dollars One Million Only')

    def test_po_pdf_downloads_with_special_characters(self):
        po = self._po(number='PO-PDF')
        po.items_json = json.dumps([{'item_name': 'Ethanol <99.9%> & HPLC', 'company': 'R&D Co',
                                     'quantity': 2, 'unit_price': 10, 'tax': 18}])
        po.notes = 'Keep < 4 °C & dry'
        db.session.commit()
        resp = self._client().get(f'/purchasing/purchase-orders/download/{po.id}')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.mimetype, 'application/pdf')
        self.assertTrue(resp.data.startswith(b'%PDF'))

    def test_receiving_a_po_goes_through_the_ledger(self):
        import json
        item = InventoryItem(organization_id=self.org.id, name='Acetone', quantity=Decimal('2'),
                             category_id=self.cat.id, supplier_id=self.sup.id)
        db.session.add(item)
        db.session.commit()
        po = self._po('submitted', 50)
        po.items_json = json.dumps([{'item_name': 'Acetone', 'quantity': 3, 'unit_price': 10,
                                     'item_id': str(item.id)}])
        db.session.commit()
        self.assertIn('Add to inventory', self._get(f'/purchasing/purchase-orders/receive/{po.id}/confirm'))
        form = self._get(f'/purchasing/purchase-orders/receive/{po.id}/inventory')
        self.assertIn('In inventory', form)
        import re
        data = {m.group(1): m.group(2) for m in re.finditer(r'name="([^"]+)"[^>]*value="([^"]*)"', form)}
        data.update({k: v for k, v in re.findall(r'<select[^>]*name="([^"]+)"[^>]*>\s*(?:<option[^>]*>[^<]*</option>\s*)*?<option selected value="([^"]*)"', form)})
        resp = self._client().post(f'/purchasing/purchase-orders/receive/{po.id}/inventory', data=data)
        self.assertEqual(resp.status_code, 302, resp.get_data(as_text=True)[:2000])
        db.session.expire_all()
        self.assertEqual(db.session.get(InventoryItem, item.id).quantity, Decimal('5'))
        tx = StockTransaction.query.filter_by(inventory_item_id=item.id).one()
        self.assertEqual((tx.quantity, tx.type), (Decimal('3'), 'inbound'))

    def test_bills_summary_counts_only_real_balances(self):
        po = self._po('received', 100)
        self._bill(po, total=100, status='partial', paid=30)
        self._po('cancelled', 999, 'PO-X')                           # never counted
        self._po('draft', 500, 'PO-D')
        html = self._get('/purchasing/bills')
        self.assertIn('₹70.00', html)
        self.assertNotIn('₹1,569', html)
        self.assertIn('Mark paid', html)

    def test_partial_payment_needs_an_amount_and_totals_validate(self):
        base = {'supplier_id': str(self.sup.id), 'purchase_record_id': '0', 'date': date.today().isoformat(),
                'bill_number': 'INV-9', 'total_amount': '100', 'tax': '0', 'shipping': '0'}
        resp = self._client().post('/purchasing/bills/add', data=dict(base, payment_status='partial', amount_paid=''))
        self.assertEqual(resp.status_code, 400)
        self.assertIn('Enter how much has been paid.', resp.get_data(as_text=True))
        resp = self._client().post('/purchasing/bills/add', data=dict(base, total_amount='-5', payment_status='pending'))
        self.assertEqual(resp.status_code, 400)
        from app.models import Bill
        self.assertEqual(Bill.query.count(), 0)
        resp = self._client().post('/purchasing/bills/add', data=dict(base, subtotal='80', tax='10', shipping='5',
                                                                       total_amount='80', payment_status='pending'))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(Bill.query.one().total_amount, Decimal('95.00'))

    def test_bill_forms_render(self):
        b = self._bill(self._po('received', 100))
        self.assertIn('Add bill', self._get('/purchasing/bills/add'))
        self.assertIn('Save changes', self._get(f'/purchasing/bills/edit/{b.id}'))
        self.assertIn('Mark paid', self._get(f'/purchasing/bills/view/{b.id}'))

    def test_mark_bill_paid(self):
        b = self._bill(total=40, status='pending')
        self._client().post(f'/purchasing/bills/{b.id}/mark-paid')
        db.session.expire_all()
        from app.models import Bill
        b = db.session.get(Bill, b.id)
        self.assertEqual((b.payment_status, b.amount_paid, b.payment_date), ('paid', Decimal('40'), date.today()))
        # read-only users cannot
        b2 = self._bill(total=10, number='B-2')
        self.assertEqual(self._client(self.user).post(f'/purchasing/bills/{b2.id}/mark-paid').status_code, 302)
        self.assertEqual(db.session.get(Bill, b2.id).payment_status, 'pending')

    def test_vendor_pages(self):
        self._po('submitted', 120)
        self._bill(total=50)
        html = self._get(f'/purchasing/vendors/view/{self.sup.id}')     # used to crash with a pending bill
        self.assertIn('₹120.00', html)
        self.assertIn('₹50.00', html)
        listing = self._get('/purchasing/vendors')
        self.assertIn('Acme Chemicals', listing)
        self.assertNotIn("confirm('", listing)
        self._get(f'/purchasing/vendors/items/{self.sup.id}')           # used to crash on url_for
        self.assertIn('Save changes', self._get(f'/purchasing/vendors/edit/{self.sup.id}'))
        self.assertIn('Add vendor', self._get('/purchasing/vendors/add'))

    def test_vendor_rename_cannot_duplicate(self):
        resp = self._client().post(f'/purchasing/vendors/edit/{self.sup2.id}', data={'name': 'acme chemicals'})
        self.assertEqual(resp.status_code, 400)
        self.assertIn('Another vendor already has this name.', resp.get_data(as_text=True))


class EquipmentPagesTests(ModulePagesBase):
    def setUp(self):
        super().setUp()
        from app.models import Equipment
        self.eq = Equipment(organization_id=self.org.id, name='HPLC', serial_num='SN-1', is_active=True,
                            next_maint=date.today() - timedelta(days=3))
        db.session.add(self.eq)
        db.session.commit()

    def _book(self, who, day, start, end, **extra):
        return self._client(who).post(f'/equipment/book/{self.eq.id}',
                                      data=dict(date=day, start_time=start, end_time=end, purpose='Run', **extra))

    def test_list_and_detail_flag_overdue_service(self):
        html = self._get('/equipment/')
        self.assertIn('Service overdue', html)
        self.assertIn('HPLC', html)
        view = self._get(f'/equipment/view/{self.eq.id}')
        self.assertIn('Service overdue', view)
        self.assertIn('Log maintenance', view)
        self.assertNotIn('Log maintenance', self._get(f'/equipment/view/{self.eq.id}', self.user))

    def test_booking_validation_and_overlap(self):
        from app.models import EquipmentBooking
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        self.assertEqual(self._book(self.user, 'nonsense', '10:00', '11:00').status_code, 302)   # no 500
        self._book(self.user, tomorrow, '11:00', '10:00')                                         # end before start
        self._book(self.user, (date.today() - timedelta(days=2)).isoformat(), '10:00', '11:00')  # past
        self.assertEqual(EquipmentBooking.query.count(), 0)
        self._book(self.user, tomorrow, '10:00', '11:00')
        self._book(self.other, tomorrow, '10:30', '12:00')                                        # overlaps
        self.assertEqual(EquipmentBooking.query.count(), 1)
        html = self._get(f'/equipment/view/{self.eq.id}', self.user)
        self.assertIn('Uma User', html)

    def test_cannot_book_out_of_service_equipment(self):
        from app.models import EquipmentBooking
        self.eq.is_active = False
        db.session.commit()
        self._book(self.user, (date.today() + timedelta(days=1)).isoformat(), '10:00', '11:00')
        self.assertEqual(EquipmentBooking.query.count(), 0)

    def test_cancel_own_booking_only(self):
        from app.models import EquipmentBooking
        self._book(self.user, (date.today() + timedelta(days=1)).isoformat(), '10:00', '11:00')
        b = EquipmentBooking.query.one()
        self._client(self.other).post(f'/equipment/booking/{b.id}/cancel')
        self.assertEqual(db.session.get(EquipmentBooking, b.id).status, 'active')
        self._client(self.user).post(f'/equipment/booking/{b.id}/cancel')
        db.session.expire_all()
        self.assertEqual(db.session.get(EquipmentBooking, b.id).status, 'cancelled')

    def test_log_maintenance_updates_schedule(self):
        from app.models import Equipment, EquipmentMaintenance
        nxt = (date.today() + timedelta(days=180)).isoformat()
        self._client().post(f'/equipment/maintenance/{self.eq.id}', data={
            'date_performed': date.today().isoformat(), 'next_maint': nxt, 'cost': '1500', 'notes': 'Calibrated'})
        db.session.expire_all()
        eq = db.session.get(Equipment, self.eq.id)
        self.assertEqual((eq.last_maint, eq.next_maint.isoformat()), (date.today(), nxt))
        self.assertEqual(EquipmentMaintenance.query.one().notes, 'Calibrated')
        self.assertIn('Calibrated', self._get(f'/equipment/view/{self.eq.id}'))
        self.assertEqual(self._client(self.user).post(f'/equipment/maintenance/{self.eq.id}', data={}).status_code, 302)
        self.assertEqual(EquipmentMaintenance.query.count(), 1)

    def test_add_form_validates(self):
        from app.models import Equipment
        resp = self._client().post('/equipment/add', data={'name': '', 'last_maint': 'bad'})
        self.assertEqual(resp.status_code, 400)
        self.assertIn('Enter a name.', resp.get_data(as_text=True))
        resp = self._client().post('/equipment/add', data={'name': 'hplc'})
        self.assertIn('Another instrument already has this name.', resp.get_data(as_text=True))
        resp = self._client().post('/equipment/add', data={'name': 'Centrifuge', 'is_active': 'on',
                                                           'next_maint': (date.today() + timedelta(days=9)).isoformat()})
        self.assertEqual(resp.status_code, 302)
        self.assertIn('Service due soon', self._get('/equipment/'))
        self.assertEqual(Equipment.query.count(), 2)
        self.assertIn('Save changes', self._get(f'/equipment/edit/{self.eq.id}'))


class ProjectPagesTests(ModulePagesBase):
    def _project(self, name, members=()):
        from app.models import Project, TaskColumn
        pr = Project(organization_id=self.org.id, name=name)
        pr.assignees = list(members)
        db.session.add(pr)
        db.session.flush()
        cols = [TaskColumn(organization_id=self.org.id, project_id=pr.id, name=n, position=i)
                for i, n in enumerate(['To Do', 'Done'])]
        db.session.add_all(cols)
        db.session.commit()
        return pr, cols

    def test_list_shows_progress_and_respects_membership(self):
        from app.models import Task
        pr, (todo, done) = self._project('Stability study', [self.user])
        self._project('Secret', [])
        db.session.add_all([
            Task(organization_id=self.org.id, project_id=pr.id, column_id=done.id, title='A'),
            Task(organization_id=self.org.id, project_id=pr.id, column_id=todo.id, title='B',
                 due_date=datetime_now() - timedelta(days=2))])
        db.session.commit()
        html = self._get('/projects/', self.user)
        self.assertIn('Stability study', html)
        self.assertNotIn('Secret', html)
        self.assertIn('1 of 2 tasks done', html)
        self.assertIn('1 overdue', html)
        self.assertNotIn('deleteProject', html.split('function deleteProject')[0])   # members cannot delete
        admin_html = self._get('/projects/')
        self.assertIn(f"""onclick='deleteProject("{pr.id}")'""", admin_html)   # quoting must not break the attribute

    def test_member_creating_a_project_is_added_to_it(self):
        from app.models import Project
        self._client(self.user).post('/projects/create', data={'name': 'Mine'})
        pr = Project.query.filter_by(name='Mine').one()
        self.assertIn(self.user.id, [a.id for a in pr.assignees])

    def test_only_members_edit_and_only_admins_delete(self):
        from app.models import Project
        pr, _ = self._project('Team', [self.user])
        c = self._client(self.other)
        self.assertEqual(c.put(f'/projects/{pr.id}', json={'name': 'Hijacked'}).status_code, 403)
        self.assertEqual(self._client(self.user).put(f'/projects/{pr.id}', json={'name': 'Renamed'}).status_code, 200)
        self.assertEqual(self._client(self.user).put(f'/projects/{pr.id}', json={'name': ' '}).status_code, 400)
        self.assertEqual(self._client(self.user).delete(f'/projects/{pr.id}').status_code, 403)
        self.assertEqual(self._client().delete(f'/projects/{pr.id}').status_code, 200)
        self.assertEqual(Project.query.count(), 0)

    def test_admin_deletes_project_linked_to_requests_orders_and_sub_projects(self):
        from app.models import Project, Task
        pr, (todo, _) = self._project('Linked')
        sub, _ = self._project('Child')
        sub.parent_id = pr.id
        req = self._req('Acetone', self.user)
        req.project_id = pr.id
        po = PurchaseRecord(organization_id=self.org.id, supplier_id=self.sup.id, po_number='PO-L',
                            status='draft', total=10, total_amount=10, subtotal=10, project_id=pr.id)
        db.session.add_all([po, Task(organization_id=self.org.id, project_id=pr.id, column_id=todo.id, title='T')])
        db.session.commit()
        ids = (req.id, po.id, sub.id)

        resp = self._client().delete(f'/projects/{pr.id}')
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        db.session.expire_all()
        self.assertIsNone(db.session.get(Project, pr.id))
        self.assertEqual(Task.query.count(), 0)
        self.assertIsNone(db.session.get(NewItemRequest, ids[0]).project_id)   # records kept, unlinked
        self.assertIsNone(db.session.get(PurchaseRecord, ids[1]).project_id)
        self.assertIsNone(db.session.get(Project, ids[2]).parent_id)           # sub-project becomes top-level

    def test_assignees_and_parent_must_belong_to_the_org(self):
        from app.models import Project
        org2 = Organization(name='Other', slug='other')
        db.session.add(org2)
        db.session.flush()
        outsider = Profile(id=uuid.uuid4(), email='x@else.org', full_name='X', password_hash='x')
        foreign = Project(organization_id=org2.id, name='Foreign')
        db.session.add_all([outsider, foreign])
        db.session.commit()
        self._client().post('/projects/create', data={'name': 'Sub', 'parent_id': str(foreign.id)})
        self.assertIsNone(Project.query.filter_by(name='Sub').first())
        self._client().post('/projects/create', data={'name': 'Mixed', 'assignee_ids': [str(outsider.id), str(self.user.id)]})
        pr = Project.query.filter_by(name='Mixed').one()
        self.assertEqual([a.id for a in pr.assignees], [self.user.id])

    def test_task_list_view(self):
        from app.models import Task
        pr, (todo, done) = self._project('Study', [self.user])
        t = Task(organization_id=self.org.id, project_id=pr.id, column_id=todo.id, title='Prepare buffers', priority='urgent')
        t.assignees = [self.user]
        db.session.add(t)
        db.session.commit()
        html = self._get(f'/projects/{pr.id}/tasks/list', self.user)
        self.assertIn('Prepare buffers', html)
        self.assertIn('Urgent', html)
        self.assertNotIn('under construction', html)
        self.assertIn('Board', self._get(f'/projects/{pr.id}/tasks/board', self.user))


class FinancialReportTests(ModulePagesBase):
    def test_report_figures_and_periods(self):
        from app.models import Bill
        sent = PurchaseRecord(organization_id=self.org.id, supplier_id=self.sup.id, po_number='PO-S',
                              status='submitted', total=300, total_amount=300)
        cancelled = PurchaseRecord(organization_id=self.org.id, supplier_id=self.sup2.id, po_number='PO-C',
                                   status='cancelled', total=900, total_amount=900)
        db.session.add_all([sent, cancelled])
        db.session.flush()
        db.session.add_all([
            Bill(organization_id=self.org.id, supplier_id=self.sup.id, date=date.today(), bill_number='B1',
                 total_amount=100, payment_status='partial', amount_paid=40, payment_date=date.today()),
            Bill(organization_id=self.org.id, supplier_id=self.sup.id, date=date.today() - timedelta(days=100),
                 bill_number='B2', total_amount=50, payment_status='pending')])
        db.session.commit()
        html = self._get('/purchasing/reports/financial')
        self.assertIn('₹110.00', html)          # owed: 60 + 50
        self.assertIn('₹300.00', html)          # committed: the sent order, not the cancelled one
        self.assertNotIn('₹900', html)
        self.assertIn('Over 90 days', html)
        for n in (3, 6, 24):
            self.assertEqual(self._client().get(f'/purchasing/reports/financial?months={n}').status_code, 200)
        self.assertEqual(self._client().get('/purchasing/reports/financial?months=abc').status_code, 200)
        csv_resp = self._client().get('/purchasing/reports/financial?format=csv&months=3')
        self.assertEqual(csv_resp.mimetype, 'text/csv')
        lines = csv_resp.get_data(as_text=True).splitlines()
        self.assertEqual(lines[0], 'Month,Billed,Paid')
        self.assertEqual(len({l.split(',')[0] for l in lines[1:4]}), 3)   # three distinct calendar months
        self.assertEqual(self._client(self.user).get('/purchasing/reports/financial').status_code, 302)


if __name__ == '__main__':
    unittest.main()
