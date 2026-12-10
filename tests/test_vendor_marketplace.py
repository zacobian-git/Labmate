"""Vendor portal, vendor subscription and lab vendor marketplace.

Builds on the billing test base: FakeRazorpay stands in for Razorpay and
webhooks are signed and posted to the real endpoint.
"""
import hashlib
import hmac
import re
import tempfile
import uuid
from datetime import date, datetime, timedelta, timezone
from io import BytesIO

from werkzeug.security import generate_password_hash

from app.extensions import db
from app.models import (LabVendorLink, Membership, Profile, PurchaseRecord, Supplier, SupplierInvitation,
                        VendorAccount, VendorCategory, VendorDocument, VendorPayment, VendorSubscription,
                        VendorUser, plans)
from app.vendor import services, throttle
from app.vendor.cli import seed_categories
from test_billing_system import KEY_SECRET, BillingTestBase
from tests.plan_helpers import grant_plan

GSTIN = '27AAPFU0939F1ZV'          # valid check digit, Maharashtra (27)
GSTIN_2 = '33AAACH7409R1Z8'        # valid, Tamil Nadu (33)
PASSWORD = 'VendorPass123'


class VendorTestBase(BillingTestBase):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.app.config.update(VENDOR_RATE_LIMITS=False, STORAGE_BACKEND='local', UPLOAD_FOLDER=self.tmp.name,
                               PRIVATE_UPLOAD_FOLDER=self.tmp.name + '/private')
        throttle.reset()
        seed_categories()
        self.vendor_plan = plans.query.filter_by(code='vendor_monthly').one()
        self.outbox = self.app.extensions.setdefault('vendor_outbox', [])
        self.outbox.clear()
        from tests.plan_helpers import grant_plan
        grant_plan(self.org)            # the marketplace is a paid-plan feature

    def tearDown(self):
        super().tearDown()
        self.tmp.cleanup()

    # Fixtures ---------------------------------------------------------------
    def make_vendor(self, name='Acme Scientific', status='verified', paid=True, email=None, gstin=GSTIN,
                    paid_through=None):
        email = email or f'{uuid.uuid4().hex[:8]}@acme.test'
        vendor = VendorAccount(id=uuid.uuid4(), business_name=name, slug=services.unique_slug(name),
                               contact_person='Asha Rao', email=email, phone='+919876543210', status=status,
                               id_type='gstin', id_number=gstin, gstin=gstin, pan=gstin[2:12], state_code=gstin[:2],
                               city='Mumbai', description='Reagents and plasticware.',
                               verified_at=datetime.now(timezone.utc) if status == 'verified' else None)
        vendor.categories = [VendorCategory.query.filter_by(slug='reagents').one()]
        user = VendorUser(id=uuid.uuid4(), vendor_id=vendor.id, email=email, full_name='Asha Rao',
                          password_hash=generate_password_hash(PASSWORD), is_owner=True,
                          email_verified_at=datetime.now(timezone.utc))
        db.session.add_all([vendor, user])
        db.session.flush()
        if paid:
            db.session.add(VendorSubscription(vendor_id=vendor.id, plan_id=self.vendor_plan.id,
                                              gateway_id=f'sub_seed_{uuid.uuid4().hex[:8]}', status='active',
                                              paid_count=1,
                                              paid_through=paid_through or date.today() + timedelta(days=20)))
        db.session.commit()
        return vendor, user

    def vendor_client(self, user, password=PASSWORD):
        c = self.app.test_client()
        r = c.post('/vendor/login', data={'email': user.email, 'password': password})
        self.assertEqual(r.status_code, 302, r.data[:300])
        return c

    def request_link(self, vendor, client=None, **body):
        client = client or self.client_for(self.admin)
        return client.post(f'/purchasing/marketplace/{vendor.slug}/request', json=body)

    def link(self, vendor, user):
        r = self.request_link(vendor)
        self.assertEqual(r.status_code, 201, r.get_json())
        link_id = r.get_json()['link_id']
        r = self.vendor_client(user).post(f'/vendor/requests/{link_id}/accept', json={})
        self.assertEqual(r.status_code, 200, r.get_json())
        db.session.expire_all()
        return db.session.get(LabVendorLink, uuid.UUID(link_id))


# ── Registration, verification and sign-in ────────────────────────────────────

