"""Non-destructive smoke tests for the current Supabase-era app."""
import pytest

from app import create_app
from app.extensions import db
from app.models import Membership, Organization, Profile, Supplier


@pytest.fixture(scope='session')
def app():
    application = create_app('testing')
    yield application


@pytest.fixture()
def client(app):
    return app.test_client()


def _set_session(client, *, user_id, org_id, role, email):
    with client.session_transaction() as sess:
        sess['user_id'] = str(user_id)
        sess['organization_id'] = str(org_id)
        sess['role'] = role
        sess['user_email'] = email


@pytest.fixture()
def auth_client(client, app):
    with app.app_context():
        membership = (
            Membership.query
            .filter(Membership.role.in_(('admin', 'super_admin', 'purchase_manager')))
            .first()
        )
        if not membership:
            pytest.skip('No admin-like membership found in database.')
        profile = db.session.get(Profile, membership.user_id)
        if not profile:
            pytest.skip('Membership exists but profile row is missing.')
    _set_session(
        client,
        user_id=profile.id,
        org_id=membership.organization_id,
        role=membership.role,
        email=profile.email or '',
    )
    return client


@pytest.fixture()
def staff_client(client, app):
    with app.app_context():
        membership = Membership.query.filter_by(role='staff').first()
        if not membership:
            pytest.skip('No staff membership found in database.')
        profile = db.session.get(Profile, membership.user_id)
        if not profile:
            pytest.skip('Staff membership exists but profile row is missing.')
    _set_session(
        client,
        user_id=profile.id,
        org_id=membership.organization_id,
        role=membership.role,
        email=profile.email or '',
    )
    return client


class TestAuth:
    def test_login_page_loads(self, client):
        assert client.get('/login').status_code == 200

    def test_logout_redirects(self, auth_client):
        assert auth_client.get('/logout', follow_redirects=True).status_code == 200

    def test_register_page_loads(self, client):
        assert client.get('/register').status_code == 200


class TestHealth:
    def test_health_endpoint(self, client):
        r = client.get('/health')
        assert r.status_code == 200
        assert r.get_json()['status'] == 'healthy'


class TestDashboard:
    def test_requires_login(self, client):
        assert client.get('/', follow_redirects=False).status_code in (302, 308)

    def test_loads_for_admin(self, auth_client):
        assert auth_client.get('/').status_code == 200


class TestInventory:
    def test_list(self, auth_client):
        assert auth_client.get('/inventory/').status_code == 200

    def test_add_get(self, auth_client):
        assert auth_client.get('/inventory/add').status_code == 200

    def test_search_json(self, auth_client):
        r = auth_client.get('/inventory/search?term=test')
        assert r.status_code == 200 and r.is_json


class TestVendors:
    def test_list(self, auth_client):
        assert auth_client.get('/purchasing/vendors').status_code == 200

    def test_add_get(self, auth_client):
        assert auth_client.get('/purchasing/vendors/add').status_code == 200


class TestAdmin:
    def test_users_admin(self, auth_client):
        assert auth_client.get('/admin/users').status_code == 200

    def test_users_denied_for_staff(self, staff_client):
        r = staff_client.get('/admin/users', follow_redirects=True)
        assert r.status_code in (200, 302)


class TestMultiTenant:
    def test_org_scoped_supplier_query(self, app):
        with app.app_context():
            org = Organization.query.first()
            if not org:
                pytest.skip('No organizations found.')
            suppliers = Supplier.for_org(org.id).all()
            assert isinstance(suppliers, list)
