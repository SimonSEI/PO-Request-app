"""
HR app (employee + admin sides) and the smoother sign-in: email or username, keep me signed in,
forgot/reset password by email, change password, other devices signed out.

    python -m unittest tests.test_hr -v
"""
import io
import os
import re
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
             'hr_requests', 'hr_notes', 'hr_checklist', 'hr_admins', 'hr_audit']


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
             (5, 'nomail', pw, 'technician', 'No Mail', None, 'install'),
             (6, 'root', pw, 'admin', 'Root Admin', 'root@example.com', None)])
        conn.execute("INSERT INTO hr_admins (username, added_by) VALUES ('boss', 'setup')")
        conn.commit()
        conn.close()
        self.sent = []
        self._mail = mock.patch.object(A, 'send_app_email',
                                       lambda to, subj, body: self.sent.append((to, subj, body)) or (True, ''))
        self._mail.start()
        self.addCleanup(self._mail.stop)
        techs = mock.patch.object(H, 'TECHS_ALLOWED', True)      # HrClosedToTechsTest covers the switch being off
        techs.start()
        self.addCleanup(techs.stop)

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


class HrClosedToTechsTest(Base):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(H, 'TECHS_ALLOWED', False)
        p.start()
        self.addCleanup(p.stop)

    def test_techs_have_no_hr_and_office_keeps_it(self):
        tech = self.client('ramon')
        dash = tech.get('/dashboard')
        self.assertEqual(dash.status_code, 200)
        self.assertNotIn('href="/hr', dash.get_data(as_text=True))
        for url in ('/hr', '/hr/files/1'):
            self.assertEqual(tech.get(url).headers['Location'], '/dashboard')       # not /login, which loops
        for url in ('/hr/api/me', '/hr/api/directory', '/hr/api/admin/overview'):
            self.assertEqual(tech.get(url).status_code, 403, url)
        self.assertEqual(tech.post('/hr/api/me/requests', json={'subject': 'Hi', 'body': 'x'}).status_code, 403)
        for name in ('office2', 'root', 'boss'):
            self.assertEqual(self.client(name).get('/hr').status_code, 200, name)

    def test_a_tech_named_hr_admin_still_gets_in(self):
        with mock.patch.object(H, 'HR_ADMINS_ENV', {'ramon'}):
            self.assertEqual(self.client('ramon').get('/hr/api/admin/overview').status_code, 200)

    def test_hr_emails_skip_techs(self):
        boss = self.client('boss')
        boss.post('/hr/api/admin/import-logins', json={})
        boss.post('/hr/api/admin/announcements', json={'title': 'Hi', 'body': 'All', 'email': True})
        to = {m[0] for m in self.sent}
        self.assertIn('olga@example.com', to)
        self.assertNotIn('ramon@example.com', to)