class VendorAccountTests(VendorTestBase):
    def _register(self, client, email='owner@newco.test'):
        return client.post('/vendor/register', data={
            'business_name': 'NewCo Labs Supply', 'contact_person': 'Ravi Kumar', 'email': email,
            'phone': '098765 43210', 'password': PASSWORD, 'confirm_password': PASSWORD, 'accept_terms': 'y'})

    def test_register_verify_and_sign_in(self):
        c = self.app.test_client()
        r = self._register(c)
        self.assertEqual(r.status_code, 200)
        self.assertIn(b'Check your email', r.data)
        vendor = VendorAccount.query.one()
        self.assertEqual((vendor.status, vendor.phone), ('pending', '+919876543210'))
        self.assertIsNone(vendor.owner.email_verified_at)
        link = re.search(r'/vendor/verify/([\w.\-]+)', self.outbox[-1]['html']).group(0)

        self.assertEqual(c.get(link).status_code, 302)
        db.session.expire_all()
        self.assertIsNotNone(VendorUser.query.one().email_verified_at)
        self.assertEqual(c.get(link).status_code, 400)               # single use

        r = c.post('/vendor/login', data={'email': 'OWNER@newco.test', 'password': PASSWORD})
        self.assertIn('/vendor/onboarding', r.location)

    def test_duplicate_email_is_not_revealed(self):
        self._register(self.app.test_client())
        r = self._register(self.app.test_client())
        self.assertIn(b'Check your email', r.data)
        self.assertEqual(VendorAccount.query.count(), 1)
        self.assertIn('already have', self.outbox[-1]['subject'])

    def test_weak_password_and_bad_mobile_are_rejected(self):
        r = self.app.test_client().post('/vendor/register', data={
            'business_name': 'X Co', 'contact_person': 'Ravi', 'email': 'x@x.test', 'phone': '12345',
            'password': '1234567890', 'confirm_password': '1234567890', 'accept_terms': 'y'})
        self.assertEqual(VendorAccount.query.count(), 0)
        self.assertIn(b'10-digit Indian mobile', r.data)
        self.assertIn(b'too easy to guess', r.data)

    def test_wrong_password_and_suspended_accounts(self):
        vendor, user = self.make_vendor()
        c = self.app.test_client()
        r = c.post('/vendor/login', data={'email': user.email, 'password': 'wrong-password'})
        self.assertEqual(r.status_code, 401)
        r = c.post('/vendor/login', data={'email': 'nobody@x.test', 'password': 'wrong-password'})
        self.assertEqual(r.status_code, 401)
        vendor.status = 'suspended'
        db.session.commit()
        self.assertEqual(c.post('/vendor/login', data={'email': user.email, 'password': PASSWORD}).status_code, 403)

    def test_login_is_rate_limited(self):
        self.app.config['VENDOR_RATE_LIMITS'] = True
        c = self.app.test_client()
        codes = [c.post('/vendor/login', data={'email': 'a@b.test', 'password': 'nope-nope-nope'}).status_code
                 for _ in range(11)]
        self.assertEqual(codes[-1], 429)
        self.assertNotIn(429, codes[:10])

    def test_password_reset_link_works_once_and_ends_sessions(self):
        _, user = self.make_vendor()
        signed_in = self.vendor_client(user)
        c = self.app.test_client()
        c.post('/vendor/forgot', data={'email': user.email})
        link = re.search(r'/vendor/reset/([\w.\-]+)', self.outbox[-1]['html']).group(0)
        r = c.post(link, data={'password': 'BrandNewPass42', 'confirm_password': 'BrandNewPass42'})
        self.assertIn('/vendor/login', r.location)
        self.assertIn('/vendor/forgot', c.get(link).location)          # used
        self.assertIn('/vendor/login', signed_in.get('/vendor/dashboard').location)
        self.vendor_client(user, 'BrandNewPass42')

    def test_lab_and_vendor_sessions_are_separate(self):
        _, user = self.make_vendor()
        vc = self.vendor_client(user)
        self.assertEqual(vc.get('/vendor/dashboard').status_code, 200)
        self.assertTrue(vc.get('/purchasing/vendors').location.startswith('/login'))

        lab = self.client_for(self.admin)
        self.assertEqual(lab.get('/purchasing/vendors').status_code, 200)
        self.assertIn('/vendor/login', lab.get('/vendor/dashboard').location)

        # One browser can hold both sessions at once.
        lab.post('/vendor/login', data={'email': user.email, 'password': PASSWORD})
        self.assertEqual(lab.get('/vendor/dashboard').status_code, 200)
        self.assertEqual(lab.get('/purchasing/vendors').status_code, 200)
        lab.post('/vendor/logout')
        self.assertEqual(lab.get('/purchasing/vendors').status_code, 200)

    def test_vendor_email_gets_generic_error_on_lab_login(self):
        _, user = self.make_vendor()
        c = self.app.test_client()
        r = c.post('/login', data={'email': user.email, 'password': PASSWORD})
        unknown = self.app.test_client().post('/login', data={'email': 'nobody@x.test', 'password': PASSWORD})
        self.assertEqual(r.status_code, unknown.status_code)
        self.assertNotEqual(r.status_code, 302)
        with c.session_transaction() as session:
            self.assertNotIn('user_id', session)


# ── Identity, documents and review ────────────────────────────────────────────

