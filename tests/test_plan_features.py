"""Plan tiers: which features and emails each plan unlocks, and admin-only direct purchase orders."""
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from app.billing.features import BASIC, ENTERPRISE, FREE, PRO, has_feature, plan_level
from app.extensions import db
from app.models import InventoryItem, Project, PurchaseRecord
from tests.plan_helpers import grant_plan
from tests.test_module_pages import ModulePagesBase


def _plan(tier, code=None, name='', price=100):
    return SimpleNamespace(tier=tier, code=code, name=name, is_free=price == 0)


class PlanLevelTests(ModulePagesBase):
    def test_tier_names_map_to_levels(self):
        cases = [
            (_plan('legacy_free', price=0), FREE), (_plan('free', 'free', price=0), FREE),
            (_plan('legacy_basic'), BASIC), (_plan('lab', 'lab_monthly'), BASIC),
            (_plan('legacy_pro'), PRO), (_plan('pro', 'pro_yearly'), PRO),
            (_plan('legacy_enterprise'), ENTERPRISE), (_plan(None, None, 'Enterprise Annual'), ENTERPRISE),
            (_plan('mystery'), BASIC),                    # unknown paid plan: never treated as free
            (_plan('free'), BASIC),                       # a "free" tier that costs money is not free
            (_plan('mystery', price=0), FREE), (None, FREE),
        ]
        for plan, level in cases:
            self.assertEqual(plan_level(plan), level, plan)

    def test_org_without_plan_is_free(self):
        grant_plan(self.org, 0)
        self.assertFalse(has_feature('marketplace', self.org.id))
        grant_plan(self.org, 1)
        self.assertTrue(has_feature('marketplace', self.org.id))
        self.assertFalse(has_feature('tasks', self.org.id))


class FeatureGateTests(ModulePagesBase):
    GATED = {
        'marketplace': ('/purchasing/marketplace', BASIC),
        'bulk_import': ('/inventory/import', BASIC),
        'usage_report': ('/inventory/usage-report', BASIC),
        'financial_reports': ('/purchasing/reports/financial', PRO),
        'audit_trail': ('/admin/audit-logs', ENTERPRISE),
    }

    def test_each_feature_unlocks_at_its_level(self):
        c = self._client(self.admin)
        for level in (FREE, BASIC, PRO, ENTERPRISE):
            grant_plan(self.org, level)
            for key, (url, needed) in self.GATED.items():
                r = c.get(url)
                if level >= needed:
                    self.assertEqual(r.status_code, 200, (key, level))
                else:
                    self.assertEqual(r.status_code, 302, (key, level))
                    self.assertIn('/billing/pricing', r.location)

    def test_task_board_needs_pro(self):
        project = Project(organization_id=self.org.id, name='Assay')
        db.session.add(project)
        db.session.commit()
        c = self._client(self.admin)
        for level, ok in ((BASIC, False), (PRO, True)):
            grant_plan(self.org, level)
            r = c.get(f'/projects/{project.id}/tasks/board')
            self.assertEqual(r.status_code, 200 if ok else 302, level)
            api = c.get(f'/projects/{project.id}/tasks/api/board-data', headers={'Accept': 'application/json'})
            self.assertEqual(api.status_code, 200 if ok else 402, level)
            page = c.get('/projects/').get_data(as_text=True)
            self.assertEqual('Task boards are part of Pro' in page, not ok)

    def test_member_permissions_need_enterprise(self):
        c = self._client(self.admin)
        grant_plan(self.org, PRO)
        self.assertEqual(c.get(f'/admin/users/{self.user.id}/permissions').status_code, 302)
        grant_plan(self.org, ENTERPRISE)
        self.assertEqual(c.get(f'/admin/users/{self.user.id}/permissions').status_code, 200)

    def test_pricing_page_lists_features_and_highlights_the_blocked_one(self):
        grant_plan(self.org, FREE)
        page = self._client(self.admin).get('/billing/pricing?feature=tasks').get_data(as_text=True)
        self.assertIn('Compare plans', page)
        self.assertIn('Project task boards', page)
        self.assertIn('Weekly expiry digest', page)
        self.assertIn('is-highlight', page)


