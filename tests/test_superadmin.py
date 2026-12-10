"""Platform super admin: access control, enforcement, subscription actions,
impersonation, audit log, CLI, CSRF, rate limiting and TOTP."""
import json
import os
import tempfile
import unittest
import uuid
from datetime import date, timedelta
from unittest.mock import patch

import pyotp
from sqlalchemy.pool import StaticPool
from werkzeug.security import generate_password_hash

from app import create_app
from app.billing.access import entitlement, invalidate_cache
from app.billing.seed import seed_plans_to_db
from app.extensions import db
from app.models import AuditLog, Membership, Organization, Profile, SystemSettings, plans, subscription
from app.superadmin import services
from app.vendor import throttle

PASSWORD = 'correct horse battery'


class SuperAdminTestCase(unittest.TestCase):
    csrf = False

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app({
            'TESTING': True, 'WTF_CSRF_ENABLED': self.csrf,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'SQLALCHEMY_ENGINE_OPTIONS': {'poolclass': StaticPool, 'connect_args': {'check_same_thread': False}},
            'UPLOAD_FOLDER': self.tmp.name, 'PRIVATE_UPLOAD_FOLDER': os.path.join(self.tmp.name, 'private'),
            'STORAGE_BACKEND': 'local', 'RATE_LIMITS': False,
        })
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        throttle.reset()
        from app.services import platform_settings
        platform_settings.invalidate()
        seed_plans_to_db()
        self.org = self._org('Lab One', 'lab-one')
        self.admin = self._member('admin@lab.example.com', 'admin', self.org)
        self.user = self._member('user@lab.example.com', 'user', self.org)
        self.root = services.create_super_admin('root@platform.example.com', 'a-very-long-password')
        self.other_root = services.create_super_admin('root2@platform.example.com', 'a-very-long-password')

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()
        self.tmp.cleanup()

    def _org(self, name, slug):
        org = Organization(name=name, slug=slug)
        db.session.add(org)
        db.session.flush()
        db.session.add(SystemSettings(organization_id=org.id, organization_slug=slug))
        db.session.commit()
        return org

    def _member(self, email, role, org):
        p = Profile(id=uuid.uuid4(), email=email, full_name=email.split('@')[0].title(),
                    password_hash=generate_password_hash(PASSWORD), is_verified=True)
        db.session.add(p)
        db.session.flush()
        db.session.add(Membership(user_id=p.id, organization_id=org.id, role=role))
        db.session.commit()
        return p

    def client_for(self, who, org=None):
        c = self.app.test_client()
        with c.session_transaction() as s:
            s['user_id'] = str(who.id)
            if not who.is_super_admin_flag:
                s['organization_id'] = str((org or self.org).id)
        return c

    def login(self, email, password=PASSWORD, client=None):
        c = client or self.app.test_client()
        return c, c.post('/login', data={'email': email, 'password': password})

    def actions(self):
        db.session.expire_all()
        return [a.action for a in AuditLog.query.filter(AuditLog.action.like('platform.%'))
                .order_by(AuditLog.created_at).all()]

    def paid_subscription(self, org, status='active'):
        plan = plans.query.filter_by(code='lab_monthly').one()
        today = date.today()
        sub = subscription(user_id=self.admin.id, organization_id=org.id, plan_id=plan.id,
                           subscription_id=f'sub_{uuid.uuid4().hex[:10]}', status=status,
                           start_date=today - timedelta(days=5), end_date=today + timedelta(days=25),
                           paid_through=today + timedelta(days=25), paid_count=1)
        db.session.add(sub)
        db.session.commit()
        invalidate_cache()
        return sub


class AccessControlTests(SuperAdminTestCase):
    def test_console_is_404_for_everyone_but_super_admins(self):
        anon = self.app.test_client().get('/superadmin/')
        self.assertEqual(anon.status_code, 302)
        self.assertIn('/login', anon.location)
        for who in (self.user, self.admin):
            c = self.client_for(who)
            for url in ('/superadmin/', '/superadmin/users', '/superadmin/audit',
                        f'/superadmin/organizations/{self.org.id}'):
                self.assertEqual(c.get(url).status_code, 404, (who.email, url))
            self.assertEqual(c.post(f'/superadmin/users/{self.user.id}/ban').status_code, 404)
        self.assertFalse(db.session.get(Profile, self.user.id).is_banned)

    def test_super_admin_sees_every_page(self):
        c = self.client_for(self.root)
        for url in ('/superadmin/', '/superadmin/organizations', f'/superadmin/organizations/{self.org.id}',
                    '/superadmin/organizations?q=lab&state=active&sub=free', '/superadmin/users',
                    f'/superadmin/users?role=admin&org={self.org.id}&banned=no&q=lab',
                    f'/superadmin/users/{self.user.id}', '/superadmin/audit', '/superadmin/security'):
            self.assertEqual(c.get(url).status_code, 200, url)

    def test_legacy_super_admin_membership_grants_nothing(self):
        legacy = self._member('legacy@lab.example.com', 'super_admin', self.org)
        self.assertEqual(self.client_for(legacy).get('/superadmin/').status_code, 404)
        self.assertEqual(legacy.role, 'user')

    def test_super_admin_has_no_organisation_and_org_pages_do_not_crash(self):
        c = self.client_for(self.root)
        for url in ('/', '/inventory/', '/billing/', '/admin/users', '/purchasing/vendors'):
            r = c.get(url)
            self.assertEqual(r.status_code, 302, url)
            self.assertIn('/superadmin', r.location, url)
        for url in ('/profile', '/help', '/sitemap'):
            self.assertEqual(c.get(url).status_code, 200, url)

    def test_super_admins_cannot_act_on_themselves_or_each_other(self):
        c = self.client_for(self.root)
        for target in (self.root, self.other_root):
            for action in ('ban', 'force-password-reset', 'impersonate'):
                c.post(f'/superadmin/users/{target.id}/{action}', data={'reason': 'x'})
        db.session.expire_all()
        for target in (self.root, self.other_root):
            p = db.session.get(Profile, target.id)
            self.assertFalse(p.is_banned)
            self.assertFalse(p.must_reset_password)
            self.assertTrue(p.is_super_admin_flag)
        self.assertNotIn('platform.user.ban', self.actions())


