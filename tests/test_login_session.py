"""
Sign-in tolerates username autofill quirks, failed attempts are recorded in
the activity log, and a signed-in user opening / lands on the dashboard.

    python -m unittest tests.test_login_session -v
"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix='login_session_test_')
os.environ.update(SECRET_KEY='test-secret-key-0123456789abcdef-login', DATA_DIR=TMP,
                  PUMPS_AUTO_SCAN='false', SESSION_COOKIE_SECURE='false')
os.environ.pop('ANTHROPIC_API_KEY', None)
os.environ.pop('JOBBER_API_TOKEN', None)

import app as A  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

A.app.config['TESTING'] = True
A.app.config['WTF_CSRF_ENABLED'] = False
A.app.config['RATELIMIT_ENABLED'] = False

PASSWORD = 'correct-horse'
WRONG = 'correct-horse-NO'


class LoginSessionTest(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TMP, ignore_errors=True)

    def setUp(self):
        self.c = A.app.test_client()
        self.password_hash = generate_password_hash(PASSWORD)
        conn = sqlite3.connect(A.DB_PATH)
        conn.execute("DELETE FROM users")
        conn.execute("DELETE FROM activity_log")
        conn.execute(
            "INSERT INTO users (id, username, password, role, email, full_name, tech_type) "
            "VALUES (1, 'fredymatias', ?, 'technician', 'fredy@example.com', 'Fredy Matias', 'service')",
            (self.password_hash,))
        conn.commit()
        conn.close()

    def query(self, sql, *args):
        conn = sqlite3.connect(A.DB_PATH)
        try:
            return conn.execute(sql, args).fetchall()
        finally:
            conn.close()

    def stored_password(self):
        return self.query("SELECT password FROM users WHERE username='fredymatias'")[0][0]

    def test_username_whitespace_and_case_still_signs_in(self):
        before = self.stored_password()
        for typed in (' FredyMatias ', 'fredymatias\n', 'fredy\u200bmatias', 'FredyMatias\u00a0'):
            client = A.app.test_client()
            r = client.post('/login', data={'username': typed, 'password': PASSWORD})
            self.assertEqual(r.status_code, 302, typed)
            self.assertTrue(r.headers['Location'].endswith('/dashboard'), typed)
            with client.session_transaction() as s:
                self.assertEqual(s['username'], 'fredymatias', typed)
                self.assertEqual(s['role'], 'technician', typed)
        self.assertEqual(self.stored_password(), before)
        actions = [row[0] for row in self.query(
            "SELECT action FROM activity_log ORDER BY id")]
        self.assertEqual(actions, ['LOGIN', 'LOGIN', 'LOGIN', 'LOGIN'])

    def test_failed_login_is_in_the_activity_log_without_the_password(self):
        r = self.c.post('/login', data={'username': 'FredyMatias ', 'password': WRONG},
                        headers={'User-Agent': 'iPhone-test', 'X-Forwarded-For': '203.0.113.8, 10.0.0.1'})
        self.assertEqual(r.status_code, 200)
        self.assertIn(b'Invalid credentials', r.data)
        self.assertEqual(self.stored_password(), self.password_hash)

        rows = self.query(
            "SELECT username, user_email, action, details, timestamp FROM activity_log")
        self.assertEqual(len(rows), 1)
        username, email, action, details, timestamp = rows[0]
        self.assertEqual(username, 'fredymatias')
        self.assertEqual(email, 'fredy@example.com')
        self.assertEqual(action, 'LOGIN_FAILED')
        self.assertIn('Wrong password', details)
        self.assertIn('ip=203.0.113.8', details)
        self.assertIn('ua=iPhone-test', details)
        self.assertIn("submitted='FredyMatias '", details)
        self.assertNotIn(PASSWORD, details)
        self.assertNotIn(WRONG, details)
        self.assertNotIn(self.password_hash, details)
        datetime.strptime(timestamp, '%Y-%m-%d %H:%M:%S')

        r = self.c.post('/login', data={'username': 'nobody ', 'password': WRONG},
                        headers={'User-Agent': 'Mac-test'})
        self.assertIn(b'Invalid credentials', r.data)
        unknown = self.query(
            "SELECT username, action, details FROM activity_log WHERE username='nobody'")
        self.assertEqual(unknown[0][1], 'LOGIN_FAILED')
        self.assertIn('Unknown username', unknown[0][2])
        self.assertIn('ua=Mac-test', unknown[0][2])
        self.assertIn("submitted='nobody '", unknown[0][2])
        self.assertNotIn(WRONG, unknown[0][2])
        self.assertEqual(self.stored_password(), self.password_hash)

    def test_signed_in_home_opens_the_dashboard(self):
        manifest_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                     'office_assets', 'manifest.webmanifest')
        with open(manifest_path, encoding='utf-8') as f:
            self.assertEqual(json.load(f)['start_url'], '/')

        anon = A.app.test_client()
        r = anon.get('/')
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers['Location'].endswith('/login'))

        r = self.c.post('/login', data={'username': 'fredymatias', 'password': PASSWORD})
        cookies = [c for c in r.headers.getlist('Set-Cookie') if c.startswith('session=')]
        self.assertTrue(cookies)
        self.assertIn('Expires=', cookies[0])
        self.assertEqual(A.app.permanent_session_lifetime, timedelta(hours=24))

        r = self.c.get('/')
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers['Location'].endswith('/dashboard'))
        r = self.c.get('/', follow_redirects=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn(b'Fredy Matias', r.data)
        self.assertNotIn(b'Sign in to your account', r.data)

        r = self.c.get('/login')
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers['Location'].endswith('/dashboard'))
        with self.c.session_transaction() as s:
            self.assertEqual(s['username'], 'fredymatias')
            self.assertEqual(s['role'], 'technician')


if __name__ == '__main__':
    unittest.main()
