"""
Invoices that found no PO while Claude was unavailable are tried again once it's back.

    python -m unittest tests.test_po_rematch -v
"""
import io
import os
import shutil
import sqlite3
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix='po_rematch_test_')
os.environ.update(SECRET_KEY='test-secret-key-0123456789abcdef-rematch', DATA_DIR=TMP, PUMPS_AUTO_SCAN='false',
                  SESSION_COOKIE_SECURE='false')
os.environ.pop('ANTHROPIC_API_KEY', None)
os.environ.pop('JOBBER_API_TOKEN', None)

import anthropic  # noqa: E402
import httpx  # noqa: E402
from reportlab.pdfgen import canvas  # noqa: E402

import app as A  # noqa: E402


def pdf(*pages):
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for lines in pages:
        for i, line in enumerate(lines):
            c.drawString(60, 760 - 20 * i, line)
        c.showPage()
    c.save()
    return buf.getvalue()


def no_credit():
    r = httpx.Response(400, request=httpx.Request('POST', 'https://example.com'))
    return anthropic.BadRequestError('Your credit balance is too low', response=r, body=None)


class FakeClaude:
    """answers: {text found in the invoice: (PO, confidence)}. error: raised instead of answering."""
    error, answers, calls = None, {}, 0

    def __init__(self, **k):
        self.messages = self

    def create(self, messages, **k):
        FakeClaude.calls += 1
        if FakeClaude.error:
            raise FakeClaude.error
        text = messages[0]['content'].split('INVOICE TEXT:')[1]
        po, conf = next((v for key, v in FakeClaude.answers.items() if key in text), (None, 'low'))
        out = (f'MATCHED: yes\nJOB_NAME: Osprey Point\nPO_NUMBER: {po}\nCONFIDENCE: {conf}\nREASONING: x' if po else
               'MATCHED: no\nJOB_NAME: none\nPO_NUMBER: none\nCONFIDENCE: low\nREASONING: x')
        return types.SimpleNamespace(content=[types.SimpleNamespace(text=out)],
                                     usage=types.SimpleNamespace(input_tokens=10, output_tokens=5))


