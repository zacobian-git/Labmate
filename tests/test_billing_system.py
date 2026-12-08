"""Subscription billing: checkout, verified activation, webhooks, lifecycle, entitlements.

Razorpay is replaced by ``FakeRazorpay``, a small stateful stand-in for the
Plans, Subscriptions, Payments and Refunds APIs. Webhooks are signed exactly as
Razorpay signs them and posted to the real endpoint.

By default the tests use an in-memory database. To run them against
PostgreSQL (recommended before deploying), point BILLING_TEST_DATABASE_URL at
an empty, disposable database:

    BILLING_TEST_DATABASE_URL=postgresql+psycopg2://user@localhost/labcore_test pytest tests/test_billing_system.py
"""
import hashlib
import hmac
import json
import os
import unittest
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import StaticPool
from werkzeug.security import generate_password_hash

from app import create_app
from app.billing import access
from app.billing.access import entitlement, get_plan_quotas, user_can_add_inventory_item, user_can_add_member
from app.billing.pricing import annual_saving, quote
from app.billing.razorpay_service import _resolve_total_count, verify_checkout_signature
from app.billing.seed import seed_plans_to_db
from app.extensions import db
from app.models import (BillingEvent, InventoryItem, Membership, Organization, Profile, SystemSettings, payments,
                        plans, subscription)

KEY_SECRET = 'rzp_test_key_secret'
WEBHOOK_SECRET = 'rzp_test_webhook_secret'
PG_URL = os.getenv('BILLING_TEST_DATABASE_URL')


def _ts(d):
    if isinstance(d, datetime):
        return int(d.timestamp())
    return int(datetime(d.year, d.month, d.day, 6, tzinfo=timezone.utc).timestamp())


class FakeRazorpay:
    """Stateful stand-in for the parts of the Razorpay API LABCORE uses."""

    class _Res:
        def __init__(self, **fns):
            self.__dict__.update(fns)

    def __init__(self):
        self.plans, self.subs, self.payments, self.refunds = {}, {}, {}, {}
        self.calls = []
        self.fail_next = None
        self.plan = self._Res(create=self._plan_create, fetch=lambda pid: self.plans[pid])
        self.subscription = self._Res(create=self._sub_create, fetch=self._sub_fetch,
                                      edit=self._sub_edit, cancel=self._sub_cancel)
        self.payment = self._Res(fetch=lambda pid: dict(self.payments[pid]), refund=self._refund)

    def _call(self, name, *args):
        self.calls.append((name,) + args)
        if self.fail_next == name:
            self.fail_next = None
            raise RuntimeError(f'{name} failed (simulated)')

    def _plan_create(self, body):
        self._call('plan.create', body)
        pid = f'plan_{len(self.plans) + 1:04d}'
        self.plans[pid] = {'id': pid, 'period': body['period'], 'item': dict(body['item'])}
        return self.plans[pid]

    def _sub_create(self, body):
        self._call('subscription.create', body)
        sid = f'sub_{uuid.uuid4().hex[:12]}'
        self.subs[sid] = {'id': sid, 'entity': 'subscription', 'plan_id': body['plan_id'], 'status': 'created',
                          'notes': body.get('notes', {}), 'paid_count': 0, 'total_count': body['total_count'],
                          'start_at': body.get('start_at'), 'expire_by': body.get('expire_by'),
                          'current_start': None, 'current_end': None, 'charge_at': None, 'customer_id': None,
                          'payment_method': None}
        return dict(self.subs[sid])

    def _sub_fetch(self, sid):
        self._call('subscription.fetch', sid)
        return dict(self.subs[sid])

    def _sub_edit(self, sid, body):
        self._call('subscription.edit', sid, body)
        return dict(self.subs[sid])

    def _sub_cancel(self, sid, body):
        self._call('subscription.cancel', sid, body)
        if not body.get('cancel_at_cycle_end'):
            self.subs[sid]['status'] = 'cancelled'
        return dict(self.subs[sid])

    def _refund(self, pid, body):
        self._call('payment.refund', pid, body)
        rid = f'rfnd_{len(self.refunds) + 1:04d}'
        self.refunds[rid] = {'id': rid, 'payment_id': pid, 'amount': body.get('amount'), 'status': 'processed'}
        return self.refunds[rid]

    # Customer and Razorpay actions ------------------------------------------
    def charge(self, sid, start: date, method='card', status='captured'):
        """Razorpay charges one cycle starting on ``start``."""
        sub = self.subs[sid]
        amount = self.plans[sub['plan_id']]['item']['amount']
        months = 12 if self.plans[sub['plan_id']]['period'] == 'yearly' else 1
        end = _add_months(start, months)
        pid = f'pay_{uuid.uuid4().hex[:12]}'
        self.payments[pid] = {'id': pid, 'entity': 'payment', 'amount': amount, 'currency': 'INR', 'status': status,
                              'method': method, 'created_at': _ts(start), 'invoice_id': f'inv_{pid[4:]}',
                              'amount_refunded': 0,
                              'error_description': 'Card declined' if status == 'failed' else None}
        if status == 'captured':
            sub.update(status='active', paid_count=sub['paid_count'] + 1, current_start=_ts(start),
                       current_end=_ts(end), charge_at=_ts(end), payment_method=method, customer_id='cust_TEST')
        else:
            sub.update(status='pending')
        return self.payments[pid]