class DashboardAndLandingTests(ModulePagesBase):
    def test_upgrade_button_only_on_free_plan(self):
        grant_plan(self.org, FREE)
        for who in (self.admin, self.user):
            self.assertIn('Upgrade plan', self._client(who).get('/').get_data(as_text=True))
        grant_plan(self.org, BASIC)
        self.assertNotIn('Upgrade plan', self._client(self.admin).get('/').get_data(as_text=True))

    def test_landing_shows_every_feature(self):
        from app.billing.features import FEATURES
        page = self.app.test_client().get('/').get_data(as_text=True)
        for f in FEATURES:
            self.assertIn(f.label.replace('&', '&amp;'), page, f.key)


class DirectPurchaseOrderTests(ModulePagesBase):
    def _po_form(self):
        return {'po_number': f'PO-{uuid.uuid4().hex[:6]}', 'supplier_id': str(self.sup.id), 'project_id': '0',
                'date': date.today().isoformat(), 'shipping': '0',
                'items[0][item_id]': '', 'items[0][item_name]': 'Acetone', 'items[0][quantity]': '2',
                'items[0][unit_price]': '10', 'items[0][tax]': '0'}

    def test_user_cannot_create_a_direct_po(self):
        c = self._client(self.user)
        r = c.get('/purchasing/purchase-orders/create')
        self.assertEqual(r.status_code, 302)
        self.assertIn('/requests/item-requests', r.location)
        self.assertEqual(c.get(f'/purchasing/purchase-orders/create/{self.sup.id}').status_code, 302)
        before = PurchaseRecord.query.count()
        c.post('/purchasing/purchase-orders/create', data=self._po_form())
        self.assertEqual(PurchaseRecord.query.count(), before)
        page = c.get('/purchasing/purchase-orders').get_data(as_text=True)
        self.assertNotIn('New purchase order', page)
        self.assertIn('Request an order', page)

    def test_user_can_order_through_an_approved_request(self):
        new = self._req('Gloves', self.user, status='new')
        approved = self._req('Tips', self.user, status='approved')
        c = self._client(self.user)
        # Unapproved requests do not open the form.
        self.assertEqual(c.get(f'/purchasing/purchase-orders/create?request_ids={new.id}').status_code, 302)
        self.assertEqual(c.get(f'/purchasing/purchase-orders/create?request_ids={approved.id}').status_code, 200)
        r = c.get(f'/requests/item-requests/{approved.id}/create-po')
        self.assertEqual(r.status_code, 302)
        db.session.refresh(approved)
        self.assertIsNotNone(approved.purchase_record_id)

    def test_user_batch_po_from_requests_saves_and_sends(self):
        approved = self._req('Tips', self.user, status='approved')
        c = self._client(self.user)
        form = self._po_form() | {'save_send': ''}
        with mock.patch('app.services.mailer.notify_po_sent'), mock.patch('app.services.notifications.push_po_sent'):
            r = c.post(f'/purchasing/purchase-orders/create?request_ids={approved.id}', data=form)
        self.assertEqual(r.status_code, 302, r.get_data(as_text=True)[:300])
        db.session.refresh(approved)
        po = db.session.get(PurchaseRecord, approved.purchase_record_id)
        self.assertEqual(po.status, 'submitted')

    def test_admin_can_create_a_direct_po(self):
        c = self._client(self.admin)
        self.assertEqual(c.get('/purchasing/purchase-orders/create').status_code, 200)
        before = PurchaseRecord.query.count()
        r = c.post('/purchasing/purchase-orders/create', data=self._po_form())
        self.assertEqual(r.status_code, 302)
        self.assertEqual(PurchaseRecord.query.count(), before + 1)


