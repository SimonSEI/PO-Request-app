"""
HR app (employee + admin sides) and the smoother sign-in: email or username, keep me signed in,
forgot/reset password by email, change password, other devices signed out.

    python -m unittest tests.test_hr -v
"""
import io
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from datetime import date, datetime, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix='hr_test_')
os.environ.update(SECRET_KEY='test-secret-key-0123456789abcdef-hr', DATA_DIR=TMP, PUMPS_AUTO_SCAN='false',
                  SESSION_COOKIE_SECURE='false')
os.environ.pop('ANTHROPIC_API_KEY', None)
os.environ.pop('JOBBER_API_TOKEN', None)
os.environ.pop('HR_ADMINS', None)

import app as A  # noqa: E402
import hr as H  # noqa: E402
from werkzeug.security import check_password_hash, generate_password_hash  # noqa: E402

A.app.config['TESTING'] = True
A.app.config['WTF_CSRF_ENABLED'] = False
H._cfg['sync_mail'] = True
A.limiter.enabled = False
APP_URL = 'https://web-production-01609.up.railway.app'
HR_TABLES = ['hr_employees', 'hr_leave', 'hr_documents', 'hr_acks', 'hr_certs', 'hr_announcements',
             'hr_requests', 'hr_notes', 'hr_checklist', 'hr_admins', 'hr_audit', 'hr_holidays']


def next_weekday(d, wd):
    return d + timedelta(days=(wd - d.weekday()) % 7 or 7)


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


class Base(unittest.TestCase):
    def setUp(self):
        conn = sqlite3.connect(A.DB_PATH)
        conn.execute("DELETE FROM users")
        conn.execute("DELETE FROM password_reset_tokens")
        for t in HR_TABLES:
            conn.execute(f"DELETE FROM {t}")
        pw = generate_password_hash('Secret-123')
        conn.executemany(
            "INSERT INTO users (id, username, password, role, full_name, email, tech_type) VALUES (?,?,?,?,?,?,?)",
            [(1, 'boss', pw, 'office', 'Beatriz Office', 'beatriz@example.com', None),
             (2, 'ramon', pw, 'technician', 'Ramon Diaz', 'ramon@example.com', 'service'),
             (3, 'pm1', pw, 'property_manager', 'Pat Manager', 'pm@example.com', None),
             (4, 'office2', pw, 'office', 'Olga Two', 'olga@example.com', None),
             (5, 'nomail', pw, 'technician', 'No Mail', None, 'install')])
        conn.commit()
        conn.close()
        H.init_db()  # recreate any missing tables and re-seed 2027 holidays if that year is empty
        self.sent = []
        self._mail = mock.patch.object(A, 'send_app_email',
                                       lambda to, subj, body: self.sent.append((to, subj, body)) or (True, ''))
        self._mail.start()
        self.addCleanup(self._mail.stop)

    def client(self, username, password='Secret-123', **extra):
        c = A.app.test_client()
        r = c.post('/login', data={'username': username, 'password': password, **extra})
        self.assertEqual(r.status_code, 302, r.get_data(as_text=True)[:300])
        return c

    def q(self, sql, *args):
        conn = sqlite3.connect(A.DB_PATH)
        try:
            return conn.execute(sql, args).fetchall()
        finally:
            conn.close()


