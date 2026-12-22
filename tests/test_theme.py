"""
The shared look (office_theme.py): every main page gets the same stylesheet and top bar.

    python -m unittest tests.test_theme -v
"""
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix='theme_test_')
os.environ.update(SECRET_KEY='test-secret-key-0123456789abcdef-theme', DATA_DIR=TMP, PUMPS_AUTO_SCAN='false',
                  SESSION_COOKIE_SECURE='false')
os.environ.pop('ANTHROPIC_API_KEY', None)

import app as A  # noqa: E402
import office_theme  # noqa: E402

OFFICE = ['/office_dashboard', '/manage_jobs', '/office_admin', '/manage_office_admins', '/manage_techs',
          '/manage_service_techs', '/manage_install_techs', '/activity_log', '/job_costing', '/install_scheduling',
          '/community_billing_office', '/manage_communities', '/installation', '/installation/vendor-invoices',
          '/installation/all-change-orders', '/installation/schedule', '/installation/crews',
          '/installation/rate-card', '/snowbirds', '/pumps', '/pumps/improvements']


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


class ThemeTest(unittest.TestCase):
    def client(self, role, tech_type=None):
        conn = sqlite3.connect(A.DB_PATH)
        conn.execute("INSERT OR REPLACE INTO users (username, password, role, full_name, tech_type, created_date) "
                     "VALUES (?,?,?,?,?,'2026-01-01 08:00:00')", (role, 'x', role, 'A <b>Name', tech_type))
        conn.commit()
        conn.close()
        c = A.app.test_client()
        with c.session_transaction() as s:
            s.update(username=role, role=role, full_name='A <b>Name', tech_type=tech_type)
        return c

    def check(self, client, url):
        r = client.get(url)
        page = r.get_data(as_text=True)
        self.assertEqual(r.status_code, 200, url)
        self.assertEqual(page.count('/ui/theme.css'), 1, url)
        self.assertEqual(page.count('<header class="sx-top'), 1, url)
        self.assertIn('class="sx-back"', page, url)
        self.assertNotIn('{% call', page, url)
        self.assertNotIn('A <b>Name', page, url)

    def test_office_pages_share_the_top_bar(self):
        c = self.client('office')
        for url in OFFICE:
            self.check(c, url)

    def test_tech_pages_share_the_top_bar(self):
        c = self.client('technician', 'service')
        for url in ('/tech_dashboard', '/community_billing_tech'):
            self.check(c, url)

    def test_theme_files(self):
        c = A.app.test_client()
        for name in ('theme.css', 'inter.woff2', 'logo.png'):
            r = c.get('/ui/' + name)
            self.assertEqual(r.status_code, 200)
            r.close()
        self.assertEqual(c.get('/ui/inter-LICENSE.txt').status_code, 404)

    def test_titles_are_escaped(self):
        with A.app.test_request_context():
            self.assertIn('&lt;script&gt;', A.install_bar('<script>', 'job'))

    def test_every_app_picture_loads(self):
        c = A.app.test_client()
        for name in office_theme.APP_ICONS:
            r = c.get(f'/ui/apps/{name}.svg')
            self.assertEqual((r.status_code, r.mimetype), (200, 'image/svg+xml'), name)
        self.assertEqual(c.get('/ui/apps/../theme.py').status_code, 404)


if __name__ == '__main__':
    unittest.main()