class VendorOnboardingTests(VendorTestBase):
    def setUp(self):
        super().setUp()
        self.vendor, self.user = self.make_vendor(status='pending', paid=False, gstin=GSTIN)
        self.vendor.id_type = self.vendor.id_number = self.vendor.gstin = self.vendor.pan = None
        db.session.commit()
        self.c = self.vendor_client(self.user)

    def identity(self, **over):
        data = {'id_type': 'gstin', 'id_number': GSTIN.lower(), 'legal_name': 'Acme Scientific Pvt Ltd',
                'address_line': '12 Lab Road, Andheri', 'city': 'Mumbai', 'state_code': '27',
                'pincode': '400053', 'categories': ['reagents', 'glassware']}
        data.update(over)
        return self.c.post('/vendor/onboarding/identity', data=data)

    def upload(self, data=b'%PDF-1.4\n%test\n', kind='gst_certificate', name='gst.pdf'):
        return self.c.post('/vendor/documents', data={'kind': kind, 'file': (BytesIO(data), name)},
                           content_type='multipart/form-data', headers={'Accept': 'application/json'})

    def test_gstin_checksum_and_state_are_validated(self):
        r = self.identity(id_number='27AAPFU0939F1ZX')
        self.assertIn(b'check', r.data.lower())
        r = self.identity(state_code='29')
        self.assertIn(b'registered in Maharashtra', r.data)
        db.session.expire_all()
        self.assertIsNone(db.session.get(VendorAccount, self.vendor.id).id_number)

        self.assertEqual(self.identity(state_code='29', office_elsewhere='y').status_code, 302)
        db.session.expire_all()
        v = db.session.get(VendorAccount, self.vendor.id)
        self.assertEqual((v.gstin, v.pan), (GSTIN, 'AAPFU0939F'))
        self.assertIn('state_mismatch', v.flags)
        self.assertEqual(sorted(c.slug for c in v.categories), ['glassware', 'reagents'])

    def test_duplicate_gstin_refused_and_shared_pan_flagged(self):
        self.make_vendor(name='Other Co', gstin=GSTIN)
        r = self.identity()
        self.assertIn(b'already registered', r.data)
        # Same PAN as another account (e.g. a branch): accepted, flagged for review (D5).
        self.assertEqual(self.identity(id_type='pan', id_number='AAPFU0939F').status_code, 302)
        db.session.expire_all()
        self.assertIn('pan_reuse', db.session.get(VendorAccount, self.vendor.id).flags)

    def test_documents_are_sniffed_and_needed_before_submission(self):
        self.identity()
        r = self.c.post('/vendor/onboarding/submit')
        self.assertIn('#documents', r.location)
        self.assertEqual(self.upload(b'MZ\x90\x00 not a pdf', name='gst.pdf').status_code, 400)
        self.assertEqual(self.upload(b'').status_code, 400)
        self.assertEqual(self.upload(b'%PDF-' + b'0' * (5 * 1024 * 1024)).status_code, 400)
        r = self.upload()
        self.assertEqual(r.status_code, 201)
        self.assertEqual(self.upload().status_code, 409)                 # same file twice
        doc = VendorDocument.query.one()
        self.assertTrue(doc.file_path.startswith('vendor_documents/'))
        self.assertEqual(self.c.get(f'/vendor/documents/{doc.id}').data, b'%PDF-1.4\n%test\n')
        # Another vendor cannot open it.
        _, other = self.make_vendor(name='Snoop Co', gstin=GSTIN_2)
        self.assertEqual(self.vendor_client(other).get(f'/vendor/documents/{doc.id}').status_code, 404)

        self.c.post('/vendor/onboarding/submit')
        db.session.expire_all()
        self.assertIsNotNone(db.session.get(VendorAccount, self.vendor.id).submitted_at)
        self.assertEqual(self.c.delete(f'/vendor/documents/{doc.id}', headers={'Accept': 'application/json'})
                         .status_code, 403)                              # locked while under review

    def test_admin_review_flow(self):
        self.identity()
        self.upload()
        self.c.post('/vendor/onboarding/submit')
        # Platform super admin: a profile flag, no organisation membership.
        sa = Profile(id=uuid.uuid4(), full_name='Root', email='root@platform.test', password_hash='x',
                     is_super_admin_flag=True)
        db.session.add(sa)
        db.session.commit()
        admin = self.client_for(sa)
        self.assertIn(b'Acme Scientific', admin.get('/superadmin/vendors').data)
        self.assertEqual(self.client_for(self.admin).get('/superadmin/vendors').status_code, 404)   # lab admin: no

        doc = VendorDocument.query.one()
        self.assertEqual(admin.get(f'/superadmin/vendors/{self.vendor.id}/documents/{doc.id}').status_code, 200)
        admin.post(f'/superadmin/vendors/{self.vendor.id}/reject', data={'reason': ''})
        db.session.expire_all()
        self.assertEqual(db.session.get(VendorAccount, self.vendor.id).status, 'pending')   # reason required
        admin.post(f'/superadmin/vendors/{self.vendor.id}/reject', data={'reason': 'Blurry certificate'})
        db.session.expire_all()
        self.assertEqual(db.session.get(VendorAccount, self.vendor.id).status, 'rejected')
        self.assertIn(b'Blurry certificate', self.c.get('/vendor/onboarding/identity').data)

        admin.post(f'/superadmin/vendors/{self.vendor.id}/approve')
        db.session.expire_all()
        v = db.session.get(VendorAccount, self.vendor.id)
        self.assertEqual(v.status, 'verified')
        self.assertIn('verified', self.outbox[-1]['subject'])
        self.assertEqual(self.identity(city='Pune').status_code, 302)    # locked: redirect, no change
        db.session.expire_all()
        self.assertEqual(db.session.get(VendorAccount, self.vendor.id).city, 'Mumbai')

        admin.post(f'/superadmin/vendors/{self.vendor.id}/suspend', data={'reason': 'Fraud report'})
        self.assertIn('/vendor/login', self.c.get('/vendor/dashboard').location)   # session cut
        admin.post(f'/superadmin/vendors/{self.vendor.id}/reinstate')
        db.session.expire_all()
        self.assertEqual(db.session.get(VendorAccount, self.vendor.id).status, 'verified')