class SignInTest(Base):
    def test_sign_in_with_username_or_email_any_case(self):
        for ident in ('ramon', 'RAMON', 'ramon@example.com', ' Ramon@Example.com '):
            c = A.app.test_client()
            r = c.post('/login', data={'username': ident, 'password': 'Secret-123'})
            self.assertEqual(r.headers['Location'], '/dashboard', ident)
        r = A.app.test_client().post('/login', data={'username': 'ramon', 'password': 'wrong'})
        self.assertEqual(r.status_code, 200)
        self.assertIn('Forgot password', r.get_data(as_text=True))

    def test_next_goes_back_only_to_this_site(self):
        r = A.app.test_client().post('/login', data={'username': 'ramon', 'password': 'Secret-123', 'next': '/hr'})
        self.assertEqual(r.headers['Location'], '/hr')
        for bad in ('https://evil.example.com', '//evil.example.com', '/\\evil.example.com'):
            r = A.app.test_client().post('/login', data={'username': 'ramon', 'password': 'Secret-123', 'next': bad})
            self.assertEqual(r.headers['Location'], '/dashboard', bad)

    def test_signed_in_people_skip_the_login_page(self):
        c = self.client('ramon')
        self.assertEqual(c.get('/login').headers['Location'], '/dashboard')
        self.assertEqual(c.get('/login?next=/hr').headers['Location'], '/hr')

    def test_keep_me_signed_in_sets_a_30_day_cookie(self):
        c = A.app.test_client()
        r = c.post('/login', data={'username': 'ramon', 'password': 'Secret-123', 'remember': '1'})
        cookie = [h for h in r.headers.getlist('Set-Cookie') if h.startswith('session=')][0]
        exp = datetime.strptime(cookie.split('Expires=')[1].split(';')[0], '%a, %d %b %Y %H:%M:%S GMT')
        self.assertGreater(exp - datetime.utcnow(), timedelta(days=29))
        c2 = A.app.test_client()
        r = c2.post('/login', data={'username': 'ramon', 'password': 'Secret-123'})
        cookie = [h for h in r.headers.getlist('Set-Cookie') if h.startswith('session=')][0]
        exp = datetime.strptime(cookie.split('Expires=')[1].split(';')[0], '%a, %d %b %Y %H:%M:%S GMT')
        self.assertLess(exp - datetime.utcnow(), timedelta(hours=25))

    def test_idle_session_without_remember_ends_after_24_hours(self):
        c = self.client('ramon')
        with c.session_transaction() as s:
            s['seen'] = int(time.time()) - 25 * 3600
        self.assertEqual(c.get('/dashboard').status_code, 302)
        c = self.client('ramon', remember='1')
        with c.session_transaction() as s:
            s['seen'] = int(time.time()) - 25 * 3600
        self.assertEqual(c.get('/dashboard').status_code, 200)

    def test_forgot_password_by_email_or_username(self):
        for ident in ('ramon@example.com', 'ramon'):
            self.sent.clear()
            r = A.app.test_client().post('/forgot_password', data={'email': ident})
            self.assertEqual(r.status_code, 302)
            self.assertEqual(len(self.sent), 1, ident)
            to, subj, body = self.sent[0]
            self.assertEqual(to, 'ramon@example.com')
            token = self.q("SELECT token FROM password_reset_tokens WHERE user_id=2 AND used=0")[0][0]
            self.assertIn(f'{APP_URL}/reset_password/{token}', body)
        self.assertEqual(len(self.q("SELECT 1 FROM password_reset_tokens WHERE user_id=2 AND used=0")), 1)

    def test_forgot_password_never_reveals_accounts(self):
        a = A.app.test_client()
        a.post('/forgot_password', data={'email': 'nobody@example.com'})
        msg_unknown = a.get('/forgot_password').get_data(as_text=True)
        b = A.app.test_client()
        b.post('/forgot_password', data={'email': 'ramon@example.com'})
        msg_known = b.get('/forgot_password').get_data(as_text=True)
        self.assertIn('If that account has an email on file', msg_unknown)
        self.assertIn('If that account has an email on file', msg_known)
        self.assertEqual(len(self.sent), 1)

    def test_reset_link_saves_password_and_signs_in(self):
        A.app.test_client().post('/forgot_password', data={'email': 'ramon'})
        token = self.q("SELECT token FROM password_reset_tokens WHERE user_id=2")[0][0]
        c = A.app.test_client()
        page = c.get(f'/reset_password/{token}').get_data(as_text=True)
        self.assertIn('ramon', page)
        r = c.post(f'/reset_password/{token}', data={'password': 'abc', 'confirm_password': 'abc'})
        self.assertIn('at least 6', r.get_data(as_text=True))
        r = c.post(f'/reset_password/{token}', data={'password': 'NewPass-99', 'confirm_password': 'NewPass-99'})
        self.assertEqual(r.headers['Location'], '/dashboard')
        self.assertEqual(c.get('/dashboard').status_code, 200)
        self.assertTrue(check_password_hash(self.q("SELECT password FROM users WHERE id=2")[0][0], 'NewPass-99'))
        r = A.app.test_client().get(f'/reset_password/{token}')
        self.assertIn('/forgot_password', r.headers['Location'])

    def test_expired_link_is_refused(self):
        conn = sqlite3.connect(A.DB_PATH)
        old = (datetime.now() - timedelta(hours=3)).strftime('%Y-%m-%d %H:%M:%S')
        conn.execute("INSERT INTO password_reset_tokens (user_id, token, created_at, expires_at) VALUES (2,'tok',?,?)",
                     (old, old))
        conn.commit()
        conn.close()
        r = A.app.test_client().get('/reset_password/tok')
        self.assertEqual(r.status_code, 302)
        self.assertIn('forgot_password', r.headers['Location'])

    def test_change_password_and_other_devices_sign_out(self):
        phone = self.client('ramon', remember='1')
        laptop = self.client('ramon', remember='1')
        r = laptop.post('/account/password', data={'current_password': 'nope', 'password': 'Brand-New-1',
                                                   'confirm_password': 'Brand-New-1'})
        self.assertIn('current password is not right', r.get_data(as_text=True))
        r = laptop.post('/account/password', data={'current_password': 'Secret-123', 'password': 'Brand-New-1',
                                                   'confirm_password': 'Brand-New-1'})
        self.assertEqual(r.headers['Location'], '/dashboard')
        self.assertEqual(laptop.get('/dashboard').status_code, 200)
        with phone.session_transaction() as s:
            s['seen'] = int(time.time()) - 600           # due for its periodic check
        self.assertEqual(phone.get('/dashboard').status_code, 302)
        self.client('ramon', password='Brand-New-1')

    def test_dashboard_groups_apps_and_shows_hr(self):
        html = self.client('boss').get('/dashboard').get_data(as_text=True)
        for s in ('Field work', 'Office &amp; finance', 'People &amp; admin', 'href="/hr"', 'id="app-search"',
                  'href="/account/password"', 'Features Coming Soon', 'Open Pumps'):
            self.assertIn(s, html)
        self.assertNotIn('Receivables', html)
        self.assertIn('data-i18n="hr_desc_admin"', html)
        tech = self.client('ramon').get('/dashboard').get_data(as_text=True)
        self.assertIn('href="/hr"', tech)
        self.assertIn('data-i18n="hr_desc"', tech)
        self.assertNotIn('data-i18n="hr_desc_admin"', tech)
        pm = self.client('pm1').get('/dashboard').get_data(as_text=True)
        self.assertNotIn('href="/hr"', pm)