class EmailTierTests(ModulePagesBase):
    def _item(self, **kw):
        item = InventoryItem(organization_id=self.org.id, name=kw.get('name', 'Buffer'), quantity=kw.get('qty', 1),
                             min_stock_level=5, expiry_date=kw.get('expiry'))
        db.session.add(item)
        db.session.commit()
        return item

    def test_business_emails_follow_the_plan(self):
        from app.services import mailer
        req = self._req('Tips', self.user, status='approved')
        po = PurchaseRecord(organization_id=self.org.id, supplier_id=self.sup.id, po_number='PO-E-1', status='submitted')
        db.session.add(po)
        db.session.commit()
        item = self._item()
        calls = {
            'request': lambda: mailer.notify_new_request(req),
            'status': lambda: mailer.notify_status_change(req, 'new'),
            'po': lambda: mailer.notify_po_sent(po),
            'low_stock': lambda: mailer.notify_low_stock(item),
        }
        expected = {
            FREE: set(), BASIC: {'request', 'status'},
            PRO: {'request', 'status', 'po', 'low_stock'}, ENTERPRISE: {'request', 'status', 'po', 'low_stock'},
        }
        for level, wanted in expected.items():
            grant_plan(self.org, level)
            for name, call in calls.items():
                with mock.patch.object(mailer, '_send', return_value=True) as send:
                    call()
                self.assertEqual(send.called, name in wanted, (level, name))

    def test_account_emails_are_sent_on_the_free_plan(self):
        from app.services import mailer
        grant_plan(self.org, FREE)
        with mock.patch.object(mailer, '_send', return_value=True) as send:
            mailer.send_password_reset_email(self.user, 'token')
        self.assertTrue(send.called)

    def test_expiry_digest_is_enterprise_and_monday_only(self):
        from app.services import mailer
        self._item(name='Old buffer', qty=3, expiry=date.today() - timedelta(days=2))
        monday = date.today() - timedelta(days=date.today().weekday())
        tuesday = monday + timedelta(days=1)
        for level, day, sent in ((PRO, monday, 0), (ENTERPRISE, tuesday, None), (ENTERPRISE, monday, 1)):
            grant_plan(self.org, level)
            with mock.patch.object(mailer, '_send', return_value=True) as send:
                result = mailer.send_expiry_digests(today=day)
            if sent is None:
                self.assertEqual(result, {'skipped': 'not Monday'})
                self.assertFalse(send.called)
            else:
                self.assertEqual(result['sent'], sent, level)
                self.assertEqual(send.called, bool(sent))


class TierMoveTests(ModulePagesBase):
    """Equipment and Excel export need Pro; bills and creating categories/locations need Basic."""

    def test_pages_unlock_at_their_level(self):
        cases = {
            '/equipment/': PRO, '/inventory/export': PRO,
            '/purchasing/bills': BASIC, '/purchasing/bills/add': BASIC, '/inventory/categories/add': BASIC,
        }
        c = self._client(self.admin)
        for level in (FREE, BASIC, PRO):
            grant_plan(self.org, level)
            for url, needed in cases.items():
                r = c.get(url)
                if level >= needed:
                    self.assertEqual(r.status_code, 200, (url, level))
                else:
                    self.assertEqual(r.status_code, 302, (url, level))
                    self.assertIn('/billing/pricing', r.location)

    def test_quick_add_category_and_location_need_basic(self):
        from app.models import Category, Location
        c = self._client(self.admin)
        grant_plan(self.org, FREE)
        r = c.post('/inventory/api/categories/add', json={'name': 'Enzymes'})
        self.assertEqual(r.status_code, 402)
        r = c.post('/inventory/api/locations/add', json={'name': 'Shelf Z'})
        self.assertEqual(r.status_code, 402)
        self.assertIsNone(Category.for_org(self.org.id).filter_by(name='Enzymes').first())
        grant_plan(self.org, BASIC)
        self.assertEqual(c.post('/inventory/api/categories/add', json={'name': 'Enzymes'}).status_code, 200)
        self.assertEqual(c.post('/inventory/api/locations/add', json={'name': 'Shelf Z'}).status_code, 201)
        self.assertTrue(Location.for_org(self.org.id).filter_by(name='Shelf Z').first())