# ── Subscription billing ──────────────────────────────────────────────────────

class VendorBillingTests(VendorTestBase):
    def setUp(self):
        super().setUp()
        self.vendor, self.user = self.make_vendor(paid=False)
        self.c = self.vendor_client(self.user)

    def checkout(self):
        r = self.c.post('/vendor/subscription/checkout', json={})
        self.assertEqual(r.status_code, 200, r.get_json())
        return r.get_json()['subscription_id']

    def test_vendor_plan_is_hidden_from_labs(self):
        self.assertNotIn(b'Supplier listing', self.client_for(self.admin).get('/billing/pricing').data)
        r = self.client_for(self.admin).post('/billing/subscribe', json={'plan_id': str(self.vendor_plan.id)})
        self.assertGreaterEqual(r.status_code, 400)
        self.assertEqual(VendorSubscription.query.count(), 0)

    def test_checkout_webhooks_activate_listing_and_number_invoices(self):
        sid = self.checkout()
        self.assertEqual(self.c.post('/vendor/subscription/checkout', json={}).get_json()['subscription_id'], sid)
        self.assertEqual(self.gw.subs[sid]['notes']['owner'], 'vendor')
        self.assertFalse(services.is_listed(self.vendor))

        pay = self.gw.charge(sid, date.today())
        self.assertEqual(pay['amount'], 10000)                             # ₹100, GST included
        self.assertEqual(self.webhook('subscription.activated', sid).status_code, 200)
        self.assertEqual(self.webhook('subscription.charged', sid, payment=pay).status_code, 200)
        self.assertEqual(self.webhook('payment.captured', payment=dict(pay, subscription_id=sid)).status_code, 200)

        db.session.expire_all()
        vendor = db.session.get(VendorAccount, self.vendor.id)
        self.assertEqual(services.entitlement(vendor).state, 'active')
        self.assertTrue(services.is_listed(vendor))
        p = VendorPayment.query.one()                                      # de-duplicated
        self.assertEqual(p.invoice_number, 'LCV/2026-27/000001')
        self.assertTrue(any('active' in m['subject'].lower() for m in self.outbox))

        nxt = self.gw.charge(sid, date.today() + timedelta(days=31))
        self.webhook('subscription.charged', sid, payment=nxt)
        numbers = sorted(x.invoice_number for x in VendorPayment.query.all())
        self.assertEqual(numbers, ['LCV/2026-27/000001', 'LCV/2026-27/000002'])

        pdf = self.c.get(f'/vendor/billing/{p.id}/invoice.pdf')
        self.assertEqual((pdf.status_code, pdf.mimetype), (200, 'application/pdf'))
        self.assertTrue(pdf.data.startswith(b'%PDF'))
        # Labs' subscriptions are untouched.
        from app.models import subscription
        self.assertEqual(subscription.query.filter(subscription.subscription_id == sid).count(), 0)

    def test_checkout_signature_is_verified(self):
        sid = self.checkout()
        pay = self.gw.charge(sid, date.today())
        bad = self.c.post('/vendor/subscription/verify', json={
            'razorpay_subscription_id': sid, 'razorpay_payment_id': pay['id'], 'razorpay_signature': 'forged'})
        self.assertEqual(bad.status_code, 400)
        sig = hmac.new(KEY_SECRET.encode(), f"{pay['id']}|{sid}".encode(), hashlib.sha256).hexdigest()
        ok = self.c.post('/vendor/subscription/verify', json={
            'razorpay_subscription_id': sid, 'razorpay_payment_id': pay['id'], 'razorpay_signature': sig})
        self.assertEqual(ok.get_json()['status'], 'active')
        # Another vendor cannot confirm this checkout.
        _, other = self.make_vendor(name='Other', gstin=GSTIN_2)
        r = self.vendor_client(other).post('/vendor/subscription/verify', json={
            'razorpay_subscription_id': sid, 'razorpay_payment_id': pay['id'], 'razorpay_signature': sig})
        self.assertEqual(r.status_code, 404)

    def test_refund_and_cancel(self):
        sid = self.checkout()
        pay = self.gw.charge(sid, date.today())
        self.webhook('subscription.charged', sid, payment=pay)
        self.webhook('refund.processed', refund={'id': 'rfnd_x', 'payment_id': pay['id'], 'amount': 10000})
        self.assertEqual(VendorPayment.query.one().status, 'refunded')

        self.c.post('/vendor/subscription/cancel')
        db.session.expire_all()
        self.assertTrue(VendorSubscription.query.filter_by(gateway_id=sid).one().cancel_at_period_end)
        # Resubscribing is allowed after a cancellation and starts after the paid period.
        self.assertNotEqual(self.checkout(), sid)

    def test_grace_lapse_and_sweep(self):
        today = date.today()
        vendor, _ = self.make_vendor(name='Lapsing Co', gstin=GSTIN_2, paid_through=today - timedelta(days=1))
        self.assertEqual(services.entitlement(vendor).state, 'grace')
        self.assertTrue(services.is_listed(vendor))
        later = today + timedelta(days=10)
        self.assertEqual(services.entitlement(vendor, later).state, 'lapsed')
        self.assertFalse(services.is_listed(vendor, later))
        self.assertNotIn(vendor.id, [v.id for v in services.listed_vendors(later).all()])

        from app.vendor.billing import sweep
        self.outbox.clear()
        self.assertEqual(sweep(later)['lapsed'], 1)
        self.assertEqual(sweep(later)['lapsed'], 0)                        # once per lapse
        self.assertEqual(len([m for m in self.outbox if 'hidden' in m['subject']]), 1)


