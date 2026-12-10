"""Per-member permissions: admins have full access and decide what each user may do."""
import json
import os
import tempfile
import unittest
import uuid

from sqlalchemy.pool import StaticPool
from werkzeug.security import generate_password_hash

from app import create_app
from app.extensions import db
from app.models import (AuditLog, Membership, MemberPermission, NewItemRequest, Organization,
                        Profile, SystemSettings)
from app.rbac import P, PERMISSION_META, effective_permissions, member_preset


class MemberPermissionTests(unittest.TestCase):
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
        self.org = self._org('Lab', 'lab')
        self.other_org = self._org('Other', 'other')
        self.admin = self._member('a@example.com', 'admin', self.org)
        self.user = self._member('u@example.com', 'user', self.org)
        self.outsider_admin = self._member('x@example.com', 'admin', self.other_org)
        db.session.commit()
        from tests.plan_helpers import grant_plan
        grant_plan(self.org)            # per-member permissions are an Enterprise feature
        grant_plan(self.other_org)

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
        return org

    def _member(self, email, role, org):
        p = Profile(id=uuid.uuid4(), email=email, full_name=email.split('@')[0].title(),
                    password_hash=generate_password_hash('pw'), is_verified=True)
        db.session.add(p)
        db.session.flush()
        db.session.add(Membership(user_id=p.id, organization_id=org.id, role=role))
        return p

    def _client(self, who, org=None):
        c = self.app.test_client()
        with c.session_transaction() as s:
            s['user_id'] = str(who.id)
            s['organization_id'] = str((org or self.org).id)
        return c

    def _url(self, who=None):
        return f'/admin/users/{(who or self.user).id}/permissions'

    def _save(self, perms, who=None, as_=None):
        return self._client(as_ or self.admin).post(self._url(who), data={'permissions': sorted(perms)})

    def _rows(self):
        db.session.expire_all()
        return {(r.permission, r.granted) for r in MemberPermission.query.filter_by(user_id=self.user.id)}

    # ── Admin ────────────────────────────────────────────────────────────────
    def test_admin_always_has_every_permission(self):
        self.assertEqual(effective_permissions('admin', revokes={P.INVENTORY_VIEW}),
                         frozenset(PERMISSION_META))

    def test_admin_access_cannot_be_narrowed(self):
        resp = self._save(set(), who=self.admin)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(MemberPermission.query.count(), 0)
        html = self._client(self.admin).get(self._url(self.admin)).get_data(as_text=True)
        self.assertIn('Full access', html)

    # ── Granting and removing ────────────────────────────────────────────────
    def test_removing_a_permission_blocks_the_page(self):
        self.assertEqual(self._client(self.user).get('/inventory/').status_code, 200)
        wanted = member_preset('standard') - {P.INVENTORY_VIEW}
        self.assertEqual(self._save(wanted).status_code, 302)
        # inventory:view gone, and so is everything that depends on it
        self.assertIn((P.INVENTORY_VIEW, False), self._rows())
        self.assertIn((P.INVENTORY_CREATE, False), self._rows())
        resp = self._client(self.user).get('/inventory/')
        self.assertEqual(resp.status_code, 302)

    def test_granting_a_permission_allows_the_action(self):
        req = NewItemRequest(organization_id=self.org.id, item_name='Pipettes', quantity=1,
                             requester_id=self.user.id, status='new')
        db.session.add(req)
        db.session.commit()
        url = f'/requests/item-requests/{req.id}/approve'
        self._client(self.user).post(url)
        db.session.expire_all()
        self.assertEqual(db.session.get(NewItemRequest, req.id).status, 'new')

        self._save(member_preset('standard') | {P.REQUEST_APPROVE})
        self.assertEqual(self._rows(), {(P.REQUEST_APPROVE, True)})
        self._client(self.user).post(url)
        db.session.expire_all()
        self.assertEqual(db.session.get(NewItemRequest, req.id).status, 'approved')

    def test_only_differences_from_role_default_are_stored(self):
        self._save(member_preset('standard'))
        self.assertEqual(self._rows(), set())

    def test_permission_without_its_prerequisite_is_not_granted(self):
        self._save({P.INVENTORY_EDIT})          # edit needs view
        rows = self._rows()
        self.assertNotIn((P.INVENTORY_EDIT, True), rows)
        self.assertIn((P.INVENTORY_VIEW, False), rows)

    def test_admin_only_permissions_cannot_be_delegated(self):
        self._save(member_preset('standard') | {P.USER_DELETE})
        self.assertEqual(self._rows(), set())
        self.assertEqual(self._client(self.user).get('/admin/users').status_code, 302)

    def test_change_is_audited_and_reset_restores_default(self):
        self._save(member_preset('standard') | {P.BILL_VIEW})
        log = AuditLog.query.filter_by(action='PERMISSIONS').one()
        self.assertEqual(json.loads(log.new_data)['granted'], [P.BILL_VIEW])
        self._client(self.admin).post(self._url(), data={'action': 'reset'})
        self.assertEqual(self._rows(), set())

    def test_removing_member_clears_their_overrides(self):
        self._save(member_preset('read_only'))
        self.assertTrue(self._rows())
        self._client(self.admin).post(f'/admin/users/delete/{self.user.id}')
        self.assertEqual(self._rows(), set())

    # ── Who may manage ───────────────────────────────────────────────────────
    def test_user_cannot_manage_permissions(self):
        resp = self._save(set(PERMISSION_META), as_=self.user)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self._rows(), set())

    def test_admin_of_another_org_cannot_touch_member(self):
        c = self._client(self.outsider_admin, self.other_org)
        self.assertEqual(c.get(self._url()).status_code, 404)
        self.assertEqual(c.post(self._url(), data={'permissions': []}).status_code, 404)
        self.assertEqual(self._rows(), set())

    def test_org_admin_cannot_edit_platform_role_defaults(self):
        resp = self._client(self.admin).get('/admin/permissions')
        self.assertEqual(resp.status_code, 302)

    # ── Pages ────────────────────────────────────────────────────────────────
    def test_pages_render_with_state(self):
        self._save(member_preset('standard') | {P.BILL_VIEW})
        team = self._client(self.admin).get('/admin/users').get_data(as_text=True)
        self.assertIn('Customised (1 change)', team)
        self.assertIn('Full access', team)
        page = self._client(self.admin).get(self._url()).get_data(as_text=True)
        self.assertIn('value="bill:view"', page)
        self.assertIn('Save permissions', page)
        self.assertIn('Reset to User role default', page)

    def test_navigation_hides_removed_modules(self):
        self._save(member_preset('standard') - {P.EQUIPMENT_VIEW, P.EQUIPMENT_BOOK})
        html = self._client(self.user).get('/').get_data(as_text=True)
        self.assertNotIn('/equipment/', html)


if __name__ == '__main__':
    unittest.main()