class OrgDefaultsTests(ModulePagesBase):
    def test_new_org_gets_predefined_categories_and_locations_once(self):
        from app.models import Category, Location, Organization
        from app.services.org_defaults import DEFAULT_CATEGORIES, DEFAULT_LOCATIONS, seed_org_defaults
        org = Organization(name='Fresh', slug='fresh')
        db.session.add(org)
        db.session.commit()
        self.assertEqual(seed_org_defaults(org.id), {'categories': len(DEFAULT_CATEGORIES),
                                                     'locations': len(DEFAULT_LOCATIONS)})
        self.assertEqual(seed_org_defaults(org.id), {'categories': 0, 'locations': 0})
        freezer = Location.for_org(org.id).filter_by(name='Freezer (−20 °C)').one()
        self.assertEqual(freezer.path, 'Cold Room > Freezer (−20 °C)')
        self.assertEqual(freezer.parent.name, 'Cold Room')
        self.assertEqual(Category.for_org(org.id).count(), len(DEFAULT_CATEGORIES))

    def test_existing_lists_are_left_alone(self):
        from app.models import Category, Location
        from app.services.org_defaults import seed_org_defaults
        added = seed_org_defaults(self.org.id)          # the test org already has one category
        self.assertEqual(added['categories'], 0)
        self.assertGreater(added['locations'], 0)
        self.assertEqual(Category.for_org(self.org.id).count(), 1)
        self.assertTrue(Location.for_org(self.org.id).count())

    def test_brand_new_org_is_seeded_when_it_opens_the_item_form(self):
        from app.models import Category, Location, Membership, Organization, SystemSettings
        org = Organization(name='Empty', slug='empty')
        db.session.add(org)
        db.session.flush()
        db.session.add(SystemSettings(organization_id=org.id, organization_slug='empty'))
        db.session.add(Membership(user_id=self.admin.id, organization_id=org.id, role='admin'))
        db.session.commit()
        c = self.app.test_client()
        with c.session_transaction() as s:
            s['user_id'] = str(self.admin.id)
            s['organization_id'] = str(org.id)
        self.assertEqual(c.get('/inventory/add').status_code, 200)
        self.assertTrue(Category.for_org(org.id).count())
        self.assertTrue(Location.for_org(org.id).count())

    def test_registration_seeds_defaults(self):
        from app.models import Category, Location, Organization
        r = self.app.test_client().post('/register', data={
            'org_name': 'Seeded Lab', 'admin_name': 'Sam Seed', 'admin_email': 'sam@seeded.org',
            'password': 'a-strong-Password-1', 'confirm_password': 'a-strong-Password-1'})
        org = Organization.query.filter_by(name='Seeded Lab').first()
        self.assertIsNotNone(org, r.get_data(as_text=True)[:500])
        self.assertTrue(Category.for_org(org.id).count())
        self.assertTrue(Location.for_org(org.id).count())


