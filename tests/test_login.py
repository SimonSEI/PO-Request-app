"""
Sign-in: stray whitespace in the username, failed-attempt logging, and `/` for a
signed-in person (the home-screen icon opens `/`).

    python -m unittest tests.test_login -v
"""
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix='login_test_')
os.environ.update(SECRET_KEY='test-secret-key-0123456789abcdef-login', DATA_DIR=TMP,
                  PUMPS_AUTO_SCAN='false', SESSION_COOKIE_SECURE='false')
os.environ.pop('ANTHROPIC_API_KEY', None)
os.environ.pop('JOBBER_API_TOKEN', None)

import app as A  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

A.app.config['TESTING'] = True
A.app.config['WTF_CSRF_ENABLED'] = False
A.app.config['RATELIMIT_ENABLED'] = False
A.limiter.enabled = False

RIGHT = 'Right-Password-1'
WRONG = 'Wrong-Password-99'


class LoginTest(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TMP, ignore_errors=True)

    def setUp(self):
        self.pw = generate_password_hash(RIGHT)
        self.c = A.app.test_client()
        conn = sqlite3.connect(A.DB_PATH)
        conn.execute("DELETE FROM users")
        conn.execute("DELETE FROM activity_log")
        conn.execute(
            "INSERT INTO users (username, password, role, email, full_name, created_date, last_login, tech_type) "
            "VALUES ('fredymatias', ?, 'technician', 'fredy@example.com', 'Fredy Matias', "
            "'2026-01-02', '2026-01-01 00:00:00', 'service')",
            (self.pw,))
        conn.execute(
            "INSERT INTO users (username, password, role, full_name, created_date) "
            "VALUES ('office1', 'x', 'office', 'Office One', '2026-01-02')")
        conn.commit()
        conn.close()

    def logs(self):
        conn = sqlite3.connect(A.DB_PATH)
        try:
            return conn.execute(
                "SELECT username, user_email, action, details, timestamp FROM activity_log ORDER BY id"
            ).fetchall()
        finally:
            conn.close()

    def user_row(self):
        conn = sqlite3.connect(A.DB_PATH)
        try:
            return conn.execute(
                "SELECT username, password, last_login FROM users WHERE username='fredymatias'"
            ).fetchone()
        finally:
            conn.close()

    def test_whitespace_and_case_still_sign_in(self):
        for typed in (' FredyMatias ', 'fredymatias\n', 'fredymatias\u00a0', 'fredy\u200bmatias'):
            client = A.app.test_client()
            r = client.post('/login', data={'username': typed, 'password': RIGHT})
            self.assertEqual(r.status_code, 302, typed)
            self.assertTrue(r.headers['Location'].endswith('/dashboard'), typed)
            with client.session_transaction() as s:
                self.assertEqual(s['username'], 'fredymatias', typed)
                self.assertEqual(s['role'], 'technician', typed)
        # The account row is the same name and the same password hash.
        username, password, _last = self.user_row()
        self.assertEqual(username, 'fredymatias')
        self.assertEqual(password, self.pw)
        self.assertEqual([row[2] for row in self.logs()], ['LOGIN', 'LOGIN', 'LOGIN', 'LOGIN'])

    def test_internal_space_is_not_folded_into_another_name(self):
        r = self.c.post('/login', data={'username': 'fredy matias', 'password': RIGHT},
                        headers={'User-Agent': 'test', 'X-Forwarded-For': '203.0.113.4'})
        self.assertEqual(r.status_code, 200)
        self.assertIn(b'Invalid credentials', r.data)
        row = self.logs()[0]
        self.assertEqual(row[0], '"fredy matias"')
        self.assertEqual(row[2], 'LOGIN_FAILED')
        self.assertIn('unknown username', row[3])
        self.assertEqual(self.user_row()[1], self.pw)
        self.assertEqual(self.user_row()[2], '2026-01-01 00:00:00')

    def test_failed_login_is_in_the_activity_log_without_the_password(self):
        unknown = self.c.post(
            '/login',
            data={'username': 'nobody ', 'password': WRONG},
            headers={'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X)',
                     'X-Forwarded-For': '203.0.113.9, 10.0.0.2'})
        self.assertEqual(unknown.status_code, 200)
        wrong = self.c.post(
            '/login',
            data={'username': 'FredyMatias ', 'password': WRONG},
            headers={'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)',
                     'X-Forwarded-For': '203.0.113.8, 10.0.0.1'})
        self.assertEqual(wrong.status_code, 200)

        unknown_row, wrong_row = self.logs()
        self.assertEqual(unknown_row[0], '"nobody "')
        self.assertEqual(unknown_row[1], 'N/A')
        self.assertEqual(unknown_row[2], 'LOGIN_FAILED')
        self.assertIn('Failed login: unknown username. Username "nobody ".', unknown_row[3])
        self.assertIn('IP 203.0.113.9.', unknown_row[3])
        self.assertIn('User-Agent: Mozilla/5.0 (Macintosh; Intel Mac OS X)', unknown_row[3])
        datetime.strptime(unknown_row[4], '%Y-%m-%d %H:%M:%S')

        self.assertEqual(wrong_row[0], '"FredyMatias "')
        self.assertEqual(wrong_row[1], 'fredy@example.com')
        self.assertEqual(wrong_row[2], 'LOGIN_FAILED')
        self.assertIn('Failed login: wrong password. Username "FredyMatias ". '
                      'Account fredymatias.', wrong_row[3])
        self.assertIn('IP 203.0.113.8.', wrong_row[3])
        self.assertIn('iPhone', wrong_row[3])
        # The first hop of X-Forwarded-For, not the proxy behind it.
        self.assertNotIn('10.0.0.1', wrong_row[3])

        blob = ' '.join(str(part) for row in self.logs() for part in row)
        self.assertNotIn(WRONG, blob)
        self.assertNotIn(RIGHT, blob)

        # A failed attempt does not rewrite the account.
        self.assertEqual(self.user_row()[1], self.pw)
        self.assertEqual(self.user_row()[2], '2026-01-01 00:00:00')

        office = A.app.test_client()
        with office.session_transaction() as s:
            s['username'], s['role'] = 'office1', 'office'
        html = office.get('/activity_log').get_data(as_text=True)
        self.assertIn('LOGIN_FAILED', html)
        # Jinja escapes the quote marks. The space stays inside them.
        self.assertIn('&#34;nobody &#34;', html)
        self.assertIn('&#34;FredyMatias &#34;', html)
        self.assertIn('unknown username', html)
        self.assertIn('wrong password', html)
        self.assertIn('203.0.113.9', html)
        self.assertIn('203.0.113.8', html)
        self.assertIn('class="log-text"', html)
        self.assertNotIn(WRONG, html)
        self.assertNotIn(RIGHT, html)

    def test_signed_in_home_and_login_open_the_dashboard(self):
        anon = A.app.test_client()
        home = anon.get('/')
        self.assertEqual(home.status_code, 302)
        self.assertTrue(home.headers['Location'].endswith('/login'))
        self.assertEqual(anon.get('/login').status_code, 200)

        r = self.c.post('/login', data={'username': ' FredyMatias ', 'password': RIGHT})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers['Location'].endswith('/dashboard'))
        cookies = r.headers.getlist('Set-Cookie')
        session_cookie = [c for c in cookies if c.startswith('session=')]
        self.assertEqual(len(session_cookie), 1)
        self.assertIn('Expires=', session_cookie[0])
        self.assertIn('Max-Age=86400', session_cookie[0])
        self.assertIn('HttpOnly', session_cookie[0])
        self.assertIn('SameSite=Lax', session_cookie[0])
        self.assertEqual(len([c for c in cookies if c.startswith('csrf_token=')]), 1)

        # The cookie from that sign-in is what the next request sends.
        again = self.c.get('/')
        self.assertEqual(again.status_code, 302)
        self.assertTrue(again.headers['Location'].endswith('/dashboard'))
        login_page = self.c.get('/login')
        self.assertEqual(login_page.status_code, 302)
        self.assertTrue(login_page.headers['Location'].endswith('/dashboard'))

        # Max-Age is appended. The Secure flag production sets must stay on the cookie.
        A.app.config['SESSION_COOKIE_SECURE'] = True
        try:
            secured = A.app.test_client().post('/login', data={'username': 'fredymatias', 'password': RIGHT})
            secured_cookie = [c for c in secured.headers.getlist('Set-Cookie') if c.startswith('session=')]
            self.assertEqual(len(secured_cookie), 1)
            self.assertIn('Secure', secured_cookie[0])
            self.assertIn('Max-Age=86400', secured_cookie[0])
            self.assertIn('HttpOnly', secured_cookie[0])
        finally:
            A.app.config['SESSION_COOKIE_SECURE'] = False

    def test_password_fields_techs_type_can_be_shown(self):
        html = self.c.get('/login').get_data(as_text=True)
        self.assertEqual(html.count('id="pw-toggle-boot"'), 1)
        self.assertIn('type="password" name="password"', html)
        self.assertNotIn('type="text" name="password"', html)
        self.assertIn('Show password', html)
        self.assertIn('min-width:44px', html)
        self.assertIn('touch-action:manipulation', html)

        conn = sqlite3.connect(A.DB_PATH)
        uid = conn.execute("SELECT id FROM users WHERE username='fredymatias'").fetchone()[0]
        conn.execute(
            "INSERT INTO password_reset_tokens (user_id, token, created_at, expires_at, used) "
            "VALUES (?, 'tok-show', '2026-12-18 00:00:00', '2027-01-01 00:00:00', 0)",
            (uid,))
        conn.commit()
        conn.close()
        reset = self.c.get('/reset_password/tok-show').get_data(as_text=True)
        self.assertIn('type="password" name="password"', reset)
        self.assertIn('type="password" name="confirm_password"', reset)
        self.assertEqual(reset.count('id="pw-toggle-boot"'), 1)
        self.assertIn('min-width:44px', reset)

    def test_invisible_character_is_visible_in_the_failed_log(self):
        self.c.post('/login', data={'username': 'nope\u200b', 'password': WRONG},
                    headers={'User-Agent': 'ua', 'X-Forwarded-For': '198.51.100.7'})
        row = self.logs()[0]
        self.assertEqual(row[0], '"nope\\u200b"')
        self.assertIn('Username "nope\\u200b".', row[3])
        self.assertNotIn(WRONG, row[3])