class HrAccessTest(Base):
    def test_who_sees_what(self):
        self.assertEqual(A.app.test_client().get('/hr').headers['Location'], '/login?next=/hr')
        pm = self.client('pm1')
        self.assertEqual(pm.get('/hr').status_code, 302)
        self.assertEqual(pm.get('/hr/api/me').status_code, 401)
        tech = self.client('ramon')
        self.assertEqual(tech.get('/hr').status_code, 200)
        self.assertNotIn('id="sw-admin"', tech.get('/hr').get_data(as_text=True))
        for url in ('/hr/api/admin/overview', '/hr/api/admin/employees', '/hr/api/admin/leave',
                    '/hr/api/admin/requests', '/hr/api/admin/settings', '/hr/api/admin/documents',
                    '/hr/api/admin/holidays'):
            self.assertEqual(tech.get(url).status_code, 403, url)
        self.assertEqual(tech.post('/hr/api/admin/employees', json={'first_name': 'X'}).status_code, 403)
        self.assertEqual(tech.get('/hr/api/admin/export.csv').status_code, 403)
        boss = self.client('boss')
        self.assertIn('id="sw-admin"', boss.get('/hr').get_data(as_text=True))
        self.assertTrue(boss.get('/hr/api/admin/overview').get_json()['success'])

    def test_naming_hr_admins_narrows_the_admin_side(self):
        boss, olga = self.client('boss'), self.client('office2')
        self.assertEqual(olga.get('/hr/api/admin/overview').status_code, 200)
        self.assertTrue(boss.post('/hr/api/admin/admins', json={'username': 'ramon'}).get_json()['success'])
        self.assertEqual(olga.get('/hr/api/admin/overview').status_code, 403)       # office, not listed
        self.assertEqual(boss.get('/hr/api/admin/overview').status_code, 200)       # added with the first one
        self.assertEqual(self.client('ramon').get('/hr/api/admin/overview').status_code, 200)
        r = boss.post('/hr/api/admin/admins', json={'username': 'boss', 'remove': True})
        self.assertEqual(r.status_code, 400)

    def test_employee_never_sees_pay_or_private_notes(self):
        boss, tech = self.client('boss'), self.client('ramon')
        me = tech.get('/hr/api/me').get_json()['me']
        boss.post(f"/hr/api/admin/employees/{me['id']}", json={'pay_rate': 31.5, 'notes': 'private'})
        boss.post('/hr/api/admin/notes', json={'employee_id': me['id'], 'kind': 'Warning', 'body': 'late twice'})
        boss.post('/hr/api/admin/notes', json={'employee_id': me['id'], 'kind': 'Recognition', 'body': 'great job',
                                               'shared': True})
        d = tech.get('/hr/api/me').get_json()
        self.assertNotIn('pay_rate', d['me'])
        self.assertNotIn('notes', d['me'])
        self.assertEqual([n['body'] for n in d['reviews']], ['great job'])
        people = tech.get('/hr/api/directory').get_json()['people']
        self.assertTrue(people and all(set(p) == set(H.DIRECTORY_FIELDS) | {'name'} for p in people))