class BanEnforcementTests(SuperAdminTestCase):
    def test_ban_signs_out_a_live_session_and_blocks_login(self):
        victim = self.client_for(self.user)
        self.assertEqual(victim.get('/inventory/').status_code, 200)

        r = self.client_for(self.root).post(f'/superadmin/users/{self.user.id}/ban', data={'reason': 'abuse'})
        self.assertEqual(r.status_code, 302)

        r = victim.get('/inventory/')
        self.assertEqual(r.status_code, 302)
        self.assertIn('/login', r.location)
        page = victim.get('/login').get_data(as_text=True)
        self.assertIn('Your account has been disabled', page)
        self.assertNotIn('Please log in to access this page', page)

        _, r = self.login('user@lab.example.com')
        self.assertEqual(r.status_code, 403)
        self.assertIn(b'Your account has been disabled', r.data)
        _, r = self.login('user@lab.example.com', 'wrong password')
        self.assertNotIn(b'disabled', r.data)            # no hint without the right password

        self.client_for(self.root).post(f'/superadmin/users/{self.user.id}/unban')
        _, r = self.login('user@lab.example.com')
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.actions()[-2:], ['platform.user.ban', 'platform.user.unban'])

    def test_suspended_organisation_signs_members_out_and_blocks_login(self):
        member = self.client_for(self.user)
        self.client_for(self.root).post(f'/superadmin/organizations/{self.org.id}/suspend',
                                        data={'reason': 'unpaid'})
        r = member.get('/inventory/')
        self.assertIn('/login', r.location)
        self.assertIn(b'Your organisation has been suspended', member.get('/login').data)
        _, r = self.login('admin@lab.example.com')
        self.assertEqual(r.status_code, 403)
        self.assertIn(b'suspended', r.data)

        self.client_for(self.root).post(f'/superadmin/organizations/{self.org.id}/reactivate')
        _, r = self.login('admin@lab.example.com')
        self.assertEqual(r.status_code, 302)

    def test_soft_delete_keeps_data_and_can_be_restored(self):
        self.client_for(self.root).post(f'/superadmin/organizations/{self.org.id}/delete',
                                        data={'confirm_name': self.org.name})
        db.session.expire_all()
        org = db.session.get(Organization, self.org.id)
        self.assertIsNotNone(org.deleted_at)
        self.assertEqual(Membership.query.filter_by(organization_id=org.id).count(), 2)
        _, r = self.login('user@lab.example.com')
        self.assertEqual(r.status_code, 403)
        self.client_for(self.root).post(f'/superadmin/organizations/{self.org.id}/reactivate')
        db.session.expire_all()
        self.assertIsNone(db.session.get(Organization, self.org.id).deleted_at)
        self.assertIn('platform.org.restore', self.actions())

    def test_force_password_reset_signs_out_until_a_new_password_is_set(self):
        victim = self.client_for(self.user)
        with patch('app.services.mailer.send_password_reset_email') as send:
            self.client_for(self.root).post(f'/superadmin/users/{self.user.id}/force-password-reset')
        send.assert_called_once()
        self.assertIn('/login', victim.get('/inventory/').location)
        _, r = self.login('user@lab.example.com')
        self.assertEqual(r.status_code, 403)

        from app.auth import generate_reset_token
        with self.app.test_request_context():
            token = generate_reset_token('user@lab.example.com')
        self.app.test_client().post(f'/reset-password?token={token}',
                                    data={'token': token, 'password': 'brand-new-pass-1',
                                          'confirm_password': 'brand-new-pass-1'})
        db.session.expire_all()
        self.assertFalse(db.session.get(Profile, self.user.id).must_reset_password)
        _, r = self.login('user@lab.example.com', 'brand-new-pass-1')
        self.assertEqual(r.status_code, 302)