class MonthlyLimitTests(ModulePagesBase):
    def _batch(self, client, n):
        data = {'item_indices': ','.join(str(i) for i in range(1, n + 1))}
        for i in range(1, n + 1):
            data.update({f'item_name_{i}': f'Thing {i}', f'quantity_{i}': '1', f'reason_{i}': 'Need it',
                         f'category_id_{i}': str(self.cat.id), f'urgency_{i}': 'normal'})
        return client.post('/requests/item-requests/create', data=data)

    def test_free_plan_request_limit(self):
        from app.billing.features import MONTHLY_LIMITS, quota
        from app.models import NewItemRequest
        grant_plan(self.org, FREE)
        limit = MONTHLY_LIMITS['requests']
        for i in range(limit - 1):
            self._req(f'Old {i}', self.user)
        self.assertEqual(quota('requests', self.org.id)['remaining'], 1)
        c = self._client(self.user)
        page = c.get('/requests/item-requests').get_data(as_text=True)
        self.assertIn(f'{limit - 1} of {limit} item requests used', page)
        before = NewItemRequest.query.count()
        r = self._batch(c, 2)                       # two more would pass the limit: nothing is saved
        self.assertEqual(NewItemRequest.query.count(), before, r.status_code)
        grant_plan(self.org, BASIC)
        self.assertIsNone(quota('requests', self.org.id))

    def test_free_plan_purchase_order_limit(self):
        from app.billing.features import MONTHLY_LIMITS
        grant_plan(self.org, FREE)
        for i in range(MONTHLY_LIMITS['purchase_orders']):
            db.session.add(PurchaseRecord(organization_id=self.org.id, supplier_id=self.sup.id, po_number=f'PO-L-{i}',
                                          status='draft'))
        db.session.commit()
        c = self._client(self.admin)
        r = c.get('/purchasing/purchase-orders/create')
        self.assertEqual(r.status_code, 302)
        approved = self._req('Tips', self.user, status='approved')
        c.get(f'/requests/item-requests/{approved.id}/create-po')
        db.session.refresh(approved)
        self.assertIsNone(approved.purchase_record_id)
        # A super admin can lift the limit for one organisation.
        self.org.feature_overrides = {'unlimited_purchase_orders': True}
        db.session.commit()
        self.assertEqual(c.get('/purchasing/purchase-orders/create').status_code, 200)

    def test_backdated_po_still_counts(self):
        from app.billing.features import monthly_usage
        grant_plan(self.org, FREE)
        db.session.add(PurchaseRecord(organization_id=self.org.id, supplier_id=self.sup.id, po_number='PO-OLD',
                                      status='draft', created_at=datetime(2020, 1, 1)))
        db.session.commit()
        self.assertEqual(monthly_usage('purchase_orders', self.org.id), 1)


class OverrideResolutionTests(ModulePagesBase):
    def test_org_switch_beats_plan_switch_beats_tier(self):
        plan = grant_plan(self.org, BASIC)
        self.assertTrue(has_feature('marketplace', self.org.id))
        self.assertFalse(has_feature('tasks', self.org.id))
        plan.feature_overrides = {'tasks': True, 'marketplace': False}
        db.session.commit()
        self.assertTrue(has_feature('tasks', self.org.id))
        self.assertFalse(has_feature('marketplace', self.org.id))
        self.org.feature_overrides = {'tasks': False, 'marketplace': True, 'not_a_feature': True}
        db.session.commit()
        self.assertFalse(has_feature('tasks', self.org.id))
        self.assertTrue(has_feature('marketplace', self.org.id))

    def test_pricing_cards_show_plan_switches_and_details(self):
        plan = grant_plan(self.org, BASIC)
        plan.is_public = True
        plan.feature_overrides = {'tasks': True}
        db.session.commit()
        page = self._client(self.admin).get('/billing/pricing').get_data(as_text=True)
        self.assertIn('All features', page)
        self.assertIn('Kanban boards', page)            # descriptions are on the cards
        self.assertIn('Unlimited item requests', page)
        billing = self._client(self.admin).get('/billing/').get_data(as_text=True)
        self.assertIn('What your plan includes', billing)