class HrEmployeeSideTest(Base):
    def test_record_made_from_login_and_profile_edit(self):
        tech = self.client('ramon')
        me = tech.get('/hr/api/me').get_json()['me']
        self.assertEqual((me['first_name'], me['last_name'], me['email'], me['job_title']),
                         ('Ramon', 'Diaz', 'ramon@example.com', 'Service Technician'))
        r = tech.post('/hr/api/me/profile', json={'phone': '239-555-0100', 'emergency_name': 'Ana',
                                                  'emergency_phone': '239-555-0199', 'job_title': 'CEO', 'pay_rate': 99})
        self.assertTrue(r.get_json()['success'])
        row = self.q("SELECT phone, emergency_phone, job_title, pay_rate FROM hr_employees WHERE username='ramon'")[0]
        self.assertEqual(row, ('239-555-0100', '239-555-0199', 'Service Technician', None))
        self.assertEqual(tech.post('/hr/api/me/profile', json={'personal_email': 'nope'}).status_code, 400)

    def test_time_off_request_approval_and_balances(self):
        tech, boss = self.client('ramon'), self.client('boss')
        hols = {date.fromisoformat(r[0]) for r in self.q("SELECT date FROM hr_holidays")}
        mon = next_weekday(date.today(), 0)
        for _ in range(60):
            end = mon + timedelta(days=6)
            if H.weekdays_between(mon, end, hols) == 5:
                break
            mon += timedelta(days=7)
        else:
            self.fail('could not find a 5-workday week')
        eid = tech.get('/hr/api/me').get_json()['me']['id']
        r = tech.post('/hr/api/me/leave', json={'type': 'Vacation', 'start_date': mon.isoformat(),
                                                'end_date': end.isoformat(), 'note': 'family trip'})
        self.assertTrue(r.get_json()['success'])
        self.assertEqual(sorted(t for t, *_ in self.sent), ['beatriz@example.com', 'olga@example.com'])
        lid = r.get_json()['id']
        self.assertEqual(self.q("SELECT days, status FROM hr_leave WHERE id=?", lid)[0], (5.0, 'Pending'))
        r = tech.post('/hr/api/me/leave', json={'type': 'Personal', 'start_date': mon.isoformat()})
        self.assertIn('already have time off', r.get_json()['error'])
        sat = next_weekday(date.today(), 5)
        self.assertIn('weekend', tech.post('/hr/api/me/leave', json={'type': 'Vacation', 'start_date': sat.isoformat(),
                                                                     'end_date': (sat + timedelta(days=1)).isoformat()}).get_json()['error'])
        year_bal = next(b for b in boss.get(f'/hr/api/admin/leave?year={mon.year}').get_json()['balances'] if b['id'] == eid)
        self.assertEqual((year_bal['pto']['pending'], year_bal['pto']['left']), (5.0, 10.0))
        self.sent.clear()
        self.assertTrue(boss.post(f'/hr/api/admin/leave/{lid}', json={'status': 'Approved'}).get_json()['success'])
        self.assertEqual(self.sent[0][0], 'ramon@example.com')
        self.assertIn('approved', self.sent[0][1])
        year_bal = next(b for b in boss.get(f'/hr/api/admin/leave?year={mon.year}').get_json()['balances'] if b['id'] == eid)
        self.assertEqual((year_bal['pto']['used'], year_bal['pto']['left']), (5.0, 5.0))
        self.assertTrue(tech.post(f'/hr/api/me/leave/{lid}/cancel').get_json()['success'])
        self.assertEqual(self.q("SELECT status FROM hr_leave WHERE id=?", lid)[0][0], 'Cancelled')

    def test_half_day_sick_and_who_is_off(self):
        tech, boss = self.client('ramon'), self.client('boss')
        today = date.today()
        if today.weekday() >= 5:
            self.skipTest('weekend')
        lid = tech.post('/hr/api/me/leave', json={'type': 'Sick', 'start_date': today.isoformat(),
                                                  'half_day': True}).get_json()['id']
        self.assertEqual(self.q("SELECT days FROM hr_leave WHERE id=?", lid)[0][0], 0.5)
        boss.post(f'/hr/api/admin/leave/{lid}', json={'status': 'Approved'})
        off = self.client('office2').get('/hr/api/me').get_json()['whos_off']
        self.assertEqual(off, [{'name': 'Ramon Diaz', 'until': today.isoformat(), 'type': 'Sick'}])
        off = self.client('nomail').get('/hr/api/me').get_json()['whos_off']
        self.assertEqual(off[0]['type'], 'Out')                 # coworkers don't see why

    def test_hr_request_and_confidential_reply(self):
        tech, boss = self.client('ramon'), self.client('boss')
        r = tech.post('/hr/api/me/requests', json={'category': 'Complaint or concern', 'subject': 'Private',
                                                   'body': 'sensitive details', 'confidential': True})
        self.assertTrue(r.get_json()['success'])
        self.assertTrue(self.sent and all('sensitive details' not in b for _, _, b in self.sent))
        qid = boss.get('/hr/api/admin/requests').get_json()['requests'][0]['id']
        self.sent.clear()
        boss.post(f'/hr/api/admin/requests/{qid}', json={'reply': 'We will talk Monday'})
        self.assertEqual(self.sent[0][0], 'ramon@example.com')
        self.assertNotIn('We will talk Monday', self.sent[0][2])
        mine = tech.get('/hr/api/me').get_json()['requests'][0]
        self.assertEqual((mine['status'], mine['reply']), ('Answered', 'We will talk Monday'))