# ── Marketplace and links ─────────────────────────────────────────────────────

class MarketplaceTests(VendorTestBase):
    def setUp(self):
        super().setUp()
        self.vendor, self.vuser = self.make_vendor(name='Acme Scientific')
        self.unpaid, _ = self.make_vendor(name='Unpaid Supplies', paid=False, gstin=GSTIN_2)
        self.lab = self.client_for(self.admin)

    def test_search_lists_only_verified_paid_vendors_with_public_fields(self):
        pending, _ = self.make_vendor(name='Pending Co', status='pending', gstin='07AAGFF2194N1Z1')
        data = self.lab.get('/purchasing/marketplace/search?q=acme').get_json()
        self.assertEqual([r['name'] for r in data['results']], ['Acme Scientific'])
        names = [r['name'] for r in self.lab.get('/purchasing/marketplace/search').get_json()['results']]
        self.assertNotIn('Unpaid Supplies', names)
        self.assertNotIn('Pending Co', names)
        card = data['results'][0]
        for private in ('email', 'phone', 'id_number', 'pan', 'gstin', 'address_line'):
            self.assertNotIn(private, card)
        self.assertEqual(card['gstin_masked'][:2], '27')
        self.assertIn('•', card['gstin_masked'])
        self.assertEqual(self.lab.get(f'/purchasing/marketplace/{self.unpaid.slug}').status_code, 404)
        self.assertEqual(self.lab.get('/purchasing/marketplace').status_code, 200)
        filtered = self.lab.get('/purchasing/marketplace/search?category=glassware').get_json()
        self.assertEqual(filtered['total'], 0)

    def test_request_accept_creates_linked_supplier_usable_on_pos(self):
        r = self.request_link(self.vendor, message='We order monthly.')
        self.assertEqual(r.status_code, 201)
        self.assertEqual(self.request_link(self.vendor).status_code, 409)
        self.assertIn('wants to add you', self.outbox[-1]['subject'])

        vc = self.vendor_client(self.vuser)
        page = vc.get('/vendor/requests')
        self.assertIn(b'We order monthly.', page.data)
        link_id = r.get_json()['link_id']
        accepted = vc.post(f'/vendor/requests/{link_id}/accept', json={})
        self.assertEqual(accepted.get_json()['status'], 'accepted')
        self.assertEqual(vc.post(f'/vendor/requests/{link_id}/accept', json={}).status_code, 409)

        supplier = Supplier.query.filter_by(vendor_id=self.vendor.id).one()
        self.assertEqual((supplier.organization_id, supplier.gst_no, supplier.is_active), (self.org.id, GSTIN, True))
        self.assertIn(b'Acme Scientific', self.lab.get('/purchasing/purchase-orders/create').data)
        self.assertEqual(self.request_link(self.vendor).status_code, 409)   # already linked

        # Vendor sees this lab's sent orders only.
        po = PurchaseRecord(organization_id=self.org.id, supplier_id=supplier.id, po_number='PO-MKT-1',
                            status='submitted', total_amount=50)
        db.session.add(po)
        db.session.commit()
        self.assertIn(b'PO-MKT-1', vc.get('/vendor/orders').data)
        pdf = vc.get(f'/vendor/orders/{po.id}/pdf')
        self.assertEqual(pdf.status_code, 200)

        # Profile edits flow to the lab's supplier record.
        vc.post('/vendor/profile', data={'business_name': 'Acme Scientific India', 'contact_person': 'Asha Rao',
                                         'email': 'sales@acme.test', 'phone': '9876543210',
                                         'categories': ['reagents'], 'listed': 'y'})
        db.session.expire_all()
        self.assertEqual(db.session.get(Supplier, supplier.id).name, 'Acme Scientific India')

    def test_request_can_link_an_existing_supplier_record(self):
        old = Supplier(organization_id=self.org.id, name='Acme Scientific', gst_no=GSTIN)
        db.session.add(old)
        db.session.commit()
        r = self.request_link(self.vendor, link_supplier_id=str(old.id))
        self.vendor_client(self.vuser).post(f"/vendor/requests/{r.get_json()['link_id']}/accept", json={})
        self.assertEqual(Supplier.query.filter_by(organization_id=self.org.id).count(), 1)
        db.session.expire_all()
        self.assertEqual(db.session.get(Supplier, old.id).vendor_id, self.vendor.id)

    def test_decline_starts_a_cooldown_and_withdraw_works(self):
        r = self.request_link(self.vendor)
        vc = self.vendor_client(self.vuser)
        vc.post(f"/vendor/requests/{r.get_json()['link_id']}/decline", json={'reason': 'Not serving your area'})
        self.assertIn('declined', self.outbox[-1]['subject'])
        again = self.request_link(self.vendor)
        self.assertEqual(again.status_code, 429)
        self.assertEqual(again.get_json()['code'], 'cooldown')

        other, other_user = self.make_vendor(name='Beta Labware', gstin='07AAGFF2194N1Z1')
        r = self.request_link(other)
        self.lab.post(f"/purchasing/vendor-links/{r.get_json()['link_id']}/withdraw", json={})
        res = self.vendor_client(other_user).post(f"/vendor/requests/{r.get_json()['link_id']}/accept", json={})
        self.assertEqual(res.status_code, 409)
        self.assertIn('withdrawn', res.get_json()['error'])

    def test_lapsed_vendor_cannot_accept_new_labs_but_keeps_existing_links(self):
        link = self.link(self.vendor, self.vuser)
        VendorSubscription.query.filter_by(vendor_id=self.vendor.id).update(
            {'paid_through': date.today() - timedelta(days=30)})
        db.session.commit()
        org2, admin2 = self._org('Second Lab', 'second-lab')
        grant_plan(org2)
        # Not listed any more, so a new lab cannot even request.
        self.assertEqual(self.request_link(self.vendor, self.client_for(admin2, org2)).status_code, 404)
        # A request created before the lapse cannot be accepted.
        db.session.add(LabVendorLink(organization_id=org2.id, vendor_id=self.vendor.id, status='requested',
                                     expires_at=datetime.now(timezone.utc) + timedelta(days=3)))
        db.session.commit()
        pending = LabVendorLink.query.filter_by(organization_id=org2.id).one()
        r = self.vendor_client(self.vuser).post(f'/vendor/requests/{pending.id}/accept', json={})
        self.assertEqual((r.status_code, r.get_json()['code']), (403, 'subscription_inactive'))
        # The first lab still orders from them (D3).
        self.assertIn(b'Acme Scientific', self.lab.get('/purchasing/purchase-orders/create').data)
        self.assertEqual(link.status, 'accepted')

    def test_disable_hides_vendor_from_new_pos_and_unlink_cuts_access(self):
        self.link(self.vendor, self.vuser)
        supplier = Supplier.query.filter_by(vendor_id=self.vendor.id).one()
        po = PurchaseRecord(organization_id=self.org.id, supplier_id=supplier.id, po_number='PO-OLD-9',
                            status='draft', total_amount=10)
        db.session.add(po)
        db.session.commit()

        option = f'value="{supplier.id}"'.encode()
        self.lab.post(f'/purchasing/vendors/{supplier.id}/disable')
        self.assertNotIn(option, self.lab.get('/purchasing/purchase-orders/create').data)
        self.assertEqual(self.lab.get(f'/purchasing/purchase-orders/create/{supplier.id}').status_code, 302)
        self.assertIn(option, self.lab.get(f'/purchasing/purchase-orders/edit/{po.id}').data)
        self.assertIn(b'Disabled', self.lab.get('/purchasing/vendors').data)
        self.lab.post(f'/purchasing/vendors/{supplier.id}/enable')
        self.lab.get('/purchasing/vendors')                                 # consume the flash
        self.assertIn(option, self.lab.get('/purchasing/purchase-orders/create').data)

        po.status = 'submitted'
        db.session.commit()
        vc = self.vendor_client(self.vuser)
        self.assertEqual(vc.get(f'/vendor/orders/{po.id}').status_code, 200)
        self.lab.post(f'/purchasing/vendors/{supplier.id}/unlink')
        self.assertEqual(vc.get(f'/vendor/orders/{po.id}').status_code, 404)
        db.session.expire_all()
        s = db.session.get(Supplier, supplier.id)
        self.assertEqual((s.vendor_id, s.is_active), (None, False))
        self.assertEqual(PurchaseRecord.query.filter_by(id=po.id).count(), 1)

    def test_permissions(self):
        user = self.client_for(self.user)
        self.assertEqual(user.get('/purchasing/marketplace').status_code, 200)
        r = user.post(f'/purchasing/marketplace/{self.vendor.slug}/request', json={},
                      headers={'Accept': 'application/json'})
        self.assertIn(r.status_code, (302, 403))
        self.assertEqual(LabVendorLink.query.count(), 0)

    def test_rating_requires_a_received_order(self):
        self.link(self.vendor, self.vuser)
        supplier = Supplier.query.filter_by(vendor_id=self.vendor.id).one()
        r = self.lab.post(f'/purchasing/vendors/{supplier.id}/rating', json={'score': 5})
        self.assertEqual(r.status_code, 403)
        db.session.add(PurchaseRecord(organization_id=self.org.id, supplier_id=supplier.id, po_number='PO-R',
                                      status='received', total_amount=5))
        db.session.commit()
        self.assertEqual(self.lab.post(f'/purchasing/vendors/{supplier.id}/rating', json={'score': 4}).status_code, 200)
        self.lab.post(f'/purchasing/vendors/{supplier.id}/rating', json={'score': 2})
        db.session.expire_all()
        v = db.session.get(VendorAccount, self.vendor.id)
        self.assertEqual((v.rating_count, float(v.rating_avg)), (1, 2.0))

    def test_requests_expire(self):
        r = self.request_link(self.vendor)
        link = db.session.get(LabVendorLink, uuid.UUID(r.get_json()['link_id']))
        link.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.session.commit()
        res = self.vendor_client(self.vuser).post(f'/vendor/requests/{link.id}/accept', json={})
        self.assertEqual(res.status_code, 409)
        db.session.expire_all()
        self.assertEqual(db.session.get(LabVendorLink, link.id).status, 'expired')
        self.assertEqual(self.request_link(self.vendor).status_code, 201)   # the lab may ask again