def _add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    return date(d.year + y, m + 1, min(d.day, 28))


class BillingTestBase(unittest.TestCase):
    def setUp(self):
        cfg = {
            'TESTING': True, 'WTF_CSRF_ENABLED': False, 'SECRET_KEY': 'test',
            'SQLALCHEMY_DATABASE_URI': PG_URL or 'sqlite:///:memory:',
            'RAZORPAY_KEY_ID': 'rzp_test_key', 'RAZORPAY_KEY_SECRET': KEY_SECRET,
            'RAZORPAY_WEBHOOK_SECRET': WEBHOOK_SECRET, 'BILLING_GRACE_DAYS': 5,
            'BILLING_ASYNC_SIDE_EFFECTS': False,
            # Never reach a real mail provider from tests (.env may hold live credentials).
            'MAIL_SERVER': None, 'MAIL_PASSWORD': None, 'MAIL_USERNAME': None,
        }
        if not PG_URL:
            cfg['SQLALCHEMY_ENGINE_OPTIONS'] = {'poolclass': StaticPool, 'connect_args': {'check_same_thread': False}}
        self.app = create_app(cfg)
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        from app.rbac import seed_permissions_to_db
        seed_permissions_to_db()
        seed_plans_to_db()
        self.gw = FakeRazorpay()
        self._patch = patch('app.billing.razorpay_service.client', return_value=self.gw)
        self._patch.start()
        self.sent_mail = []
        self._mail_patch = patch('app.services.mailer._send', side_effect=lambda *a, **k: self.sent_mail.append(a) or True)
        self._mail_patch.start()
        self.org, self.admin = self._org('BioTech Labs', 'biotech')
        self.user = self._member(self.org, 'user')
        self.lab = plans.query.filter_by(code='lab_monthly').one()
        self.lab_yearly = plans.query.filter_by(code='lab_yearly').one()
        self.pro = plans.query.filter_by(code='pro_monthly').one()
        self.free = plans.query.filter_by(code='free').one()
        from app.billing.razorpay_service import create_plan
        for p in plans.query.filter(plans.price > 0).all():
            remote = create_plan(p)
            p.razorpay_plan_id, p.razorpay_amount = remote['id'], remote['item']['amount']
        db.session.commit()
        self.gw.calls.clear()

    def tearDown(self):
        self._patch.stop()
        self._mail_patch.stop()
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    # Fixtures ---------------------------------------------------------------
    def _org(self, name, slug):
        org = Organization(id=uuid.uuid4(), name=name, slug=slug)
        db.session.add(org)
        db.session.flush()
        db.session.add(SystemSettings(organization_id=org.id, organization_slug=slug))
        admin = self._member(org, 'admin')
        db.session.commit()
        return org, admin

    def _member(self, org, role):
        p = Profile(id=uuid.uuid4(), full_name=f'{role.title()} of {org.slug}', email=f'{role}.{uuid.uuid4().hex[:6]}@{org.slug}.test',
                    password_hash=generate_password_hash('pw'), is_verified=True)
        db.session.add(p)
        db.session.flush()
        db.session.add(Membership(user_id=p.id, organization_id=org.id, role=role))
        db.session.commit()
        return p

    def client_for(self, who=None, org=None):
        c = self.app.test_client()
        with c.session_transaction() as s:
            s['user_id'] = str((who or self.admin).id)
            s['organization_id'] = str((org or self.org).id)
        return c

    def ent(self, org=None, today=None):
        access.invalidate_cache()
        db.session.expire_all()
        return entitlement((org or self.org).id, today=today)

    def subscribe(self, plan, who=None, org=None):
        resp = self.client_for(who, org).post('/billing/subscribe', json={'plan_id': str(plan.id)})
        return resp, resp.get_json()

    def webhook(self, event, sub_id=None, payment=None, refund=None, created_at=None, event_id=None, raw=None,
                signature=None):
        payload = {}
        if sub_id:
            payload['subscription'] = {'entity': dict(self.gw.subs[sub_id])}
        if payment:
            payload['payment'] = {'entity': dict(payment)}
        if refund:
            payload['refund'] = {'entity': dict(refund)}
        body = raw or json.dumps({'entity': 'event', 'event': event, 'payload': payload,
                                  'created_at': created_at or int(datetime.now(timezone.utc).timestamp())}).encode()
        sig = signature or hmac.new(WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
        resp = self.app.test_client().post('/billing/webhooks/razorpay', data=body, headers={
            'X-Razorpay-Signature': sig, 'X-Razorpay-Event-Id': event_id or f'evt_{uuid.uuid4().hex}',
            'Content-Type': 'application/json'})
        db.session.expire_all()
        return resp

    def local(self, sub_id):
        db.session.expire_all()
        return subscription.query.filter_by(subscription_id=sub_id).one()

    def start_paid(self, plan=None, start=None, method='card'):
        """Full happy path: checkout → Razorpay charge → activated + charged webhooks."""
        plan = plan or self.lab
        _, data = self.subscribe(plan)
        sid = data['subscription_id']
        pay = self.gw.charge(sid, start or date.today(), method=method)
        self.webhook('subscription.authenticated', sid)
        self.webhook('subscription.activated', sid)
        self.webhook('subscription.charged', sid, payment=pay)
        return sid, pay


class PricingAndCatalogueTests(BillingTestBase):
    def test_quote_adds_gst_and_rounds_to_paisa(self):
        q = quote(self.lab)
        self.assertEqual((q.base, q.tax, q.total, q.total_paise), (Decimal('299.00'), Decimal('53.82'), Decimal('352.82'), 35282))
        saved, pct = annual_saving(self.lab, self.lab_yearly)
        self.assertEqual(saved, Decimal('705.64'))     # 12 × 352.82 − 3,528.20
        self.assertEqual(pct, 17)

    def test_seed_is_insert_only_and_retires_legacy_without_touching_subscribers(self):
        self.lab.price = Decimal('349.00')
        legacy = plans(name='Basic Monthly', price=Decimal('399'), billing_period='monthly', max_user=3, storage_limit=250)
        db.session.add(legacy)
        db.session.commit()
        result = seed_plans_to_db(retire_legacy=True)
        self.assertEqual(result, {'inserted': 0, 'retired': 1})
        db.session.expire_all()
        self.assertEqual(plans.query.filter_by(code='lab_monthly').one().price, Decimal('349.00'))
        self.assertFalse(db.session.get(plans, legacy.id).is_active)

    def test_sync_plans_creates_razorpay_plan_with_gst_inclusive_amount(self):
        self.lab.razorpay_plan_id = self.lab.razorpay_amount = None
        db.session.commit()
        out = self.app.test_cli_runner().invoke(args=['billing', 'sync-plans'])
        self.assertEqual(out.exit_code, 0, out.output)
        db.session.expire_all()
        lab = db.session.get(plans, self.lab.id)
        self.assertEqual(self.gw.plans[lab.razorpay_plan_id]['item']['amount'], 35282)
        self.assertEqual(self.gw.plans[lab.razorpay_plan_id]['period'], 'monthly')

    def test_total_count_is_bounded(self):
        self.assertEqual(_resolve_total_count('monthly'), 60)
        self.assertEqual(_resolve_total_count('monthly', 500), 100)
        self.assertEqual(_resolve_total_count('yearly', 20), 10)

    def test_pricing_page_renders_for_visitors_and_admins(self):
        html = self.app.test_client().get('/billing/pricing').get_data(as_text=True)
        self.assertIn('₹299.00', html)
        self.assertIn('₹352.82 per month incl. 18% GST', html)
        self.assertIn('Save ₹705.64 a year (17%)', html)
        self.assertIn('Start free', html)
        admin_html = self.client_for().get('/billing/pricing').get_data(as_text=True)
        self.assertIn(f'data-plan-id="{self.lab.id}"', admin_html)
        self.assertNotIn(KEY_SECRET, admin_html)


class EntitlementTests(BillingTestBase):
    def test_new_org_is_on_free_plan_and_reading_writes_nothing(self):
        ent = self.ent()
        self.assertEqual(ent.plan.code, 'free')
        self.assertFalse(ent.is_paid)
        self.assertEqual(subscription.query.count(), 0)
        self.assertEqual(get_plan_quotas(self.org.id)['max_items'], 100)

    def test_free_limits_apply_to_members_and_items(self):
        self.assertFalse(user_can_add_member(self.org.id))          # admin + user = 2 of 2
        db.session.add_all([InventoryItem(organization_id=self.org.id, name=f'Item {i}', quantity=1) for i in range(100)])
        db.session.commit()
        access.invalidate_cache()
        self.assertFalse(user_can_add_inventory_item(self.org.id))

    def test_one_live_subscription_per_org_is_enforced_by_the_database(self):
        for n in range(2):
            db.session.add(subscription(user_id=self.admin.id, organization_id=self.org.id, plan_id=self.lab.id,
                                        subscription_id=f'sub_dup{n}', status='active', start_date=date.today(),
                                        end_date=date.today()))
        with self.assertRaises(IntegrityError):
            db.session.commit()
        db.session.rollback()

    def test_organization_allows_only_one_admin(self):
        p = Profile(id=uuid.uuid4(), full_name='Second', email='second@biotech.test')
        db.session.add_all([p, Membership(user_id=p.id, organization_id=self.org.id, role='admin')])
        with self.assertRaises(IntegrityError):
            db.session.commit()
        db.session.rollback()


class CheckoutTests(BillingTestBase):
    def test_checkout_records_subscription_but_grants_nothing_until_paid(self):
        resp, data = self.subscribe(self.lab)
        self.assertEqual(resp.status_code, 200, data)
        self.assertEqual(data['status'], 'checkout')
        self.assertEqual(data['key_id'], 'rzp_test_key')
        local = self.local(data['subscription_id'])
        self.assertEqual((local.status, local.plan_id, local.amount), ('created', self.lab.id, Decimal('352.82')))
        created = [c for c in self.gw.calls if c[0] == 'subscription.create'][0][1]
        self.assertEqual(created['plan_id'], self.lab.razorpay_plan_id)
        self.assertEqual(created['notes']['labcore_organization_id'], str(self.org.id))
        self.assertTrue(created['expire_by'])
        self.assertFalse(self.ent().is_paid)

    def test_double_click_reuses_the_open_checkout(self):
        _, first = self.subscribe(self.lab)
        _, second = self.subscribe(self.lab)
        self.assertEqual(first['subscription_id'], second['subscription_id'])
        self.assertEqual(sum(c[0] == 'subscription.create' for c in self.gw.calls), 1)

    def test_browser_cannot_choose_price_or_unknown_plans(self):
        resp = self.client_for().post('/billing/subscribe', json={'plan_id': str(self.lab.id), 'amount': 1, 'price': 1})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.local(resp.get_json()['subscription_id']).amount, Decimal('352.82'))
        self.assertEqual(self.subscribe(plans(id=uuid.uuid4()))[0].status_code, 404)
        self.lab.is_active = False
        db.session.commit()
        self.assertEqual(self.subscribe(self.lab)[0].status_code, 404)

    def test_price_mismatch_with_razorpay_plan_refuses_checkout(self):
        self.lab.price = Decimal('249.00')          # DB edited, Razorpay plan still charges ₹352.82
        db.session.commit()
        resp, data = self.subscribe(self.lab)
        self.assertEqual((resp.status_code, data['code']), (409, 'price_mismatch'))
        self.assertFalse(any(c[0] == 'subscription.create' for c in self.gw.calls))

    def test_unsynced_plan_and_gateway_failure_give_clear_errors(self):
        self.pro.razorpay_plan_id = None
        db.session.commit()
        resp, data = self.subscribe(self.pro)
        self.assertEqual((resp.status_code, data['code']), (503, 'plan_not_synced'))
        self.gw.fail_next = 'subscription.create'
        resp, data = self.subscribe(self.lab)
        self.assertEqual(resp.status_code, 502)
        self.assertNotIn('simulated', data['error'])      # internal errors are not shown to users
        self.assertEqual(subscription.query.count(), 0)

    def test_standard_user_cannot_buy(self):
        resp = self.client_for(self.user).post('/billing/subscribe', json={'plan_id': str(self.lab.id)})
        self.assertIn(resp.status_code, (302, 403))
        self.assertEqual(subscription.query.count(), 0)