class PoRematchTest(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TMP, ignore_errors=True)

    def setUp(self):
        saved = (A.ANTHROPIC_API_KEY, A.anthropic.Anthropic, A.send_notification_email)
        self.addCleanup(lambda: (setattr(A, 'ANTHROPIC_API_KEY', saved[0]), setattr(A.anthropic, 'Anthropic', saved[1]),
                                 setattr(A, 'send_notification_email', saved[2])))
        self.emails = []
        A.ANTHROPIC_API_KEY, A.anthropic.Anthropic = 'k', FakeClaude
        A.send_notification_email = lambda *a: self.emails.append(a)
        FakeClaude.error, FakeClaude.answers, FakeClaude.calls = no_credit(), {}, 0
        for f in os.listdir(A.app.config['UPLOAD_FOLDER']):
            if f.endswith('.pdf'):
                os.remove(os.path.join(A.app.config['UPLOAD_FOLDER'], f))
        conn = sqlite3.connect(A.DB_PATH)
        conn.execute('CREATE TABLE IF NOT EXISTS po_rematch (filename TEXT PRIMARY KEY, result TEXT, at TEXT)')
        for t in ('po_requests', 'invoices', 'claude_api_log', 'po_rematch', 'jobs', 'activity_log', 'email_processing_log'):
            conn.execute(f'DELETE FROM {t}')
        conn.execute("INSERT INTO jobs (job_name, active) VALUES ('Osprey Point', 1)")
        conn.commit()
        conn.close()
        self.add_po(7001, 'Osprey Point')

    def add_po(self, po, job, when=None):
        self.q("INSERT INTO po_requests (id, tech_name, job_name, estimated_cost, status, request_date) "
               "VALUES (?, 'Tech', ?, 0, 'awaiting_invoice', ?)", po, job,
               when or (datetime.now() - timedelta(days=5)).strftime('%Y-%m-%d %H:%M:%S'))

    def q(self, sql, *args):
        conn = sqlite3.connect(A.DB_PATH)
        try:
            rows = conn.execute(sql, args).fetchall()
            conn.commit()
            return rows
        finally:
            conn.close()

    def arrives(self, *pages, uid='m1'):
        """An invoice comes in by email."""
        msg = {'From': 'ap@vendor.example', 'Subject': 'Invoice', 'Date': ''}
        res = A.process_email_attachments(uid, msg, [('inv.pdf', pdf(*pages))])
        A.log_email_processing(uid, msg['From'], msg['Subject'], '', 1, res)
        return res

    INV = ['Sample Supply Co', 'Invoice #: AB90210', 'Ship to: Ospry Pt', 'Total: $125.50']

    def results(self):
        return sorted(r[0] for r in self.q('SELECT result FROM po_rematch'))

    def test_matched_once_claude_is_back(self):
        self.assertEqual(self.arrives(self.INV)['matched'], 0)
        # Still out of credit: nothing recorded, tried again next time.
        self.assertEqual(A.rematch_after_outage(), {'tried': 0, 'matched': 0})
        self.assertEqual(self.results(), [])
        FakeClaude.error, FakeClaude.answers = None, {'AB90210': (7001, 'high')}
        self.assertEqual(A.rematch_after_outage(), {'tried': 1, 'matched': 1})
        po = self.q('SELECT status, invoice_number, invoice_cost, match_method, invoice_filename FROM po_requests')[0]
        self.assertEqual(po[:4], ('matched', 'AB90210', '125.50', 'Claude AI (re-matched)'))
        self.assertTrue(os.path.exists(os.path.join(A.app.config['UPLOAD_FOLDER'], po[4])))
        self.assertEqual(self.q('SELECT po_id, invoice_number, invoice_cost FROM invoices'), [(7001, 'AB90210', 125.5)])
        self.assertEqual(len(self.q("SELECT 1 FROM activity_log WHERE username='Claude re-match'")), 1)
        self.assertEqual(self.emails, [])
        calls = FakeClaude.calls
        A.rematch_after_outage()
        self.assertEqual(FakeClaude.calls, calls, 'each invoice is tried once')

    def test_pages_of_one_invoice_stay_together(self):
        self.arrives(self.INV, ['Sample Supply Co', 'Invoice #: AB90210', 'Page two', 'Total: $125.50'])
        FakeClaude.error, FakeClaude.answers = None, {'AB90210': (7001, 'medium')}
        self.assertEqual(A.rematch_after_outage(), {'tried': 1, 'matched': 1})
        import PyPDF2
        name = self.q('SELECT invoice_filename FROM po_requests')[0][0]
        self.assertEqual(len(PyPDF2.PdfReader(os.path.join(A.app.config['UPLOAD_FOLDER'], name)).pages), 2)
        self.assertEqual(len(self.q('SELECT 1 FROM invoices')), 1)

    def test_only_invoices_that_missed_claude(self):
        FakeClaude.error = None   # Claude answered: no match
        self.arrives(self.INV)
        FakeClaude.answers = {'AB90210': (7001, 'high')}
        self.assertEqual(A.rematch_after_outage(), {'tried': 0, 'matched': 0})
        self.assertEqual(self.q('SELECT status FROM po_requests'), [('awaiting_invoice',)])

    def test_left_alone_when_unsure_or_already_entered_or_the_po_is_newer(self):
        self.arrives(self.INV)
        self.arrives([x.replace('AB90210', 'AB90211') for x in self.INV], uid='m2')
        self.arrives([x.replace('AB90210', 'AB90212') for x in self.INV], uid='m3')
        self.q("INSERT INTO invoices (po_id, invoice_number) VALUES (1, 'ab90211')")   # somebody entered it by hand
        self.add_po(7002, 'Osprey Point', (datetime.now() + timedelta(hours=1)).strftime('%Y-%m-%d %H:%M:%S'))
        FakeClaude.error = None
        FakeClaude.answers = {'AB90210': (7001, 'low'), 'AB90211': (7001, 'high'), 'AB90212': (7002, 'high')}
        self.assertEqual(A.rematch_after_outage(), {'tried': 2, 'matched': 0})
        self.assertEqual(self.results(), ['already on a PO', 'no match', 'no match'])
        self.assertEqual({r[0] for r in self.q('SELECT status FROM po_requests')}, {'awaiting_invoice'})

    def test_two_invoices_never_land_on_one_po(self):
        self.arrives(self.INV)
        self.arrives([x.replace('AB90210', 'AB90213') for x in self.INV], uid='m2')
        self.add_po(7003, 'Osprey Point')
        FakeClaude.error, FakeClaude.answers = None, {'AB902': (7001, 'high')}
        self.assertEqual(A.rematch_after_outage(), {'tried': 2, 'matched': 1})
        self.assertEqual(len(self.q('SELECT 1 FROM invoices WHERE po_id=7001')), 1)

    def test_runs_with_the_hourly_check_even_without_new_mail(self):
        self.arrives(self.INV)
        FakeClaude.error, FakeClaude.answers = None, {'AB90210': (7001, 'high')}
        fetch = A.fetch_emails
        self.addCleanup(setattr, A, 'fetch_emails', fetch)
        A.fetch_emails = lambda: {'emails': [], 'diagnostics': {}}
        A._auto_check_po_emails_run()
        self.assertEqual(self.q('SELECT status FROM po_requests'), [('matched',)])


if __name__ == '__main__':
    unittest.main()