class HrAdminSideTest(Base):
    def test_hire_with_login_onboarding_and_setup_email(self):
        boss = self.client('boss')
        r = boss.post('/hr/api/admin/employees', json={
            'first_name': 'Luis', 'last_name': 'Gomez', 'email': 'luis@example.com', 'job_title': 'Install Tech',
            'department': 'Installation', 'pay_type': 'Hourly', 'pay_rate': '24.50', 'create_login': True,
            'login_role': 'technician'}).get_json()
        self.assertTrue(r['success'], r)
        self.assertIn('lgomez', r['message'])
        self.assertEqual(self.q("SELECT role, tech_type, email FROM users WHERE username='lgomez'")[0],
                         ('technician', 'install', 'luis@example.com'))
        self.assertEqual(self.sent[0][0], 'luis@example.com')
        self.assertIn('/reset_password/', self.sent[0][2])
        emp = boss.get(f"/hr/api/admin/employees/{r['id']}").get_json()['employee']
        self.assertEqual(len(emp['checklist']), len(H.ONBOARDING_ITEMS))
        self.assertTrue(emp['has_login'])
        self.assertEqual(emp['pay_rate'], 24.5)
        self.assertIsNone(emp['hire_date'])
        kid = emp['checklist'][0]['id']
        self.assertEqual(boss.post(f'/hr/api/admin/checklist/{kid}/toggle').get_json()['done'], 1)
        ov = boss.get('/hr/api/admin/overview').get_json()
        self.assertEqual(ov['checklists'][0]['done'], 1)
        bad = boss.post('/hr/api/admin/employees', json={'first_name': 'Dup', 'username': 'lgomez'}).get_json()
        self.assertIn('already linked', bad['error'])

    def test_terminate_turns_off_login_and_signs_them_out(self):
        boss = self.client('boss')
        tech = self.client('ramon', remember='1')
        eid = tech.get('/hr/api/me').get_json()['me']['id']
        mon = next_weekday(date.today(), 0)
        tech.post('/hr/api/me/leave', json={'type': 'Vacation', 'start_date': mon.isoformat()})
        r = boss.post(f'/hr/api/admin/employees/{eid}/terminate', json={'reason': 'moved away',
                                                                        'disable_login': True}).get_json()
        self.assertTrue(r['success'])
        self.assertEqual(self.q("SELECT status FROM hr_employees WHERE id=?", eid)[0][0], 'Terminated')
        self.assertEqual(self.q("SELECT status FROM hr_leave WHERE employee_id=?", eid)[0][0], 'Cancelled')
        kinds = {k for (k,) in self.q("SELECT kind FROM hr_checklist WHERE employee_id=?", eid)}
        self.assertIn('Offboarding', kinds)
        A.app.test_client().post('/login', data={'username': 'ramon', 'password': 'Secret-123'})
        self.assertEqual(A.app.test_client().post('/login', data={'username': 'ramon', 'password': 'Secret-123'}).status_code, 200)
        with tech.session_transaction() as s:
            s['seen'] = int(time.time()) - 600
        self.assertEqual(tech.get('/hr').status_code, 302)
        names = [p['name'] for p in boss.get('/hr/api/directory').get_json()['people']]
        self.assertNotIn('Ramon Diaz', names)

    def test_import_logins_and_csv_export(self):
        boss = self.client('boss')
        d = boss.get('/hr/api/admin/employees').get_json()
        self.assertEqual({u['username'] for u in d['unlinked_logins']}, {'boss', 'ramon', 'office2', 'nomail'})
        self.assertEqual(boss.post('/hr/api/admin/import-logins').get_json()['added'], 4)
        self.assertEqual(boss.get('/hr/api/admin/employees').get_json()['unlinked_logins'], [])
        eid = self.q("SELECT id FROM hr_employees WHERE username='nomail'")[0][0]
        boss.post(f'/hr/api/admin/employees/{eid}', json={'job_title': '=HYPERLINK("x")'})
        csv_text = boss.get('/hr/api/admin/export.csv').get_data(as_text=True)
        self.assertIn('Ramon,Diaz', csv_text)
        self.assertIn("'=HYPERLINK", csv_text)

    def test_documents_acknowledgement_and_private_files(self):
        boss, tech, olga = self.client('boss'), self.client('ramon'), self.client('office2')
        r = boss.post('/hr/api/admin/documents', data={'file': (io.BytesIO(b'%PDF-1.4 handbook'), 'handbook.pdf'),
                                                       'title': 'Handbook', 'category': 'Handbook', 'requires_ack': '1'},
                      content_type='multipart/form-data').get_json()
        self.assertTrue(r['success'], r)
        hb = r['id']
        bad = boss.post('/hr/api/admin/documents', data={'file': (io.BytesIO(b'x'), 'run.exe')},
                        content_type='multipart/form-data')
        self.assertEqual(bad.status_code, 400)
        me = tech.get('/hr/api/me').get_json()
        self.assertEqual(me['to_acknowledge'], 1)
        self.assertNotIn('stored_name', me['documents'][0])
        self.assertEqual(tech.get(f'/hr/files/{hb}').status_code, 200)
        tech.post(f'/hr/api/me/ack/{hb}')
        self.assertEqual(tech.get('/hr/api/me').get_json()['to_acknowledge'], 0)
        docs = boss.get('/hr/api/admin/documents').get_json()['documents']
        self.assertEqual([a['name'] for a in docs[0]['acked']], ['Ramon Diaz'])
        eid = me['me']['id']
        priv = boss.post('/hr/api/admin/documents', data={'file': (io.BytesIO(b'w4'), 'w4.pdf'), 'employee_id': str(eid),
                                                          'category': 'Tax form', 'visible_to_employee': '1'},
                         content_type='multipart/form-data').get_json()['id']
        hidden = boss.post('/hr/api/admin/documents', data={'file': (io.BytesIO(b'inv'), 'investigation.pdf'),
                                                            'employee_id': str(eid), 'visible_to_employee': '0'},
                           content_type='multipart/form-data').get_json()['id']
        self.assertEqual(tech.get(f'/hr/files/{priv}').status_code, 200)
        self.assertEqual(tech.get(f'/hr/files/{hidden}').status_code, 404)
        self.client('nomail').get('/hr/api/me')
        self.assertEqual(self.client('nomail').get(f'/hr/files/{priv}').status_code, 404)
        self.assertEqual(boss.get(f'/hr/files/{hidden}').status_code, 200)
        self.assertIsNotNone(olga)

    def test_certs_expiring_and_audit_trail(self):
        boss, tech = self.client('boss'), self.client('ramon')
        eid = tech.get('/hr/api/me').get_json()['me']['id']
        soon = (date.today() + timedelta(days=20)).isoformat()
        boss.post('/hr/api/admin/certs', json={'employee_id': eid, 'name': 'Backflow tester', 'expires': soon})
        ov = boss.get('/hr/api/admin/overview').get_json()
        self.assertEqual([(c['name'], c['cert_name'], c['state']) for c in ov['certs']],
                         [('Ramon Diaz', 'Backflow tester', 'soon')])
        self.assertEqual(tech.get('/hr/api/me').get_json()['certs'][0]['state'], 'soon')
        boss.post(f'/hr/api/admin/employees/{eid}', json={'pay_rate': 30})
        audit = boss.get('/hr/api/admin/settings').get_json()['audit']
        self.assertTrue(any(a['action'] == 'employee.update' and 'pay_rate' in a['detail'] for a in audit))

    def test_announcement_emails_everyone(self):
        boss = self.client('boss')
        boss.post('/hr/api/admin/import-logins')
        self.sent.clear()
        boss.post('/hr/api/admin/announcements', json={'title': 'Holiday party', 'body': 'Friday 5pm', 'email': True})
        self.assertEqual(sorted(t for t, *_ in self.sent),
                         ['beatriz@example.com', 'olga@example.com', 'ramon@example.com'])
        self.assertEqual(self.client('ramon').get('/hr/api/me').get_json()['announcements'][0]['title'], 'Holiday party')