class SubscriptionTests(SuperAdminTestCase):
    def test_cancel_subscription_cancels_at_razorpay_and_is_audited(self):
        sub = self.paid_subscription(self.org)
        with patch('app.billing.razorpay_service.cancel_subscription', return_value={}) as cancel:
            r = self.client_for(self.root).post(f'/superadmin/organizations/{self.org.id}/cancel-subscription')
        self.assertEqual(r.status_code, 302)
        cancel.assert_called_once_with(sub.subscription_id, at_cycle_end=True)
        db.session.expire_all()
        self.assertTrue(db.session.get(subscription, sub.id).cancel_at_period_end)
        entry = AuditLog.query.filter_by(action='platform.subscription.cancel').one()
        self.assertEqual(entry.user_id, self.root.id)
        self.assertEqual(json.loads(entry.details)['gateway_subscription'], sub.subscription_id)
        self.assertEqual(services.subscription_summary(db.session.get(Organization, self.org.id)).status,
                         'cancelled')

    def test_gateway_failure_changes_nothing(self):
        from app.billing.razorpay_service import GatewayError
        sub = self.paid_subscription(self.org)
        with patch('app.billing.razorpay_service.cancel_subscription', side_effect=GatewayError('down')):
            self.client_for(self.root).post(f'/superadmin/organizations/{self.org.id}/cancel-subscription')
        db.session.expire_all()
        self.assertFalse(db.session.get(subscription, sub.id).cancel_at_period_end)
        self.assertNotIn('platform.subscription.cancel', self.actions())

    def test_cancel_without_subscription_is_refused(self):
        r = self.client_for(self.root).post(f'/superadmin/organizations/{self.org.id}/cancel-subscription',
                                            follow_redirects=True)
        self.assertIn(b'no active subscription', r.data)

    def test_extend_trial_grants_a_plan_until_a_date_then_cancel_revokes_it(self):
        pro = plans.query.filter_by(code='pro_monthly').one()
        self.client_for(self.root).post(f'/superadmin/organizations/{self.org.id}/extend',
                                        data={'days': 14, 'plan_id': str(pro.id)})
        invalidate_cache()
        ent = entitlement(self.org.id)
        self.assertEqual(ent.state, 'granted')
        self.assertEqual(ent.plan.id, pro.id)
        self.assertEqual(ent.paid_through, date.today() + timedelta(days=14))
        self.assertEqual(entitlement(self.org.id, today=date.today() + timedelta(days=15)).state, 'free')

        # The organisation's billing page still renders for a granted plan.
        self.assertEqual(self.client_for(self.admin).get('/billing/').status_code, 200)

        self.client_for(self.root).post(f'/superadmin/organizations/{self.org.id}/cancel-subscription')
        invalidate_cache()
        self.assertEqual(entitlement(self.org.id).state, 'free')
        self.assertEqual(self.actions()[-2:], ['platform.subscription.extend', 'platform.subscription.cancel'])

    def test_extend_a_paid_subscription_starts_after_its_paid_period(self):
        sub = self.paid_subscription(self.org)
        until = services.extend_access(self.root, self.org, 10)
        self.assertEqual(until, sub.paid_through + timedelta(days=10))

    def test_change_plan_is_refused_for_paying_customers(self):
        self.paid_subscription(self.org)
        pro = plans.query.filter_by(code='pro_monthly').one()
        with self.assertRaises(services.SuperAdminError):
            services.change_plan(self.root, self.org, pro, date.today() + timedelta(days=30))

    def test_change_plan_grants_a_complimentary_plan(self):
        pro = plans.query.filter_by(code='pro_monthly').one()
        until = date.today() + timedelta(days=30)
        self.client_for(self.root).post(f'/superadmin/organizations/{self.org.id}/change-plan',
                                        data={'plan_id': str(pro.id), 'until': until.isoformat()})
        invalidate_cache()
        self.assertEqual(entitlement(self.org.id).plan.id, pro.id)

    def test_dashboard_counts(self):
        self.paid_subscription(self.org)
        other = self._org('Lab Two', 'lab-two')
        sub = self.paid_subscription(other)
        sub.cancel_at_period_end = True
        db.session.commit()
        stats = services.dashboard_stats()
        self.assertEqual((stats['total_orgs'], stats['total_users']), (2, 2))
        self.assertEqual((stats['active_subscriptions'], stats['cancelled_subscriptions']), (1, 1))
        self.assertEqual(stats['new_users_30d'], 2)


class ImpersonationTests(SuperAdminTestCase):
    def test_impersonate_shows_banner_and_returns_to_super_admin(self):
        c = self.client_for(self.root)
        r = c.post(f'/superadmin/users/{self.user.id}/impersonate')
        self.assertEqual(r.status_code, 302)
        with c.session_transaction() as s:
            self.assertEqual(s['user_id'], str(self.user.id))
            self.assertEqual(s[services.IMPERSONATOR_KEY], str(self.root.id))
        page = c.get('/inventory/').get_data(as_text=True)
        self.assertIn('Return to super admin', page)
        self.assertIn('user@lab.example.com', page)
        self.assertEqual(c.get('/superadmin/').status_code, 404)     # no console while impersonating

        r = c.post('/superadmin/impersonation/stop')
        self.assertIn('/superadmin/users', r.location)
        with c.session_transaction() as s:
            self.assertEqual(s['user_id'], str(self.root.id))
            self.assertNotIn(services.IMPERSONATOR_KEY, s)
        self.assertEqual(c.get('/superadmin/').status_code, 200)

        start = AuditLog.query.filter_by(action='platform.user.impersonate_start').one()
        self.assertEqual((start.user_id, start.record_id), (self.root.id, str(self.user.id)))
        self.assertEqual(AuditLog.query.filter_by(action='platform.user.impersonate_end').count(), 1)

    def test_stop_is_404_without_impersonation(self):
        self.assertEqual(self.client_for(self.user).post('/superadmin/impersonation/stop').status_code, 404)

    def test_banned_super_admin_loses_an_impersonation_session(self):
        c = self.client_for(self.root)
        c.post(f'/superadmin/users/{self.user.id}/impersonate')
        self.root.is_banned = True
        db.session.commit()
        self.assertIn('/login', c.get('/inventory/').location)