# ── Migration from the invitation portal ──────────────────────────────────────

class LegacyMigrationTests(VendorTestBase):
    def test_portal_accounts_move_to_vendor_accounts(self):
        legacy = Profile(id=uuid.uuid4(), full_name='Old Supplier', email='old@supplier.test',
                         password_hash=generate_password_hash('OldPortalPass1'), is_verified=True)
        db.session.add(legacy)
        db.session.flush()
        supplier = Supplier(organization_id=self.org.id, name='Old Supplier Co', email='old@supplier.test',
                            gst_no=GSTIN, portal_user_id=legacy.id)
        pending = Supplier(organization_id=self.org.id, name='Never Joined', email='never@x.test')
        db.session.add_all([supplier, pending])
        db.session.flush()
        db.session.add(SupplierInvitation(supplier_id=pending.id, email='never@x.test', token_hash='h' * 64,
                                          expires_at=datetime.now(timezone.utc) + timedelta(days=1)))
        db.session.commit()

        from app.vendor.migrate import migrate_portal_accounts
        self.assertEqual(migrate_portal_accounts(dry_run=True)['vendors'], 1)
        self.assertEqual(VendorAccount.query.count(), 0)
        stats = migrate_portal_accounts()
        self.assertEqual((stats['vendors'], stats['links'], stats['invitations_discarded']), (1, 1, 1))
        self.assertEqual(migrate_portal_accounts()['vendors'], 0)          # idempotent

        vendor = VendorAccount.query.one()
        self.assertEqual((vendor.status, vendor.legacy, vendor.gstin), ('pending', True, GSTIN))
        self.assertIsNotNone(vendor.verification_due_at)
        db.session.expire_all()
        s = db.session.get(Supplier, supplier.id)
        self.assertEqual((s.vendor_id, s.portal_user_id), (vendor.id, None))
        # Same password works at /vendor; the lab login no longer accepts it.
        c = self.app.test_client()
        self.assertEqual(c.post('/vendor/login', data={'email': 'old@supplier.test',
                                                       'password': 'OldPortalPass1'}).status_code, 302)
        r = self.app.test_client().post('/login', data={'email': 'old@supplier.test', 'password': 'OldPortalPass1'})
        self.assertNotEqual(r.status_code, 302)
        self.assertTrue(any('moved' in m['subject'] for m in self.outbox))