class UploadRuleTests(ModulePagesBase):
    """Uploads follow the Supabase bucket settings: 500 KB and each bucket's MIME types."""

    def _file(self, name, size, content_type=None):
        from io import BytesIO
        from werkzeug.datastructures import FileStorage
        return FileStorage(BytesIO(b'x' * size), filename=name, content_type=content_type)

    def test_size_and_type_rules_per_bucket(self):
        from app.services.storage import MAX_UPLOAD_BYTES, StorageService
        ok = [('a.pdf', 'msds'), ('a.docx', 'bills'), ('a.png', 'avatars'), ('a.svg', 'logos'),
              ('a.zip', 'task_attachments'), ('a.pdf', 'supplier_invoices'), ('a.jpg', 'vendor_documents')]
        for name, bucket in ok:
            self.assertIsNone(StorageService.upload_problem(self._file(name, 100), bucket), (name, bucket))
        refused = [('a.webp', 'avatars'), ('a.exe', 'bills'), ('a.txt', 'msds'), ('a.pdf', 'logos')]
        for name, bucket in refused:
            self.assertIn('Upload a', StorageService.upload_problem(self._file(name, 100), bucket), (name, bucket))
        self.assertIn('500 KB', StorageService.upload_problem(self._file('a.pdf', MAX_UPLOAD_BYTES + 1), 'msds'))
        self.assertIsNone(StorageService.upload_problem(self._file('a.pdf', MAX_UPLOAD_BYTES), 'msds'))
        # Word files often arrive as octet-stream; the extension decides.
        self.assertIsNone(StorageService.upload_problem(
            self._file('a.docx', 100, 'application/octet-stream'), 'bills'))

    def test_upload_file_refuses_oversized_files(self):
        from app.services.storage import MAX_UPLOAD_BYTES, StorageService
        self.assertIsNone(StorageService.upload_file(self._file('big.pdf', MAX_UPLOAD_BYTES + 1), 'bills', 'x'))

    def test_profile_picture_too_large_keeps_the_old_one(self):
        from io import BytesIO
        from app.services.storage import MAX_UPLOAD_BYTES
        self.admin.avatar_url = 'avatars/old.png'
        db.session.commit()
        r = self._client(self.admin).post('/profile', data={
            'name': 'Ada Admin', 'email': 'a@lab.org',
            'profile_picture': (BytesIO(b'x' * (MAX_UPLOAD_BYTES + 10)), 'me.png')},
            content_type='multipart/form-data', follow_redirects=True)
        db.session.refresh(self.admin)
        self.assertEqual(self.admin.avatar_url, 'avatars/old.png')
        self.assertIn('500 KB', r.get_data(as_text=True))


class ProfilePhotoTests(ModulePagesBase):
    PNG = b'\x89PNG\r\n\x1a\n' + b'\x00' * 64

    def _upload(self, data, name='me.png'):
        from io import BytesIO
        return self._client(self.admin).post('/profile/photo', data={'photo': (BytesIO(data), name)},
                                             content_type='multipart/form-data',
                                             headers={'Accept': 'application/json'})

    def test_page_has_clickable_photo_and_rules(self):
        page = self._client(self.admin).get('/profile').get_data(as_text=True)
        self.assertIn('id="avatarPicker"', page)
        self.assertIn('Click the photo to change it', page)
        self.assertIn('"max_bytes": 512000', page)

    def test_upload_replaces_photo(self):
        r = self._upload(self.PNG)
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertTrue(r.get_json()['ok'])
        db.session.refresh(self.admin)
        self.assertTrue(self.admin.avatar_url.startswith('avatars/'))

    def test_wrong_size_type_or_content_is_refused_with_a_message(self):
        from app.services.storage import MAX_UPLOAD_BYTES
        cases = [
            (self.PNG + b'\x00' * MAX_UPLOAD_BYTES, 'me.png', '500 KB'),
            (b'GIF89a...', 'me.webp', 'Upload a'),
            (b'<html>not an image</html>', 'me.png', 'not a valid'),
            (b'', 'me.png', 'empty'),
        ]
        for data, name, expected in cases:
            r = self._upload(data, name)
            self.assertEqual(r.status_code, 400, name)
            self.assertIn(expected, r.get_json()['error'], name)
        db.session.refresh(self.admin)
        self.assertIsNone(self.admin.avatar_url)

    def test_remove_photo(self):
        self._upload(self.PNG)
        r = self._client(self.admin).post('/profile/photo/remove')
        self.assertEqual(r.status_code, 302)
        db.session.refresh(self.admin)
        self.assertIsNone(self.admin.avatar_url)
