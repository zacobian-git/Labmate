"""Tests for the LabCore Billing and Subscription System."""
import hashlib
import hmac
import os
import unittest
import uuid
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from sqlalchemy.pool import StaticPool
from sqlalchemy.exc import IntegrityError

os.environ['DATABASE_URL'] = 'sqlite:///:memory:'
os.environ['AUTO_INIT_DB'] = 'false'
os.environ['SECRET_KEY'] = 'test-secret-key'
os.environ['RAZORPAY_KEY_ID'] = 'rzp_test_mock_key'
os.environ['RAZORPAY_KEY_SECRET'] = 'rzp_test_mock_secret'
os.environ['RAZORPAY_WEBHOOK_SECRET'] = 'rzp_test_webhook_secret'

from app import create_app
from app.extensions import db
from app.models import Membership, Organization, Profile, SystemSettings, InventoryItem, payments, plans, subscription
from app.billing.access import active_subscription, get_plan_quotas, user_can_add_inventory_item, user_can_add_member
from app.billing.razorpay_service import verify_payment_signature
from app.billing.seed import seed_plans_to_db
from app.billing.webhook import process_event, verify_signature


class TestBillingSystem(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'SQLALCHEMY_ENGINE_OPTIONS': {
                'poolclass': StaticPool,
                'connect_args': {'check_same_thread': False},
            },
            'WTF_CSRF_ENABLED': False,
            'SECRET_KEY': 'test-secret-key',
            'RAZORPAY_KEY_ID': 'rzp_test_mock_key',
            'RAZORPAY_KEY_SECRET': 'rzp_test_mock_secret',
            'RAZORPAY_WEBHOOK_SECRET': 'rzp_test_webhook_secret',
            'RATELIMIT_ENABLED': False,
        })

    def setUp(self):
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        self.client = self.app.test_client()

        # Seed plans
        seed_plans_to_db()

        # Create Org, Admin Profile, and Membership
        self.org = Organization(id=uuid.uuid4(), name='BioTech Labs', slug='biotech-labs')
        db.session.add(self.org)

        self.user = Profile(
            id=uuid.uuid4(),
            full_name='Dr. Avinash',
            email='avinash@biotech.com',
            org_id=self.org.id,
            is_verified=True,
        )
        db.session.add(self.user)

        self.membership = Membership(
            user_id=self.user.id,
            organization_id=self.org.id,
            role='admin',
        )
        db.session.add(self.membership)

        self.settings = SystemSettings(
            organization_id=self.org.id,
            organization_slug=self.org.slug,
        )
        db.session.add(self.settings)
        db.session.commit()

    def tearDown(self):
        db.session.rollback()
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def test_verify_payment_signature(self):
        """Test Razorpay HMAC SHA256 subscription payment signature verification."""
        payment_id = 'pay_mock12345'
        sub_id = 'sub_mock67890'
        secret = 'rzp_test_mock_secret'
        msg = f"{payment_id}|{sub_id}".encode('utf-8')
        valid_sig = hmac.new(secret.encode('utf-8'), msg, hashlib.sha256).hexdigest()

        self.assertTrue(verify_payment_signature(payment_id, sub_id, valid_sig))
        self.assertFalse(verify_payment_signature(payment_id, sub_id, 'invalid_signature_hex'))
        self.assertFalse(verify_payment_signature('other_pay', sub_id, valid_sig))

    def test_auto_provision_starter_subscription(self):
        """Test that an organization without a subscription gets auto-provisioned on Starter."""
        sub = active_subscription(self.org.id)
        self.assertIsNotNone(sub)
        self.assertEqual(sub.status, 'active')
        self.assertEqual(sub.plan.name, 'Starter')
        self.assertEqual(sub.plan.price, Decimal('0.00'))

    def test_plan_quotas_and_limits(self):
        """Test quota calculation and user/item limits."""
        sub = active_subscription(self.org.id)
        quotas = get_plan_quotas(self.org.id)
        self.assertEqual(quotas['plan_name'], 'Starter')
        self.assertEqual(quotas['current_users'], 1)
        self.assertEqual(quotas['max_users'], 2)
        self.assertTrue(quotas['can_add_user'])
        self.assertEqual(quotas['max_items'], 25)
        self.assertTrue(quotas['can_add_item'])

        # Add 1 more user -> reached limit (2 / 2)
        user2 = Profile(id=uuid.uuid4(), full_name='Assistant 1', email='asst1@biotech.com', org_id=self.org.id)
        mem2 = Membership(user_id=user2.id, organization_id=self.org.id, role='user')
        db.session.add_all([user2, mem2])
        db.session.commit()

        self.assertFalse(user_can_add_member(self.org.id))

    def test_organization_allows_only_one_admin(self):
        second_user = Profile(
            id=uuid.uuid4(),
            full_name='Second Admin',
            email='second-admin@biotech.com',
            org_id=self.org.id,
        )
        second_admin = Membership(
            user_id=second_user.id,
            organization_id=self.org.id,
            role='admin',
        )
        db.session.add_all([second_user, second_admin])

        with self.assertRaises(IntegrityError):
            db.session.commit()
        db.session.rollback()

    def test_inventory_item_limit_enforcement(self):
        """Test inventory quota check on Starter plan (limit: 25 items)."""
        for i in range(25):
            item = InventoryItem(
                id=uuid.uuid4(),
                organization_id=self.org.id,
                name=f"Item {i}",
                quantity=10.0,
                unit_price=Decimal('100.00'),
            )
            db.session.add(item)
        db.session.commit()

        # 25 items added, limit is 25 for Starter
        self.assertFalse(user_can_add_inventory_item(self.org.id))

    def test_create_free_subscription_route(self):
        """Test POST /billing/create-subscription with free Starter plan."""
        starter_plan = plans.query.filter_by(name='Starter').first()

        with self.client.session_transaction() as sess:
            sess['user_id'] = str(self.user.id)
            sess['user_email'] = self.user.email
            sess['role'] = 'admin'
            sess['organization_id'] = str(self.org.id)

        resp = self.client.post(
            '/billing/create-subscription',
            json={'plan_id': str(starter_plan.id)},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data.get('status'), 'active')

    def test_verify_paid_payment_and_activate_subscription(self):
        """Test POST /billing/verify-payment with verified HMAC signature activates paid plan."""
        pro_plan = plans.query.filter_by(name='Pro Monthly').first()
        self.assertIsNotNone(pro_plan)

        payment_id = 'pay_test_payment_999'
        subscription_id = 'sub_test_rzp_999'
        secret = 'rzp_test_mock_secret'
        msg = f"{payment_id}|{subscription_id}".encode('utf-8')
        signature = hmac.new(secret.encode('utf-8'), msg, hashlib.sha256).hexdigest()

        with self.client.session_transaction() as sess:
            sess['user_id'] = str(self.user.id)
            sess['user_email'] = self.user.email
            sess['role'] = 'admin'
            sess['organization_id'] = str(self.org.id)

        resp = self.client.post(
            '/billing/verify-payment',
            json={
                'razorpay_payment_id': payment_id,
                'razorpay_subscription_id': subscription_id,
                'razorpay_signature': signature,
                'plan_id': str(pro_plan.id),
            },
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data.get('status'), 'success')
        self.assertEqual(data.get('plan_name'), 'Pro Monthly')

        # Verify DB records
        active_sub = active_subscription(self.org.id)
        self.assertEqual(active_sub.plan.name, 'Pro Monthly')
        self.assertEqual(active_sub.subscription_id, subscription_id)
        self.assertEqual(active_sub.status, 'active')

        # Verify payment record
        pay_record = payments.query.filter_by(payment_id=payment_id).first()
        self.assertIsNotNone(pay_record)
        self.assertEqual(pay_record.amount, Decimal('999.00'))
        self.assertEqual(pay_record.status, 'success')

        # Quotas should now reflect Pro plan (10 users, unlimited items, 10GB storage)
        quotas = get_plan_quotas(self.org.id)
        self.assertEqual(quotas['max_users'], 10)
        self.assertIsNone(quotas['max_items'])  # Unlimited
        self.assertTrue(user_can_add_inventory_item(self.org.id))

    def test_webhook_event_processing(self):
        """Test idempotent processing of Razorpay webhook events."""
        pro_plan = plans.query.filter_by(name='Pro Monthly').first()
        local_sub = subscription(
            id=uuid.uuid4(),
            user_id=self.user.id,
            organization_id=self.org.id,
            plan_id=pro_plan.id,
            subscription_id='sub_hook_123',
            status='active',
            start_date=date.today(),
            end_date=date.today() + timedelta(days=30),
        )
        db.session.add(local_sub)
        db.session.commit()

        # Simulate subscription.charged event
        payload = {
            'entity': 'event',
            'event': 'subscription.charged',
            'payload': {
                'subscription': {
                    'entity': {
                        'id': 'sub_hook_123',
                        'status': 'active',
                        'plan_id': pro_plan.razorpay_plan_id,
                        'current_start': 1700000000,
                        'current_end': 1702592000,
                    }
                },
                'payment': {
                    'entity': {
                        'id': 'pay_hook_999',
                        'amount': 99900,
                        'currency': 'INR',
                        'status': 'captured',
                        'method': 'card',
                        'created_at': 1700000000,
                    }
                }
            }
        }

        result = process_event('subscription.charged', payload)
        self.assertEqual(result, 'processed')

        # Verify payment was stored
        pay_row = payments.query.filter_by(payment_id='pay_hook_999').first()
        self.assertIsNotNone(pay_row)
        self.assertEqual(pay_row.amount, Decimal('999.00'))

    def test_resolve_total_count_limits(self):
        """Test that total_count is correctly bounded within Razorpay API limits."""
        from app.billing.razorpay_service import _resolve_total_count, create_subscription

        # Monthly defaults and caps (max 100)
        self.assertEqual(_resolve_total_count(period='monthly'), 60)
        self.assertEqual(_resolve_total_count(period='monthly', total_count=120), 100)
        self.assertEqual(_resolve_total_count(period='monthly', total_count=50), 50)

        # Yearly defaults and caps (max 10)
        self.assertEqual(_resolve_total_count(period='yearly'), 10)
        self.assertEqual(_resolve_total_count(period='annual', total_count=20), 10)
        self.assertEqual(_resolve_total_count(period='yearly', total_count=5), 5)

        # Weekly defaults and caps (max 1040)
        self.assertEqual(_resolve_total_count(period='weekly'), 52)
        self.assertEqual(_resolve_total_count(period='weekly', total_count=2000), 1040)

        # Daily defaults and caps (max 7300)
        self.assertEqual(_resolve_total_count(period='daily'), 365)
        self.assertEqual(_resolve_total_count(period='daily', total_count=10000), 7300)

        # Test create_subscription passes bounded total_count to razorpay client
        with patch('app.billing.razorpay_service.client') as mock_client_fn:
            mock_client = MagicMock()
            mock_client_fn.return_value = mock_client
            mock_client.subscription.create.return_value = {'id': 'sub_test_123'}

            create_subscription('plan_123', {'test': '1'}, period='yearly')
            mock_client.subscription.create.assert_called_once_with({
                'plan_id': 'plan_123',
                'total_count': 10,
                'customer_notify': 1,
                'notes': {'test': '1'},
            })


if __name__ == '__main__':
    unittest.main()

