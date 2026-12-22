"""
Text typed by people, or read from invoice emails, must never run as code in the PO, Community and Installation pages.

    python -m unittest tests.test_page_escaping -v
"""
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

TMP = tempfile.mkdtemp(prefix='page_escaping_test_')
os.environ.update(SECRET_KEY='test-secret-key-0123456789abcdef-escaping', DATA_DIR=TMP, PUMPS_AUTO_SCAN='false',
                  SESSION_COOKIE_SECURE='false')
os.environ.pop('ANTHROPIC_API_KEY', None)
os.environ.pop('JOBBER_API_TOKEN', None)

import app as A  # noqa: E402

A.app.config['TESTING'] = True
A.app.config['WTF_CSRF_ENABLED'] = False

NASTY = "x');alert(1);//</script><img src=x onerror=\"alert(1)\">"
NOW = '2026-12-10 09:00:00'

# The only values allowed bare between quotes in an onclick="f('...')": ids, dates and labels fixed in our own code.
# Anything a person typed goes through hArg(value), or {{ value|tojson|forceescape }}, with no quotes around it.
FIXED = {'dept', 'item.itemId', 'f.key', 'listId', 'uid', 'col.key', 'cat.key', 'item.id', 'day.date_str', 'day.label'}


class PageEscapingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        conn = sqlite3.connect(A.DB_PATH)
        c = conn.cursor()
        c.execute("INSERT INTO jobs (job_name, year, active) VALUES (?, 2026, 1)", (NASTY,))
        cls.job = c.lastrowid
        c.execute("INSERT INTO po_requests (tech_username, tech_name, po_type, job_name, status) "
                  "VALUES ('ramon', ?, 'service', ?, 'approved')", (NASTY, NASTY))
        c.execute("INSERT INTO communities (name, created_by, created_at, active) VALUES (?, 'x', ?, 1)", (NASTY, NOW))
        c.execute("INSERT INTO community_billing_submissions (community_name, tech_username, work_date, status, created_at) "
                  "VALUES (?, 'ramon', '2026-12-01', 'draft', ?)", (NASTY, NOW))
        c.execute("INSERT INTO installation_change_orders (job_id, co_number, title, amount, created_at) VALUES (?,?,?,5,?)",
                  (cls.job, NASTY, NASTY, NOW))
        conn.commit()
        conn.close()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TMP, ignore_errors=True)

    def page(self, url, user='beatriz', role='office'):
        c = A.app.test_client()
        with c.session_transaction() as s:
            s['username'], s['role'] = user, role
        r = c.get(url)
        self.assertEqual(r.status_code, 200, url)
        return r.get_data(as_text=True)

    def test_pages_never_contain_typed_text_as_code(self):
        pages = [(u, 'beatriz', 'office') for u in (
            '/office_dashboard', '/manage_jobs', '/manage_communities', '/community_billing_office', '/job_costing',
            '/install_scheduling', '/installation', '/installation/job/%d' % self.job, '/installation/schedule',
            '/installation/crews', '/installation/all-change-orders')]
        pages += [(u, 'ramon', 'technician') for u in ('/tech_dashboard', '/community_billing_tech')]
        for url, user, role in pages:
            html = self.page(url, user, role)
            self.assertNotIn('<img src=x', html, url)
            for handler in re.findall(r'\bon\w+="([^"]*)"', html):
                # An entity-encoded quote is a real quote by the time the browser runs the handler.
                self.assertNotIn("x&#39;);alert", handler.replace('\\u0027', ''), url)

    def test_no_typed_value_sits_bare_inside_a_handler(self):
        with open(os.path.join(ROOT, 'app.py'), encoding='utf-8') as f:
            src = f.read()
        bad = []
        for m in re.finditer(r'\bon\w+="([^"\n]*)', src):
            for value in re.findall(r"'\$\{([^}]*)\}'|'\{\{([^}]*)\}\}'", m[1]):
                value = (value[0] or value[1]).strip()
                if value not in FIXED:
                    bad.append((src.count('\n', 0, m.start()) + 1, value))
        self.assertEqual(bad, [])

    def test_pages_that_use_the_helpers_define_them(self):
        for name in dir(A):
            t = getattr(A, name)
            if name.endswith('_TEMPLATE') and isinstance(t, str) and re.search(r'\bh(Esc|Arg)\(', t):
                self.assertIn('function hEsc(', t, name)
                self.assertIn('function hArg(', t, name)


if __name__ == '__main__':
    unittest.main()