class AuditLogTests(SuperAdminTestCase):
    def test_every_action_is_logged_with_actor_and_filterable(self):
        c = self.client_for(self.root)
        c.post(f'/superadmin/users/{self.user.id}/ban', data={'reason': 'spam'})
        c.post(f'/superadmin/organizations/{self.org.id}/suspend', data={'reason': 'x'})
        ban = AuditLog.query.filter_by(action='platform.user.ban').one()
        self.assertEqual(ban.user_id, self.root.id)
        self.assertEqual(ban.target_type, 'Profile')
        self.assertEqual(ban.target_id, str(self.user.id))
        self.assertEqual(json.loads(ban.details)['reason'], 'spam')
        self.assertIsNone(ban.organization_id)

        page = c.get('/superadmin/audit?action=platform.user.ban').get_data(as_text=True)
        self.assertIn('user.ban', page)
        self.assertNotIn('org.suspend</code>', page)
        page = c.get(f'/superadmin/audit?actor={self.other_root.id}').get_data(as_text=True)
        self.assertNotIn('user.ban</code>', page)
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        page = c.get(f'/superadmin/audit?from={tomorrow}').get_data(as_text=True)
        self.assertIn('No entries', page)

    def test_cli_creation_is_audited(self):
        self.assertIn('platform.superadmin.create', self.actions())


class CliTests(SuperAdminTestCase):
    def test_create_superadmin_prompts_for_password(self):
        runner = self.app.test_cli_runner()
        r = runner.invoke(args=['create-superadmin', 'new@platform.example.com'],
                          input='a-strong-password-1\na-strong-password-1\n')
        self.assertEqual(r.exit_code, 0, r.output)
        p = Profile.query.filter_by(email='new@platform.example.com').one()
        self.assertTrue(p.is_super_admin_flag)
        self.assertEqual(Membership.query.filter_by(user_id=p.id).count(), 0)

    def test_refuses_short_passwords_duplicates_and_org_members(self):
        runner = self.app.test_cli_runner()
        r = runner.invoke(args=['create-superadmin', 'x@platform.example.com'], input='short\nshort\n')
        self.assertNotEqual(r.exit_code, 0)
        r = runner.invoke(args=['create-superadmin', 'user@lab.example.com'], input='a-strong-password-1\n' * 2)
        self.assertIn('--promote', r.output)
        r = runner.invoke(args=['create-superadmin', 'user@lab.example.com', '--promote'],
                          input='a-strong-password-1\n' * 2)
        self.assertIn('belongs to an organisation', r.output)
        self.assertFalse(db.session.get(Profile, self.user.id).is_super_admin_flag)

    def test_registration_cannot_create_a_super_admin(self):
        r = self.app.test_client().post('/register', data={
            'admin_name': 'Evil', 'admin_email': 'evil@example.com', 'org_name': 'Evil Lab',
            'password': 'a-strong-Password-1', 'confirm_password': 'a-strong-Password-1',
            'role': 'super_admin', 'is_super_admin': '1'})
        p = Profile.query.filter_by(email='evil@example.com').first()
        self.assertIsNotNone(p, r.get_data(as_text=True)[:500])   # registration itself worked
        self.assertFalse(p.is_super_admin_flag)
        self.assertEqual(p.role, 'admin')


class CsrfTests(SuperAdminTestCase):
    csrf = True

    def test_console_actions_require_a_csrf_token(self):
        c = self.client_for(self.root)
        r = c.post(f'/superadmin/users/{self.user.id}/ban', data={'reason': 'x'})
        self.assertEqual(r.status_code, 400)
        self.assertFalse(db.session.get(Profile, self.user.id).is_banned)

    def test_permission_api_is_no_longer_csrf_exempt(self):
        r = self.client_for(self.root).post('/admin/api/permissions/reset-all', json={})
        self.assertEqual(r.status_code, 400)