class ActivationTests(BillingTestBase):
    def test_successful_payment_activates_only_after_verified_webhook(self):
        _, data = self.subscribe(self.lab)
        sid = data['subscription_id']
        pay = self.gw.charge(sid, date.today())
        self.assertFalse(self.ent().is_paid)             # Razorpay charged, no event yet
        self.assertEqual(self.webhook('subscription.activated', sid).status_code, 200)
        self.webhook('subscription.charged', sid, payment=pay)
        ent = self.ent()
        self.assertTrue(ent.is_paid)
        self.assertEqual(ent.plan.id, self.lab.id)
        self.assertEqual(ent.paid_through, _add_months(date.today(), 1))
        row = payments.query.filter_by(payment_id=pay['id']).one()
        self.assertEqual((row.amount, row.status, row.payment_method), (Decimal('352.82'), 'captured', 'card'))
        self.assertEqual(get_plan_quotas(self.org.id)['max_users'], 5)
        self.assertTrue(BillingEvent.query.filter_by(event_type='subscription.status.active').count())

    def test_activation_without_a_paid_cycle_unlocks_nothing(self):
        _, data = self.subscribe(self.pro)
        sid = data['subscription_id']
        self.gw.subs[sid]['status'] = 'active'         # active but paid_count 0 (no charge yet)
        self.webhook('subscription.activated', sid)
        self.assertEqual(self.local(sid).status, 'active')
        self.assertFalse(self.ent().is_paid)

    def test_checkout_callback_is_verified_against_razorpay_not_trusted(self):
        _, data = self.subscribe(self.lab)
        sid = data['subscription_id']
        pay = self.gw.charge(sid, date.today())
        sig = hmac.new(KEY_SECRET.encode(), f"{pay['id']}|{sid}".encode(), hashlib.sha256).hexdigest()
        resp = self.client_for().post('/billing/checkout/confirm', json={
            'razorpay_payment_id': pay['id'], 'razorpay_subscription_id': sid, 'razorpay_signature': sig})
        self.assertEqual(resp.status_code, 200, resp.get_json())
        self.assertTrue(resp.get_json()['active'])
        self.assertIn(('subscription.fetch', sid), self.gw.calls)      # state came from Razorpay
        self.assertTrue(self.ent().is_paid)
        # The webhook arriving later changes nothing and adds no second payment.
        self.webhook('subscription.charged', sid, payment=pay)
        self.assertEqual(payments.query.count(), 1)

    def test_valid_callback_for_an_unpaid_subscription_does_not_activate(self):
        _, data = self.subscribe(self.lab)
        sid = data['subscription_id']
        sig = hmac.new(KEY_SECRET.encode(), f"pay_fake|{sid}".encode(), hashlib.sha256).hexdigest()
        self.gw.payments['pay_fake'] = {'id': 'pay_fake', 'status': 'failed', 'amount': 35282, 'method': 'card'}
        resp = self.client_for().post('/billing/checkout/confirm', json={
            'razorpay_payment_id': 'pay_fake', 'razorpay_subscription_id': sid, 'razorpay_signature': sig})
        self.assertFalse(resp.get_json()['active'])
        self.assertFalse(self.ent().is_paid)

    def test_forged_signature_is_rejected(self):
        _, data = self.subscribe(self.pro)
        resp = self.client_for().post('/billing/checkout/confirm', json={
            'razorpay_payment_id': 'pay_x', 'razorpay_subscription_id': data['subscription_id'], 'razorpay_signature': 'f' * 64})
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(self.ent().is_paid)
        self.assertEqual(BillingEvent.query.filter_by(event_type='checkout.signature_invalid').count(), 1)

    def test_another_org_cannot_claim_a_payment(self):
        other_org, other_admin = self._org('Rival Lab', 'rival')
        _, data = self.subscribe(self.pro)
        sid = data['subscription_id']
        pay = self.gw.charge(sid, date.today())
        sig = hmac.new(KEY_SECRET.encode(), f"{pay['id']}|{sid}".encode(), hashlib.sha256).hexdigest()
        resp = self.client_for(other_admin, other_org).post('/billing/checkout/confirm', json={
            'razorpay_payment_id': pay['id'], 'razorpay_subscription_id': sid, 'razorpay_signature': sig})
        self.assertEqual(resp.status_code, 404)
        self.assertFalse(self.ent(other_org).is_paid)
        status = self.client_for(other_admin, other_org).get(f'/billing/status?subscription_id={sid}')
        self.assertEqual(status.status_code, 404)

    def test_verify_checkout_signature_uses_the_server_subscription_id(self):
        sig = hmac.new(KEY_SECRET.encode(), b'pay_1|sub_server', hashlib.sha256).hexdigest()
        self.assertTrue(verify_checkout_signature('pay_1', 'sub_server', sig))
        self.assertFalse(verify_checkout_signature('pay_1', 'sub_other', sig))