class HrJanuary2027Test(Base):
    def test_2027_holidays_seeded_and_admin_can_edit(self):
        boss, tech = self.client('boss'), self.client('ramon')
        rows = self.q("SELECT date, name FROM hr_holidays WHERE year=2027 ORDER BY date")
        dates = [d for d, _ in rows]
        for d in ('2027-01-01', '2027-05-31', '2027-07-05', '2027-09-06', '2027-11-25', '2027-11-26',
                  '2027-12-24', '2027-12-31'):
            self.assertIn(d, dates)
        self.assertEqual(len(dates), 14)
        listed = boss.get('/hr/api/admin/holidays?year=2027').get_json()
        self.assertTrue(listed['success'])
        self.assertEqual(len(listed['holidays']), 14)
        html = boss.get('/hr').get_data(as_text=True)
        self.assertIn('Company holidays', html)
        added = boss.post('/hr/api/admin/holidays', json={'date': '2027-03-26', 'name': 'Good Friday'}).get_json()
        self.assertTrue(added['success'], added)
        self.assertEqual(self.q("SELECT name FROM hr_holidays WHERE date='2027-03-26'")[0][0], 'Good Friday')
        hid = added['id']
        self.assertTrue(boss.post(f'/hr/api/admin/holidays/{hid}/delete').get_json()['success'])
        self.assertEqual(self.q("SELECT 1 FROM hr_holidays WHERE date='2027-03-26'"), [])
        self.assertEqual(tech.post('/hr/api/admin/holidays', json={'date': '2027-03-26', 'name': 'X'}).status_code, 403)

    def test_holidays_are_not_charged_as_pto(self):
        tech = self.client('ramon')
        # Fri 2027-05-28 through Memorial Day Mon 2027-05-31: only Friday counts.
        r = tech.post('/hr/api/me/leave', json={'type': 'Vacation', 'start_date': '2027-05-28',
                                                'end_date': '2027-05-31'})
        self.assertTrue(r.get_json()['success'], r.get_json())
        self.assertEqual(self.q("SELECT days FROM hr_leave WHERE id=?", r.get_json()['id'])[0][0], 1.0)
        only = tech.post('/hr/api/me/leave', json={'type': 'Vacation', 'start_date': '2027-05-31'})
        self.assertIn('holiday', only.get_json()['error'])
        half = tech.post('/hr/api/me/leave', json={'type': 'Sick', 'start_date': '2027-07-05', 'half_day': True})
        self.assertIn('holiday', half.get_json()['error'])

    def test_blank_hire_date_stays_empty(self):
        boss = self.client('boss')
        r = boss.post('/hr/api/admin/employees', json={'first_name': 'Pat', 'last_name': 'Lee'}).get_json()
        self.assertTrue(r['success'], r)
        emp = boss.get(f"/hr/api/admin/employees/{r['id']}").get_json()['employee']
        self.assertIsNone(emp['hire_date'])
        self.assertEqual(self.q("SELECT hire_date FROM hr_employees WHERE id=?", r['id'])[0][0], None)
        ov = boss.get('/hr/api/admin/overview').get_json()
        self.assertTrue(ov['success'])
        self.assertFalse(any(u['name'] == 'Pat Lee' and u['kind'] == 'Work anniversary' for u in ov['upcoming']))
        csv_text = boss.get('/hr/api/admin/export.csv').get_data(as_text=True)
        self.assertIn('Pat,Lee', csv_text)
        kept = boss.post('/hr/api/admin/employees', json={'first_name': 'Kim', 'last_name': 'Ng',
                                                          'hire_date': '2019-04-15'}).get_json()
        self.assertEqual(boss.get(f"/hr/api/admin/employees/{kept['id']}").get_json()['employee']['hire_date'],
                         '2019-04-15')
        blanked = boss.post(f"/hr/api/admin/employees/{kept['id']}", json={'hire_date': ''}).get_json()
        self.assertTrue(blanked['success'])
        self.assertIsNone(boss.get(f"/hr/api/admin/employees/{kept['id']}").get_json()['employee']['hire_date'])

    def test_cross_year_leave_splits_balances(self):
        tech, boss = self.client('ramon'), self.client('boss')
        eid = tech.get('/hr/api/me').get_json()['me']['id']
        # Tue 2026-12-29 through Mon 2027-01-04: 2026 has Dec 29-31 (3 days);
        # 2027 has Jan 1 (holiday) and Jan 4 (1 day).
        r = boss.post('/hr/api/admin/leave', json={'employee_id': eid, 'type': 'Vacation',
                                                   'start_date': '2026-12-29', 'end_date': '2027-01-04',
                                                   'approve': True}).get_json()
        self.assertTrue(r['success'], r)
        self.assertEqual(self.q("SELECT days FROM hr_leave WHERE id=?", r['id'])[0][0], 4.0)
        b2026 = boss.get('/hr/api/admin/leave?year=2026').get_json()
        b2027 = boss.get('/hr/api/admin/leave?year=2027').get_json()
        row2026 = next(b for b in b2026['balances'] if b['id'] == eid)
        row2027 = next(b for b in b2027['balances'] if b['id'] == eid)
        self.assertEqual(row2026['pto']['used'], 3.0)
        self.assertEqual(row2027['pto']['used'], 1.0)
        self.assertTrue(any(l['id'] == r['id'] for l in b2026['leave']))
        self.assertTrue(any(l['id'] == r['id'] for l in b2027['leave']))

    def test_import_logins_skips_placeholders_and_filters_office(self):
        conn = sqlite3.connect(A.DB_PATH)
        pw = generate_password_hash('Secret-123')
        conn.executemany(
            "INSERT INTO users (username, password, role, full_name, email, tech_type) VALUES (?,?,?,?,?,?)",
            [('tech1', pw, 'technician', 'Tech One', None, 'service'),
             ('tech2', pw, 'technician', 'Tech Two', None, 'install'),
             ('tech3', pw, 'technician', 'Tech Three', None, 'service'),
             ('tech4', pw, 'technician', 'Tech Four', None, 'service'),
             ('tech5', pw, 'technician', 'Tech Five', None, 'install'),
             ('realtech', pw, 'technician', 'Real Tech', 'real@example.com', 'service')])
        conn.commit()
        conn.close()
        boss = self.client('boss')
        unlinked = {u['username'] for u in boss.get('/hr/api/admin/employees').get_json()['unlinked_logins']}
        self.assertNotIn('tech1', unlinked)
        self.assertIn('realtech', unlinked)
        office = boss.post('/hr/api/admin/import-logins', json={'office_only': True}).get_json()
        self.assertEqual(office['added'], 2)  # boss, office2
        names = {r[0] for r in self.q("SELECT username FROM hr_employees")}
        self.assertEqual(names, {'boss', 'office2'})
        rest = boss.post('/hr/api/admin/import-logins', json={'role': 'technician'}).get_json()
        self.assertEqual(rest['added'], 3)  # ramon, nomail, realtech
        self.assertEqual(rest['skipped'], 5)
        names = {r[0] for r in self.q("SELECT username FROM hr_employees")}
        self.assertTrue({'ramon', 'nomail', 'realtech'} <= names)
        self.assertFalse({'tech1', 'tech2', 'tech3', 'tech4', 'tech5'} & names)
        leftover = boss.post('/hr/api/admin/import-logins').get_json()
        self.assertEqual(leftover['added'], 0)
        self.assertEqual(leftover['skipped'], 5)


if __name__ == '__main__':
    unittest.main()
