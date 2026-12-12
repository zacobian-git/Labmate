"""Tests for LABCORE XML Sitemap, Robots.txt, and HTML Site Map page."""
import os
import unittest
import xml.etree.ElementTree as ET
from sqlalchemy.pool import StaticPool

os.environ['DATABASE_URL'] = 'sqlite:///:memory:'
os.environ['AUTO_INIT_DB'] = 'false'
os.environ['SECRET_KEY'] = 'test-secret-key'

from app import create_app
from app.extensions import db
from app.models import Profile


class TestSitemapEndpoints(unittest.TestCase):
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
            'RATELIMIT_ENABLED': False,
        })

    def setUp(self):
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        self.client = self.app.test_client()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def test_sitemap_xml_validity(self):
        """Test /sitemap.xml returns valid XML with proper xmlns, urls, priority, and changefreq."""
        response = self.client.get('/sitemap.xml')
        self.assertEqual(response.status_code, 200)
        self.assertIn('application/xml', response.content_type)

        xml_data = response.data.decode('utf-8')
        root = ET.fromstring(xml_data)

        # Standard sitemap namespace
        ns = {'sm': 'http://www.sitemaps.org/schemas/sitemap/0.9'}
        self.assertTrue(root.tag.endswith('urlset'))

        urls = root.findall('sm:url', ns)
        self.assertGreater(len(urls), 5)

        locs = [u.find('sm:loc', ns).text for u in urls if u.find('sm:loc', ns) is not None]
        self.assertTrue(any(loc.endswith('/') for loc in locs))
        self.assertTrue(any('/billing/pricing' in loc for loc in locs))
        self.assertTrue(any('/sitemap' in loc for loc in locs))
        self.assertTrue(any('/login' in loc for loc in locs))
        self.assertTrue(any('/register' in loc for loc in locs))

        # Check priority and changefreq exist on first item
        first_url = urls[0]
        self.assertIsNotNone(first_url.find('sm:priority', ns))
        self.assertIsNotNone(first_url.find('sm:changefreq', ns))
        self.assertIsNotNone(first_url.find('sm:lastmod', ns))

    def test_robots_txt_content(self):
        """Test /robots.txt serves correct directives and sitemap declaration."""
        response = self.client.get('/robots.txt')
        self.assertEqual(response.status_code, 200)
        self.assertIn('text/plain', response.content_type)

        content = response.data.decode('utf-8')
        self.assertIn('User-agent: *', content)
        self.assertIn('Allow: /', content)
        self.assertIn('Allow: /sitemap', content)
        self.assertIn('Disallow: /admin/', content)
        self.assertIn('Disallow: /superadmin/', content)
        self.assertIn('Sitemap:', content)
        self.assertIn('/sitemap.xml', content)

    def test_sitemap_html_page_rendering(self):
        """Test /sitemap renders the full interactive HTML site map."""
        response = self.client.get('/sitemap')
        self.assertEqual(response.status_code, 200)
        self.assertIn('text/html', response.content_type)

        html = response.data.decode('utf-8')
        self.assertIn('LABCORE Site Map', html)
        self.assertIn('id="sitemapSearch"', html)
        self.assertIn('Public &amp; Discovery', html)
        self.assertIn('Inventory &amp; Reagents', html)
        self.assertIn('Procurement &amp; Purchasing', html)
        self.assertIn('Item Requisitions', html)
        self.assertIn('Equipment &amp; Instruments', html)
        self.assertIn('Projects &amp; Tasks', html)
        self.assertIn('Admin &amp; RBAC Console', html)
        self.assertIn('Billing &amp; Subscription', html)
        self.assertIn('Platform Superadmin', html)
        self.assertIn('sitemap.xml', html)
        self.assertIn('robots.txt', html)

    def test_landing_page_includes_sitemap_links(self):
        """Test landing page footer contains the site map link."""
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        html = response.data.decode('utf-8')
        self.assertIn('/sitemap', html)
        self.assertIn('Site Map', html)
        # The landing page no longer shows user / organisation counts.
        self.assertNotIn('liveUsersCount', html)
        self.assertNotIn('Registered Users', html)
        self.assertNotIn('Organizations on LABCORE', html)
        self.assertNotIn('Trusted by 3+', html)

    def test_public_stats_report_database_counts_only(self):
        response = self.client.get('/api/stats/public')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {'users': 0, 'orgs': 0, 'items': 0})

        db.session.add(Profile(email='real-user@example.com'))
        db.session.commit()

        response = self.client.get('/api/stats/public')
        self.assertEqual(response.get_json(), {'users': 1, 'orgs': 0, 'items': 0})


if __name__ == '__main__':
    unittest.main()