class LoginSecurityTests(SuperAdminTestCase):
    def test_login_is_rate_limited(self):
        self.app.config['RATE_LIMITS'] = True
        c = self.app.test_client()
        for _ in range(10):
            self.login('user@lab.example.com', 'wrong', client=c)
        _, r = self.login('user@lab.example.com', client=c)
        self.assertEqual(r.status_code, 429)

    def test_super_admin_login_records_last_login_and_lands_on_console(self):
        _, r = self.login('root@platform.example.com', 'a-very-long-password')
        self.assertIn('/superadmin', r.location)
        db.session.expire_all()
        self.assertIsNotNone(db.session.get(Profile, self.root.id).last_login_at)

    def test_totp_second_step(self):
        c = self.client_for(self.root)
        c.get('/superadmin/security')
        with c.session_transaction() as s:
            secret = s['_pending_totp_secret']
        c.post('/superadmin/security', data={'code': '000000'})
        db.session.expire_all()
        self.assertFalse(db.session.get(Profile, self.root.id).totp_enabled)
        c.post('/superadmin/security', data={'code': pyotp.TOTP(secret).now()})
        db.session.expire_all()
        self.assertTrue(db.session.get(Profile, self.root.id).totp_enabled)

        c, r = self.login('root@platform.example.com', 'a-very-long-password')
        self.assertIn('/login/verify', r.location)
        self.assertEqual(c.get('/superadmin/').status_code, 302)    # not signed in yet
        r = c.post('/login/verify', data={'code': '123456'})
        self.assertIn(b'did not match', r.data)
        r = c.post('/login/verify', data={'code': pyotp.TOTP(secret).now()})
        self.assertIn('/superadmin', r.location)
        self.assertEqual(c.get('/superadmin/').status_code, 200)
        self.assertIn('platform.superadmin.totp_enable', self.actions())


class PlatformSettingsTests(SuperAdminTestCase):
    def _save(self, section, **form):
        return self.client_for(self.root).post('/superadmin/settings', data={'section': section, **form})

    def tearDown(self):
        from app.services import platform_settings
        platform_settings.invalidate()
        super().tearDown()

    def test_maintenance_mode_closes_the_app_except_for_super_admins(self):
        self._save('maintenance', enabled='on', message='Back at 6 pm')
        r = self.client_for(self.user).get('/inventory/')
        self.assertEqual(r.status_code, 503)
        self.assertIn(b'Back at 6 pm', r.data)
        self.assertEqual(r.headers.get('Retry-After'), '600')
        self.assertEqual(self.app.test_client().get('/login').status_code, 200)       # super admin can still sign in
        self.assertEqual(self.app.test_client().get('/vendor/login').status_code, 503)
        self.assertNotEqual(self.app.test_client().post('/billing/webhooks/razorpay', data='{}').status_code, 503)
        self.assertEqual(self.client_for(self.root).get('/superadmin/').status_code, 200)
        self._save('maintenance')
        self.assertEqual(self.client_for(self.user).get('/inventory/').status_code, 200)
        self.assertEqual(self.actions().count('platform.settings.maintenance'), 2)

    def test_announcement_banner_is_shown_everywhere(self):
        self._save('announcement', enabled='on', message='Planned downtime Sunday', level='warning')
        self.assertIn(b'Planned downtime Sunday', self.client_for(self.user).get('/inventory/').data)
        self.assertIn(b'Planned downtime Sunday', self.app.test_client().get('/vendor/login').data)
        self._save('announcement', message='Planned downtime Sunday')        # switched off
        self.assertNotIn(b'Planned downtime Sunday', self.client_for(self.user).get('/inventory/').data)

    def test_registrations_can_be_closed(self):
        self._save('registrations', vendors='on')                             # labs off
        r = self.app.test_client().get('/register')
        self.assertIn('/login', r.location)
        self.assertEqual(self.app.test_client().get('/vendor/register').status_code, 200)
        self._save('registrations', labs='on')                                # vendors off
        self.assertIn('/vendor/login', self.app.test_client().get('/vendor/register').location)
        self.assertEqual(self.app.test_client().get('/register').status_code, 200)

    def test_settings_page_is_404_for_others(self):
        self.assertEqual(self.client_for(self.admin).post('/superadmin/settings',
                                                          data={'section': 'maintenance', 'enabled': 'on'}).status_code, 404)
        self.assertEqual(self.client_for(self.user).get('/inventory/').status_code, 200)


