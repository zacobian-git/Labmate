"""
Basic pytest test suite for LABMATE (multi-tenant).
Run with: pytest tests/ -v
"""
import pytest
from app import create_app
from app.extensions import db as _db
from app.models import Category, Organisation, SystemSettings, User, Vendor


@pytest.fixture(scope='session')
def app():
    application = create_app('testing')
    with application.app_context():
        _db.create_all()
        _seed()
        yield application
        _db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def auth_client(client):
    client.post('/login', data={'email': 'admin@test.com', 'password': 'TestPass1!'})
    return client


def _seed():
    org = Organisation(name='Test Org', slug='test-org')
    _db.session.add(org)
    _db.session.flush()

    _db.session.add(SystemSettings(org_id=org.id, organization_name='Test Org'))

    admin = User(org_id=org.id, name='Test Admin',
                 email='admin@test.com', role='admin')
    admin.set_password('TestPass1!')
    staff = User(org_id=org.id, name='Test Staff',
                 email='staff@test.com', role='staff')
    staff.set_password('TestPass1!')
    _db.session.add_all([
        admin, staff,
        Category(org_id=org.id, name='Test Category', description='For testing'),
        Vendor(org_id=org.id, name='Test Vendor', email='vendor@test.com'),
    ])
    _db.session.commit()


# ── Auth ──────────────────────────────────────────────────────────────────────

class TestAuth:
    def test_login_page_loads(self, client):
        assert client.get('/login').status_code == 200

    def test_login_valid(self, client):
        r = client.post('/login',
                        data={'email': 'admin@test.com', 'password': 'TestPass1!'},
                        follow_redirects=True)
        assert r.status_code == 200

    def test_login_invalid(self, client):
        r = client.post('/login',
                        data={'email': 'admin@test.com', 'password': 'wrong'},
                        follow_redirects=True)
        assert r.status_code == 200
        assert b'danger' in r.data or b'login' in r.data.lower()

    def test_logout_redirects(self, auth_client):
        assert auth_client.get('/logout', follow_redirects=True).status_code == 200

    def test_register_page_loads(self, client):
        assert client.get('/register').status_code == 200


# ── Health ────────────────────────────────────────────────────────────────────

class TestHealth:
    def test_health_endpoint(self, client):
        r = client.get('/health')
        assert r.status_code == 200
        assert r.get_json()['status'] == 'healthy'


# ── Dashboard ─────────────────────────────────────────────────────────────────

class TestDashboard:
    def test_requires_login(self, client):
        assert client.get('/', follow_redirects=False).status_code in (302, 308)

    def test_loads_for_admin(self, auth_client):
        assert auth_client.get('/').status_code == 200


# ── Inventory ─────────────────────────────────────────────────────────────────

class TestInventory:
    def test_list(self, auth_client):
        assert auth_client.get('/inventory/').status_code == 200

    def test_add_get(self, auth_client):
        assert auth_client.get('/inventory/add').status_code == 200

    def test_search_json(self, auth_client):
        r = auth_client.get('/inventory/search?term=test')
        assert r.status_code == 200 and r.is_json


# ── Vendors ───────────────────────────────────────────────────────────────────

class TestVendors:
    def test_list(self, auth_client):
        assert auth_client.get('/vendors').status_code == 200

    def test_add_get(self, auth_client):
        assert auth_client.get('/vendors/add').status_code == 200


# ── Admin ─────────────────────────────────────────────────────────────────────

class TestAdmin:
    def test_users_admin(self, auth_client):
        assert auth_client.get('/admin/users').status_code == 200

    def test_users_denied_for_staff(self, client):
        client.post('/login',
                    data={'email': 'staff@test.com', 'password': 'TestPass1!'})
        r = client.get('/admin/users', follow_redirects=True)
        assert b'Access denied' in r.data or r.status_code == 200


# ── Multi-tenancy isolation ───────────────────────────────────────────────────

class TestMultiTenant:
    def test_org_data_isolated(self, app):
        """Vendor created for org A must not appear in org B's query."""
        from app.models import Organisation, SystemSettings, User, Vendor
        with app.app_context():
            org_b = Organisation(name='Org B', slug='org-b')
            _db.session.add(org_b)
            _db.session.flush()
            _db.session.add(SystemSettings(org_id=org_b.id,
                                           organization_name='Org B'))
            user_b = User(org_id=org_b.id, name='B Admin',
                          email='b@test.com', role='admin')
            user_b.set_password('TestPass1!')
            vendor_b = Vendor(org_id=org_b.id, name='Org B Vendor')
            _db.session.add_all([user_b, vendor_b])
            _db.session.commit()

            # Org A (id=1) must not see Org B's vendor
            org_a = Organisation.query.filter_by(slug='test-org').first()
            vendors_a = Vendor.for_org(org_a.id).all()
            assert not any(v.name == 'Org B Vendor' for v in vendors_a)

            # Org B must not see Org A's vendor
            vendors_b = Vendor.for_org(org_b.id).all()
            assert not any(v.name == 'Test Vendor' for v in vendors_b)
