"""QR labels and scanning: short codes, lookup, the /q/ resolver, label sheets,
plan gating and organisation scoping."""
import unittest
import uuid
from decimal import Decimal

from sqlalchemy.pool import StaticPool
from werkzeug.security import generate_password_hash

from app import create_app
from app.extensions import db
from app.models import (Equipment, InventoryItem, Membership, Organization, Profile, Sample, SampleBox,
                        StorageUnit, SystemSettings)
from app.services import labels as svc
from app.services import samples as sample_svc
from app.services import stock as stock_svc
from tests.plan_helpers import grant_plan


class ScanTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            'TESTING': True, 'WTF_CSRF_ENABLED': False, 'SERVER_NAME': 'lab.test',
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'SQLALCHEMY_ENGINE_OPTIONS': {'poolclass': StaticPool,
                                          'connect_args': {'check_same_thread': False}},
        })
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        from app.rbac import seed_permissions_to_db
        seed_permissions_to_db()
        self.org = self._org('Lab', 'lab')
        self.admin = self._member('a@example.com', 'admin', self.org)
        self.item = InventoryItem(organization_id=self.org.id, name='Ethanol absolute', quantity=Decimal('3'),
                                  catalog_number='E7023', barcode='4006381333931')
        self.unit = StorageUnit(organization_id=self.org.id, name='Freezer A', kind='freezer_80')
        db.session.add_all([self.item, self.unit])
        db.session.flush()
        self.box = SampleBox(organization_id=self.org.id, unit_id=self.unit.id, name='Box 1', rows=2, cols=2)
        db.session.add(self.box)
        db.session.flush()
        self.sample = Sample(organization_id=self.org.id, name='gDNA-7', sample_type='dna', status='stored')
        db.session.add(self.sample)
        sample_svc.place(self.sample, self.box, 1, 2)
        self.eq = Equipment(organization_id=self.org.id, name='Centrifuge', serial_num='CF-991')
        db.session.add(self.eq)
        db.session.commit()
        grant_plan(self.org, 3)

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def _org(self, name, slug):
        org = Organization(name=name, slug=slug)
        db.session.add(org)
        db.session.flush()
        db.session.add(SystemSettings(organization_id=org.id, organization_slug=slug))
        return org

    def _member(self, email, role, org):
        p = Profile(id=uuid.uuid4(), email=email, full_name=role.title(),
                    password_hash=generate_password_hash('pw'), is_verified=True)
        db.session.add(p)
        db.session.flush()
        db.session.add(Membership(user_id=p.id, organization_id=org.id, role=role))
        return p

    def _client(self, who=None, org=None):
        c = self.app.test_client()
        with c.session_transaction() as s:
            s['user_id'] = str((who or self.admin).id)
            s['organization_id'] = str((org or self.org).id)
        return c

    # ── codes ────────────────────────────────────────────────────────────────
    def test_codes_round_trip(self):
        code = svc.code_for(self.sample)
        self.assertEqual(code, 's' + self.sample.id.hex)
        self.assertEqual(svc.parse_code(code), ('s', self.sample.id))
        self.assertEqual(svc.parse_code(f'https://anywhere.example/q/{code.upper()}'), ('s', self.sample.id))
        self.assertEqual(svc.parse_code(f'/q/{code}'), ('s', self.sample.id))
        for bad in ('', 'x' + self.sample.id.hex, 's1234', f'https://x.test/inventory/{code}', 'hello'):
            self.assertIsNone(svc.parse_code(bad), bad)
        with self.app.test_request_context():
            self.assertEqual(svc.link_for(self.item), f'https://lab.test/q/i{self.item.id.hex}')

    def test_q_link_opens_the_record(self):
        c = self._client()
        for obj, path in ((self.item, f'/inventory/view/{self.item.id}'), (self.sample, f'/samples/{self.sample.id}'),
                          (self.box, f'/samples/boxes/{self.box.id}'), (self.eq, f'/equipment/view/{self.eq.id}')):
            r = c.get(f'/q/{svc.code_for(obj)}')
            self.assertEqual(r.status_code, 302)
            self.assertTrue(r.headers['Location'].endswith(path), (r.headers['Location'], path))

    def test_q_link_works_without_the_scanning_feature(self):
        grant_plan(self.org, 0)
        r = self._client().get(f'/q/{svc.code_for(self.item)}')
        self.assertTrue(r.headers['Location'].endswith(f'/inventory/view/{self.item.id}'))

    def test_q_link_needs_sign_in_and_stays_in_the_org(self):
        r = self.app.test_client().get(f'/q/{svc.code_for(self.item)}')
        self.assertIn('/login', r.headers['Location'])
        other = self._org('Other', 'other')
        stranger = self._member('o@example.com', 'admin', other)
        db.session.commit()
        grant_plan(other, 3)
        c = self._client(stranger, other)
        r = c.get(f'/q/{svc.code_for(self.item)}')
        self.assertNotIn(str(self.item.id), r.headers['Location'])
        data = c.get('/scan/lookup', query_string={'code': svc.code_for(self.item)}).get_json()
        self.assertEqual(data['matches'], [])
        self.assertEqual(c.get('/scan/lookup', query_string={'code': 'E7023'}).get_json()['matches'], [])

    # ── lookup ───────────────────────────────────────────────────────────────
    def _look(self, code, c=None):
        return (c or self._client()).get('/scan/lookup', query_string={'code': code}).get_json()

    def test_lookup_label_code_with_actions(self):
        d = self._look(f'https://lab.test/q/{svc.code_for(self.item)}')
        self.assertTrue(d['exact'])
        m = d['matches'][0]
        self.assertEqual((m['kind'], m['title']), ('Item', 'Ethanol absolute'))
        self.assertIn('3 in stock', m['sub'])
        self.assertEqual([a['label'] for a in m['actions']], ['Use stock', 'Receive'])
        self.assertIn('type=out', m['actions'][0]['url'])

    def test_lookup_supplier_barcode_catalog_serial_sample(self):
        self.assertEqual(self._look('4006381333931')['matches'][0]['title'], 'Ethanol absolute')
        self.assertEqual(self._look(' e7023 ')['matches'][0]['title'], 'Ethanol absolute')
        self.assertEqual(self._look('cf-991')['matches'][0]['kind'], 'Equipment')
        d = self._look('GDNA-7')
        self.assertEqual(d['matches'][0]['kind'], 'Sample')
        self.assertIn('Freezer A › Box 1 · A2', d['matches'][0]['sub'])
        self.assertEqual(self._look(str(self.item.id))['matches'][0]['title'], 'Ethanol absolute')   # old labels

    def test_lookup_lot_number(self):
        self.item.track_lots = True
        db.session.commit()
        lot = stock_svc.open_lot(self.item, 'LOT-42')
        stock_svc.record_movement(self.item, 'in', 5, reason='received', lot=lot)
        db.session.commit()
        m = self._look('lot-42')['matches'][0]
        self.assertEqual(m['kind'], 'Lot')
        self.assertEqual(m['actions'][0]['label'], 'Use from this lot')
        self.assertIn(f'lot={lot.id}', m['actions'][0]['url'])

    def test_lookup_partial_name_is_not_exact(self):
        d = self._look('ethan')
        self.assertFalse(d['exact'])
        self.assertEqual(d['matches'][0]['title'], 'Ethanol absolute')
        self.assertEqual(self._look('zzz-nothing'), {'matches': [], 'exact': False})

    def test_lookup_links(self):
        self.assertEqual(self._look(f'http://lab.test/inventory/view/{self.item.id}'),
                         {'redirect': f'/inventory/view/{self.item.id}'})
        d = self._look('https://evil.example/phish')
        self.assertTrue(d.get('foreign'))
        self.assertNotIn('redirect', d)

    def test_lookup_hides_kinds_the_plan_lacks(self):
        grant_plan(self.org, 1)    # Basic: scanning yes, samples and equipment no
        self.assertEqual(self._look('GDNA-7')['matches'], [])
        self.assertEqual(self._look(svc.code_for(self.sample))['matches'], [])
        self.assertEqual(self._look('CF-991')['matches'], [])
        self.assertEqual(len(self._look('E7023')['matches']), 1)

    # ── pages ────────────────────────────────────────────────────────────────
    def test_scan_page_and_camera_permission(self):
        c = self._client()
        r = c.get('/scan')
        self.assertEqual(r.status_code, 200)
        self.assertIn('camera=(self)', r.headers['Permissions-Policy'])
        self.assertIn('@zxing/library@0.21.3', r.get_data(as_text=True))
        self.assertIn('camera=()', c.get('/inventory/').headers['Permissions-Policy'])

    def test_scanning_needs_basic_plan(self):
        grant_plan(self.org, 0)
        c = self._client()
        for url in ('/scan', f'/labels?item={self.item.id}'):
            r = c.get(url)
            self.assertEqual(r.status_code, 302, url)
            self.assertIn('/pricing', r.headers['Location'])
        self.assertEqual(c.get('/scan/lookup?code=x', headers={'Accept': 'application/json'}).status_code, 402)

    def test_label_sheet(self):
        c = self._client()
        r = c.get(f'/labels?box={self.box.id}&contents=1&item={self.item.id}')
        html = r.get_data(as_text=True)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(html.count('class="lbl"'), 3)         # box, its sample, the item
        self.assertIn('gDNA-7', html)
        self.assertIn('Box 1 · A2', html)
        self.assertIn('data:image/svg+xml;base64,', html)
        self.assertIn(f'https://lab.test/q/s{self.sample.id.hex}', html)

    def test_label_sheet_post_and_unknown_ids(self):
        c = self._client()
        other = InventoryItem(organization_id=self.org.id, name='Acetone', quantity=1)
        db.session.add(other)
        db.session.commit()
        r = c.post('/labels', data={'item': [str(other.id), str(self.item.id), 'junk', str(uuid.uuid4())]})
        html = r.get_data(as_text=True)
        self.assertEqual(html.count('class="lbl"'), 2)
        self.assertLess(html.index('Acetone'), html.index('Ethanol absolute'))
        self.assertIn('Nothing to print yet', c.get('/labels').get_data(as_text=True))

    def test_item_qr_uses_short_link(self):
        r = self._client().get(f'/inventory/qr/{self.item.id}.svg')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers['X-QR-Data'], f'https://lab.test/q/i{self.item.id.hex}')

    def test_entry_points_render(self):
        c = self._client()
        for url in (f'/inventory/view/{self.item.id}', '/inventory/', f'/samples/boxes/{self.box.id}',
                    f'/samples/{self.sample.id}', f'/samples/units/{self.unit.id}', f'/equipment/view/{self.eq.id}'):
            r = c.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertIn('/labels', r.get_data(as_text=True), url)
        self.assertIn('href="/scan"', c.get('/inventory/').get_data(as_text=True))


if __name__ == '__main__':
    unittest.main()