class ConsoleToolsTests(SuperAdminTestCase):
    def test_new_pages_render(self):
        c = self.client_for(self.root)
        self.paid_subscription(self.org)
        for url in ('/superadmin/search?q=lab', '/superadmin/search', '/superadmin/revenue',
                    '/superadmin/revenue?tab=subscriptions&state=cancelling', '/superadmin/revenue?status=failed&q=x',
                    '/superadmin/plans', '/superadmin/settings', '/superadmin/vendors', '/superadmin/vendor-billing',
                    '/superadmin/vendor-categories', '/superadmin/static/console.css'):
            self.assertEqual(c.get(url).status_code, 200, url)
        for url in ('/superadmin/search', '/superadmin/revenue', '/superadmin/plans', '/superadmin/settings',
                    '/superadmin/export/users.csv'):
            self.assertEqual(self.client_for(self.admin).get(url).status_code, 404, url)

    def test_global_search_finds_orgs_and_users(self):
        page = self.client_for(self.root).get('/superadmin/search?q=lab').get_data(as_text=True)
        self.assertIn('Lab One', page)
        self.assertIn('user@lab.example.com', page)

    def test_bulk_ban_skips_super_admins_and_audits_each_user(self):
        other = self._member('other@lab.example.com', 'user', self.org)
        c = self.client_for(self.root)
        r = c.post('/superadmin/users/bulk', data={'action': 'ban', 'reason': 'spam', 'ids': [
            str(self.user.id), str(other.id), str(self.other_root.id), 'not-a-uuid']}, follow_redirects=True)
        self.assertEqual(r.status_code, 200)
        db.session.expire_all()
        self.assertTrue(db.session.get(Profile, self.user.id).is_banned)
        self.assertTrue(db.session.get(Profile, other.id).is_banned)
        self.assertFalse(db.session.get(Profile, self.other_root.id).is_banned)
        self.assertEqual(self.actions().count('platform.user.ban'), 2)
        self.assertIn(b'cannot ban a super admin', r.data)

    def test_bulk_suspend_organisations(self):
        other = self._org('Lab Two', 'lab-two')
        self.client_for(self.root).post('/superadmin/organizations/bulk',
                                        data={'action': 'suspend', 'ids': [str(self.org.id), str(other.id)]})
        db.session.expire_all()
        self.assertFalse(db.session.get(Organization, self.org.id).is_active)
        self.assertFalse(db.session.get(Organization, other.id).is_active)
        self.assertIn('/login', self.client_for(self.user).get('/inventory/').location)

    def test_csv_export_neutralises_formulas_and_is_audited(self):
        self.user.full_name = '=HYPERLINK("http://evil")'
        db.session.commit()
        r = self.client_for(self.root).get('/superadmin/export/users.csv')
        self.assertEqual(r.mimetype, 'text/csv')
        self.assertIn('attachment', r.headers['Content-Disposition'])
        body = r.get_data(as_text=True)
        self.assertIn("'=HYPERLINK", body)
        self.assertNotIn(',=HYPERLINK', body)
        self.assertIn('platform.export.users', self.actions())
        self.assertIn('Lab One', self.client_for(self.root).get('/superadmin/export/organizations.csv')
                      .get_data(as_text=True))

    def test_plan_toggles_and_free_plan_cannot_be_retired(self):
        pro = plans.query.filter_by(code='pro_monthly').one()
        free = plans.query.filter_by(code='free').one()
        c = self.client_for(self.root)
        c.post(f'/superadmin/plans/{pro.id}/toggle', data={'field': 'is_public'})
        c.post(f'/superadmin/plans/{free.id}/toggle', data={'field': 'is_active'})
        db.session.expire_all()
        self.assertFalse(db.session.get(plans, pro.id).is_public)
        self.assertTrue(db.session.get(plans, free.id).is_active)
        self.assertEqual(self.actions().count('platform.plan.is_public'), 1)

    def _plan_form(self, plan=None, **changes):
        base = {'name': 'Team', 'tier': 'team', 'description': 'Bigger labs', 'features': 'Ten users\n\nSupport',
                'max_user': '10', 'max_items': '', 'storage_limit': '5120', 'sort_order': '15',
                'price': '499', 'tax_percent': '18', 'billing_period': 'monthly'}
        if plan is not None:
            base.update({'name': plan.name, 'tier': plan.tier, 'description': plan.description or '',
                         'features': '\n'.join(plan.features or []), 'max_user': str(plan.max_user),
                         'max_items': '' if plan.max_items is None else str(plan.max_items),
                         'storage_limit': str(plan.storage_limit), 'sort_order': str(plan.sort_order),
                         'price': str(plan.price), 'tax_percent': str(plan.tax_percent),
                         'billing_period': plan.billing_period})
        base.update(changes)
        return base

    def test_plan_editor_pages_render_and_are_404_for_others(self):
        pro = plans.query.filter_by(code='pro_monthly').one()
        vendor = plans.query.filter_by(code='vendor_monthly').one()
        c = self.client_for(self.root)
        self.assertEqual(c.get('/superadmin/plans/new').status_code, 200)
        self.assertIn(b'Pro', c.get(f'/superadmin/plans/{pro.id}/edit').data)
        self.assertEqual(c.get(f'/superadmin/plans/{vendor.id}/edit').status_code, 404)
        self.assertEqual(self.client_for(self.admin).get(f'/superadmin/plans/{pro.id}/edit').status_code, 404)
        self.assertEqual(self.client_for(self.admin).post('/superadmin/plans/new',
                                                          data=self._plan_form(code='x_plan')).status_code, 404)

    def test_create_plan_creates_razorpay_plan(self):
        remote = {'id': 'plan_new123', 'item': {'amount': 58882}}
        with patch('app.billing.razorpay_service.is_configured', return_value=True), \
                patch('app.billing.razorpay_service.create_plan', return_value=remote) as create:
            r = self.client_for(self.root).post('/superadmin/plans/new', data=self._plan_form(code='team_monthly',
                                                                                               is_public='on'))
        self.assertEqual(r.status_code, 302)
        create.assert_called_once()
        plan = plans.query.filter_by(code='team_monthly').one()
        self.assertEqual((plan.razorpay_plan_id, plan.razorpay_amount), ('plan_new123', 58882))
        self.assertEqual(plan.features, ['Ten users', 'Support'])
        self.assertIsNone(plan.max_items)
        self.assertTrue(plan.is_active and plan.is_public and plan.audience == 'lab')
        self.assertIn('platform.plan.create', self.actions())

    def test_create_plan_validation(self):
        c = self.client_for(self.root)
        for bad in ({'code': 'lab_monthly'}, {'code': 'Bad Code'}, {'code': 'ok_code', 'price': '0'},
                    {'code': 'ok_code', 'max_user': '0'}, {'code': 'ok_code', 'billing_period': 'weekly'},
                    {'code': 'ok_code', 'name': ''}, {'code': 'ok_code', 'tax_percent': '150'}):
            r = c.post('/superadmin/plans/new', data=self._plan_form(**bad))
            self.assertEqual(r.status_code, 200, bad)          # form shown again with the error
        self.assertIsNone(plans.query.filter_by(code='ok_code').first())
        self.assertNotIn('platform.plan.create', self.actions())

    def test_razorpay_failure_creates_nothing(self):
        from app.billing.razorpay_service import GatewayError
        with patch('app.billing.razorpay_service.is_configured', return_value=True), \
                patch('app.billing.razorpay_service.create_plan', side_effect=GatewayError('down')):
            r = self.client_for(self.root).post('/superadmin/plans/new', data=self._plan_form(code='team_monthly'))
        self.assertIn(b'nothing was changed', r.data)
        self.assertIsNone(plans.query.filter_by(code='team_monthly').first())

    def test_edit_details_and_limits_in_place(self):
        sub = self.paid_subscription(self.org)
        lab = db.session.get(plans, sub.plan_id)
        self.client_for(self.root).post(f'/superadmin/plans/{lab.id}/edit',
                                        data=self._plan_form(lab, name='Lab Plus', max_user='8'))
        db.session.expire_all()
        lab = db.session.get(plans, lab.id)
        self.assertEqual((lab.name, lab.max_user, lab.code), ('Lab Plus', 8, 'lab_monthly'))
        self.assertEqual(entitlement(self.org.id).plan.max_user, 8)
        self.assertEqual(plans.query.filter_by(tier='lab', billing_period='monthly').count(), 1)
        self.assertIn('platform.plan.update', self.actions())

    def test_reprice_with_subscribers_creates_a_new_version(self):
        sub = self.paid_subscription(self.org)
        lab = db.session.get(plans, sub.plan_id)
        lab.razorpay_plan_id, lab.razorpay_amount = 'plan_old', 35282
        db.session.commit()
        remote = {'id': 'plan_v2', 'item': {'amount': 41182}}
        with patch('app.billing.razorpay_service.is_configured', return_value=True), \
                patch('app.billing.razorpay_service.create_plan', return_value=remote):
            self.client_for(self.root).post(f'/superadmin/plans/{lab.id}/edit', data=self._plan_form(lab, price='349'))
        db.session.expire_all()
        old = db.session.get(plans, lab.id)
        new = plans.query.filter_by(code='lab_monthly').one()
        self.assertNotEqual(old.id, new.id)
        self.assertTrue(old.code.startswith('lab_monthly@'))
        self.assertFalse(old.is_active or old.is_public)
        self.assertEqual(old.razorpay_plan_id, 'plan_old')            # webhooks still find the subscriber's plan
        self.assertEqual(db.session.get(subscription, sub.id).plan_id, old.id)
        self.assertEqual((float(new.price), new.razorpay_plan_id, new.is_active, new.is_public),
                         (349.0, 'plan_v2', True, True))
        self.assertIn('platform.plan.reprice', self.actions())

    def test_reprice_unsold_plan_edits_in_place_and_free_plan_stays_free(self):
        pro = plans.query.filter_by(code='pro_yearly').one()
        free = plans.query.filter_by(code='free').one()
        c = self.client_for(self.root)
        c.post(f'/superadmin/plans/{pro.id}/edit', data=self._plan_form(pro, price='8990'))
        c.post(f'/superadmin/plans/{free.id}/edit', data=self._plan_form(free, price='99', max_user='3'))
        db.session.expire_all()
        self.assertEqual(float(db.session.get(plans, pro.id).price), 8990.0)
        self.assertEqual(plans.query.filter_by(tier='pro', billing_period='yearly').count(), 1)
        free = db.session.get(plans, free.id)
        self.assertTrue(free.is_free)
        self.assertEqual(free.max_user, 3)

    def test_sync_button(self):
        pro = plans.query.filter_by(code='pro_monthly').one()
        with patch('app.billing.razorpay_service.is_configured', return_value=True), \
                patch('app.billing.razorpay_service.create_plan', return_value={'id': 'plan_p', 'item': {'amount': 94282}}):
            self.client_for(self.root).post(f'/superadmin/plans/{pro.id}/sync')
        db.session.expire_all()
        self.assertEqual(db.session.get(plans, pro.id).razorpay_plan_id, 'plan_p')
        self.assertIn('platform.plan.sync', self.actions())

    def test_link_existing_razorpay_plan_checks_amount_and_period(self):
        pro = plans.query.filter_by(code='pro_monthly').one()           # ₹799 + 18% = ₹942.82
        c = self.client_for(self.root)
        url = f'/superadmin/plans/{pro.id}/link-razorpay'
        wrong = {'id': 'plan_Abc123456', 'period': 'monthly', 'interval': 1,
                 'item': {'amount': 79900, 'currency': 'INR'}}
        with patch('app.billing.razorpay_service.fetch_plan', return_value=wrong):
            r = c.post(url, data={'razorpay_plan_id': 'plan_Abc123456'}, follow_redirects=True)
        self.assertIn('does not match', r.get_data(as_text=True))
        r = c.post(url, data={'razorpay_plan_id': 'not-a-plan'}, follow_redirects=True)
        self.assertIn(b'looks like plan_', r.data)
        db.session.expire_all()
        self.assertIsNone(db.session.get(plans, pro.id).razorpay_plan_id)

        good = dict(wrong, item={'amount': 94282, 'currency': 'INR'})
        with patch('app.billing.razorpay_service.fetch_plan', return_value=good):
            c.post(url, data={'razorpay_plan_id': 'plan_Abc123456'})
        db.session.expire_all()
        pro = db.session.get(plans, pro.id)
        self.assertEqual((pro.razorpay_plan_id, pro.razorpay_amount), ('plan_Abc123456', 94282))
        self.assertIn('platform.plan.link', self.actions())
        lab = plans.query.filter_by(code='lab_monthly').one()          # same id cannot be linked twice
        r = c.post(f'/superadmin/plans/{lab.id}/link-razorpay', data={'razorpay_plan_id': 'plan_Abc123456'},
                   follow_redirects=True)
        self.assertIn(b'already linked', r.data)

    def test_dashboard_revenue_figures(self):
        from app.models import payments
        sub = self.paid_subscription(self.org)
        sub.amount = 1200
        db.session.add(payments(user_id=self.admin.id, organization_id=self.org.id, subscription_id=sub.id,
                                payment_id='pay_1', amount=1200, currency='INR', status='captured',
                                payment_method='card', payment_date=date.today()))
        db.session.commit()
        stats = services.dashboard_v2()
        self.assertEqual(stats['mrr'], 1200)
        self.assertEqual(stats['revenue_30d'], 1200)
        self.assertEqual(len(stats['signups']), 12)
        self.assertEqual(sum(w['count'] for w in stats['signups']), 2)
        self.assertIn(b'Monthly recurring', self.client_for(self.root).get('/superadmin/').data)

    def test_verify_email(self):
        self.user.is_verified = False
        db.session.commit()
        self.client_for(self.root).post(f'/superadmin/users/{self.user.id}/verify-email')
        db.session.expire_all()
        self.assertTrue(db.session.get(Profile, self.user.id).is_verified)