class HrAccessTest(Base):
    def test_who_sees_what(self):
        self.assertEqual(A.app.test_client().get('/hr').headers['Location'], '/login?next=/hr')
        pm = self.client('pm1')
        self.assertEqual(pm.get('/hr').status_code, 302)
        self.assertEqual(pm.get('/hr').headers['Location'], '/dashboard')
        self.assertEqual(pm.get('/hr/api/me').status_code, 403)
        tech = self.client('ramon')
        self.assertEqual(tech.get('/hr').status_code, 200)
        self.assertNotIn('id="sw-admin"', tech.get('/hr').get_data(as_text=True))
        for url in ('/hr/api/admin/overview', '/hr/api/admin/employees', '/hr/api/admin/leave',
                    '/hr/api/admin/requests', '/hr/api/admin/settings', '/hr/api/admin/documents'):
            self.assertEqual(tech.get(url).status_code, 403, url)
        self.assertEqual(tech.post('/hr/api/admin/employees', json={'first_name': 'X'}).status_code, 403)
        self.assertEqual(tech.get('/hr/api/admin/export.csv').status_code, 403)
        boss = self.client('boss')
        self.assertIn('id="sw-admin"', boss.get('/hr').get_data(as_text=True))
        self.assertTrue(boss.get('/hr/api/admin/overview').get_json()['success'])

    def test_only_named_people_are_hr_admins(self):
        boss, olga, root = self.client('boss'), self.client('office2'), self.client('root')
        for c in (olga, root):                                                      # office and admin roles
            self.assertEqual(c.get('/hr/api/admin/overview').status_code, 403)
            self.assertNotIn('id="sw-admin"', c.get('/hr').get_data(as_text=True))
            self.assertEqual(c.post('/hr/api/admin/admins', json={'username': 'office2'}).status_code, 403)
        self.assertTrue(boss.post('/hr/api/admin/admins', json={'username': 'office2'}).get_json()['success'])
        self.assertEqual(olga.get('/hr/api/admin/overview').status_code, 200)
        self.assertEqual(boss.post('/hr/api/admin/admins', json={'username': 'boss', 'remove': True}).status_code, 400)

    def test_nobody_is_hr_admin_until_named_and_env_names_work(self):
        conn = sqlite3.connect(A.DB_PATH)
        conn.execute("DELETE FROM hr_admins")
        conn.commit()
        conn.close()
        boss = self.client('boss')
        self.assertEqual(boss.get('/hr/api/admin/employees').status_code, 403)
        self.client('ramon').post('/hr/api/me/requests', json={'subject': 'Hi', 'body': 'x'})
        self.assertEqual(self.sent, [])
        with mock.patch.object(H, 'HR_ADMINS_ENV', {'boss'}):
            self.assertEqual(boss.get('/hr/api/admin/employees').status_code, 200)

    def test_others_cannot_take_over_an_hr_admins_login(self):
        olga, root = self.client('office2'), self.client('root')
        before = [r[:4] for r in self.q("SELECT id, username, password, role FROM users ORDER BY id")]
        for url, body in (('/edit_office_admin_password', {'admin_id': 1, 'password': 'Taken-123'}),
                          ('/delete_office_admin', {'admin_id': 1}), ('/delete_tech', {'user_id': 1}),
                          ('/office_admin/rename_user', {'user_id': 1, 'username': 'other'})):
            r = olga.post(url, json=body).get_json()
            self.assertFalse(r['success'], url)
            self.assertIn('HR admin', r['error'])
        root.post('/admin/users/edit/1', data={'username': 'boss', 'password': 'Taken-123', 'role': 'office',
                                               'email': 'root@example.com', 'full_name': 'B'})
        root.post('/admin/users/delete/1')
        self.assertEqual([r[:4] for r in self.q("SELECT id, username, password, role FROM users ORDER BY id")], before)
        # a listed name with no login yet can't be claimed either
        with mock.patch.object(H, 'HR_ADMINS_ENV', {'christian'}):
            self.assertFalse(olga.post('/office_admin/rename_user', json={'user_id': 4, 'username': 'Christian'}).get_json()['success'])
        # an HR admin still can, and a rename keeps their access
        boss = self.client('boss')
        self.assertTrue(boss.post('/office_admin/rename_user', json={'user_id': 1, 'username': 'Bea'}).get_json()['success'])
        self.assertEqual(self.client('bea').get('/hr/api/admin/overview').status_code, 200)

    def test_hr_cannot_make_admin_logins(self):
        boss = self.client('boss')
        r = boss.post('/hr/api/admin/employees', json={'first_name': 'New', 'last_name': 'Boss', 'create_login': True,
                                                       'login_role': 'admin'})
        self.assertEqual(r.status_code, 400)
        eid = boss.post('/hr/api/admin/employees', json={'first_name': 'New', 'last_name': 'Boss'}).get_json()['id']
        self.assertFalse(boss.post(f'/hr/api/admin/employees/{eid}/login', json={'role': 'admin'}).get_json()['success'])
        self.assertEqual(self.q("SELECT COUNT(*) FROM users WHERE role='admin'")[0][0], 1)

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
        mon = next_weekday(date.today(), 0)
        r = tech.post('/hr/api/me/leave', json={'type': 'Vacation', 'start_date': mon.isoformat(),
                                                'end_date': (mon + timedelta(days=6)).isoformat(), 'note': 'family trip'})
        self.assertTrue(r.get_json()['success'])
        self.assertEqual(sorted(t for t, *_ in self.sent), ['beatriz@example.com'])
        lid = r.get_json()['id']
        self.assertEqual(self.q("SELECT days, status FROM hr_leave WHERE id=?", lid)[0], (5.0, 'Pending'))
        r = tech.post('/hr/api/me/leave', json={'type': 'Personal', 'start_date': mon.isoformat()})
        self.assertIn('already have time off', r.get_json()['error'])
        sat = next_weekday(date.today(), 5)
        self.assertIn('weekend', tech.post('/hr/api/me/leave', json={'type': 'Vacation', 'start_date': sat.isoformat(),
                                                                     'end_date': (sat + timedelta(days=1)).isoformat()}).get_json()['error'])
        b = tech.get('/hr/api/me').get_json()['balances']
        if mon.year == date.today().year:
            self.assertEqual((b['pto']['pending'], b['pto']['left']), (5.0, 10.0))
        self.sent.clear()
        self.assertTrue(boss.post(f'/hr/api/admin/leave/{lid}', json={'status': 'Approved'}).get_json()['success'])
        self.assertEqual(self.sent[0][0], 'ramon@example.com')
        self.assertIn('approved', self.sent[0][1])
        b = tech.get('/hr/api/me').get_json()['balances']
        if mon.year == date.today().year:
            self.assertEqual((b['pto']['used'], b['pto']['left']), (5.0, 5.0))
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
        self.assertEqual(self.client('office2').get('/hr/api/me').get_json()['whos_off'][0]['type'], 'Out')
        off = boss.get('/hr/api/me').get_json()['whos_off']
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

    def test_turned_off_login_cannot_come_back_until_rehired(self):
        boss, tech = self.client('boss'), self.client('ramon')
        eid = tech.get('/hr/api/me').get_json()['me']['id']
        with tech.session_transaction() as s:
            token = s['session_id']
        self.client('office2').post('/send_tech_setup_link', json={'tech_id': 2})
        link = re.search(r'/reset_password/[\w-]+', self.sent[-1][2])[0]
        boss.post(f'/hr/api/admin/employees/{eid}/terminate', json={'disable_login': True})
        self.sent.clear()
        out = A.app.test_client()
        for who in ('ramon', 'ramon@example.com'):
            out.post('/forgot_password', data={'email': who})
        self.assertEqual(self.sent, [])
        self.assertIn('/forgot_password', out.post(link, data={'password': 'Back-1234', 'confirm_password': 'Back-1234'}).headers['Location'])
        self.assertIn('/login', out.get(f'/login_with_token/{token}').headers['Location'])
        for url in ('/reset_tech_password', '/send_tech_setup_link'):
            self.assertFalse(boss.post(url, json={'tech_id': 2, 'password': 'Back-1234'}).get_json()['success'])
        self.assertFalse(boss.post(f'/hr/api/admin/employees/{eid}/login', json={}).get_json()['success'])
        self.assertTrue(boss.get(f'/hr/api/admin/employees/{eid}').get_json()['employee']['login_off'])
        # a session from before password fingerprints is signed out too
        with tech.session_transaction() as s:
            s.pop('pwfp')
            s['seen'] = int(time.time()) - 600
        self.assertEqual(tech.get('/hr').status_code, 302)
        self.assertIn('back on', boss.post(f'/hr/api/admin/employees/{eid}/rehire').get_json()['message'])
        out.post('/forgot_password', data={'email': 'ramon'})
        self.assertEqual(self.sent[-1][0], 'ramon@example.com')

    def test_import_logins_and_csv_export(self):
        boss = self.client('boss')
        d = boss.get('/hr/api/admin/employees').get_json()
        self.assertEqual({u['username'] for u in d['unlinked_logins']}, {'boss', 'ramon', 'office2', 'nomail', 'root'})
        self.assertEqual(boss.post('/hr/api/admin/import-logins').get_json()['added'], 5)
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
                         ['beatriz@example.com', 'olga@example.com', 'ramon@example.com', 'root@example.com'])
        self.assertEqual(self.client('ramon').get('/hr/api/me').get_json()['announcements'][0]['title'], 'Holiday party')


if __name__ == '__main__':
    unittest.main()
