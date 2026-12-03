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
                        Supplier, SupplierDeliveryUpdate, SupplierInvitation,
                        SupplierInvoice)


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
        self.token = 'one-time-supplier-invite'
        db.session.add_all([
            self.other_po,
            SupplierInvitation(
                supplier_id=self.supplier.id,
                email=self.supplier.email,
                token_hash=hashlib.sha256(self.token.encode()).hexdigest(),
                expires_at=datetime.now(timezone.utc) + timedelta(hours=12),
            ),
        ])
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()
        self.upload_dir.cleanup()

    def _accept_invitation(self):
        response = self.client.post(
            f'/supplier/register/{self.token}',
            data={
                'full_name': 'Alex Supplier',
                'password': 'SupplierPass123',
                'confirm_password': 'SupplierPass123',
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn('/supplier/dashboard', response.location)

    def test_invitation_links_supplier_and_portal_hides_drafts(self):
        self._accept_invitation()

        response = self.client.get('/supplier/dashboard')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'PO-SENT-1', response.data)
        self.assertNotIn(b'PO-DRAFT-1', response.data)
        self.assertIsNotNone(SupplierInvitation.query.first().accepted_at)
        linked_supplier = db.session.get(Supplier, self.supplier.id)
        self.assertEqual(linked_supplier.portal_user.role, 'supplier')
        self.assertEqual(
            Membership.query.filter_by(user_id=linked_supplier.portal_user_id).count(),
            0,
        )

        replay = self.client.post(
            f'/supplier/register/{self.token}',
            data={
                'full_name': 'Alex Supplier',
                'password': 'SupplierPass123',
                'confirm_password': 'SupplierPass123',
            },
        )
        self.assertIn('/login', replay.location)

    def test_supplier_login_uses_portal_without_lab_membership(self):
        self._accept_invitation()
        self.client.get('/logout')

        response = self.client.post('/login', data={
            'email': 'supplier@example.com',
            'password': 'SupplierPass123',
        })

        self.assertEqual(response.status_code, 302)
        self.assertIn('/supplier/dashboard', response.location)
        with self.client.session_transaction() as session:
            self.assertNotIn('organization_id', session)
            self.assertEqual(session.get('role'), 'supplier')

    def test_lab_admin_can_send_expiring_supplier_invitation(self):
        admin = Profile(
            id=uuid.uuid4(),
            full_name='Lab Admin',
            email='admin@example.com',
            password_hash='unused',
            org_id=self.org.id,
        )
        db.session.add(admin)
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

        with patch('app.services.mailer.notify_supplier_invited', return_value=True) as send_email:
            response = self.client.post(
                f'/purchasing/vendors/{self.supplier.id}/invite'
            )

        self.assertEqual(response.status_code, 302)
        invitation = SupplierInvitation.query.filter_by(supplier_id=self.supplier.id).one()
        expires_at = invitation.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        self.assertGreater(expires_at, datetime.now(timezone.utc))
        sent_url = send_email.call_args.args[1]
        self.assertIn('/supplier/register/', sent_url)
        sent_token = sent_url.rsplit('/', 1)[-1]
        self.assertEqual(
            invitation.token_hash,
            hashlib.sha256(sent_token.encode()).hexdigest(),
        )

    def test_supplier_access_is_scoped_and_internal_routes_are_blocked(self):
        self._accept_invitation()

        own_order = self.client.get(f'/supplier/orders/{self.visible_po.id}')
        other_order = self.client.get(f'/supplier/orders/{self.other_po.id}')
        internal_page = self.client.get('/purchasing/vendors')

        self.assertEqual(own_order.status_code, 200)
        self.assertEqual(other_order.status_code, 404)
        self.assertEqual(internal_page.status_code, 403)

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

    def test_supplier_can_submit_delivery_update_and_private_invoice(self):
        self._accept_invitation()
        delivery = self.client.post(
            f'/supplier/orders/{self.visible_po.id}/delivery',
            data={
                'status': 'shipped',
                'tracking_number': 'TRACK-123',
                'expected_date': '2026-12-10',
                'note': 'Dispatched today',
            },
        )
        self.assertEqual(delivery.status_code, 302)

        invoice = self.client.post(
            '/supplier/invoices',
            data={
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
        self.assertIsNone(stored_invoice.file_url)
        self.assertTrue(os.path.exists(os.path.join(
            self.upload_dir.name, 'private', stored_invoice.file_path
        )))
        self.assertFalse(os.path.exists(os.path.join(
            self.upload_dir.name, stored_invoice.file_path
        )))
        downloaded = self.client.get(
            f'/supplier/invoices/{stored_invoice.id}/download'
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
            f'/supplier/invoices/{uuid.uuid4()}/download'
        )
        self.assertEqual(other_invoice.status_code, 404)


if __name__ == '__main__':
    unittest.main()
