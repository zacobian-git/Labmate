import hashlib
import json
import os
import re
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO
from unittest.mock import patch

from sqlalchemy.pool import StaticPool

from app import create_app
from app.extensions import db
from app.models import (Category, InventoryItem, Membership, NewItemRequest, Project,
                        Organization, Profile, PurchaseRecord, StockTransaction,
                        Supplier, SupplierDeliveryUpdate, SupplierInvoice,
                        LabVendorLink, VendorAccount, VendorUser)
from werkzeug.security import generate_password_hash


class SupplierPortalTests(unittest.TestCase):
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
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()

        self.org = Organization(name='Test Lab', slug='test-lab')
        db.session.add(self.org)
        db.session.flush()
        self.supplier = Supplier(
            organization_id=self.org.id,
            name='Northwind Scientific',
            contact_person='Alex Supplier',
            email='supplier@example.com',
        )
        db.session.add(self.supplier)
        db.session.flush()
        self.visible_po = PurchaseRecord(
            organization_id=self.org.id,
            supplier_id=self.supplier.id,
            po_number='PO-SENT-1',
            status='submitted',
            total_amount=125.50,
        )
        self.draft_po = PurchaseRecord(
            organization_id=self.org.id,
            supplier_id=self.supplier.id,
            po_number='PO-DRAFT-1',
            status='draft',
            total_amount=40,
        )
        self.other_supplier = Supplier(
            organization_id=self.org.id,
            name='Other Supplier',
            email='other@example.com',
        )
        db.session.add_all([self.visible_po, self.draft_po, self.other_supplier])
        db.session.flush()
        self.other_po = PurchaseRecord(
            organization_id=self.org.id,
            supplier_id=self.other_supplier.id,
            po_number='PO-OTHER-1',
            status='submitted',
            total_amount=80,
        )
        db.session.add(self.other_po)
        db.session.flush()
        # Northwind is a verified marketplace vendor linked to this lab.
        self.vendor = VendorAccount(id=uuid.uuid4(), business_name='Northwind Scientific', slug='northwind',
                                    contact_person='Alex Supplier', email='supplier@example.com',
                                    phone='+919876543210', status='verified')
        self.vendor_user = VendorUser(id=uuid.uuid4(), vendor_id=self.vendor.id, email='supplier@example.com',
                                      full_name='Alex Supplier', is_owner=True,
                                      password_hash=generate_password_hash('SupplierPass123'),
                                      email_verified_at=datetime.now(timezone.utc))
        db.session.add_all([self.vendor, self.vendor_user])
        db.session.flush()
        self.supplier.vendor_id = self.vendor.id
        now = datetime.now(timezone.utc)
        db.session.add(LabVendorLink(organization_id=self.org.id, vendor_id=self.vendor.id,
                                     supplier_id=self.supplier.id, status='accepted', requested_at=now,
                                     responded_at=now, expires_at=now))
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()
        self.upload_dir.cleanup()

    def _vendor_login(self):
        response = self.client.post('/vendor/login', data={
            'email': 'supplier@example.com', 'password': 'SupplierPass123'})
        self.assertEqual(response.status_code, 302)
        self.assertIn('/vendor/dashboard', response.location)

    def test_vendor_portal_lists_linked_orders_and_hides_drafts(self):
        self._vendor_login()
        response = self.client.get('/vendor/orders')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'PO-SENT-1', response.data)
        self.assertNotIn(b'PO-DRAFT-1', response.data)
        self.assertNotIn(b'PO-OTHER-1', response.data)
        self.assertEqual(self.client.get('/vendor/dashboard').status_code, 200)

    def test_vendor_email_cannot_sign_in_to_the_lab_app(self):
        response = self.client.post('/login', data={
            'email': 'supplier@example.com', 'password': 'SupplierPass123'})
        self.assertNotEqual(response.status_code, 302)
        with self.client.session_transaction() as session:
            self.assertNotIn('user_id', session)

    def test_old_supplier_portal_links_redirect_to_vendor_portal(self):
        register = self.client.get('/supplier/register/some-old-token')
        self.assertEqual(register.status_code, 301)
        self.assertIn('/vendor/register', register.location)
        dashboard = self.client.get('/supplier/dashboard')
        self.assertIn('/vendor/login', dashboard.location)
        self.assertEqual(self.client.post(f'/purchasing/vendors/{self.supplier.id}/invite').status_code, 404)

    def test_vendor_access_is_scoped_and_lab_routes_need_a_lab_session(self):
        self._vendor_login()
        own_order = self.client.get(f'/vendor/orders/{self.visible_po.id}')
        draft = self.client.get(f'/vendor/orders/{self.draft_po.id}')
        other_order = self.client.get(f'/vendor/orders/{self.other_po.id}')
        internal_page = self.client.get('/purchasing/vendors')

        self.assertEqual(own_order.status_code, 200)
        self.assertEqual(draft.status_code, 404)
        self.assertEqual(other_order.status_code, 404)
        self.assertEqual(internal_page.status_code, 302)
        self.assertTrue(internal_page.location.startswith('/login'))

    def test_vendor_delivery_update_is_visible_on_lab_purchase_orders(self):
        user = Profile(
            id=uuid.uuid4(),
            full_name='Lab User',
            email='lab-user@example.com',
            password_hash='unused',
            org_id=self.org.id,
        )
        old_update = SupplierDeliveryUpdate(
            purchase_record_id=self.visible_po.id,
            supplier_id=self.supplier.id,
            status='processing',
            tracking_number='TRACK-OLD',
            created_at=datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc),
        )
        latest_update = SupplierDeliveryUpdate(
            purchase_record_id=self.visible_po.id,
            supplier_id=self.supplier.id,
            status='shipped',
            tracking_number='TRACK-LATEST',
            expected_date=datetime(2026, 12, 10).date(),
            note='Dispatched from warehouse',
            created_at=datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc),
        )
        db.session.add_all([user, old_update, latest_update])
        db.session.flush()
        db.session.add(Membership(
            user_id=user.id,
            organization_id=self.org.id,
            role='user',
        ))
        db.session.commit()
        with self.client.session_transaction() as session:
            session['user_id'] = str(user.id)
            session['organization_id'] = str(self.org.id)

        list_page = self.client.get('/purchasing/purchase-orders')
        detail_page = self.client.get(
            f'/purchasing/purchase-orders/view/{self.visible_po.id}'
        )
        dashboard_page = self.client.get('/')

        self.assertEqual(list_page.status_code, 200)
        self.assertIn(b'Shipped', list_page.data)
        self.assertIn(b'TRACK-LATEST', list_page.data)
        self.assertIn(b'125.50', list_page.data)
        self.assertNotIn(b'TRACK-OLD', list_page.data)
        self.assertEqual(detail_page.status_code, 200)
        detail_html = detail_page.data.decode()
        self.assertIn('125.50', detail_html)
        self.assertIn('Dispatched from warehouse', detail_html)
        self.assertIn('TRACK-OLD', detail_html)
        self.assertIn('TRACK-LATEST', detail_html)
        self.assertLess(detail_html.index('TRACK-LATEST'), detail_html.index('TRACK-OLD'))
        self.assertEqual(dashboard_page.status_code, 200)
        self.assertIn(b'TRACK-LATEST', dashboard_page.data)
        self.assertIn(b'125.50', dashboard_page.data)

    def test_purchase_order_created_from_request_saves_and_displays_grand_total(self):
        admin = Profile(
            id=uuid.uuid4(),
            full_name='Lab Admin',
            email='po-admin@example.com',
            password_hash='unused',
            org_id=self.org.id,
        )
        project = Project(
            id=uuid.uuid4(),
            organization_id=self.org.id,
            name='Research Expansion',
        )
        item_request = NewItemRequest(
            organization_id=self.org.id,
            item_name='Buffer solution',
            supplier_id=self.supplier.id,
            quantity=3,
            unit_price=12.50,
            tax=10,
            status='approved',
            approved_by=admin.id,
            company='Northwind Scientific',
            project_id=project.id,
        )
        db.session.add_all([admin, project, item_request])
        db.session.flush()
        db.session.add(Membership(
            user_id=admin.id,
            organization_id=self.org.id,
            role='admin',
        ))
        db.session.commit()
        with self.client.session_transaction() as session:
            session['user_id'] = str(admin.id)
            session['organization_id'] = str(self.org.id)

        response = self.client.get(
            f'/requests/item-requests/{item_request.id}/create-po'
        )

        self.assertEqual(response.status_code, 302)
        db.session.refresh(item_request)
        po = db.session.get(PurchaseRecord, item_request.purchase_record_id)
        self.assertIsNotNone(po)
        self.assertEqual(float(po.subtotal), 37.5)
        self.assertEqual(float(po.tax), 3.75)
        self.assertEqual(float(po.total_amount), 41.25)
        self.assertEqual(float(po.total), 41.25)
        self.assertEqual(float(po.quantity), 3)
        self.assertEqual(po.approved_by, admin.id)
        self.assertEqual(po.project_id, project.id)
        self.assertEqual(po.project_name, project.name)

        detail = self.client.get(
            f'/purchasing/purchase-orders/view/{po.id}'
        )
        self.assertEqual(detail.status_code, 200)
        self.assertIn(b'41.25', detail.data)
        self.assertIn(b'Lab Admin', detail.data)
        self.assertIn(b'Research Expansion', detail.data)
        self.assertIn(b'Northwind Scientific', detail.data)

    def test_manual_purchase_order_displays_project_approver_and_item_company(self):
        admin = Profile(
            id=uuid.uuid4(),
            full_name='PO Creator',
            email='manual-po-creator@example.com',
            password_hash='unused',
            org_id=self.org.id,
        )
        project = Project(
            id=uuid.uuid4(),
            organization_id=self.org.id,
            name='Equipment Calibration',
        )
        db.session.add_all([admin, project])
        db.session.flush()
        db.session.add(Membership(
            user_id=admin.id,
            organization_id=self.org.id,
            role='admin',
        ))
        db.session.commit()
        with self.client.session_transaction() as session:
            session['user_id'] = str(admin.id)
            session['organization_id'] = str(self.org.id)

        response = self.client.post(
            '/purchasing/purchase-orders/create',
            data={
                'po_number': 'PO-MANUAL-1',
                'supplier_id': str(self.supplier.id),
                'date': '2026-12-02',
                'project_id': str(project.id),
                'quotation_number': 'QUOTE-1',
                'items[0][item_id]': '',
                'items[0][item_name]': 'Calibration standard',
                'items[0][catalog_number]': 'CAL-1',
                'items[0][company]': 'Calibration Supplies Ltd',
                'items[0][quantity]': '2',
                'items[0][unit_price]': '5',
                'items[0][tax]': '10',
                'items[0][total]': '11',
                'submit': 'Save Purchase Order',
            },
        )

        self.assertEqual(response.status_code, 302)
        po = PurchaseRecord.query.filter_by(po_number='PO-MANUAL-1').one()
        detail = self.client.get(f'/purchasing/purchase-orders/view/{po.id}')

        self.assertEqual(detail.status_code, 200)
        self.assertIn(b'PO Creator', detail.data)
        self.assertIn(b'Equipment Calibration', detail.data)
        self.assertGreaterEqual(detail.data.count(b'Calibration Supplies Ltd'), 2)

    def test_purchase_order_displays_metadata_from_linked_request_when_po_fields_are_empty(self):
        approver = Profile(
            id=uuid.uuid4(),
            full_name='Request Approver',
            email='request-approver@example.com',
            password_hash='unused',
            org_id=self.org.id,
        )
        project = Project(
            id=uuid.uuid4(),
            organization_id=self.org.id,
            name='Linked Request Project',
        )
        po = PurchaseRecord(
            organization_id=self.org.id,
            supplier_id=self.supplier.id,
            po_number='PO-LINKED-REQUEST-1',
            status='received',
        )
        db.session.add_all([approver, project, po])
        db.session.flush()
        db.session.add(NewItemRequest(
            organization_id=self.org.id,
            item_name='Requested lab equipment',
            supplier_id=self.supplier.id,
            quantity=1,
            status='approved',
            approved_by=approver.id,
            project_id=project.id,
            purchase_record_id=po.id,
        ))
        db.session.add(Membership(
            user_id=approver.id,
            organization_id=self.org.id,
            role='admin',
        ))
        db.session.commit()
        with self.client.session_transaction() as session:
            session['user_id'] = str(approver.id)
            session['organization_id'] = str(self.org.id)

        detail = self.client.get(f'/purchasing/purchase-orders/view/{po.id}')

        self.assertEqual(detail.status_code, 200)
        self.assertIn(b'Linked Request Project', detail.data)
        self.assertIn(b'Request Approver', detail.data)

    def test_received_purchase_order_metadata_can_be_filled_without_changing_order(self):
        admin = Profile(
            id=uuid.uuid4(),
            full_name='Metadata Admin',
            email='metadata-admin@example.com',
            password_hash='unused',
            org_id=self.org.id,
        )
        project = Project(
            id=uuid.uuid4(),
            organization_id=self.org.id,
            name='Operations Upgrade',
        )
        po = PurchaseRecord(
            organization_id=self.org.id,
            supplier_id=self.supplier.id,
            po_number='PO-METADATA-1',
            status='received',
            total_amount=150,
            total=150,
        )
        db.session.add_all([admin, project, po])
        db.session.flush()
        db.session.add(Membership(
            user_id=admin.id,
            organization_id=self.org.id,
            role='admin',
        ))
        db.session.commit()
        with self.client.session_transaction() as session:
            session['user_id'] = str(admin.id)
            session['organization_id'] = str(self.org.id)

        detail = self.client.get(f'/purchasing/purchase-orders/view/{po.id}')
        self.assertEqual(detail.status_code, 200)
        self.assertIn(b'Add missing details', detail.data)
        edit_page = self.client.get(
            f'/purchasing/purchase-orders/{po.id}/metadata'
        )
        self.assertEqual(edit_page.status_code, 200)
        self.assertIn(b'Add missing PO details', edit_page.data)

        response = self.client.post(
            f'/purchasing/purchase-orders/{po.id}/metadata',
            data={
                'project_id': str(project.id),
                'project_name': '',
                'approved_by_id': str(admin.id),
                'submit': 'Save details',
            },
        )

        self.assertEqual(response.status_code, 302)
        db.session.refresh(po)
        self.assertEqual(po.project_id, project.id)
        self.assertEqual(po.project_name, project.name)
        self.assertEqual(po.approved_by, admin.id)
        self.assertEqual(po.status, 'received')
        self.assertEqual(float(po.total_amount), 150)

    def test_receiving_purchase_order_adds_decimal_quantity_to_inventory(self):
        admin = Profile(
            id=uuid.uuid4(),
            full_name='Lab Admin',
            email='receive-admin@example.com',
            password_hash='unused',
            org_id=self.org.id,
        )
        category = Category(
            organization_id=self.org.id,
            name='Reagents',
        )
        db.session.add(category)
        db.session.flush()
        inventory_item = InventoryItem(
            organization_id=self.org.id,
            name='Buffer solution',
            catalog_number='BUF-10',
            category_id=category.id,
            supplier_id=self.supplier.id,
            quantity=Decimal('1.50'),
            unit_price=Decimal('7.50'),
        )
        db.session.add_all([admin, inventory_item])
        db.session.flush()
        po = PurchaseRecord(
            organization_id=self.org.id,
            supplier_id=self.supplier.id,
            po_number='PO-RECEIVE-1',
            status='submitted',
            items_json=json.dumps([{
                'item_id': str(inventory_item.id),
                'item_name': 'Buffer solution',
                'catalog_number': 'BUF-10',
                'company': 'Northwind Scientific',
                'quantity': 2.25,
                'unit_price': 7.50,
            }, {
                'item_name': 'New reagent',
                'catalog_number': 'NEW-20',
                'company': 'Northwind Scientific',
                'quantity': 4,
                'unit_price': 2.50,
            }]),
        )
        db.session.add(po)
        db.session.flush()
        db.session.add_all([
            Membership(user_id=admin.id, organization_id=self.org.id, role='admin'),
            NewItemRequest(
                organization_id=self.org.id,
                item_name='New reagent',
                supplier_id=self.supplier.id,
                category_id=category.id,
                quantity=4,
                unit_price=2.50,
                status='ordered',
                purchase_record_id=po.id,
            ),
        ])
        db.session.commit()
        with self.client.session_transaction() as session:
            session['user_id'] = str(admin.id)
            session['organization_id'] = str(self.org.id)

        confirm = self.client.get(
            f'/purchasing/purchase-orders/receive/{po.id}/confirm'
        )
        self.assertEqual(confirm.status_code, 200)
        self.assertIn(b'2 items', confirm.data)
        self.assertIn(b'Mark received only', confirm.data)

        response = self.client.post(
            f'/purchasing/purchase-orders/receive/{po.id}',
            data={'action': 'add_to_inventory'},
        )

        self.assertEqual(response.status_code, 302)
        self.assertIn('/inventory', response.location)
        db.session.refresh(inventory_item)
        db.session.refresh(po)
        self.assertEqual(inventory_item.quantity, Decimal('1.50'))
        self.assertEqual(po.status, 'submitted')

        add_page = self.client.get(response.location)
        self.assertEqual(add_page.status_code, 200)
        self.assertIn(b'value="Buffer solution"', add_page.data)
        self.assertIn(b'value="2.25"', add_page.data)
        self.assertIn(b'value="New reagent"', add_page.data)

        saved = self.client.post(response.location, data={
            'item-0-name': 'Edited buffer solution',
            'item-0-catalog_number': 'BUF-10-EDIT',
            'item-0-category_id': str(category.id),
            'item-0-supplier_id': str(self.supplier.id),
            'item-0-quantity': '2.25',
            'item-0-unit_price': '8.00',
            'item-0-min_stock_level': '5',
            'item-0-company': 'Updated Northwind',
            'item-0-location_id': '',
            'item-0-expiry_date': '',
            'item-0-barcode': '',
            'item-0-hazard_flags': '',
            'item-0-storage_reqs': '',
            'item-1-name': 'New reagent',
            'item-1-catalog_number': 'NEW-20',
            'item-1-category_id': str(category.id),
            'item-1-supplier_id': str(self.supplier.id),
            'item-1-quantity': '4',
            'item-1-unit_price': '2.50',
            'item-1-min_stock_level': '5',
            'item-1-company': 'Northwind Scientific',
            'item-1-location_id': '',
            'item-1-expiry_date': '',
            'item-1-barcode': '',
            'item-1-hazard_flags': '',
            'item-1-storage_reqs': '',
        })

        self.assertEqual(saved.status_code, 302)
        db.session.refresh(inventory_item)
        db.session.refresh(po)
        self.assertEqual(inventory_item.name, 'Edited buffer solution')
        self.assertEqual(inventory_item.quantity, Decimal('3.75'))
        self.assertEqual(po.status, 'received')
        new_item = InventoryItem.for_org(self.org.id).filter_by(
            name='New reagent'
        ).one()
        self.assertEqual(new_item.quantity, Decimal('4.0000000000'))
        transactions = StockTransaction.query.filter_by(
            inventory_item_id=inventory_item.id
        ).all()
        self.assertEqual(len(transactions), 1)
        self.assertEqual(transactions[0].quantity, Decimal('2.25'))
        self.assertEqual(
            StockTransaction.query.filter_by(inventory_item_id=new_item.id).one().quantity,
            Decimal('4.0000000000'),
        )

    def test_receiving_purchase_order_can_skip_inventory_update(self):
        admin = Profile(
            id=uuid.uuid4(),
            full_name='Lab Admin',
            email='skip-inventory-admin@example.com',
            password_hash='unused',
            org_id=self.org.id,
        )
        inventory_item = InventoryItem(
            organization_id=self.org.id,
            name='Existing item',
            quantity=Decimal('6'),
        )
        db.session.add_all([admin, inventory_item])
        db.session.flush()
        po = PurchaseRecord(
            organization_id=self.org.id,
            supplier_id=self.supplier.id,
            po_number='PO-SKIP-INVENTORY',
            status='submitted',
            items_json=json.dumps([{
                'item_id': str(inventory_item.id),
                'item_name': 'Existing item',
                'quantity': 2,
            }]),
        )
        db.session.add_all([
            po,
            Membership(user_id=admin.id, organization_id=self.org.id, role='admin'),
        ])
        db.session.commit()
        with self.client.session_transaction() as session:
            session['user_id'] = str(admin.id)
            session['organization_id'] = str(self.org.id)

        response = self.client.post(
            f'/purchasing/purchase-orders/receive/{po.id}',
            data={'action': 'receive_without_inventory'},
        )

        self.assertEqual(response.status_code, 302)
        db.session.refresh(po)
        db.session.refresh(inventory_item)
        self.assertEqual(po.status, 'received')
        self.assertEqual(inventory_item.quantity, Decimal('6'))
        self.assertEqual(StockTransaction.query.count(), 0)

    def test_staff_stock_movement_updates_inventory_without_approval_status(self):
        user = Profile(
            id=uuid.uuid4(),
            full_name='Lab Staff',
            email='stock-staff@example.com',
            password_hash='unused',
            org_id=self.org.id,
        )
        inventory_item = InventoryItem(
            organization_id=self.org.id,
            name='Buffer solution',
            quantity=Decimal('6'),
            min_stock_level=Decimal('2'),
        )
        db.session.add_all([user, inventory_item])
        db.session.flush()
        db.session.add(Membership(
            user_id=user.id,
            organization_id=self.org.id,
            role='user',
        ))
        db.session.commit()
        with self.client.session_transaction() as session:
            session['user_id'] = str(user.id)
            session['organization_id'] = str(self.org.id)

        page = self.client.get(f'/inventory/stock-movement/{inventory_item.id}')
        self.assertEqual(page.status_code, 200)
        self.assertNotIn(b'<th>Status</th>', page.data)

        response = self.client.post(
            f'/inventory/stock-movement/{inventory_item.id}',
            data={
                'movement_type': 'remove',
                'quantity': '2.5',
                'reason': 'Used in experiment',
            },
            follow_redirects=True,
        )

        self.assertEqual(response.status_code, 200)
        db.session.refresh(inventory_item)
        self.assertEqual(inventory_item.quantity, Decimal('3.5'))
        movement = StockTransaction.query.filter_by(
            inventory_item_id=inventory_item.id
        ).one()
        self.assertTrue(movement.approved)
        self.assertEqual(movement.quantity, Decimal('2.5'))
        self.assertNotIn(b'<th>Status</th>', response.data)

    def test_low_stock_request_form_submits_with_csrf_protection(self):
        user = Profile(
            id=uuid.uuid4(),
            full_name='Lab Staff',
            email='low-stock-requester@example.com',
            password_hash='unused',
            org_id=self.org.id,
        )
        item = InventoryItem(
            organization_id=self.org.id,
            name='Low stock reagent',
            quantity=Decimal('0'),
            min_stock_level=Decimal('5'),
        )
        db.session.add_all([user, item])
        db.session.flush()
        db.session.add(Membership(
            user_id=user.id,
            organization_id=self.org.id,
            role='user',
        ))
        db.session.commit()
        with self.client.session_transaction() as session:
            session['user_id'] = str(user.id)
            session['organization_id'] = str(self.org.id)
        self.app.config['WTF_CSRF_ENABLED'] = True

        page = self.client.get('/inventory/low-stock')
        self.assertEqual(page.status_code, 200)
        token_match = re.search(rb'name="csrf_token" value="([^"]+)"', page.data)
        self.assertIsNotNone(token_match)

        response = self.client.post(
            f'/inventory/request-low-stock/{item.id}',
            data={
                'csrf_token': token_match.group(1).decode(),
                'item_name': item.name,
                'quantity': '2',
                'reason': 'Reorder low stock',
            },
            headers={'Referer': 'https://localhost/inventory/low-stock'},
        )

        self.assertEqual(response.status_code, 302)
        request_record = NewItemRequest.query.filter_by(
            requester_id=user.id
        ).one()
        self.assertEqual(request_record.item_name, item.name)
        self.assertEqual(request_record.quantity, 2)

    def test_request_details_renders_decimal_estimated_total(self):
        requester = Profile(
            id=uuid.uuid4(),
            full_name='Lab Requester',
            email='request-details@example.com',
            password_hash='unused',
            org_id=self.org.id,
        )
        item_request = NewItemRequest(
            organization_id=self.org.id,
            item_name='Decimal-priced reagent',
            quantity=Decimal('3'),
            unit_price=Decimal('10.25'),
            tax=Decimal('8'),
            requester_id=requester.id,
            status='new',
        )
        db.session.add_all([requester, item_request])
        db.session.flush()
        db.session.add(Membership(
            user_id=requester.id,
            organization_id=self.org.id,
            role='user',
        ))
        db.session.commit()
        with self.client.session_transaction() as session:
            session['user_id'] = str(requester.id)
            session['organization_id'] = str(self.org.id)

        response = self.client.get(f'/requests/item-requests/{item_request.id}')

        self.assertEqual(response.status_code, 200)
        self.assertIn('₹33.21', response.get_data(as_text=True))

    def test_deleting_inventory_item_also_deletes_its_stock_history(self):
        admin = Profile(
            id=uuid.uuid4(),
            full_name='Lab Admin',
            email='inventory-delete-admin@example.com',
            password_hash='unused',
            org_id=self.org.id,
        )
        inventory_item = InventoryItem(
            organization_id=self.org.id,
            name='Received reagent',
            quantity=Decimal('1'),
        )
        db.session.add_all([admin, inventory_item])
        db.session.flush()
        db.session.add_all([
            Membership(user_id=admin.id, organization_id=self.org.id, role='admin'),
            StockTransaction(
                organization_id=self.org.id,
                inventory_item_id=inventory_item.id,
                type='inbound',
                quantity=Decimal('1'),
                performed_by=admin.id,
                reason='Received from PO #PO-1',
                approved=True,
                approved_by_id=admin.id,
            ),
        ])
        db.session.commit()
        with self.client.session_transaction() as session:
            session['user_id'] = str(admin.id)
            session['organization_id'] = str(self.org.id)

        response = self.client.post(
            f'/inventory/delete/{inventory_item.id}',
            follow_redirects=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Item and its stock transaction history permanently deleted', response.data)
        self.assertIsNone(db.session.get(InventoryItem, inventory_item.id))
        self.assertEqual(
            StockTransaction.query.filter_by(
                inventory_item_id=inventory_item.id
            ).count(),
            0,
        )

    def test_delete_without_permission_shows_admin_access_popup(self):
        user = Profile(
            id=uuid.uuid4(),
            full_name='Lab User',
            email='no-delete-permission@example.com',
            password_hash='unused',
            org_id=self.org.id,
        )
        inventory_item = InventoryItem(
            organization_id=self.org.id,
            name='Protected item',
            quantity=Decimal('1'),
        )
        db.session.add_all([user, inventory_item])
        db.session.flush()
        db.session.add(Membership(
            user_id=user.id,
            organization_id=self.org.id,
            role='user',
        ))
        db.session.commit()
        with self.client.session_transaction() as session:
            session['user_id'] = str(user.id)
            session['organization_id'] = str(self.org.id)

        response = self.client.post(
            f'/inventory/delete/{inventory_item.id}',
            follow_redirects=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Access denied. Please contact your administrator.', response.data)
        self.assertIn(b'id="appNoticeModal"', response.data)
        self.assertIn(b'data-bs-dismiss="modal">OK</button>', response.data)
        self.assertNotIn(b'window.alert(', response.data)
        self.assertIsNotNone(db.session.get(InventoryItem, inventory_item.id))

    def test_vendor_can_submit_delivery_update_and_private_invoice(self):
        self._vendor_login()
        delivery = self.client.post(
            f'/vendor/orders/{self.visible_po.id}/delivery',
            data={
                'status': 'shipped',
                'tracking_number': 'TRACK-123',
                'expected_date': '2026-12-10',
                'note': 'Dispatched today',
            },
        )
        self.assertEqual(delivery.status_code, 302)
        update = SupplierDeliveryUpdate.query.one()
        self.assertEqual(update.vendor_user_id, self.vendor_user.id)
        self.assertIsNone(update.updated_by)

        invoice = self.client.post(
            '/vendor/invoices',
            data={
                'lab_supplier_id': str(self.supplier.id),
                'invoice_number': 'INV-100',
                'invoice_date': '2026-12-02',
                'amount': '125.50',
                'purchase_order_id': str(self.visible_po.id),
                'invoice_file': (BytesIO(b'%PDF-1.4\ninvoice contents'), 'invoice.pdf'),
            },
            content_type='multipart/form-data',
        )
        self.assertEqual(invoice.status_code, 302)
        stored_invoice = SupplierInvoice.query.one()
        self.assertEqual(stored_invoice.organization_id, self.org.id)
        self.assertEqual(stored_invoice.vendor_user_id, self.vendor_user.id)
        self.assertIsNone(stored_invoice.file_url)
        self.assertTrue(os.path.exists(os.path.join(
            self.upload_dir.name, 'private', stored_invoice.file_path
        )))
        self.assertFalse(os.path.exists(os.path.join(
            self.upload_dir.name, stored_invoice.file_path
        )))
        downloaded = self.client.get(
            f'/vendor/invoices/{stored_invoice.id}/download'
        )
        self.assertEqual(downloaded.status_code, 200)
        self.assertEqual(downloaded.data, b'%PDF-1.4\ninvoice contents')

        staff = Profile(
            id=uuid.uuid4(),
            full_name='Lab Admin',
            email='invoice-admin@example.com',
            password_hash='unused',
            org_id=self.org.id,
        )
        db.session.add(staff)
        db.session.flush()
        db.session.add(Membership(
            user_id=staff.id,
            organization_id=self.org.id,
            role='admin',
        ))
        db.session.commit()
        staff_client = self.app.test_client()
        with staff_client.session_transaction() as session:
            session['user_id'] = str(staff.id)
            session['organization_id'] = str(self.org.id)

        generic_url = staff_client.get(
            '/api/storage/url',
            query_string={
                'bucket': 'supplier_invoices',
                'path': stored_invoice.file_path,
            },
        )
        staff_download = staff_client.get(
            f'/purchasing/vendors/invoices/{stored_invoice.id}/download'
        )
        self.assertEqual(generic_url.status_code, 400)
        self.assertEqual(staff_download.status_code, 200)

        other_invoice = self.client.get(
            f'/vendor/invoices/{uuid.uuid4()}/download'
        )
        self.assertEqual(other_invoice.status_code, 404)


class PerItemDeliveryTests(unittest.TestCase):
    """A supplier can post a delivery status for some line items of a PO."""

    # Same fixtures as SupplierPortalTests, without re-running its tests.
    tearDown = SupplierPortalTests.tearDown
    _vendor_login = SupplierPortalTests._vendor_login

    ITEMS = [{'item_name': 'Ethanol 99%', 'quantity': 2, 'unit_price': 10, 'total': 20},
             {'item_name': 'Pipette tips', 'quantity': 5, 'unit_price': 15, 'total': 75},
             {'item_name': 'Nitrile gloves', 'quantity': 1, 'unit_price': 30.5, 'total': 30.5}]

    def setUp(self):
        from app.vendor import throttle
        SupplierPortalTests.setUp(self)
        throttle.reset()
        self.visible_po.items_json = json.dumps(self.ITEMS)
        db.session.commit()

    def _post(self, items, status='shipped', **extra):
        return self.client.post(f'/vendor/orders/{self.visible_po.id}/delivery',
                                data={'status': status, 'items': [str(i) for i in items], **extra})

    def _lab_login(self):
        user = Profile(id=uuid.uuid4(), full_name='Lab User', email='lab-user@example.com',
                       password_hash='unused', org_id=self.org.id)
        db.session.add(user)
        db.session.flush()
        db.session.add(Membership(user_id=user.id, organization_id=self.org.id, role='user'))
        db.session.commit()
        with self.client.session_transaction() as session:
            session['user_id'] = str(user.id)
            session['organization_id'] = str(self.org.id)

    def test_update_for_selected_items_records_which_items(self):
        self._vendor_login()
        r = self._post([0, 2], tracking_number='AWB-1')
        self.assertEqual(r.status_code, 302)
        update = SupplierDeliveryUpdate.query.one()
        self.assertEqual(update.line_items, [{'i': 0, 'name': 'Ethanol 99%'}, {'i': 2, 'name': 'Nitrile gloves'}])
        self.assertEqual(update.item_indexes, {0, 2})

        page = self.client.get(f'/vendor/orders/{self.visible_po.id}').data.decode()
        self.assertIn('For: Ethanol 99%, Nitrile gloves', page)
        self.assertIn('Partly shipped · 2 of 3', page)
        self.assertIn('name="items" value="1"', page)

    def test_ticking_every_item_is_a_whole_order_update(self):
        self._vendor_login()
        self._post([0, 1, 2])
        self.assertIsNone(SupplierDeliveryUpdate.query.one().line_items)

    def test_no_valid_item_ticked_is_refused(self):
        self._vendor_login()
        for items in ([], ['7', 'x', '-1']):
            r = self.client.post(f'/vendor/orders/{self.visible_po.id}/delivery',
                                 data={'status': 'shipped', 'items': items}, follow_redirects=True)
            self.assertIn(b'Tick at least one item', r.data)
        self.assertEqual(SupplierDeliveryUpdate.query.count(), 0)

    def test_out_of_range_positions_are_ignored(self):
        self._vendor_login()
        self.client.post(f'/vendor/orders/{self.visible_po.id}/delivery',
                         data={'status': 'delayed', 'items': ['1', '99']})
        self.assertEqual(SupplierDeliveryUpdate.query.one().line_items, [{'i': 1, 'name': 'Pipette tips'}])

    def test_single_item_order_needs_no_selection(self):
        self.visible_po.items_json = json.dumps(self.ITEMS[:1])
        db.session.commit()
        self._vendor_login()
        self.assertNotIn(b'name="items"', self.client.get(f'/vendor/orders/{self.visible_po.id}').data)
        self.assertEqual(self._post([]).status_code, 302)
        self.assertIsNone(SupplierDeliveryUpdate.query.one().line_items)

    def test_item_status_is_latest_update_covering_it(self):
        from app.services import delivery
        self._vendor_login()
        self._post([], status='processing')               # rejected: nothing ticked
        self._post([0, 1, 2], status='processing')         # whole order
        self._post([0], status='delivered')
        self._post([1], status='delayed')
        db.session.expire_all()
        po = db.session.get(PurchaseRecord, self.visible_po.id)
        self.assertEqual([u.status for u in delivery.item_states(po)], ['delivered', 'delayed', 'processing'])
        self.assertEqual(po.delivery_summary.label, 'Delayed · 1 of 3')
        self._post([1, 2], status='delivered')
        db.session.expire_all()
        po = db.session.get(PurchaseRecord, self.visible_po.id)
        self.assertEqual(po.delivery_summary.label, 'Delivered')

    def test_lab_sees_status_per_item_and_partial_summary(self):
        self._vendor_login()
        self._post([1], status='delayed', note='Out of stock')
        self.client.get('/vendor/logout')
        self._lab_login()
        detail = self.client.get(f'/purchasing/purchase-orders/view/{self.visible_po.id}').data.decode()
        self.assertIn('The supplier reported a delay for Pipette tips', detail)
        self.assertIn('For: Pipette tips', detail)
        self.assertEqual(detail.count('No update</span>'), 2)
        listing = self.client.get('/purchasing/purchase-orders').data.decode()
        self.assertIn('Delayed · 1 of 3', listing)

    def test_dashboard_shows_order_value_pipeline_and_delays(self):
        self.visible_po.total = 125.50
        db.session.commit()
        self._vendor_login()
        self._post([1], status='delayed')
        page = self.client.get('/vendor/dashboard').data.decode()
        self.assertIn('This month', page)
        self.assertIn('₹125.5', page)                         # this month's order value
        self.assertIn('Open orders by delivery', page)
        self.assertIn('Delayed · 1 of 3', page)               # listed under Needs action
        self.assertIn('Order value per month', page)
        self.assertIn('Profile complete', page)

    def test_auth_pages_show_errors_in_the_lab_sign_in_style(self):
        r = self.client.post('/vendor/login', data={'email': 'supplier@example.com', 'password': 'wrong'})
        self.assertEqual(r.status_code, 401)
        html = r.data.decode()
        self.assertIn('auth.css', html)
        self.assertIn('Email or password is incorrect.', html)
        self.assertIn('Lab staff sign in', html)
        r = self.client.post('/vendor/register', data={'business_name': 'Acme', 'contact_person': 'A B',
                                                        'email': 'new@acme.example.com', 'phone': '9876543210',
                                                        'password': 'longenough123', 'confirm_password': 'different123'})
        html = r.data.decode()
        self.assertIn('id="confirm_password-error" aria-live="polite">The passwords do not match.', html)
        self.assertIn('id="accept_terms-error" aria-live="polite">Accept the terms to continue.', html)

    def test_vendor_page_shows_most_recent_item_supplied(self):
        self._lab_login()
        page = self.client.get(f'/purchasing/vendors/view/{self.supplier.id}').data.decode()
        self.assertNotIn('built-in method', page)
        self.assertIn('Recent item supplied', page)
        self.assertIn('Ethanol 99% +2 more', page)
        self.assertIn('PO-SENT-1', page)
        self.assertNotIn('Items from this vendor', page)      # no inventory items linked yet


if __name__ == '__main__':
    unittest.main()
