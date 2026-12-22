"""
Manage Techs: account details on the cards, welcome / reset-login flow, setup-link emails.

    python -m unittest tests.test_tech_accounts -v
"""
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix='tech_accounts_test_')
os.environ.update(SECRET_KEY='test-secret-key-0123456789abcdef-techacct', DATA_DIR=TMP, PUMPS_AUTO_SCAN='false',
                  SESSION_COOKIE_SECURE='false')
os.environ.pop('ANTHROPIC_API_KEY', None)
os.environ.pop('JOBBER_API_TOKEN', None)

import app as A  # noqa: E402
from werkzeug.security import check_password_hash  # noqa: E402

A.app.config['TESTING'] = True
A.app.config['WTF_CSRF_ENABLED'] = False

APP_URL = 'https://web-production-01609.up.railway.app'


class TechAccountsTest(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TMP, ignore_errors=True)

    def setUp(self):
        self.c = A.app.test_client()
        conn = sqlite3.connect(A.DB_PATH)
        conn.execute("DELETE FROM users")
        conn.execute("DELETE FROM password_reset_tokens")
        conn.executemany(
            "INSERT INTO users (id, username, password, role, full_name, email, created_date, last_login, tech_type) "
            "VALUES (?, ?, 'x', ?, ?, ?, '2026-01-02', ?, ?)",
            [(1, 'jsmith', 'technician', 'John Smith', 'john@example.com', '2026-12-10 15:04:00', 'service'),
             (2, 'mdoe', 'technician', 'Mary Doe', None, None, 'install'),
             (3, 'office1', 'office', 'Office One', None, None, None)])
        conn.commit()
        conn.close()
        with self.c.session_transaction() as s:
            s['username'], s['role'], s['full_name'] = 'office1', 'office', 'Office One'

    def query(self, sql, *args):
        conn = sqlite3.connect(A.DB_PATH)
        try:
            return conn.execute(sql, args).fetchall()
        finally:
            conn.close()

    # ---- cards -------------------------------------------------------------
    def test_pages_show_username_email_role_and_last_login(self):
        for url in ('/manage_techs', '/manage_service_techs', '/manage_install_techs'):
            html = self.c.get(url).get_data(as_text=True)
            self.assertIn('id="tech-search"', html, url)
            self.assertIn('id="acct-modal"', html, url)
            self.assertIn(APP_URL, html, url)
            self.assertNotIn('function resetTechPassword(id, name)', html, url)
        html = self.c.get('/manage_techs').get_data(as_text=True)
        self.assertIn('<code class="acct-code">jsmith</code>', html)
        self.assertIn('john@example.com', html)
        self.assertIn('Technician · Service', html)
        self.assertIn('Dec 10, 2026 at 3:04 PM', html)
        self.assertIn('Never logged in', html)            # mdoe
        self.assertIn('data-search="john smith jsmith"', html)
        self.assertIn('Email setup link', html)           # jsmith has an email
        install = self.c.get('/manage_install_techs').get_data(as_text=True)
        self.assertIn('Technician · Install', install)
        self.assertNotIn('Email setup link', install)     # mdoe has none

    def test_typed_names_never_become_page_code(self):
        nasty = '</script><img src=x onerror="alert(1)">'
        conn = sqlite3.connect(A.DB_PATH)
        conn.execute("UPDATE users SET full_name=? WHERE id IN (1, 3)", (nasty,))
        conn.execute("DELETE FROM po_requests")
        conn.execute("INSERT INTO po_requests (tech_username, tech_name, po_type, job_name, status) "
                     "VALUES ('jsmith', 'J', 'service', ?, 'approved')", (nasty,))
        conn.commit()
        conn.close()
        for url in ('/manage_techs', '/manage_office_admins'):
            html = self.c.get(url).get_data(as_text=True)
            self.assertNotIn('<img src=x', html, url)
            self.assertIn('&lt;img src=x', html, url)

    def test_tabs_and_office_page_list_the_right_people(self):
        self.assertIn('/manage_techs', self.c.get('/office_admin').get_data(as_text=True))
        service = self.c.get('/manage_service_techs').get_data(as_text=True)
        self.assertIn('data-search="john smith jsmith"', service)
        self.assertNotIn('mdoe', service)
        office = self.c.get('/manage_office_admins').get_data(as_text=True)
        self.assertIn('data-search="office one office1"', office)
        self.assertNotIn('jsmith', office)
        with self.c.session_transaction() as s:
            s['username'], s['role'] = 'jsmith', 'technician'
        for url in ('/office_admin', '/manage_techs', '/manage_service_techs', '/manage_install_techs', '/manage_office_admins'):
            self.assertEqual(self.c.get(url).status_code, 302, url)

    def test_login_when(self):
        self.assertEqual(A.login_when(None), 'Never logged in')
        self.assertEqual(A.login_when('2026-03-05 09:07:00'), 'Mar 05, 2026 at 9:07 AM')

    # ---- create / reset ----------------------------------------------------
    def test_add_tech_hashes_and_returns_details(self):
        j = self.c.post('/add_tech', json={'full_name': 'New Tech', 'username': 'NewTech', 'password': 'Blue-Pump-123',
                                           'email': 'new@example.com', 'tech_type': 'service'}).get_json()
        self.assertTrue(j['success'], j)
        self.assertEqual((j['username'], j['full_name'], j['email']), ('newtech', 'New Tech', 'new@example.com'))
        stored = self.query("SELECT password FROM users WHERE id=?", j['tech_id'])[0][0]
        self.assertNotEqual(stored, 'Blue-Pump-123')
        self.assertTrue(check_password_hash(stored, 'Blue-Pump-123'))
        short = self.c.post('/add_tech', json={'full_name': 'S', 'username': 's', 'password': '123',
                                               'tech_type': 'service'}).get_json()
        self.assertFalse(short['success'])

    def test_reset_hashes_and_returns_details(self):
        j = self.c.post('/reset_tech_password', json={'tech_id': 1, 'password': 'Lake-Star-456'}).get_json()
        self.assertTrue(j['success'], j)
        self.assertEqual((j['username'], j['email']), ('jsmith', 'john@example.com'))
        stored = self.query("SELECT password FROM users WHERE id=1")[0][0]
        self.assertTrue(stored.startswith(('scrypt:', 'pbkdf2:')))
        self.assertTrue(check_password_hash(stored, 'Lake-Star-456'))

    # ---- setup link --------------------------------------------------------
    def test_setup_link_lasts_24_hours_and_sets_password(self):
        sent = []
        with mock.patch.object(A, 'send_app_email', lambda to, subj, body: sent.append((to, subj, body)) or (True, '')):
            j = self.c.post('/send_tech_setup_link', json={'tech_id': 1}).get_json()
        self.assertTrue(j['success'], j)
        self.assertEqual(sent[0][0], 'john@example.com')
        token, created, expires, used = self.query(
            "SELECT token, created_at, expires_at, used FROM password_reset_tokens WHERE user_id=1")[0]
        hours = (datetime.strptime(expires, '%Y-%m-%d %H:%M:%S') - datetime.strptime(created, '%Y-%m-%d %H:%M:%S'))
        self.assertEqual(hours.total_seconds(), 24 * 3600)
        self.assertIn(f'{APP_URL}/reset_password/{token}', sent[0][2])
        self.assertIn('jsmith', sent[0][2])

        anon = A.app.test_client()
        self.assertEqual(anon.get(f'/reset_password/{token}').status_code, 200)
        r = anon.post(f'/reset_password/{token}', data={'password': 'MyOwnPass1', 'confirm_password': 'MyOwnPass1'})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(check_password_hash(self.query("SELECT password FROM users WHERE id=1")[0][0], 'MyOwnPass1'))
        self.assertEqual(self.query("SELECT used FROM password_reset_tokens WHERE token=?", token)[0][0], 1)

    def test_new_setup_link_retires_the_old_one(self):
        with mock.patch.object(A, 'send_app_email', return_value=(True, '')):
            self.c.post('/send_tech_setup_link', json={'tech_id': 1})
            self.c.post('/send_tech_setup_link', json={'tech_id': 1})
        self.assertEqual(sorted(r[0] for r in self.query("SELECT used FROM password_reset_tokens")), [0, 1])

    def test_setup_link_needs_email_office_and_working_mail(self):
        self.assertFalse(self.c.post('/send_tech_setup_link', json={'tech_id': 2}).get_json()['success'])
        with mock.patch.object(A, 'send_app_email', return_value=(False, 'Email is not set up')):
            j = self.c.post('/send_tech_setup_link', json={'tech_id': 1}).get_json()
        self.assertEqual(j, {'success': False, 'error': 'Email is not set up'})
        with self.c.session_transaction() as s:
            s['username'], s['role'] = 'jsmith', 'technician'
        self.assertEqual(self.c.post('/send_tech_setup_link', json={'tech_id': 1}).status_code, 401)


if __name__ == '__main__':
    unittest.main()