class WebhookTests(BillingTestBase):
    def test_invalid_signature_is_rejected_and_nothing_is_stored(self):
        _, data = self.subscribe(self.lab)
        sid = data['subscription_id']
        self.gw.charge(sid, date.today())
        resp = self.webhook('subscription.activated', sid, signature='0' * 64)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(self.local(sid).status, 'created')
        self.assertEqual(BillingEvent.query.filter_by(source='webhook').count(), 0)

    def test_duplicate_delivery_is_applied_once(self):
        _, data = self.subscribe(self.lab)
        sid = data['subscription_id']
        pay = self.gw.charge(sid, date.today())
        first = self.webhook('subscription.charged', sid, payment=pay, event_id='evt_same')
        second = self.webhook('subscription.charged', sid, payment=pay, event_id='evt_same')
        third = self.webhook('payment.captured', payment=dict(pay, subscription_id=sid))   # same payment, new event
        self.assertEqual(first.get_json()['status'], 'processed')
        self.assertEqual(second.get_json()['status'], 'duplicate')
        self.assertEqual(third.status_code, 200)
        self.assertEqual(payments.query.count(), 1)
        self.assertEqual(self.local(sid).paid_count, 1)

    def test_out_of_order_events_do_not_move_state_backwards(self):
        sid, _ = self.start_paid(self.lab)
        now = int(datetime.now(timezone.utc).timestamp())
        stale_pending = dict(self.gw.subs[sid], status='pending')
        self.gw.subs[sid] = stale_pending
        self.webhook('subscription.pending', sid, created_at=now - 3600)     # older than what was applied
        self.assertEqual(self.local(sid).status, 'active')
        self.assertTrue(self.ent().is_paid)

    def test_processing_error_returns_500_so_razorpay_retries(self):
        _, data = self.subscribe(self.lab)
        sid = data['subscription_id']
        pay = self.gw.charge(sid, date.today())
        with patch('app.billing.lifecycle.record_payment', side_effect=RuntimeError('db down')):
            resp = self.webhook('subscription.charged', sid, payment=pay, event_id='evt_retry')
        self.assertEqual(resp.status_code, 500)
        self.assertEqual(BillingEvent.query.filter_by(event_id='evt_retry').one().status, 'failed')
        self.assertFalse(self.ent().is_paid)
        retry = self.webhook('subscription.charged', sid, payment=pay, event_id='evt_retry')
        self.assertEqual(retry.get_json()['status'], 'processed')
        self.assertTrue(self.ent().is_paid)

    def test_unknown_subscription_is_adopted_only_with_valid_ownership(self):
        sid = self.gw._sub_create({'plan_id': self.lab.razorpay_plan_id, 'total_count': 60, 'notes': {
            'labcore_organization_id': str(self.org.id), 'labcore_user_id': str(self.admin.id)}})['id']
        pay = self.gw.charge(sid, date.today())
        self.webhook('subscription.charged', sid, payment=pay)
        self.assertEqual(self.local(sid).organization_id, self.org.id)
        self.assertTrue(self.ent().is_paid)
        foreign = self.gw._sub_create({'plan_id': self.lab.razorpay_plan_id, 'total_count': 60, 'notes': {}})['id']
        self.gw.charge(foreign, date.today())
        self.assertEqual(self.webhook('subscription.activated', foreign).get_json()['status'], 'untracked')
        self.assertEqual(subscription.query.filter_by(subscription_id=foreign).count(), 0)

    def test_refund_processed_updates_the_payment(self):
        sid, pay = self.start_paid(self.lab)
        refund = {'id': 'rfnd_1', 'payment_id': pay['id'], 'amount': 10000, 'status': 'processed'}
        self.webhook('refund.processed', refund=refund, event_id='evt_r1')
        self.webhook('refund.processed', refund=refund, event_id='evt_r1')     # duplicate
        row = payments.query.filter_by(payment_id=pay['id']).one()
        self.assertEqual((row.amount_refunded, row.status), (Decimal('100.00'), 'partially_refunded'))