class PageRenderTests(VendorTestBase):
    def test_every_vendor_admin_and_lab_page_renders(self):
        vendor, vuser = self.make_vendor()
        self.link(vendor, vuser)
        supplier = Supplier.query.filter_by(vendor_id=vendor.id).one()
        po = PurchaseRecord(organization_id=self.org.id, supplier_id=supplier.id, po_number='PO-R-1',
                            status='submitted', total_amount=10,
                            items_json='[{"item_name": "Pipette tips", "quantity": 2, "unit_price": 5}]')
        db.session.add(po)
        db.session.commit()

        public = self.app.test_client()
        for url in ('/vendor/', '/vendor/register', '/vendor/login', '/vendor/forgot'):
            self.assertEqual(public.get(url).status_code, 200, url)

        vc = self.vendor_client(vuser)
        for url in ('/vendor/', '/vendor/onboarding', '/vendor/onboarding/identity', '/vendor/dashboard',
                    '/vendor/requests', '/vendor/labs', f'/vendor/labs/{self.org.id}', '/vendor/orders',
                    '/vendor/orders?status=open', f'/vendor/orders/{po.id}', '/vendor/invoices',
                    f'/vendor/invoices/orders?lab_supplier_id={supplier.id}', '/vendor/profile',
                    '/vendor/subscription', '/vendor/billing', '/vendor/account'):
            r = vc.get(url)
            self.assertEqual(r.status_code, 200, url)
        self.assertIn(b'Pipette tips', vc.get(f'/vendor/orders/{po.id}').data)
        self.assertIn(b'PO-R-1', vc.get(f'/vendor/invoices/orders?lab_supplier_id={supplier.id}').data)

        # Platform super admin: a profile flag, no organisation membership.
        sa = Profile(id=uuid.uuid4(), full_name='Root', email='root2@platform.test', password_hash='x',
                     is_super_admin_flag=True)
        db.session.add(sa)
        db.session.commit()
        admin = self.client_for(sa)
        for url in ('/superadmin/vendors', '/superadmin/vendors?status=all&q=acme', f'/superadmin/vendors/{vendor.id}',
                    '/superadmin/vendor-billing', '/superadmin/vendor-categories'):
            self.assertEqual(admin.get(url).status_code, 200, url)

        lab = self.client_for(self.admin)
        for url in ('/purchasing/vendors', f'/purchasing/vendors/view/{supplier.id}', '/purchasing/marketplace',
                    f'/purchasing/marketplace/{vendor.slug}', f'/purchasing/marketplace/{vendor.slug}?full=1', '/'):
            self.assertEqual(lab.get(url).status_code, 200, url)
        self.assertIn(b'Linked supplier', lab.get(f'/purchasing/vendors/view/{supplier.id}').data)
        self.assertIn(b'For suppliers', self.app.test_client().get('/').data)
        self.assertIn(b'/vendor/login', self.app.test_client().get('/login').data)


