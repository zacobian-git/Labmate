"""Sample & freezer storage: freezers → racks → boxes → samples, positions,
aliquots, thaw / take-out / finish / restore, plan gating and permissions."""
import unittest
import uuid

from sqlalchemy.pool import StaticPool
from werkzeug.security import generate_password_hash

from app import create_app
from app.extensions import db
from app.models import (Membership, Organization, Profile, Sample, SampleBox, SampleEvent, SampleRack,
                        StorageUnit, SystemSettings)
from app.services import samples as svc
from app.services.samples import SampleError
from tests.plan_helpers import grant_plan


class SampleTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            'TESTING': True, 'WTF_CSRF_ENABLED': False,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'SQLALCHEMY_ENGINE_OPTIONS': {'poolclass': StaticPool,
                                          'connect_args': {'check_same_thread': False}},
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
        self.unit = StorageUnit(organization_id=self.org.id, name='Freezer A', kind='freezer_80')
        db.session.add(self.unit)
        db.session.flush()
        self.rack = SampleRack(organization_id=self.org.id, unit_id=self.unit.id, name='Rack 1', sort_order=1)
        db.session.add(self.rack)
        db.session.flush()
        self.box = SampleBox(organization_id=self.org.id, unit_id=self.unit.id, rack_id=self.rack.id,
                             name='Box 1', rows=3, cols=4)
        db.session.add(self.box)
        db.session.commit()
        grant_plan(self.org, 2)   # Pro

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    # ── helpers ──────────────────────────────────────────────────────────────
    def _member(self, email, role):
        p = Profile(id=uuid.uuid4(), email=email, full_name=role.title(),
                    password_hash=generate_password_hash('pw'), is_verified=True)
        db.session.add(p)
        db.session.flush()
        db.session.add(Membership(user_id=p.id, organization_id=self.org.id, role=role))
        return p

    def _client(self, who=None):
        c = self.app.test_client()
        with c.session_transaction() as s:
            s['user_id'] = str((who or self.admin).id)
            s['organization_id'] = str(self.org.id)
        return c

    def _sample(self, name='S', row=1, col=1, box=None):
        s = Sample(organization_id=self.org.id, name=name, sample_type='dna', status='stored', thaw_count=0)
        db.session.add(s)
        svc.place(s, box or self.box, row, col)
        svc.log(s, 'created')
        db.session.commit()
        return s

    def _fresh(self, obj):
        db.session.expire_all()
        return db.session.get(type(obj), obj.id)

    # ── service ──────────────────────────────────────────────────────────────
    def test_position_labels_and_parsing(self):
        self.assertEqual(svc.position_label(2, 7), 'B7')
        self.assertEqual(svc.parse_position(' c04 ', self.box), (3, 4))
        for bad in ('', 'Z1', 'A5', '7B', 'A0'):
            with self.assertRaises(SampleError):
                svc.parse_position(bad, self.box)

    def test_free_positions_in_reading_order(self):
        self._sample('x', 1, 2)
        self.assertEqual(list(svc.free_positions(self.box))[:3], [(1, 1), (1, 3), (1, 4)])
        self.assertEqual(next(svc.free_positions(self.box, (1, 2))), (1, 3))
        self.assertEqual(svc.fill_counts([self.box]), {self.box.id: 1})

    def test_a_position_holds_one_sample(self):
        self._sample('first', 2, 2)
        other = Sample(organization_id=self.org.id, name='second', status='stored')
        db.session.add(other)
        with self.assertRaises(SampleError):
            svc.place(other, self.box, 2, 2)

    def test_thaw_take_out_put_back(self):
        s = self._sample()
        svc.thaw(s)
        svc.thaw(s)
        svc.take_out(s, note='bench')
        self.assertEqual((s.thaw_count, s.status, s.position), (2, 'out', 'A1'))
        with self.assertRaises(SampleError):
            svc.take_out(s)
        svc.put_back(s)
        db.session.commit()
        s = self._fresh(s)
        self.assertEqual(s.status, 'stored')
        self.assertEqual(sorted(e.kind for e in s.events),
                         sorted(['created', 'thawed', 'thawed', 'taken_out', 'returned']))

    def test_finish_frees_position_and_restore_puts_it_back(self):
        s = self._sample('tube', 1, 1)
        svc.finish(s, 'used', note='qPCR')
        db.session.commit()
        s = self._fresh(s)
        self.assertEqual((s.status, s.box_id, s.position), ('used', None, None))
        self.assertIn('was at Freezer A › Rack 1 › Box 1 · A1', s.events[0].detail)
        self.assertIn((1, 1), set(svc.free_positions(self.box)))
        with self.assertRaises(SampleError):
            svc.thaw(s)
        svc.restore(s, self.box, 3, 4)
        db.session.commit()
        s = self._fresh(s)
        self.assertEqual((s.status, s.position), ('stored', 'C4'))

    def test_move_logs_from_and_to(self):
        s = self._sample('m', 1, 1)
        svc.move(s, self.box, 2, 3)
        db.session.commit()
        s = self._fresh(s)
        self.assertEqual(s.position, 'B3')
        self.assertEqual(s.events[0].kind, 'moved')
        self.assertIn('A1 → Freezer A › Rack 1 › Box 1 · B3', s.events[0].detail)
        with self.assertRaises(SampleError):
            svc.move(s, self.box, 2, 3)

    # ── pages: storage layout ───────────────────────────────────────────────
    def test_pages_render(self):
        s = self._sample('HEK293 p12', 2, 1)
        c = self._client()
        for url in ('/samples/', f'/samples/units/{self.unit.id}', f'/samples/boxes/{self.box.id}',
                    f'/samples/{s.id}', f'/samples/{s.id}/edit', '/samples/new', '/samples/units/new',
                    f'/samples/units/{self.unit.id}/edit', f'/samples/new?box={self.box.id}&pos=A2'):
            r = c.get(url)
            self.assertEqual(r.status_code, 200, url)
        box_page = c.get(f'/samples/boxes/{self.box.id}').get_data(as_text=True)
        self.assertIn('HEK293 p12', box_page)
        self.assertIn('pos=A2', box_page)          # empty cells link to "add here"
        self.assertNotIn('pos=B1', box_page)        # B1 is taken
        self.assertIn('Samples', c.get('/samples/').get_data(as_text=True))

    def test_create_unit_rack_box(self):
        c = self._client()
        r = c.post('/samples/units/new', data={'name': 'LN2 tank', 'kind': 'ln2', 'temperature': '−196 °C'})
        self.assertEqual(r.status_code, 302)
        unit = StorageUnit.query.filter_by(name='LN2 tank').one()
        self.assertEqual(c.post('/samples/units/new', data={'name': 'ln2 TANK', 'kind': 'ln2'}).status_code, 200)
        c.post(f'/samples/units/{unit.id}/racks', data={'name': 'Cane 1'})
        rack = SampleRack.query.filter_by(unit_id=unit.id).one()
        r = c.post(f'/samples/units/{unit.id}/boxes', data={'name': 'Cryo', 'rack_id': str(rack.id), 'rows': '8', 'cols': '12'})
        box = SampleBox.query.filter_by(name='Cryo').one()
        self.assertEqual((box.rack_id, box.capacity), (rack.id, 96))
        self.assertIn(f'/samples/boxes/{box.id}', r.headers['Location'])
        c.post(f'/samples/units/{unit.id}/boxes', data={'name': 'Huge', 'rows': '30', 'cols': '9'})
        self.assertIsNone(SampleBox.query.filter_by(name='Huge').first())

    def test_box_cannot_shrink_past_samples(self):
        self._sample('far', 3, 4)
        c = self._client()
        c.post(f'/samples/boxes/{self.box.id}/edit', data={'name': 'Box 1', 'rows': '2', 'cols': '4'})
        self.assertEqual(self._fresh(self.box).rows, 3)
        c.post(f'/samples/boxes/{self.box.id}/edit', data={'name': 'Box 1b', 'rows': '3', 'cols': '5'})
        box = self._fresh(self.box)
        self.assertEqual((box.name, box.cols, box.rack_id), ('Box 1b', 5, None))

    def test_delete_guards(self):
        s = self._sample()
        c = self._client()
        c.post(f'/samples/boxes/{self.box.id}/delete')
        c.post(f'/samples/units/{self.unit.id}/delete')
        self.assertIsNotNone(self._fresh(self.box))
        self.assertIsNotNone(self._fresh(self.unit))
        # used-up samples keep their record but free the box
        c.post(f'/samples/{s.id}/action', data={'action': 'used'})
        c.post(f'/samples/racks/{self.rack.id}/delete')
        self.assertIsNone(self._fresh(self.box).rack_id)
        c.post(f'/samples/boxes/{self.box.id}/delete')
        self.assertIsNone(db.session.get(SampleBox, self.box.id))
        c.post(f'/samples/units/{self.unit.id}/delete')
        self.assertIsNone(db.session.get(StorageUnit, self.unit.id))
        self.assertIsNotNone(self._fresh(s))

    # ── pages: samples ──────────────────────────────────────────────────────
    def test_add_aliquots_fill_next_free_positions(self):
        self._sample('blocker', 1, 3)
        c = self._client(self.user)
        r = c.post('/samples/new', data={'name': 'cDNA', 'sample_type': 'dna', 'box_id': str(self.box.id),
                                         'position': 'a2', 'copies': '3', 'owner_id': str(self.user.id)})
        self.assertEqual(r.status_code, 302)
        made = {s.name: s.position for s in Sample.query.filter(Sample.name.like('cDNA-%'))}
        self.assertEqual(made, {'cDNA-1': 'A2', 'cDNA-2': 'A4', 'cDNA-3': 'B1'})
        self.assertEqual(Sample.query.filter_by(name='cDNA-1').one().created_by, self.user.id)
        self.assertEqual(SampleEvent.query.filter_by(kind='created').count(), 4)

    def test_add_refuses_taken_position_and_overflow(self):
        self._sample('blocker', 1, 1)
        c = self._client()
        r = c.post('/samples/new', data={'name': 'x', 'sample_type': 'dna', 'box_id': str(self.box.id),
                                         'position': 'A1', 'copies': '1'})
        self.assertEqual(r.status_code, 200)
        self.assertIn('already taken', r.get_data(as_text=True))
        r = c.post('/samples/new', data={'name': 'y', 'sample_type': 'dna', 'box_id': str(self.box.id),
                                         'position': 'C3', 'copies': '5'})
        self.assertIn('Only 2 free positions', r.get_data(as_text=True))
        self.assertEqual(Sample.query.count(), 1)

    def test_actions_and_move_through_routes(self):
        s = self._sample('t', 1, 1)
        c = self._client(self.user)
        c.post(f'/samples/{s.id}/action', data={'action': 'thaw', 'note': 'run 4'})
        c.post(f'/samples/{s.id}/action', data={'action': 'take_out'})
        self.assertEqual((self._fresh(s).thaw_count, self._fresh(s).status), (1, 'out'))
        c.post(f'/samples/{s.id}/action', data={'action': 'put_back'})
        c.post(f'/samples/{s.id}/move', data={'box_id': str(self.box.id), 'position': 'C2'})
        self.assertEqual(self._fresh(s).position, 'C2')
        c.post(f'/samples/{s.id}/action', data={'action': 'discarded'})
        self.assertEqual(self._fresh(s).status, 'discarded')
        c.post(f'/samples/{s.id}/move', data={'box_id': str(self.box.id), 'position': 'A1'})
        s = self._fresh(s)
        self.assertEqual((s.status, s.position), ('stored', 'A1'))
        self.assertEqual(s.events[0].kind, 'restored')

    def test_free_positions_api_counts_own_position_as_free(self):
        s = self._sample('own', 1, 1)
        c = self._client()
        data = c.get(f'/samples/api/boxes/{self.box.id}/free').get_json()
        self.assertNotIn('A1', data['positions'])
        data = c.get(f'/samples/api/boxes/{self.box.id}/free?sample={s.id}').get_json()
        self.assertEqual(data['positions'][0], 'A1')

    # ── access ──────────────────────────────────────────────────────────────
    def test_user_role_cannot_change_storage_layout_or_delete(self):
        s = self._sample()
        c = self._client(self.user)
        self.assertEqual(c.get('/samples/').status_code, 200)
        c.post('/samples/units/new', data={'name': 'Mine', 'kind': 'fridge'})
        c.post(f'/samples/{s.id}/delete')
        self.assertIsNone(StorageUnit.query.filter_by(name='Mine').first())
        self.assertIsNotNone(self._fresh(s))
        self.assertNotIn('Add freezer', c.get('/samples/').get_data(as_text=True))

    def test_needs_pro_plan(self):
        grant_plan(self.org, 1)   # Basic
        c = self._client()
        r = c.get('/samples/')
        self.assertEqual(r.status_code, 302)
        self.assertIn('/pricing', r.headers['Location'])
        self.assertEqual(c.get(f'/samples/api/boxes/{self.box.id}/free',
                               headers={'Accept': 'application/json'}).status_code, 402)

    def test_other_orgs_cannot_see_samples(self):
        s = self._sample()
        other = Organization(name='Other', slug='other')
        db.session.add(other)
        db.session.flush()
        db.session.add(SystemSettings(organization_id=other.id, organization_slug='other'))
        p = Profile(id=uuid.uuid4(), email='o@example.com', full_name='O',
                    password_hash=generate_password_hash('pw'), is_verified=True)
        db.session.add(p)
        db.session.flush()
        db.session.add(Membership(user_id=p.id, organization_id=other.id, role='admin'))
        db.session.commit()
        grant_plan(other, 2)
        c = self.app.test_client()
        with c.session_transaction() as sess:
            sess['user_id'] = str(p.id)
            sess['organization_id'] = str(other.id)
        self.assertEqual(c.get(f'/samples/{s.id}').status_code, 404)
        self.assertEqual(c.get(f'/samples/boxes/{self.box.id}').status_code, 404)


if __name__ == '__main__':
    unittest.main()