class LifecycleTests(BillingTestBase):
    def test_renewal_extends_the_same_subscription(self):
        sid, _ = self.start_paid(self.lab)
        first_end = self.local(sid).paid_through
        pay2 = self.gw.charge(sid, first_end)
        self.webhook('subscription.charged', sid, payment=pay2)
        local = self.local(sid)
        self.assertEqual((local.paid_count, local.paid_through), (2, _add_months(first_end, 1)))
        self.assertEqual(subscription.query.count(), 1)
        self.assertEqual(payments.query.count(), 2)

    def test_delayed_renewal_webhook_keeps_access_through_grace_only(self):
        sid, _ = self.start_paid(self.lab)
        end = self.local(sid).paid_through
        self.assertEqual(self.ent(today=end + timedelta(days=3)).state, 'grace')
        self.assertTrue(self.ent(today=end + timedelta(days=5)).is_paid)
        self.assertEqual(self.ent(today=end + timedelta(days=6)).plan.code, 'free')

    def test_failed_renewal_retries_then_halts_then_falls_back(self):
        sid, _ = self.start_paid(self.lab)
        end = self.local(sid).paid_through
        failed = self.gw.charge(sid, end, status='failed')
        self.webhook('subscription.pending', sid, payment=failed)
        self.assertEqual(self.local(sid).status, 'pending')
        self.assertEqual(payments.query.filter_by(payment_id=failed['id']).one().status, 'failed')
        ent = self.ent(today=end + timedelta(days=2))
        self.assertTrue(ent.is_paid and ent.payment_issue)
        self.gw.subs[sid]['status'] = 'halted'
        self.webhook('subscription.halted', sid)
        self.assertEqual(self.ent(today=end + timedelta(days=6)).plan.code, 'free')
        # Customer fixes the card; Razorpay charges and the plan returns.
        pay = self.gw.charge(sid, end + timedelta(days=7))
        self.webhook('subscription.charged', sid, payment=pay)
        self.assertTrue(self.ent(today=end + timedelta(days=8)).is_paid)

    def test_cancel_stops_renewal_and_keeps_access_until_period_end(self):
        sid, _ = self.start_paid(self.lab)
        resp = self.client_for().post('/billing/cancel')
        self.assertEqual(resp.status_code, 200, resp.get_json())
        self.assertIn(('subscription.cancel', sid, {'cancel_at_cycle_end': 1}), self.gw.calls)
        local = self.local(sid)
        self.assertTrue(local.cancel_at_period_end)
        self.assertEqual(self.client_for().post('/billing/cancel').status_code, 400)
        end = local.paid_through
        self.gw.subs[sid].update(status='cancelled', ended_at=_ts(end))
        self.webhook('subscription.cancelled', sid)
        self.assertTrue(self.ent(today=end).is_paid)
        self.assertEqual(self.ent(today=end + timedelta(days=1)).plan.code, 'free')   # no grace after cancel

    def test_moving_to_free_cancels_at_razorpay(self):
        sid, _ = self.start_paid(self.lab)
        resp, data = self.subscribe(self.free)
        self.assertEqual(resp.status_code, 200, data)
        self.assertEqual(data['status'], 'scheduled')
        self.assertIn(('subscription.cancel', sid, {'cancel_at_cycle_end': 1}), self.gw.calls)
        self.assertEqual(self.local(sid).pending_plan_id, self.free.id)
        self.assertTrue(self.ent().is_paid)                 # still paid until the period ends

    def test_card_upgrade_applies_only_when_razorpay_confirms(self):
        sid, _ = self.start_paid(self.lab, method='card')
        resp, data = self.subscribe(self.pro)
        self.assertEqual(data['status'], 'scheduled', data)
        self.assertIn(('subscription.edit', sid, {'plan_id': self.pro.razorpay_plan_id, 'schedule_change_at': 'now',
                                                  'customer_notify': 1}), self.gw.calls)
        self.assertEqual(self.ent().plan.id, self.lab.id)          # not yet
        self.gw.subs[sid]['plan_id'] = self.pro.razorpay_plan_id
        self.webhook('subscription.updated', sid)
        self.assertEqual(self.ent().plan.id, self.pro.id)
        self.assertIsNone(self.local(sid).pending_plan_id)
        self.assertEqual(subscription.query.count(), 1)

    def test_card_downgrade_is_scheduled_for_cycle_end(self):
        sid, _ = self.start_paid(self.pro, method='card')
        _, data = self.subscribe(self.lab)
        self.assertEqual(data['status'], 'scheduled')
        edit = [c for c in self.gw.calls if c[0] == 'subscription.edit'][0]
        self.assertEqual(edit[2]['schedule_change_at'], 'cycle_end')
        self.assertEqual(self.ent().plan.id, self.pro.id)

    def test_upi_change_starts_a_replacement_after_the_paid_period(self):
        old_sid, _ = self.start_paid(self.lab, method='upi')
        paid_through = self.local(old_sid).paid_through
        resp, data = self.subscribe(self.pro)
        self.assertEqual(data['status'], 'checkout', data)
        new_sid = data['subscription_id']
        self.assertEqual(self.gw.subs[new_sid]['start_at'], _ts(paid_through + timedelta(days=1)) - 6 * 3600)
        self.assertEqual(self.local(new_sid).replaces_id, self.local(old_sid).id)
        # Customer authorises the new mandate: the old one stops renewing.
        self.gw.subs[new_sid]['status'] = 'authenticated'
        self.webhook('subscription.authenticated', new_sid)
        self.assertIn(('subscription.cancel', old_sid, {'cancel_at_cycle_end': 1}), self.gw.calls)
        self.assertEqual(self.ent().plan.id, self.lab.id)             # still on the paid Lab period
        # The new subscription starts and is charged.
        pay = self.gw.charge(new_sid, paid_through + timedelta(days=1), method='upi')
        self.webhook('subscription.activated', new_sid)
        self.webhook('subscription.charged', new_sid, payment=pay)
        self.assertEqual(self.local(old_sid).status, 'replaced')
        self.assertEqual(self.ent(today=paid_through + timedelta(days=2)).plan.id, self.pro.id)
        self.assertEqual(subscription.query.filter(subscription.status.in_(('active', 'pending', 'halted'))).count(), 1)

    def test_resubscribe_after_expiry(self):
        sid, _ = self.start_paid(self.lab)
        self.gw.subs[sid]['status'] = 'cancelled'
        self.webhook('subscription.cancelled', sid)
        local = self.local(sid)
        local.paid_through = date.today() - timedelta(days=1)
        db.session.commit()
        self.assertFalse(self.ent().is_paid)
        sid2, _ = self.start_paid(self.pro)
        self.assertNotEqual(sid, sid2)
        self.assertEqual(self.ent().plan.id, self.pro.id)

    def test_reconcile_expires_abandoned_checkouts_and_repairs_missed_webhooks(self):
        _, data = self.subscribe(self.lab)
        abandoned = self.local(data['subscription_id'])
        abandoned.checkout_expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
        db.session.commit()
        out = self.app.test_cli_runner().invoke(args=['billing', 'reconcile'])
        self.assertEqual(out.exit_code, 0, out.output)
        self.assertEqual(self.local(data['subscription_id']).status, 'expired')

        org2, admin2 = self._org('Quiet Lab', 'quiet')
        _, data2 = self.subscribe(self.lab, admin2, org2)
        self.gw.charge(data2['subscription_id'], date.today())     # paid, but every webhook was lost
        self.assertFalse(self.ent(org2).is_paid)
        self.app.test_cli_runner().invoke(args=['billing', 'reconcile'])
        self.assertTrue(self.ent(org2).is_paid)


class PageTests(BillingTestBase):
    def test_dashboard_and_history_show_verified_data(self):
        self.assertIn('You are on the free plan', self.client_for().get('/billing/').get_data(as_text=True))
        sid, pay = self.start_paid(self.lab)
        html = self.client_for().get('/billing/').get_data(as_text=True)
        self.assertIn('₹352.82', html)
        self.assertIn(pay['id'], html)
        self.assertIn('Stop renewal', html)
        self.assertIn(self.local(sid).paid_through.strftime('%d %b %Y'), html)
        self.assertNotIn('<style', html.split('<main')[-1])
        self.assertIn(pay['id'], self.client_for().get('/billing/history').get_data(as_text=True))
        self.assertIn(self.client_for(self.user).get('/billing/').status_code, (302, 403))


if __name__ == '__main__':
    unittest.main()