class StepperTests(VendorTestBase):
    def states(self, vendor, user):
        from app.vendor.routes import wizard_steps
        with self.app.test_request_context('/vendor/onboarding'):
            return {s['key']: s['state'] for s in wizard_steps(vendor, user)}

    def test_step_states_follow_the_account(self):
        from app.vendor.routes import wizard_steps
        with self.app.test_request_context('/vendor/register'):
            self.assertEqual([s['state'] for s in wizard_steps(at='account')][:2], ['current', 'todo'])
            self.assertEqual([s['state'] for s in wizard_steps(at='email')][:2], ['done', 'current'])

        vendor, user = self.make_vendor(status='pending', paid=False)
        user.email_verified_at = None
        vendor.id_number = vendor.state_code = None
        db.session.commit()
        self.assertEqual(self.states(vendor, user),
                         {'account': 'done', 'email': 'current', 'details': 'todo', 'documents': 'todo',
                          'review': 'todo', 'live': 'todo'})
        user.email_verified_at = datetime.now(timezone.utc)
        vendor.id_number, vendor.state_code, vendor.id_type = GSTIN, '27', 'gstin'
        db.session.commit()
        self.assertEqual(self.states(vendor, user)['documents'], 'current')
        db.session.add(VendorDocument(vendor_id=vendor.id, kind='gst_certificate', file_path='x', sha256='y',
                                      size_bytes=1))
        vendor.submitted_at = datetime.now(timezone.utc)
        db.session.commit()
        self.assertEqual(self.states(vendor, user)['review'], 'current')
        vendor.status = 'rejected'
        db.session.commit()
        self.assertEqual(self.states(vendor, user)['review'], 'error')
        vendor.status = 'verified'
        db.session.commit()
        self.assertEqual(self.states(vendor, user)['live'], 'current')

        paid, paid_user = self.make_vendor(name='Paid Co', gstin=GSTIN_2)
        self.assertEqual(set(self.states(paid, paid_user).values()), {'done'})

    def test_stepper_is_shown_during_signup_and_hidden_when_live(self):
        r = self.app.test_client().get('/vendor/register')
        self.assertIn(b'vauth-steps', r.data)          # sign-up pages list the steps beside the form
        self.assertIn(b'Step 1 of 6', r.data)
        self.assertIn(b'aria-current="step"', r.data)

        pending, user = self.make_vendor(status='pending', paid=False)
        c = self.vendor_client(user)
        for url in ('/vendor/onboarding', '/vendor/onboarding/identity', '/vendor/dashboard', '/vendor/subscription'):
            self.assertIn(b'class="vp-stepper"', c.get(url).data, url)

        _, live_user = self.make_vendor(name='Live Co', gstin=GSTIN_2)
        live = self.vendor_client(live_user)
        self.assertNotIn(b'class="vp-stepper"', live.get('/vendor/dashboard').data)
        self.assertNotIn(b'class="vp-stepper"', live.get('/vendor/subscription').data)