if __name__ == '__main__':
    unittest.main()


class FeatureSwitchTests(SuperAdminTestCase):
    def test_plan_editor_saves_feature_switches(self):
        from app.billing.features import feature_enabled
        pro = plans.query.filter_by(code='pro_monthly').one()
        c = self.client_for(self.root)
        self.assertIn(b'Always off', c.get(f'/superadmin/plans/{pro.id}/edit').data)
        form = self._plan_form(pro, feature_controls='1', feat_tasks='off', feat_audit_trail='on', feat_inventory='default')
        r = c.post(f'/superadmin/plans/{pro.id}/edit', data=form)
        self.assertEqual(r.status_code, 302)
        db.session.refresh(pro)
        self.assertEqual(pro.feature_overrides, {'tasks': False, 'audit_trail': True})
        self.assertFalse(feature_enabled('tasks', pro))
        self.assertTrue(feature_enabled('audit_trail', pro))
        # A form without the feature section (older clients) keeps the switches.
        c.post(f'/superadmin/plans/{pro.id}/edit', data=self._plan_form(pro, name='Pro plus'))
        db.session.refresh(pro)
        self.assertEqual(pro.feature_overrides, {'tasks': False, 'audit_trail': True})

    def _plan_form(self, plan, **changes):
        base = {'name': plan.name, 'tier': plan.tier, 'description': plan.description or '',
                'features': '\n'.join(plan.features or []), 'max_user': str(plan.max_user),
                'max_items': '' if plan.max_items is None else str(plan.max_items),
                'storage_limit': str(plan.storage_limit), 'sort_order': str(plan.sort_order),
                'price': str(plan.price), 'tax_percent': str(plan.tax_percent), 'billing_period': plan.billing_period}
        base.update(changes)
        return base

    def test_org_feature_switches(self):
        from app.billing.features import has_feature
        c = self.client_for(self.root)
        page = c.get(f'/superadmin/organizations/{self.org.id}').get_data(as_text=True)
        self.assertIn('Feature access', page)
        self.assertFalse(has_feature('tasks', self.org.id))
        r = c.post(f'/superadmin/organizations/{self.org.id}/features',
                   data={'feat_tasks': 'on', 'feat_inventory': 'off', 'feat_marketplace': 'default'})
        self.assertEqual(r.status_code, 302)
        db.session.refresh(self.org)
        self.assertEqual(self.org.feature_overrides, {'tasks': True, 'inventory': False})
        from app.billing.access import invalidate_cache
        invalidate_cache()
        self.assertTrue(has_feature('tasks', self.org.id))
        self.assertIn('platform.org.features', self.actions())
        # The lab's own admin sees the change.
        project_page = self.client_for(self.admin).get('/projects/').get_data(as_text=True)
        self.assertNotIn('Task boards are part of Pro', project_page)
        # Nothing changed: refused, no new audit row.
        n = len(self.actions())
        c.post(f'/superadmin/organizations/{self.org.id}/features', data={'feat_tasks': 'on', 'feat_inventory': 'off'})
        self.assertEqual(len(self.actions()), n)
        # Not reachable for lab admins.
        self.assertEqual(self.client_for(self.admin).post(f'/superadmin/organizations/{self.org.id}/features',
                                                          data={'feat_tasks': 'off'}).status_code, 404)
