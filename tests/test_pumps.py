"""
Tests for the Pumps app (pumps.py, pump_reports.py).

    python -m unittest tests.test_pumps -v

Runs against a throwaway database. Jobber and Claude are never called: Jobber
is replaced by a fake that records every request, and documents are "read"
from canned text. All names below are made up.
"""
import atexit
import inspect
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
import zipfile
import re
from datetime import date, datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix='pumps_test_')
os.environ.update(SECRET_KEY='test-secret-key-0123456789abcdef-pumps', DATA_DIR=TMP, PUMPS_AUTO_SCAN='false',
                  OPENCLAW_API_KEY='test-openclaw-key', WEBSITE_URL='https://office.example.com',
                  PUMPS_DIGEST_TO='office@stahlman-england.com', AR_FROM_EMAIL='office@stahlman-england.com')
os.environ.pop('ANTHROPIC_API_KEY', None)
os.environ.pop('JOBBER_API_TOKEN', None)

# The preview's sheet rows, to check they become items when the app starts.
_db = sqlite3.connect(os.path.join(TMP, 'po_requests.db'))
_db.execute('''CREATE TABLE IF NOT EXISTS pump_invoices (id INTEGER PRIMARY KEY AUTOINCREMENT, po_number TEXT,
               entry_date TEXT, vendor TEXT, job_name TEXT, description TEXT, approved_by TEXT,
               jobber_request_made TEXT, vendor_quote_amount REAL, vendor_invoice_amount REAL,
               vendor_invoice_number TEXT, sei_invoice_number TEXT, amount REAL, notes TEXT, month_tab TEXT,
               source TEXT, email_uid TEXT, created_at TEXT, updated_at TEXT)''')
_db.execute('''INSERT INTO pump_invoices (po_number, entry_date, vendor, job_name, description, vendor_quote_amount,
               vendor_invoice_amount, vendor_invoice_number) VALUES ('0290', '2026-06-03', 'Wettech',
               'Old Sheet Lakes HOA', 'Replace transducer', 900, 900, '28001')''')
_db.commit()
_db.close()

import app as A  # noqa: E402
import pumps as P  # noqa: E402
import pump_reports as R  # noqa: E402
from docx import Document  # noqa: E402

P.ANTHROPIC_API_KEY = ''
A.app.config['TESTING'] = True


def make_report(customer='Stahlman-Lakeside Pines HOA', location='Pump #2', tech='Casey Rivera'):
    """A Wettech-style Word report, laid out like the real ones."""
    d = Document()
    for line in ('Water Equipment Technologies of Southwest Florida LLC',
                 'State of Florida Certified Plumbing Contractor #CFC1429137',
                 '451 interstate Court - Sarasota, FL  34240',
                 'Phone 941-232-4629   FAX 941-371-5151      EMAIL wettec@verizon.net', ''):
        d.add_paragraph(line)
    d.add_paragraph('IRRIGATION PUMP SYSTEM REPORT')
    t = d.add_table(rows=1, cols=4)
    for cell, text in zip(t.rows[0].cells, ('DATE', '9-12-2026', 'TIME', '0930')):
        cell.text = text
    t = d.add_table(rows=1, cols=4)
    for cell, text in zip(t.rows[0].cells, ('CUSTOMER', customer, 'LOCATION', location)):
        cell.text = text
    t = d.add_table(rows=2, cols=2)
    t.rows[0].cells[0].text, t.rows[0].cells[1].text = '√', 'CHECK ALL ELECTRICAL CONNECTIONS'
    t.rows[1].cells[0].text, t.rows[1].cells[1].text = '√', 'CLEAN SCREENS'
    d.add_paragraph('COMMENTS:')
    c = d.add_table(rows=1, cols=1)
    p = c.rows[0].cells[0].paragraphs[0]
    p.add_run(f'{tech.split()[0]} found the intake screen clogged. ')
    p.add_run('Wettech recommends a new ')
    p.add_run('check valve. Call 941-232-4629.')
    sig = d.add_table(rows=1, cols=2)
    sig.rows[0].cells[0].text, sig.rows[0].cells[1].text = 'Service Technician Signature', tech
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def extraction(kind, number, po='', client='Lakeside Pines', subtotal=1000.0, tax=65.0, wo='', items=None):
    """What Claude hands back for a quote or bill."""
    items = items if items is not None else [
        {'name': 'Replace check valve', 'description': 'Furnish and install 6" check valve. As per quotation.',
         'quantity': 1, 'unit_price': subtotal, 'amount': subtotal, 'taxable': True, 'is_tax': False},
        {'name': 'Sales Tax 6.5%', 'description': 'Sales Tax 6.5%', 'quantity': None, 'unit_price': None,
         'amount': tax, 'taxable': False, 'is_tax': True}]
    return {'kind': kind, 'vendor': 'Wettech', 'doc_number': number, 'doc_date': '2026-09-20', 'po_number': po,
            'ordered_by': '', 'wo_number': wo, 'quote_reference': '', 'client_name': client, 'site': '',
            'category': 'repair', 'description': 'Replace check valve', 'line_items': items,
            'subtotal': subtotal, 'tax': tax, 'total': round(subtotal + tax, 2), 'notes': ''}


class FakeJobber:
    """Stands in for Jobber: records every query and answers the ones Pumps sends."""

    def __init__(self, invoice_status='draft', quote_status='draft', properties=None, clients=None, quote_lines=None,
                 invoice_notes=False):
        self.calls = []
        self.invoice_notes = invoice_notes
        self.clients = clients
        self.quote_lines = quote_lines or []
        self.invoice_status = invoice_status
        self.quote_status = quote_status
        self.properties = properties if properties is not None else [
            {'id': 'P1', 'address': {'street1': '100 Lakeside Dr', 'city': 'Naples'}}]

    def __call__(self, query, variables=None):
        P.check_mutation_allowed(query)  # the real guard still runs
        if '__type(name' in query and (variables or {}).get('n') == 'NoteAttachmentAttributes':
            return {'__type': {'inputFields': [{'name': n} for n in ('url', 'fileName', 'contentType')]}}
        self.calls.append((query, variables))
        if 'mutationType' in query:
            return {'__schema': {'mutationType': {'fields': [{'name': n, 'type': {}, 'args': []} for n in
                                                             (['invoiceCreateNote'] if self.invoice_notes else [])]}}}
        if 'invoiceCreateNote' in query:
            return {'invoiceCreateNote': {'invoiceNote': {'id': 'IN1'}, 'userErrors': []}}
        if 'invoiceCreate' in query:
            return {'invoiceCreate': {'invoice': {'id': 'INV1', 'invoiceNumber': 5001,
                                                  'invoiceStatus': self.invoice_status,
                                                  'jobberWebUri': 'https://secure.getjobber.com/invoices/1'},
                                      'userErrors': []}}
        if 'quoteCreate(' in query:
            return {'quoteCreate': {'quote': {'id': 'Q1', 'quoteNumber': 812, 'quoteStatus': self.quote_status,
                                              'jobberWebUri': 'https://secure.getjobber.com/quotes/1'},
                                    'userErrors': []}}
        if 'quote(id' in query:
            return {'quote': {'quoteNumber': 812, 'lineItems': {'nodes': self.quote_lines}}}
        if 'quoteCreateNote' in query:
            return {'quoteCreateNote': {'quoteNote': {'id': 'QN1'}, 'userErrors': []}}
        if 'client(id' in query:
            return {'client': {'id': variables['id'], 'name': 'Lakeside Pines HOA',
                               'properties': self.properties, 'jobs': {'nodes': []}}}
        if 'jobCreateNote' in query:
            if 'attachments' in json.dumps(variables):
                raise P.JobberError("Argument 'attachments' is invalid")
            return {'jobCreateNote': {'jobNote': {'id': 'NOTE1'}, 'userErrors': []}}
        if 'clients(' in query and self.clients is not None:
            return {'clients': {'nodes': self.clients}}
        if 'clients(' in query:
            return {'clients': {'nodes': [
                {'id': 'C1', 'name': 'Lakeside Pines HOA c/o Example Management', 'isLead': False, 'isArchived': False},
                {'id': 'C2', 'name': 'Lakeside Pines - Work Orders', 'isLead': True, 'isArchived': False}]}}
        return {}


class PumpsTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.texts = {}
        cls.extracts = {}
        cls._orig = (P.extract_text, P._claude_extract, P.jobber_gql)
        real_extract = P.extract_text

        def fake_extract(name, data):
            if name in cls.texts:
                return cls.texts[name]
            if name in cls.extracts:
                return f'Document text for {name}'
            return real_extract(name, data)
        P.extract_text = fake_extract
        P._claude_extract = lambda text, sender='', subject='', filename='': cls.extracts.get(filename)
        # OpenClaw is switched off for the office (PUMPS_OPENCLAW); these tests still cover what it could do.
        cls._openclaw = P.OPENCLAW_ENABLED
        P.OPENCLAW_ENABLED = True
        # Bills go to Christian at once here; test_bills_wait_five_business_days covers the wait.
        cls._pay_wait, P.PAY_WAIT_DAYS = P.PAY_WAIT_DAYS, 0

    @classmethod
    def tearDownClass(cls):
        P.extract_text, P._claude_extract, P.jobber_gql = cls._orig
        P.OPENCLAW_ENABLED = cls._openclaw
        P.PAY_WAIT_DAYS = cls._pay_wait
        # Removed when the whole run ends: other test files share the same app (and this folder).
        atexit.register(shutil.rmtree, TMP, True)

    def as_if_clicked(self):
        """Jobber is only changed by a person's click on its button (Oct 22 2026); tests of what those
        clicks do run as one - and with the automatic invoice that bill tests exercise."""
        saved_h = P._human_clicked
        P._human_clicked = lambda: True
        self.addCleanup(setattr, P, '_human_clicked', saved_h)
        saved = P.AUTO_DRAFT_INVOICES
        P.AUTO_DRAFT_INVOICES = True
        self.addCleanup(setattr, P, 'AUTO_DRAFT_INVOICES', saved)

    def setUp(self):
        self.c = A.app.test_client()
        A.app.config['WTF_CSRF_ENABLED'] = False
        with self.c.session_transaction() as s:
            s['username'], s['role'], s['full_name'] = 'office1', 'office', 'Office Tester'

    def draft(self, doc_id, **body):
        """The office clicks Draft quote."""
        return self.c.post(f'/pumps/api/docs/{doc_id}/quote', json=body).get_json()

    def upload(self, name, data=b'%PDF-1.4 fake', kind=None, case_id=None):
        if not name.endswith('.docx'):
            data = data + name.encode()  # a distinct file per name
        form = {'file': (io.BytesIO(data), name)}
        if kind:
            form['kind'] = kind
        if case_id:
            form['case_id'] = str(case_id)
        r = self.c.post('/pumps/api/docs', data=form, content_type='multipart/form-data')
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        return r.get_json()['results'][0]

    def case(self, cid):
        return self.c.get(f'/pumps/api/cases/{cid}').get_json()['case']

    # ── reports ─────────────────────────────────────────────────────────────
    def test_rebrand_report(self):
        out, info = R.rebrand_report(make_report())
        text = '\n'.join(R.read_report(out)['lines'])
        for gone in ('Water Equipment', 'Wettech', 'CFC1429137', '941-232-4629', 'wettec', 'Casey', 'Rivera',
                     'Stahlman-Lakeside', 'Technician Signature'):
            self.assertNotIn(gone.lower(), text.lower(), gone)
        self.assertIn('STAHLMAN – ENGLAND, INC.', text)
        self.assertIn('IRRIGATION PUMP SYSTEM REPORT', text)
        self.assertIn('Lakeside Pines HOA', text)
        self.assertIn('Our technician found the intake screen clogged', text)
        self.assertIn('Stahlman-England Irrigation recommends a new check valve', text)
        self.assertEqual(info['technicians_removed'], ['Casey Rivera'])
        self.assertEqual(info['leftovers'], [])
        # The letterhead's logo came along.
        self.assertTrue(any('image' in rel.reltype for rel in Document(io.BytesIO(out)).part.rels.values()))

    def test_rebrand_keeps_comments_sharing_the_technician_row(self):
        """University Village North (Oct 2026): the comments sat in the same table row as the technician's
        label and name, and the whole row was dropped. Only the label and name go now."""
        d = Document(io.BytesIO(make_report()))
        t = d.add_table(rows=1, cols=3)
        for i, v in enumerate(('COMMENTS: Pump #1 bearings are noisy, recommend replacing them before summer',
                               'TECHNICIAN', 'Dana Whitlock')):
            t.cell(0, i).text = v
        buf = io.BytesIO()
        d.save(buf)
        out, info = R.rebrand_report(buf.getvalue())
        text = '\n'.join(R.read_report(out)['lines'])
        self.assertIn('bearings are noisy, recommend replacing them', text)
        self.assertNotIn('Whitlock', text)
        self.assertNotIn('TECHNICIAN', text)
        self.assertIn('Dana Whitlock', info['technicians_removed'])

    def test_read_report_fields(self):
        f = R.read_report(make_report())
        self.assertEqual((f['customer'], f['location'], f['date']), ('Lakeside Pines HOA', 'Pump #2', '9-12-2026'))

    def test_report_upload_files_item_and_logs_to_jobber(self):
        res = self.upload('9-12 Lakeside Pines.docx', make_report(customer='Stahlman-Bayview Palms HOA'))
        self.assertEqual(res['kind'], 'report')
        case = self.case(res['case_id'])
        self.assertEqual(case['category'], 'maintenance')
        self.assertEqual(case['client_name'], 'Bayview Palms HOA')
        steps = {s['key']: s for s in case['step_list']}
        self.assertTrue(steps['work_done'].get('at'))
        self.assertTrue(steps['scheduled'].get('at'), 'work done implies it was scheduled')
        self.assertEqual(case['stage'], 'vendor_bill')
        # Branded file downloads with our name on it.
        r = self.c.get(f"/pumps/api/docs/{res['doc_id']}/file?version=branded")
        self.assertEqual(r.status_code, 200)
        self.assertIn('Stahlman-England', r.headers['Content-Disposition'])
        # Log it on a job; Jobber refuses the attachment, so it falls back to a link.
        fake = FakeJobber()
        P.jobber_gql = fake
        r = self.c.post(f"/pumps/api/docs/{res['doc_id']}/report_note",
                        json={'target_type': 'job', 'target_id': 'JOB9'})
        body = r.get_json()
        self.assertTrue(body['success'], body)
        self.assertFalse(body['note']['note_attached_file'])
        note_calls = [v for q, v in fake.calls if 'jobCreateNote' in q]
        self.assertEqual(len(note_calls), 2)
        self.assertNotIn('attachments', note_calls[-1]['input'])
        self.assertIn('Pump report - IRRIGATION PUMP SYSTEM REPORT', note_calls[-1]['input']['message'])
        message = note_calls[-1]['input']['message']
        for gone in ('Casey', 'Rivera', 'Wettech', 'Water Equipment', '941-232-4629', 'wettec', 'Stahlman-Bayview'):
            self.assertNotIn(gone, message)
        self.assertIn('Bayview Palms HOA', message)
        self.assertIn('Our technician found the intake screen clogged', message)
        steps = {s['key']: s for s in self.case(res['case_id'])['step_list']}
        self.assertTrue(steps['report_logged'].get('at'))

    def test_pebblebrook_reports_go_on_one_note(self):
        """Pebblebrook (Oct 2026): Wettech sends the irrigation pumps' report and the fountains' for the month
        as two files. Logging one puts both on one note, both files attached, as the office did July's on #8515."""
        a = self.upload('10-26 Stahlman Pebblebrooke IRR.docx',
                        make_report(customer='Stahlman-Pebblebrook HOA', location='Irrigation Pumps'))
        b = self.upload('10-26 Stahlman-Pebblebrooke Fountains.docx',
                        make_report(customer='Stahlman-Pebblebrook HOA', location='Lake Fountains'))
        fake = FakeJobber()
        P.jobber_gql = fake
        r = self.c.post(f"/pumps/api/docs/{a['doc_id']}/report_note", json={'target_type': 'job', 'target_id': 'J8515'})
        self.assertTrue(r.get_json()['success'], r.get_json())
        notes = [v for q, v in fake.calls if 'jobCreateNote' in q]
        self.assertEqual(len(notes[0]['input']['attachments']), 2, 'both files on the one note')
        self.assertEqual(notes[0]['input']['message'], 'October Pump Report')
        # Jobber here refuses attachments: the fallback note carries both reports' text.
        self.assertIn('Irrigation Pumps', notes[-1]['input']['message'])
        self.assertIn('Lake Fountains', notes[-1]['input']['message'])
        other = self.c.get(f"/pumps/api/docs/{b['doc_id']}").get_json()['doc']
        self.assertEqual(other['status'], 'done')
        self.assertEqual(other['jobber']['note_id'], 'NOTE1')
        # Logging it again (the notes were wrong and deleted) still puts both from the email on one note.
        conn = P._conn()
        conn.execute("UPDATE pump_docs SET email_uid='M1' WHERE id IN (?, ?)", (a['doc_id'], b['doc_id']))
        conn.commit()
        conn.close()
        fake.calls.clear()
        r = self.c.post(f"/pumps/api/docs/{b['doc_id']}/report_note", json={'target_type': 'job', 'target_id': 'J8515'})
        self.assertTrue(r.get_json()['success'], r.get_json())
        notes = [v for q, v in fake.calls if 'jobCreateNote' in q]
        self.assertEqual(len(notes[0]['input']['attachments']), 2, 'logged again: still both files')
        self.assertEqual(notes[0]['input']['message'], 'October Pump Report')
        # Its station pages never split into a note each.
        self.assertIsNone(P.section_targets({'client_name': 'Pebblebrook HOA', 'file_name': '10-26 Pebblebrooke.docx',
                                             'report_fields': {'lines': ['PUMP REPORT', 'LOCATION · Tot Lot',
                                                                         'PUMP REPORT', 'LOCATION · Nottingham']}}))
        # Another account's reports still get a note each.
        self.assertEqual(P.joint_reports(P._conn(), {'id': 0, 'client_name': 'Bayview Palms HOA', 'file_name': 'x.docx'}), [])

    def test_multi_page_report_like_spanish_wells(self):
        """Wettech's Spanish Wells report (Oct 2026): one page per pump, each with Wettech's letterhead,
        "CUSTOMER: Stahlman England", an empty comments box and the technician - rebranded on every page, then
        put on The Lake Club's "Quarterly Pump- 850" job as "October Pump Report"."""
        self.as_if_clicked()   # the Jobber mechanics, as when a person clicks its button
        from docx import Document
        d = Document()
        for pump in ('Pump #1', 'Pump #2', 'Pump #3', 'Pump #5'):
            for t in ('Water Equipment Technologies of Southwest Florida LLC',
                      'State of Florida Certified Plumbing Contractor #CFC1429137',
                      '451 Interstate Court - Sarasota, FL  34240',
                      'Phone 941-232-4629   FAX 941-371-5151      EMAIL wettec@verizon.net', '',
                      '                   IRRIGATION PUMP SYSTEM REPORT'):
                d.add_paragraph(t)
            t = d.add_table(rows=2, cols=4)
            t.rows[0].cells[2].text, t.rows[0].cells[3].text = 'DATE', '10-1-2026'
            for cell, text in zip(t.rows[1].cells, ('CUSTOMER', 'Stahlman England', 'LOCATION', pump)):
                cell.text = text
            t = d.add_table(rows=1, cols=2)
            t.rows[0].cells[0].text, t.rows[0].cells[1].text = '√', 'GREASE MOTOR BEARINGS'
            d.add_paragraph('COMMENTS:')
            d.add_table(rows=1, cols=1)
            t = d.add_table(rows=1, cols=2)
            t.rows[0].cells[0].text, t.rows[0].cells[1].text = 'SERVICE TECHNICIAN', 'Justin Burnett'
            d.add_paragraph('')
        buf = io.BytesIO()
        d.save(buf)
        out, info = R.rebrand_report(buf.getvalue())
        self.assertEqual(info['pages_rebranded'], 4)
        self.assertEqual(info['technicians_removed'], ['Justin Burnett'])
        self.assertEqual(info['leftovers'], [])
        doc = Document(io.BytesIO(out))
        text = '\n'.join(p.text for p in doc.paragraphs) + '\n'.join(
            c.text for t in doc.tables for r in t.rows for c in r.cells)
        for gone in ('Water Equipment', 'wettec', '941-', 'Sarasota', 'CFC1429137', 'Justin', 'Burnett',
                     'Stahlman England', 'CUSTOMER', 'TECHNICIAN', 'COMMENTS'):
            self.assertNotIn(gone.lower(), text.lower(), gone)
        self.assertEqual(text.count('STAHLMAN – ENGLAND, INC.'), 4, 'our letterhead on every page')
        self.assertEqual(sum(1 for p in doc.paragraphs if p.paragraph_format.page_break_before), 3)
        for pump in ('Pump #1', 'Pump #2', 'Pump #3', 'Pump #5'):
            self.assertIn(pump, text)
        self.assertNotIn('   IRRIGATION', '\n'.join(p.text for p in doc.paragraphs))
        # Into the app and onto The Lake Club's job, with no one choosing anything.
        fake = FakeJobber()
        P.jobber_gql = fake
        P.JOBBER_STATIC_TOKEN, saved = 'test-token', P.JOBBER_STATIC_TOKEN
        try:
            res = P.ingest_document('10-26  Spanish Wells.docx', buf.getvalue(), source='email', actor='email scan',
                                    email={'uid': 'sw-1', 'from': 'office@stahlman-england.com',
                                           'subject': 'FW: Inv 29099', 'preview': ''})
        finally:
            P.JOBBER_STATIC_TOKEN = saved
        self.assertEqual((res['kind'], res['review']), ('report', ''), res)
        got = self.c.get(f"/pumps/api/docs/{res['doc_id']}").get_json()['doc']
        self.assertEqual(got['client_name'], 'Spanish Wells')
        notes = [v for q, v in fake.calls if 'jobCreateNote' in q]
        self.assertTrue(notes, res)
        self.assertEqual(notes[0]['id'], 'Z2lkOi8vSm9iYmVyL0pvYi80MTQyMDAxOA==', 'job #1609 Quarterly Pump- 850')
        self.assertEqual(notes[0]['input']['message'], 'October Pump Report')
        att = notes[0]['input'].get('attachments') or []
        # The PDF where the server can make one (LibreOffice), else the Word file.
        if self.c.get(f"/pumps/api/docs/{res['doc_id']}/file?version=branded_pdf").status_code == 200:
            self.assertEqual((att[0]['fileName'], att[0]['contentType']), ('10-26  Spanish Wells.pdf', 'application/pdf'))
        else:
            self.assertEqual(att[0]['fileName'], '10-26  Spanish Wells.docx')
        # Jobber names the file from the link (it ignores fileName), so the link ends with the name.
        self.assertTrue(att[0]['url'].endswith('/10-26%20%20Spanish%20Wells' + os.path.splitext(att[0]['fileName'])[1]),
                        att[0]['url'])
        self.assertEqual(res['auto_note']['target'], 'The Lake Club #1609 Quarterly Pump- 850')
        # Not in Jobber after all (Lely, Oct 2026: the first try didn't take): the same email sent again tries again.
        conn = P._conn()
        conn.execute("UPDATE pump_docs SET jobber='{}' WHERE id=?", (res['doc_id'],))
        conn.commit()
        conn.close()
        fake.calls.clear()
        P.JOBBER_STATIC_TOKEN, saved = 'test-token', P.JOBBER_STATIC_TOKEN
        try:
            again = P.ingest_document('10-26  Spanish Wells.docx', buf.getvalue(), source='email', actor='email scan',
                                      email={'uid': 'sw-2', 'from': 'office@stahlman-england.com',
                                             'subject': 'FW: Inv 29099', 'preview': ''})
        finally:
            P.JOBBER_STATIC_TOKEN = saved
        self.assertEqual((again['doc_id'], again.get('skipped')), (res['doc_id'], 'already have this file'), again)
        self.assertTrue(again['auto_note'].get('note_id'), again)
        self.assertTrue([v for q, v in fake.calls if 'jobCreateNote' in q])
        # Kept in the app by year.
        lib = self.c.get('/pumps/api/reports?year=2026').get_json()
        row = [r for r in lib['reports'] if r['id'] == res['doc_id']][0]
        self.assertEqual((row['date'], row['site'], row['jobber']['logged'], row['jobber']['title']),
                         ('2026-10-01', 'Spanish Wells', True, 'October Pump Report'))
        self.assertIn('2026', lib['years'])

    # ── quotes, bills, issues ───────────────────────────────────────────────
    def test_quote_then_matching_bill_checks_itself(self):
        self.extracts['q-0322.pdf'] = extraction('quote', 'Q-77', po='PO322', subtotal=1500)
        self.extracts['b-0322.pdf'] = extraction('bill', '29100', po='0322', subtotal=1500, tax=97.5)
        q = self.upload('q-0322.pdf')
        b = self.upload('b-0322.pdf')
        self.assertEqual(q['case_id'], b['case_id'], 'bill filed by PO number onto the quote\'s item')
        case = self.case(b['case_id'])
        self.assertEqual(case['compare']['state'], 'match')
        steps = {s['key']: s for s in case['step_list']}
        self.assertTrue(steps['bill_checked'].get('at'))
        self.assertEqual([i for i in case['issues'] if not i['resolved_at']], [])

    def test_bill_saying_a_quote_is_needed_puts_it_on_the_watchlist(self):
        """A bill that says more work needs a quote ("bearings worn - quote to
        follow") puts that work on the watchlist, waiting on the vendor's quote."""
        ex = extraction('bill', '29950', po='PO9950', client='Heron Bay', subtotal=300)
        ex['notes'] = 'Bearings on pump #2 are worn - quote to follow for replacement.'
        self.extracts['b-qneed.pdf'] = ex
        b = self.upload('b-qneed.pdf')
        conn = P._conn()
        try:
            new = [dict(r) for r in conn.execute("SELECT * FROM pump_cases WHERE source='bill' AND client_name=?",
                                                 ('Heron Bay',))]
            billed = dict(conn.execute('SELECT * FROM pump_cases WHERE id=?', (b['case_id'],)).fetchone())
            # Filing the same bill again doesn't add a second one.
            P.file_document(conn, b['doc_id'] if 'doc_id' in b else b['id'], 'Pumps')
            again = conn.execute("SELECT COUNT(*) FROM pump_cases WHERE source='bill' AND client_name=?",
                                 ('Heron Bay',)).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(len(new), 1)
        job = new[0]
        self.assertNotEqual(job['id'], billed['id'])
        self.assertEqual(job['stage'], 'vendor_quote')
        self.assertEqual(job['vendor'], 'Wettech')
        self.assertIn('quote to follow', job['title'])
        self.assertEqual(job['po_number'], '', "the billed job's PO stays with the billed job")
        self.assertEqual(again, 1)
        open_ids = [c['id'] for c in self.c.get('/pumps/api/cases?status=open').get_json()['cases']]
        self.assertIn(job['id'], open_ids)
        events = [e['action'] for e in self.case(b['case_id'])['events']]
        self.assertIn('quote needed', events)

    def test_bill_as_per_quotation_adds_nothing_to_the_watchlist(self):
        self.extracts['b-qnone.pdf'] = extraction('bill', '29951', po='PO9951', client='Osprey Point', subtotal=300)
        self.upload('b-qnone.pdf')
        conn = P._conn()
        try:
            n = conn.execute("SELECT COUNT(*) FROM pump_cases WHERE source='bill' AND client_name='Osprey Point'"
                             ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(n, 0)

    def test_draft_invoice_todo_says_what_kind_of_bill_it_is(self):
        """Caymas (Oct 2026): the Draft invoice to-do says what the bill is for -
        the month's maintenance with no quote, quoted work, or no quote on file."""
        maint = extraction('bill', '29132', po='PO9132', client='Caymas Irrigation', subtotal=125, tax=0, items=[
            {'name': 'Maintenance', 'description': 'Service to perform irrigation pump maintenance OCTOBER 2026. '
             'As per quotation.', 'quantity': 1, 'unit_price': 125, 'amount': 125, 'taxable': False,
             'is_tax': False}])
        maint['description'] = 'Irrigation pump maintenance'
        self.extracts['b-kind-maint.pdf'] = maint
        self.extracts['q-kind.pdf'] = extraction('quote', 'Q-9133', po='PO9133', client='Pelican Marsh', subtotal=800)
        self.extracts['b-kind-quoted.pdf'] = extraction('bill', '29133', po='PO9133', client='Pelican Marsh',
                                                        subtotal=800)
        self.extracts['b-kind-none.pdf'] = extraction('bill', '29134', po='PO9134', client='Bay Colony', subtotal=400)
        m = self.upload('b-kind-maint.pdf')
        self.upload('q-kind.pdf')
        q = self.upload('b-kind-quoted.pdf')
        n = self.upload('b-kind-none.pdf')
        bills = {d['id']: d for d in self.c.get('/pumps/api/summary').get_json()['queue']['bills_to_draft']}
        self.assertEqual(bills[m['doc_id']]['bill_kind'], 'October maintenance · no quote')
        self.assertEqual(bills[q['doc_id']]['bill_kind'], 'Quoted work · quote #Q-9133')
        self.assertEqual(bills[n['doc_id']]['bill_kind'], 'No quote on file')
        page = self.c.get('/pumps').get_data(as_text=True)
        self.assertIn('See vendor invoice', page)

    def test_bill_over_quote_is_a_todo_to_check_with_the_vendor(self):
        """The client is invoiced what they approved; a bill that differs from
        Wettech's quote is a to-do to check with Tom, not a hold."""
        self.extracts['q-0400.pdf'] = extraction('quote', 'Q-80', po='PO400', client='Heron Bay', subtotal=2000)
        self.extracts['b-0400.pdf'] = extraction('bill', '29200', po='PO 400', client='Heron Bay', subtotal=2250)
        self.upload('q-0400.pdf')
        b = self.upload('b-0400.pdf')
        case = self.case(b['case_id'])
        self.assertEqual(case['compare']['state'], 'over')
        self.assertEqual([i for i in case['issues'] if not i['resolved_at']], [])
        self.assertTrue({s['key']: s for s in case['step_list']}['bill_checked'].get('at'))
        todos = self.c.get('/pumps/api/summary').get_json()['queue']['todos']
        t = [t for t in todos if t['link'].get('case_id') == b['case_id']]
        self.assertEqual(len(t), 1)
        self.assertIn('Check with Tom', t[0]['title'])
        self.assertIn('$250.00 more than their quote $2,000.00', t[0]['detail'])
        self.assertIn('tomm@wettec.biz', t[0]['detail'])

    def test_sheet_bill_amount_is_checked(self):
        cid = self.c.post('/pumps/api/sheet/save', json={'month': 'October 2026', 'client_name': 'Egret Run',
                                                          'vendor_quote_amount': '700',
                                                          'vendor_bill_amount': '760'}).get_json()['id']
        case = self.case(cid)
        self.assertEqual(case['compare']['state'], 'over')
        todos = self.c.get('/pumps/api/summary').get_json()['queue']['todos']
        self.assertTrue(any(t['link'].get('case_id') == cid and 'Check with' in t['title'] for t in todos))

    def test_bill_without_quote_raises_issue(self):
        self.extracts['b-noquote.pdf'] = extraction('bill', '29300', client='Coral Isles', subtotal=500)
        b = self.upload('b-noquote.pdf')
        case = self.case(b['case_id'])
        self.assertEqual(case['compare']['state'], 'no_quote')
        self.assertTrue(any(i['kind'] == 'no_quote' and not i['resolved_at'] for i in case['issues']))

    def test_bill_matched_by_client_name(self):
        self.extracts['q-name.pdf'] = extraction('quote', 'Q-90', client='The Reserve at Glenwood', subtotal=800)
        self.extracts['b-name.pdf'] = extraction('bill', '29400', client='Reserve at Glenwood - Lee County',
                                                 subtotal=800)
        q = self.upload('q-name.pdf')
        b = self.upload('b-name.pdf')
        self.assertEqual(q['case_id'], b['case_id'])

    def test_unread_bill_waits_in_inbox_for_review(self):
        self.texts['scan.pdf'] = ''
        res = self.upload('scan.pdf', kind='bill')
        self.assertIsNone(res['case_id'])
        self.assertIn('enter the details by hand', res['review'])
        self.c.patch(f"/pumps/api/docs/{res['doc_id']}", json={'client_name': 'Palm Cove', 'subtotal': 300,
                                                                'total': 319.5, 'doc_number': '29500', 'file': True})
        doc = self.c.get(f"/pumps/api/docs/{res['doc_id']}").get_json()['doc']
        self.assertTrue(doc['case_id'])

    def test_read_again_once_claude_is_back(self):
        # Claude is switched on but down: the basic reader marks both for review and leaves them in the Inbox.
        P.USE_CLAUDE, use = True, P.USE_CLAUDE
        self.addCleanup(setattr, P, 'USE_CLAUDE', use)
        for name in ('Inv_29041_from_Water_Equipment.pdf', 'Inv_29042_from_Water_Equipment.pdf'):
            self.texts[name] = 'INVOICE\nWater Equipment Technologies\nTotal $1,200.00'
        a = self.upload('Inv_29041_from_Water_Equipment.pdf')
        b = self.upload('Inv_29042_from_Water_Equipment.pdf')
        for res in (a, b):
            self.assertIsNone(res['case_id'])
            self.assertIn('without Claude', res['review'])
        # Claude is back.
        for name, num in (('Inv_29041_from_Water_Equipment.pdf', '29041'), ('Inv_29042_from_Water_Equipment.pdf', '29042')):
            self.extracts[name] = extraction('bill', num, po='PO950', client='Osprey Point', subtotal=1126.76)
            self.texts.pop(name)
        r = self.c.post(f"/pumps/api/docs/{a['doc_id']}/reread", json={})
        body = r.get_json()
        self.assertTrue(body['success'], body)
        self.assertEqual(body['kind'], 'bill')
        self.assertTrue(body['case_id'], 'filed onto an item once read cleanly')
        doc = self.c.get(f"/pumps/api/docs/{a['doc_id']}").get_json()['doc']
        self.assertEqual((doc['extracted_by'], doc['review_reason'], doc['doc_number']), ('claude', '', '29041'))
        self.assertEqual(self.case(body['case_id'])['vendor_bill_number'], '29041')
        # Already on an item: not read again over the office's work.
        self.assertEqual(self.c.post(f"/pumps/api/docs/{a['doc_id']}/reread", json={}).status_code, 400)
        # The next scan picks up the rest by itself.
        done = P.reread_pending('test')
        self.assertIn(b['doc_id'], [d['doc_id'] for d in done])
        self.assertTrue(self.c.get(f"/pumps/api/docs/{b['doc_id']}").get_json()['doc']['case_id'])

    def test_wettech_letter_quote(self):
        """Wettech quotes are Word letters: "RE: The Carlise", one "Your Cost" price that includes sales tax."""
        from docx import Document
        d = Document()
        for t in ('of Southwest Florida LLC', 'State of Florida Certified Plumbing Contractor', '#CFC1429137',
                  'Phone 941-232-4629   FAX 941-371-5151', 'Email: wettec@verizon.net', 'October 5, 2026',
                  'Stahlman England', 'Attn: Andrea',
                  'RE: The Carlise', 'We are pleased to quote you on the following services',
                  'Field service to check out pump station, found pipe had melted at the fitting going into the pump '
                  'suction.  Field service to pull and inspect suction line, clean screen and reinstall.',
                  'Your Cost --------------- $ 1158.99', 'Price includes Sales tax and in freight',
                  'Terms: Net 10 days', 'Thank You', 'H. H. (Tom) Morgan III'):
            d.add_paragraph(t)
        buf = io.BytesIO()
        d.save(buf)
        res = self.upload('Carslie Back Station .docx', data=buf.getvalue())
        self.assertEqual(res['kind'], 'quote', 'a quote letter, not a pump report')
        doc = self.c.get(f"/pumps/api/docs/{res['doc_id']}").get_json()['doc']
        self.assertEqual((doc['vendor'], doc['client_name'], doc['doc_date']), ('Wettech', 'The Carlise', '2026-10-05'))
        self.assertEqual((doc['subtotal'], doc['total']), (None, 1158.99))
        self.assertEqual(len(doc['line_items']), 1)
        line = doc['quote_suggestion']['line_items'][0]
        self.assertEqual(line['unit_price'], 1506.0, 'Simon quoted $1,506.69 in Jobber quote 9136 - whole dollars now')
        self.assertEqual(line['name'], 'Service Proposal Amount')
        self.assertFalse(line['taxable'], 'tax is already in the price - Jobber must not add it again')
        # Claude's reading of the same letter is cleaned up the same way.
        x = P._clean_extraction(extraction('quote', '', client='The Carlise', subtotal=1158.99, tax=0, items=[
            {'name': 'Suction line repair', 'description': 'Field service...', 'quantity': 1, 'unit_price': 1158.99,
             'amount': 1158.99, 'taxable': True, 'is_tax': False}]) | {'tax': None, 'subtotal': None, 'total': None,
                                                                       'tax_included': True})
        self.assertEqual((x['subtotal'], x['total'], x['line_items'][0]['taxable']), (None, 1158.99, False))

    def test_same_file_twice_is_skipped(self):
        self.extracts['dup.pdf'] = extraction('quote', 'Q-91', client='Dup Lakes', subtotal=100)
        first = self.upload('dup.pdf')
        # Not in Jobber yet: the same file again is read again, not filed twice.
        again = self.upload('dup.pdf')
        self.assertTrue(again.get('read_again'))
        self.assertEqual(again['doc_id'], first['doc_id'])
        # Once the office has corrected it by hand, a resend leaves it alone.
        self.c.patch(f"/pumps/api/docs/{first['doc_id']}", json={'total': 107.5})
        self.assertIn('already have', self.upload('dup.pdf').get('skipped', ''))

    # ── Jobber: drafts only, never sent ──────────────────────────────────────
    def test_guard_blocks_everything_but_drafts_and_notes(self):
        self.as_if_clicked()   # the Jobber mechanics, as when a person clicks its button
        for q in ('mutation { invoiceSend(invoiceId: "1") { invoice { id } } }',
                  'mutation M($id: EncodedId!) { invoiceMarkAsSent(id: $id) { invoice { id } } }',
                  'mutation { x: invoiceMarkAsSent(id: "1") { invoice { id } } }',
                  'mutation { invoiceCreate(input: {}) { invoice { id } } quoteSend(quoteId: "1") { quote { id } } }',
                  'mutation { clientDelete(clientId: "1") { userErrors { message } } }'):
            with self.assertRaises(P.JobberError, msg=q):
                P.check_mutation_allowed(q)
        P.check_mutation_allowed(P.INVOICE_CREATE)
        P.check_mutation_allowed(P.QUOTE_CREATE)
        P.check_mutation_allowed('query { clients(first: 1) { nodes { id } } }')
        for target in P.NOTE_MUTATION.values():
            P.check_mutation_allowed(f'mutation N($id: EncodedId!, $input: {target[2]}!) {{ {target[0]}({target[1]}: $id, '
                                     f'input: $input) {{ {target[3]} {{ id }} userErrors {{ message }} }} }}')

    def test_no_send_mutation_anywhere_in_the_code(self):
        for name in ('pumps.py', 'pump_reports.py', 'pumps_page.py'):
            with open(os.path.join(ROOT, name)) as f:
                src = f.read()
            for word in ('invoiceSend', 'quoteSend', 'sendInvoice'):
                self.assertNotIn(word, src, f'{word} in {name}')
            # invoiceMarkAsSent may only be named in comments, never in a query.
            self.assertNotRegex(src, r"['\"][^'\"]*invoiceMarkAsSent", name)

    def test_draft_invoice_from_bill(self):
        self.extracts['q-0500.pdf'] = extraction('quote', 'Q-95', po='PO500', client='Lakeside Pines', subtotal=1803.81)
        self.extracts['b-0500.pdf'] = extraction('bill', '29600', po='PO500', client='Lakeside Pines',
                                                 subtotal=1803.81, tax=117.25)
        self.upload('q-0500.pdf')
        b = self.upload('b-0500.pdf')
        fake = FakeJobber()
        P.jobber_gql = fake
        r = self.c.post(f"/pumps/api/docs/{b['doc_id']}/invoice", json={})
        body = r.get_json()
        self.assertTrue(body['success'], body)
        self.assertEqual(body['invoice']['invoice_status'], 'draft')
        creates = [v for q, v in fake.calls if 'invoiceCreate' in q]
        self.assertEqual(len(creates), 1)
        inp = creates[0]['input']
        self.assertEqual(inp['clientId'], 'C1', 'the clear best client, not the work-orders lead')
        self.assertEqual(len(inp['lineItems']), 1, 'sales tax line left off')
        # No Jobber quote to copy: one line, the bill before tax plus 30%.
        self.assertEqual((inp['lineItems'][0]['name'], inp['lineItems'][0]['unitPrice']), ('Service Proposal Amount', 2345.0), 'whole dollars, rounded up')
        self.assertNotIn('quotation', inp['lineItems'][0]['description'].lower())
        self.assertEqual(inp['tax'], {'taxCalculationMethod': 'EXCLUSIVE'})
        self.assertFalse(any(word in q for q, _ in fake.calls for word in ('Send', 'MarkAsSent')))
        case = self.case(b['case_id'])
        self.assertEqual(case['sei_invoice_number'], '5001')
        self.assertTrue({s['key']: s for s in case['step_list']}['invoice_drafted'].get('at'))
        # A second draft for the same bill is refused.
        r = self.c.post(f"/pumps/api/docs/{b['doc_id']}/invoice", json={'client_id': 'C1'})
        self.assertEqual(r.status_code, 400)

    def test_sub_quote_goes_on_the_jobber_invoice(self):
        """Oct 2026: the sub's quote is noted on our Jobber invoice for later -
        on the invoice when Jobber takes invoice notes, else the client."""
        self.addCleanup(setattr, P, '_SCHEMA_CACHE', {})
        for n, notes in ((1, True), (2, False)):
            self.extracts[f'q-07{n}0.pdf'] = extraction('quote', f'Q-7{n}', po=f'PO7{n}', client='Lakeside Pines')
            self.extracts[f'b-07{n}0.pdf'] = extraction('bill', f'307{n}', po=f'PO7{n}', client='Lakeside Pines')
            self.upload(f'q-07{n}0.pdf')
            b = self.upload(f'b-07{n}0.pdf')
            fake = FakeJobber(invoice_notes=notes)
            P.jobber_gql, P._SCHEMA_CACHE = fake, {}
            body = self.c.post(f"/pumps/api/docs/{b['doc_id']}/invoice", json={}).get_json()
            self.assertTrue(body['success'], body)
            target = 'invoiceCreateNote' if notes else 'clientCreateNote'
            made = [v for q, v in fake.calls if target in q]
            # The sub's quote, then the vendor's invoice itself (Oct 2026), each once.
            self.assertEqual(len(made), 2, target)
            self.assertIn(f'Wettech quote #Q-7{n}', made[0]['input']['message'])
            self.assertIn(f'Wettech invoice #307{n}', made[1]['input']['message'])
            self.assertEqual({m['id'] for m in made}, {'INV1' if notes else 'C1'})
            if not notes:
                self.assertIn('For invoice #5001', made[0]['input']['message'])
            actions = [e['action'] for e in self.case(b['case_id'])['events']]
            self.assertIn('sub quote on invoice', actions)
            self.assertIn('vendor invoice on our invoice', actions)

    def test_job_list_carries_the_jobber_account_name(self):
        cases = [{'id': 9001, 'client_name': 'Huntington #6', 'jobber': {'job': {'id': 'JACC1', 'number': '14604'}}},
                 {'id': 9002, 'client_name': 'Huntington', 'jobber': {'client': {'id': 'CACC', 'name': 'Huntington Lakes HOA'}}},
                 {'id': 9003, 'client_name': 'Annas Place', 'jobber': {}}]
        conn = P._conn()
        try:
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, client_id, client_name) "
                         "VALUES ('JACC1', 'job', '14604', 'CACC', 'Huntington Lakes HOA')")
            P.add_account_names(conn, cases)
            conn.execute("DELETE FROM pump_jobber_items WHERE jobber_id='JACC1'")
            conn.commit()
        finally:
            conn.close()
        self.assertEqual([c['account_name'] for c in cases], ['Huntington Lakes HOA', 'Huntington Lakes HOA', 'Annas Place'])

    def test_two_bills_on_one_jobber_invoice(self):
        """Huntington Lakes (Oct 2026): Wettech #29259 ($150) and #29260 ($477), billed on one Jobber invoice and job.
        Drafting one offers the other; ticked, it's on the same invoice, and both bills are invoiced (not paid)."""
        self.addCleanup(setattr, P, '_SCHEMA_CACHE', {})
        self.extracts['b-hl1.pdf'] = extraction('bill', '29259', client='Huntington Lakes', subtotal=150, tax=0)
        self.extracts['b-hl2.pdf'] = extraction('bill', '29260', client='Huntington Lakes', subtotal=477, tax=0)
        a, b = self.upload('b-hl1.pdf'), self.upload('b-hl2.pdf')
        d = self.c.get(f"/pumps/api/docs/{a['doc_id']}").get_json()['doc']
        others = {o['doc_number']: o for o in d['other_bills']}
        self.assertIn('29260', others)
        fake = FakeJobber()
        P.jobber_gql, P._SCHEMA_CACHE = fake, {}
        lines = [{'name': 'Service', 'description': 'Field service', 'quantity': 1, 'unit_price': 195.0, 'taxable': False},
                 {'name': 'Repair', 'description': 'Repair', 'quantity': 1, 'unit_price': 620.1, 'taxable': False}]
        body = self.c.post(f"/pumps/api/docs/{a['doc_id']}/invoice",
                           json={'client_id': 'C1', 'line_items': lines, 'subject': 'Pump service', 'job_id': '',
                                 'also_doc_ids': [b['doc_id']]}).get_json()
        self.assertTrue(body['success'], body)
        self.assertEqual(len([q for q, v in fake.calls if 'invoiceCreate(' in q]), 1, 'one invoice')
        self.assertEqual(body['invoice']['also'], [b['doc_id']])
        for x in (a, b):
            case = self.case(x['case_id'])
            self.assertEqual(case['sei_invoice_number'], '5001')
            self.assertTrue({s['key']: s for s in case['step_list']}['invoice_drafted'].get('at'))
            self.assertFalse(case.get('vendor_paid_on'))
        # Invoiced now: not offered again.
        d = self.c.get(f"/pumps/api/docs/{a['doc_id']}").get_json()['doc']
        self.assertNotIn('29260', [o['doc_number'] for o in d.get('other_bills') or []])

    def test_non_draft_status_from_jobber_raises_issue(self):
        self.extracts['b-0600.pdf'] = extraction('bill', '29700', po='PO600', client='Sunset Cove', subtotal=400)
        b = self.upload('b-0600.pdf')
        P.jobber_gql = FakeJobber(invoice_status='awaiting_payment')
        body = self.c.post(f"/pumps/api/docs/{b['doc_id']}/invoice", json={'client_id': 'C9'}).get_json()
        self.assertTrue(body['success'], body)
        self.assertTrue(any(i['kind'] == 'not_draft' and not i['resolved_at'] for i in self.case(b['case_id'])['issues']))

    def test_draft_invoice_is_net_30(self):
        self.extracts['b-0630.pdf'] = extraction('bill', '29730', po='PO630', client='Sunset Cove', subtotal=400)
        b = self.upload('b-0630.pdf')

        class Net30Jobber(FakeJobber):
            reject_terms = False

            def __call__(self, query, variables=None):
                if '__type' in query:
                    n = variables['n']
                    if n == 'InvoiceCreateAttributes':
                        return {'__type': {'inputFields': [{'name': 'dueDetails', 'type': {
                            'kind': 'NON_NULL', 'ofType': {'kind': 'INPUT_OBJECT', 'name': 'InvoiceDueDetailsAttributes'}}}]}}
                    if n == 'InvoiceDueDetailsAttributes':
                        return {'__type': {'inputFields': [{'name': 'netTerms', 'type': {
                            'kind': 'ENUM', 'name': 'InvoiceNetTermsEnum'}}]}}
                    if n == 'InvoiceNetTermsEnum':
                        return {'__type': {'kind': 'ENUM', 'enumValues': [
                            {'name': 'DUE_ON_RECEIPT'}, {'name': 'NET_15'}, {'name': 'NET_30'}, {'name': 'NET_45'}]}}
                    return {'__type': {}}
                if 'invoiceCreate' in query and self.reject_terms and variables['input']['dueDetails']:
                    raise P.JobberError('Variable $input dueDetails is invalid')
                return super().__call__(query, variables)

        P._SCHEMA_CACHE.clear()
        fake = P.jobber_gql = Net30Jobber()
        try:
            body = self.c.post(f"/pumps/api/docs/{b['doc_id']}/invoice", json={'client_id': 'C9'}).get_json()
            self.assertTrue(body['success'], body)
            sent = [v for q, v in fake.calls if 'invoiceCreate' in q][-1]['input']
            self.assertEqual(sent['dueDetails'], {'netTerms': 'NET_30'})
            # The invoice's amount in Jobber (with the client's tax) shows on the item once synced.
            inv_id = self.case(b['case_id'])['jobber']['invoice']['id']
            conn = P._conn()
            try:
                conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, status, total) "
                             "VALUES (?, 'invoice', '5001', 'draft', 556.4)", (inv_id,))
                P._follow_invoices(conn)
                conn.commit()
            finally:
                conn.close()
            self.assertEqual(self.case(b['case_id'])['jobber']['invoice']['total'], 556.4)
            # If Jobber won't take the terms, the draft is still made with its defaults.
            self.extracts['b-0631.pdf'] = extraction('bill', '29731', po='PO631', client='Sunset Cove', subtotal=400)
            b2 = self.upload('b-0631.pdf')
            fake.reject_terms = True
            body = self.c.post(f"/pumps/api/docs/{b2['doc_id']}/invoice", json={'client_id': 'C9'}).get_json()
            self.assertTrue(body['success'], body)
        finally:
            P._SCHEMA_CACHE.clear()

    def test_ambiguous_client_asks_a_person(self):
        self.extracts['b-amb.pdf'] = extraction('bill', '29800', client='Twin Oaks', subtotal=100)
        b = self.upload('b-amb.pdf')

        def two_equal(query, variables=None):
            return {'clients': {'nodes': [{'id': 'X1', 'name': 'Twin Oaks North'}, {'id': 'X2', 'name': 'Twin Oaks South'}]}}
        P.jobber_gql = two_equal
        r = self.c.post(f"/pumps/api/docs/{b['doc_id']}/invoice", json={})
        self.assertEqual(r.status_code, 409)
        self.assertTrue(r.get_json()['needs_client'])

    def test_draft_quote_from_vendor_quote(self):
        self.extracts['q-0800.pdf'] = extraction('quote', 'Q-120', po='PO800', client='Lakeside Pines', subtotal=2450)
        q = self.upload('q-0800.pdf')
        cid = q['case_id']
        queue = self.c.get('/pumps/api/summary').get_json()['queue']
        self.assertIn(q['doc_id'], [d['id'] for d in queue['quotes_to_draft']])
        fake = FakeJobber()
        P.jobber_gql = fake
        body = self.c.post(f"/pumps/api/docs/{q['doc_id']}/quote", json={}).get_json()
        self.assertTrue(body['success'], body)
        self.assertEqual(body['quote']['quote_status'], 'draft')
        creates = [v for qq, v in fake.calls if 'quoteCreate(' in qq]
        self.assertEqual(len(creates), 1)
        attrs = creates[0]['attributes']
        self.assertEqual(attrs['clientId'], 'C1', 'the clear best client, not the work-orders lead')
        self.assertEqual(attrs['propertyId'], 'P1', "the client's only property")
        self.assertEqual(len(attrs['lineItems']), 1, 'sales tax line left off')
        self.assertEqual(attrs['lineItems'][0]['unitPrice'], 3185.0, "Wettech's price plus 30%")
        self.assertEqual(attrs['lineItems'][0]['name'], 'Service Proposal Amount')
        self.assertNotIn('quotation', attrs['lineItems'][0]['description'].lower())
        self.assertTrue(attrs['title'].startswith('Proposal'))
        notes = [v for qq, v in fake.calls if 'quoteCreateNote' in qq]
        self.assertEqual(notes[0]['id'], 'Q1', "Wettech's quote is saved as a note on our quote")
        self.assertFalse(any(word in qq for qq, _ in fake.calls for word in ('Send', 'MarkAsSent')))
        case = self.case(cid)
        self.assertEqual(case['jobber']['quote']['number'], '812')
        steps = {s['key']: s for s in case['step_list']}
        self.assertFalse(steps['client_quote'].get('at'), 'a draft is not "sent to client"')
        queue = self.c.get('/pumps/api/summary').get_json()['queue']
        self.assertNotIn(q['doc_id'], [d['id'] for d in queue['quotes_to_draft']])
        # A second draft for the same vendor quote is refused.
        r = self.c.post(f"/pumps/api/docs/{q['doc_id']}/quote", json={'client_id': 'C1', 'property_id': 'P1'})
        self.assertEqual(r.status_code, 400)
        # When the office sends it from Jobber, and the client approves, the steps tick themselves.
        conn = P._conn()
        try:
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, updated_at) "
                         "VALUES ('Q1', 'quote', '812', 'Pump service', 'awaiting_response', '2026-10-03T10:00:00Z')")
            P._follow_quotes(conn)
            conn.commit()
        finally:
            conn.close()
        steps = {s['key']: s for s in self.case(cid)['step_list']}
        self.assertEqual(steps['client_quote'].get('at'), '2026-10-03')
        self.assertFalse(steps['client_approved'].get('at'))
        conn = P._conn()
        try:
            conn.execute("UPDATE pump_jobber_items SET status='approved', updated_at='2026-10-06T09:00:00Z' "
                         "WHERE jobber_id='Q1'")
            P._follow_quotes(conn)
            conn.commit()
        finally:
            conn.close()
        steps = {s['key']: s for s in self.case(cid)['step_list']}
        self.assertEqual(steps['client_approved'].get('at'), '2026-10-06')

    def test_job_tracked_before_the_visit_step_waits_on_the_visit(self):
        """Homewood Suites was tracked from Jobber before the visit step existed:
        marked approved and scheduled, no vendor. Once, at start-up, it becomes
        'waiting on Wettech to assess' with the Jobber visit date."""
        conn = P._conn()
        try:
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, job_type, created_at, "
                         "start_at, category) VALUES ('J323', 'job', '14542', 'Homewood Suites - PO 323 Pump Service', "
                         "'upcoming', 'one_off', '2026-10-05T12:00:00Z', '2026-10-13T08:00:00Z', 'pump')")
            cid = P.create_case(conn, {'title': 'Homewood Suites - PO 323 Pump Service', 'client_name': 'Homewood Suites',
                                       'scheduled_for': '2026-10-13'}, 'test', source='jobber')
            conn.execute("UPDATE pump_cases SET jobber=? WHERE id=?", (json.dumps({'job': {'id': 'J323'}}), cid))
            P._set_step(conn, cid, 'client_approved', at='2026-10-05')
            P._set_step(conn, cid, 'scheduled', at='2026-10-05')
            conn.execute("DELETE FROM pump_state WHERE key='visit_step_backfill'")
            conn.commit()
            P._backfill_visit_step(conn)
        finally:
            conn.close()
        case = self.case(cid)
        self.assertEqual(case['stage'], 'assessment')
        self.assertEqual(case['vendor'], 'Wettech')
        steps = {s['key']: s for s in case['step_list']}
        self.assertEqual(steps['assessment'].get('due'), '2026-10-13')
        self.assertFalse(steps['scheduled'].get('at'))
        self.assertFalse(steps['client_approved'].get('at'))
        # And by hand: "Wettech needs to visit first" on a job waiting on a quote.
        other = P._conn()
        try:
            oid = P.create_case(other, {'title': 'Pump Service call - PO322', 'client_name': 'Greenscapes',
                                        'vendor': 'Wettech'}, 'test')
            other.commit()
        finally:
            other.close()
        self.assertEqual(self.case(oid)['stage'], 'vendor_quote')
        r = self.c.patch(f'/pumps/api/cases/{oid}', json={'steps': {'assessment': None}, 'assessment_due': '10/20/2026'})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        case = self.case(oid)
        self.assertEqual(case['stage'], 'assessment')
        self.assertEqual({s['key']: s for s in case['step_list']}['assessment'].get('due'), '2026-10-20')

    def test_every_huntington_lakes_quote_is_for_the_master_association(self):
        master = 'Z2lkOi8vSm9iYmVyL0NsaWVudC83NTE2ODg4Nw=='
        for name in ('Huntington Lakes', 'Huntington Lakes Residence Assoc.', 'Huntington Lakes Phase 3',
                     'HUNTINGTON LAKES PHASE 5 C/O ABILITY MANAGEMENT'):
            a = P.match_site_alias({'client_name': name, 'file_name': 'q.pdf'})
            self.assertEqual((a or {}).get('client_id'), master, name)
        for name in ('Huntington II HOA @ Legends', 'Huntington I at the Legends'):
            a = P.match_site_alias({'client_name': name, 'file_name': 'q.pdf'})
            self.assertNotEqual((a or {}).get('client_id'), master, name)
        # Other site names still don't match a name with words of its own.
        self.assertIsNone(P.match_site_alias({'client_name': 'Carlisle Golf Club', 'file_name': 'q.pdf'}))

    def test_read_a_quote_again(self):
        """A letter with two quotes was read as one; reading it again (the
        button, or the same file sent again) picks up both."""
        one = extraction('quote', 'Q-7701', po='PO7701', client='Zinnia Point', subtotal=1780.11)
        two = dict(one, line_items=[
            {'name': 'Control box', 'description': 'Furnish and install new control box', 'quantity': 1,
             'unit_price': 1780.11, 'amount': 1780.11, 'taxable': True, 'is_tax': False},
            {'name': 'Motor', 'description': 'Replace motor', 'quantity': 1, 'unit_price': 4836.9,
             'amount': 4836.9, 'taxable': True, 'is_tax': False, 'optional': True}], subtotal=None, tax=None)
        self.extracts['q-7701.pdf'] = one
        first = self.upload('q-7701.pdf')
        self.assertEqual(len(self.case(first['case_id'])['docs'][0]['line_items']), 2, 'one price + its tax line')
        self.extracts['q-7701.pdf'] = two
        r = self.c.post(f"/pumps/api/docs/{first['doc_id']}/read_again", json={})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertIn('1 optional', r.get_json()['summary'])
        doc = next(d for d in self.case(first['case_id'])['docs'] if d['id'] == first['doc_id'])
        self.assertEqual([bool(i.get('optional')) for i in doc['line_items']], [False, True])
        self.assertTrue(any(e['action'] == 'read again' for e in self.case(first['case_id'])['events']))
        # Sent again (same file): read again rather than ignored, while it isn't in Jobber.
        again = self.upload('q-7701.pdf')
        self.assertTrue(again.get('read_again'), again)
        self.assertEqual(again['doc_id'], first['doc_id'])
        # Reports aren't read this way.
        self.assertEqual(self.c.post('/pumps/api/docs/999999/read_again', json={}).status_code, 400)

    def test_quote_read_again_redoes_our_draft_in_jobber(self):
        """Our quote is already drafted in Jobber when the vendor's quote is
        read again: the draft's lines are redone - only while it's a draft."""
        self.as_if_clicked()   # the Jobber mechanics, as when a person clicks its button
        T = lambda name, kind='INPUT_OBJECT': {'kind': kind, 'name': name, 'ofType': None}
        NN = lambda t: {'kind': 'NON_NULL', 'name': None, 'ofType': t}
        LST = lambda t: {'kind': 'LIST', 'name': None, 'ofType': t}

        class Fake(FakeJobber):
            status = 'draft'
            lines = [{'name': 'Service Proposal Amount', 'unitPrice': 650.0}]   # as the app made it

            def __call__(self, query, variables=None):
                if '__schema' in query:
                    return {'__schema': {'mutationType': {'fields': [
                        {'name': 'quoteCreateLineItems', 'type': T('QuoteCreateLineItemsPayload', 'OBJECT'),
                         'args': [{'name': 'quoteId', 'type': NN(T('EncodedId', 'SCALAR'))},
                                  {'name': 'lineItems', 'type': NN(LST(NN(T('QuoteCreateLineItemAttributes'))))}]},
                        {'name': 'quoteDeleteLineItems', 'type': T('QuoteDeleteLineItemsPayload', 'OBJECT'),
                         'args': [{'name': 'quoteId', 'type': NN(T('EncodedId', 'SCALAR'))},
                                  {'name': 'lineItemIds', 'type': NN(LST(NN(T('EncodedId', 'SCALAR'))))}]}]}}}
                if '__type' in query:
                    return {'__type': {'fields': [{'name': 'quote'}, {'name': 'userErrors'}]}}
                if 'quoteCreateLineItems(' in query or 'quoteDeleteLineItems(' in query:
                    P.check_mutation_allowed(query)
                    self.calls.append((query, variables))
                    name = 'quoteCreateLineItems' if 'Create' in query.split('{')[1] else 'quoteDeleteLineItems'
                    return {name: {'quote': {'id': 'Q1'}, 'userErrors': []}}
                if 'quoteStatus lineItems' in query:
                    return {'quote': {'quoteNumber': 812, 'quoteStatus': self.status,
                                      'lineItems': {'nodes': [dict(l, id='L-old') for l in self.lines]}}}
                return super().__call__(query, variables)
        P._SCHEMA_CACHE.clear()
        fake = Fake()
        P.jobber_gql = fake
        P.JOBBER_STATIC_TOKEN, saved = 'test-token', P.JOBBER_STATIC_TOKEN
        try:
            self.extracts['q-0920.pdf'] = extraction('quote', 'Q-920', po='PO920', client='Lakeside Pines', subtotal=500)
            q = self.upload('q-0920.pdf', data=self._pdf())
            self.assertNotIn('quote', self.case(q['case_id'])['jobber'], 'nothing drafted on its own')
            self.draft(q['doc_id'])
            self.assertEqual(self.case(q['case_id'])['jobber']['quote']['number'], '812')
            self.extracts['q-0920.pdf'] = extraction('quote', 'Q-920', po='PO920', client='Lakeside Pines', subtotal=800)
            r = self.c.post(f"/pumps/api/docs/{q['doc_id']}/read_again", json={}).get_json()
            self.assertTrue(r.get('updated'), r)
            added = [v for qq, v in fake.calls if 'quoteCreateLineItems(' in qq][0]
            self.assertEqual(added['quoteId'], 'Q1')
            self.assertEqual(sum(li['unitPrice'] for li in added['lineItems']), 1040.0, '800 + 30%')
            removed = [v for qq, v in fake.calls if 'quoteDeleteLineItems(' in qq][0]
            self.assertEqual(removed['lineItemIds'], ['L-old'])
            self.assertEqual(self.case(q['case_id'])['jobber']['quote']['total'], 1040.0)
            # Changed by hand in Jobber since: left alone.
            fake.lines = [{'name': 'Service Proposal Amount', 'unitPrice': 999.0}]
            fake.calls.clear()
            r = self.c.post(f"/pumps/api/docs/{q['doc_id']}/read_again", json={}).get_json()
            self.assertFalse(r.get('updated'))
            self.assertIn('by hand', r['note'])
            self.assertFalse([1 for qq, _ in fake.calls if 'LineItems(' in qq])
            # Once it's sent, it is left alone.
            fake.lines = [{'name': 'Service Proposal Amount', 'unitPrice': 1040.0}]
            fake.status = 'awaiting_response'
            fake.calls.clear()
            r = self.c.post(f"/pumps/api/docs/{q['doc_id']}/read_again", json={}).get_json()
            self.assertFalse(r.get('updated'))
            self.assertIn('already awaiting response', r['note'])
            self.assertFalse([1 for qq, _ in fake.calls if 'LineItems(' in qq])
            # Deleted in Jobber since: forgotten, and no new one made until Draft quote is clicked.
            orig = Fake.__call__

            def deleted(self_, query, variables=None):
                if 'quoteStatus lineItems' in query:
                    raise P.JobberError("Couldn't find Quote with 'id'=Q1")
                return orig(self_, query, variables)
            Fake.__call__ = deleted
            fake.calls.clear()
            r = self.c.post(f"/pumps/api/docs/{q['doc_id']}/read_again", json={}).get_json()
            self.assertIn('#812 was deleted in Jobber - click Draft quote', r['note'])
            self.assertNotIn('quote', self.case(q['case_id'])['jobber'])
            self.assertFalse([1 for qq, _ in fake.calls if 'quoteCreate(' in qq])
        finally:
            P.JOBBER_STATIC_TOKEN = saved

    def test_letter_with_two_prices_is_one_quote_with_a_line_each(self):
        """Oakmont Woods 2 (was Autumn Woods 2) (Oct 9 2026): a flow meter and a surge arrestor, each
        with its own "Your Cost" - ONE job and ONE quote with two lines."""
        self.texts['autumn2.pdf'] = (
            "October 9, 2026\nStahlman England\nAttn: Beatriz\nRE: Oakmont Woods 2\n"
            "After preforming maintenance we found the following issues that should be addressed, We are pleased "
            "to quote on the following services and materials\n"
            "Item #1 ... Field service to furnish and install new 4 inch flow meter in place of flow meter that is "
            "unreadable in the ground\n                Your Cost ---------------- $ 2757.32\n"
            "Item #2 ... Field service to furnish and install new surge arrestor to replace failed surge arrestor\n"
            "                Your Cost ---------------- $ 1047.62\n"
            "Price does include sales tax and freight\nTerms: Net 10 days\n"
            "Delivery: 2-3 Weeks after receipt of order for completion\nPrices good for 30 days.\n")
        fake = FakeJobber()
        P.jobber_gql = fake
        P.JOBBER_STATIC_TOKEN, saved = 'test-token', P.JOBBER_STATIC_TOKEN
        try:
            doc = self.upload('autumn2.pdf')
            self.assertFalse(doc.get('parts'), 'not split into two jobs')
            case = self.case(doc['case_id'])
            d = next(x for x in case['docs'] if x['id'] == doc['doc_id'])
            self.assertEqual([i['amount'] for i in d['line_items']], [2757.32, 1047.62])
            self.assertEqual(d['total'], 3804.94)
            self.assertFalse(d['line_items'][0]['description'].lower().startswith('item'))
            r = self.draft(doc['doc_id'], client_id='C1', property_id='P1')
            self.assertTrue(r['success'], r)
        finally:
            P.JOBBER_STATIC_TOKEN = saved
        made = [v['attributes'] for qq, v in fake.calls if 'quoteCreate(' in qq]
        self.assertEqual(len(made), 1, 'one quote')
        lines = made[0]['lineItems']
        self.assertEqual([(l['name'], l['unitPrice'], l['taxable']) for l in lines],
                         [('Service Proposal Amount', 3584.0, False),
                          ('Service Proposal Amount', 1361.0, False)])
        self.assertIn('flow meter', lines[0]['description'])
        self.assertIn('surge arrestor', lines[1]['description'])
        self.assertFalse(any(l.get('optional') for l in lines))

    def test_letter_approved_in_part_by_highlighting(self):
        """Lely (Oct 2026): the office approves only part of a Wettech letter by highlighting it - the check
        valve, not the cooling fan. Only the highlighted work is priced and named on the job."""
        from docx import Document
        from docx.enum.text import WD_COLOR_INDEX
        lines = [('October 8, 2026', False), ('RE: Lely', False),
                 ('We are pleased to quote you on the following services', False),
                 ('Furnish and install new panel cooling fan in first VFD control panel, wire up and test', False),
                 ('Your Cost ---------------- $ 1704.46', False),
                 ('Furnish and install new 10 inch wafer check valve on pump #4', True),
                 ('Your Cost ---------------- $ 2239.07', True),
                 ('Price includes Sales tax and in freight', False)]
        d = Document()
        for text, hl in lines:
            run = d.add_paragraph().add_run(text)
            if hl:
                run.font.highlight_color = WD_COLOR_INDEX.YELLOW
        buf = io.BytesIO()
        d.save(buf)
        self.texts['Lely approved.docx'] = 'Stahlman England\nAttn: Simon\n' + '\n'.join(t for t, _ in lines) + '\n'
        self.assertIn('wafer check valve', P.docx_highlighted_text(buf.getvalue()))
        doc = self.upload('Lely approved.docx', buf.getvalue(), kind='quote')
        case = self.case(doc['case_id'])
        q = next(x for x in case['docs'] if x['id'] == doc['doc_id'])
        self.assertEqual([i['amount'] for i in q['line_items']], [2239.07])
        self.assertEqual(q['total'], 2239.07)
        self.assertIn('check valve', q['description'])
        self.assertIn('Approved in part', q['description'])
        self.assertIn('check valve', case['title'].lower())
        self.assertNotIn('cooling fan', case['title'].lower())
        # Nothing highlighted: the whole letter, as before.
        self.assertEqual(P._only_highlighted({'line_items': q['line_items']}, ''), {'line_items': q['line_items']})

    def test_naples_electric_bill_for_warm_springs(self):
        """Naples Electric Motor Works #28652 (Oct 2026): Warm Springs' quarterly pump maintenance. It was taken
        for an unknown vendor's, with the client "1 Warm Springs in Compass Landings" (the quantity read in)."""
        name = 'Invoice_28652_from_Naples_Electric.pdf'
        self.texts[name] = ('Naples Electric Motor Works, Inc.\n2088 J&C Blvd.\nNaples Fl. 34109\n239-591-1313\n'
                            'Invoice 28652 10/23/2026\nBill To Stahlman/England Irrigation, Inc.\nP.O. No. Warm Springs\n'
                            '1 Warm Springs in Compass Landings\n1 Quarterly Pump Station Maintenance October Service '
                            '250.00 250.00\nSales Tax 6% 0.00\nTotal $250.00\n')
        self.extracts[name] = {**extraction('bill', '28652', client='1 Warm Springs in Compass Landings', subtotal=250),
                               'vendor': 'Naples Electric Motor Works, Inc.'}
        r = P.ingest_document(name, b'%PDF-1.4 nemw 28652', source='email', actor='email scan',
                              email={'uid': 'ne-1', 'from': 'office@nemwinc.com', 'subject': 'Invoice 28652'})
        conn = P._conn()
        d = P._doc_dict(conn.execute('SELECT * FROM pump_docs WHERE id=?', (r['doc_id'],)).fetchone())
        conn.close()
        self.assertEqual(d['vendor'], 'Naples Electric')
        self.assertNotIn('known pump vendor', d.get('review_reason') or '')
        self.assertEqual(d['client_name'], 'Warm Springs in Compass Landings')
        self.assertEqual(P.match_site_alias(d)['job_label'], '#6720 Quarterly Pump 525')
        # One read before Naples Electric was known: Read again puts it right and files it.
        conn = P._conn()
        conn.execute("UPDATE pump_docs SET vendor='', client_name='1 Warm Springs in Compass Landings', status='review', "
                     "case_id=NULL, review_reason='Not from a known pump vendor - confirm it belongs here.' WHERE id=?",
                     (r['doc_id'],))
        conn.commit()
        conn.close()
        out = self.c.post(f"/pumps/api/docs/{r['doc_id']}/read_again").get_json()
        self.assertTrue(out['success'], out)
        conn = P._conn()
        d = P._doc_dict(conn.execute('SELECT * FROM pump_docs WHERE id=?', (r['doc_id'],)).fetchone())
        conn.close()
        self.assertEqual((d['vendor'], d['client_name'], d['review_reason']),
                         ('Naples Electric', 'Warm Springs in Compass Landings', ''))
        self.assertTrue(out['case_id'], 'filed on an item')

    def test_one_price_proposal_read_without_claude(self):
        """Naples Electric's proposal 232310 (Warm Springs' lake intake screen, Oct 2026): "Price $2,543.28 includes
        tax", no "Your Cost" or "Total" - the built-in reader said "No amount found". Read again fixes it."""
        name = 'Warm Springs - Intake Screen Replacement.pdf'
        self.texts[name] = ('Naples Electric Motor Works, Inc.\n2088 J & C Blvd., Naples, FL 34109\n'
                            'Phone (239) 591-1313 Fax (239) 591-3015\nPROPOSAL 232310 10/23/23\n'
                            'Company: Stahlman-England\nAttention: Andrea Mitchell\nWarm Springs\n'
                            'Self-Cleaning Lake Intake Screen Replacement\n'
                            'Naples Electric Motor Works, Inc. will furnish and install one 6" self-cleaning lake\n'
                            'intake screen at the Warm Springs irrigation pump station.\n'
                            'Price $2,543.28 includes tax.\nPrice good for 30 days.\nThank You\n')
        saved = P._claude_extract
        P._claude_extract = lambda *a, **k: None
        try:
            r = P.ingest_document(name, b'%PDF-1.4 nemw 232310', source='email', actor='email scan',
                                  email={'uid': 'ne-2', 'from': 'paul@nemwinc.com', 'subject': 'Proposal'})
            conn = P._conn()
            d = P._doc_dict(conn.execute('SELECT * FROM pump_docs WHERE id=?', (r['doc_id'],)).fetchone())
            conn.execute("UPDATE pump_docs SET total=NULL, line_items='[]', status='review', case_id=NULL, "
                         "review_reason='No amount found - enter it by hand.' WHERE id=?", (r['doc_id'],))
            conn.commit()
            conn.close()
            self.assertEqual((d['kind'], d['vendor'], d['doc_number'], d['client_name'], d['total']),
                             ('quote', 'Naples Electric', '232310', 'Warm Springs', 2543.28))
            self.assertIn('Intake Screen', d['description'])
            out = self.c.post(f"/pumps/api/docs/{r['doc_id']}/read_again").get_json()
        finally:
            P._claude_extract = saved
        self.assertTrue(out['success'], out)
        conn = P._conn()
        d = P._doc_dict(conn.execute('SELECT * FROM pump_docs WHERE id=?', (r['doc_id'],)).fetchone())
        conn.close()
        self.assertEqual((d['total'], d['review_reason']), (2543.28, ''))
        self.assertTrue(out['case_id'])

    def test_letter_split_before_oct_9_is_one_quote_again(self):
        """Oakmont Woods 2 (was Autumn Woods 2) came in while letters were split: the doc kept the
        flow meter and a copy made a job for the surge arrestor. Read again,
        it is one quote with both lines and the copy's job is cancelled."""
        self.texts['autumn2b.pdf'] = (
            "October 9, 2026\nStahlman England\nRE: Oakmont Woods 2\n"
            "We are pleased to quote on the following services and materials\n"
            "Item #1 ... Field service to furnish and install new 4 inch flow meter\n"
            "                Your Cost ---------------- $ 2757.32\n"
            "Item #2 ... Field service to furnish and install new surge arrestor\n"
            "                Your Cost ---------------- $ 1047.62\n"
            "Price does include sales tax and freight\n")
        P.SPLIT_LETTERS = True
        try:
            doc = self.upload('autumn2b.pdf')
        finally:
            P.SPLIT_LETTERS = False
        self.assertEqual(len(doc.get('parts') or []), 1, 'split the old way')
        copy = doc['parts'][0]
        conn = P._conn()
        copy_case_id = conn.execute('SELECT case_id FROM pump_docs WHERE id=?', (copy,)).fetchone()[0]
        conn.close()
        d = next(x for x in self.case(doc['case_id'])['docs'] if x['id'] == doc['doc_id'])
        self.assertEqual([i['amount'] for i in d['line_items']], [2757.32])
        again = self.c.post(f"/pumps/api/docs/{doc['doc_id']}/read_again", json={}).get_json()
        self.assertTrue(again['success'], again)
        self.assertIn('one quote again', again['summary'])
        d = next(x for x in self.case(doc['case_id'])['docs'] if x['id'] == doc['doc_id'])
        self.assertEqual([i['amount'] for i in d['line_items']], [2757.32, 1047.62])
        self.assertNotIn('letter_parts', d.get('jobber') or {})
        conn = P._conn()
        self.assertEqual(conn.execute('SELECT status FROM pump_docs WHERE id=?', (copy,)).fetchone()[0], 'dismissed')
        self.assertEqual(conn.execute('SELECT status FROM pump_cases WHERE id=?', (copy_case_id,)).fetchone()[0],
                         'cancelled')
        conn.close()
        # Reading it again once more doesn't split it or touch anything else.
        again = self.c.post(f"/pumps/api/docs/{doc['doc_id']}/read_again", json={}).get_json()
        self.assertTrue(again['success'], again)
        self.assertFalse(again.get('parts'))

    def test_duplicates_are_caught(self):
        # 1. Wettech sends invoice #40123 again as a different file: same amount = duplicate, never used again.
        self.extracts['b-40123.pdf'] = extraction('bill', '40123', po='PO777', client='Quail Hollow', subtotal=812.5)
        self.extracts['b-40123 resent.pdf'] = extraction('bill', '40123', po='PO777', client='Quail Hollow', subtotal=812.5)
        first = self.upload('b-40123.pdf')
        again = self.upload('b-40123 resent.pdf')
        self.assertIn('Duplicate', again.get('skipped', ''), again)
        self.assertEqual(again['case_id'], first['case_id'])
        q = self.c.get('/pumps/api/summary').get_json()['queue']
        self.assertEqual([d['id'] for d in q['bills_to_draft'] if d['doc_number'] == '40123'], [first['doc_id']],
                         'only one copy is offered for an invoice')
        # A different amount on the same number: a revised invoice? - a person decides.
        self.extracts['b-40123 v2.pdf'] = extraction('bill', '40123', po='PO777', client='Quail Hollow', subtotal=900)
        rev = self.upload('b-40123 v2.pdf')
        self.assertIn('different amount', rev['review'])
        self.assertTrue(any(i['kind'] == 'revised_doc' for i in self.case(first['case_id'])['issues']))

        # 2. Jobber already has a quote for this client at this price (made by hand): don't draft another.
        self.extracts['q-0901.pdf'] = extraction('quote', 'Q-901', po='PO901', client='Lakeside Pines', subtotal=1000)
        q1 = self.upload('q-0901.pdf')

        class HasQuote(FakeJobber):
            def __call__(self, query, variables=None):
                if 'quotes(first: 30)' in query:
                    return {'client': {'id': 'C1', 'quotes(first: 30)': {'nodes': [
                        {'id': 'QH', 'quoteNumber': 9200, 'quoteStatus': 'awaiting_response',
                         'createdAt': P._today().isoformat() + 'T10:00:00Z', 'amounts': {'total': 1300.0}}]}}}
                return super().__call__(query, variables)
        P.jobber_gql = HasQuote()
        r = self.c.post(f"/pumps/api/docs/{q1['doc_id']}/quote", json={'client_id': 'C1', 'property_id': 'P1'})
        self.assertEqual(r.status_code, 409, r.get_data(as_text=True))
        self.assertEqual(r.get_json()['possible_duplicate']['number'], '9200')
        self.assertFalse(any('quoteCreate(' in qq for qq, _ in P.jobber_gql.calls), 'nothing drafted')
        r = self.c.post(f"/pumps/api/docs/{q1['doc_id']}/quote", json={'client_id': 'C1', 'property_id': 'P1', 'force': True})
        self.assertEqual(r.status_code, 200, 'drafted anyway when asked')

        # 3. Two Jobber invoices for the same client and amount, close together: a to-do.
        conn = P._conn()
        try:
            for jid, num, day in (('IA', '7001', '2026-09-02'), ('IB', '7002', '2026-09-10'), ('IC', '7003', '2026-12-30')):
                conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, status, total, client_id, "
                             "client_name, created_at, web_uri) VALUES (?, 'invoice', ?, 'awaiting_payment', 450.0, 'CQ', "
                             "'Quail Run', ?, ?)", (jid, num, day + 'T12:00:00Z', 'https://jobber/i/' + num))
            found = P.duplicate_jobber_invoices(conn)
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(found, ['dup-invoice:IA:IB'])
        titles = [t['title'] for t in self.c.get('/pumps/api/summary').get_json()['queue']['todos']]
        self.assertTrue(any('#7001 and #7002' in t for t in titles), titles)
        dup = [t for t in self.c.get('/pumps/api/summary').get_json()['queue']['todos'] if '#7001 and #7002' in t['title']][0]
        self.assertEqual([u['uri'] for u in dup['link']['uris']], ['https://jobber/i/7001', 'https://jobber/i/7002'],
                         'both invoices can be opened from the to-do')

    def test_quote_sent_in_jobber_clears_send_quote(self):
        """A quote whose Jobber status was already noted as sent, but whose
        "Quote sent" step never got ticked, is ticked by the next sync."""
        j = self.c.post('/pumps/api/cases', json={'title': 'Sent already', 'client_name': 'Quail Run'}).get_json()
        cid = j.get('case_id') or j['case']['id']
        conn = P._conn()
        try:
            conn.execute("UPDATE pump_cases SET jobber=? WHERE id=?", (P.json.dumps(
                {'quote': {'id': 'QS1', 'number': '9300', 'status': 'awaiting_response'}}), cid))
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, status, updated_at) "
                         "VALUES ('QS1', 'quote', '9300', 'awaiting_response', '2026-10-01T12:00:00Z')")
            P._follow_quotes(conn)
            conn.commit()
        finally:
            conn.close()
        self.assertTrue(self.case(cid)['steps']['client_quote'].get('at'))
        self.assertNotIn(cid, [c['id'] for c in self.c.get('/pumps/api/summary').get_json()['queue']['to_quote_client']])

    def test_quote_deleted_in_jobber_is_forgotten(self):
        j = self.c.post('/pumps/api/cases', json={'title': 'Deleted quote', 'client_name': 'Quail Run'}).get_json()
        cid = j.get('case_id') or j['case']['id']
        conn = P._conn()
        try:
            conn.execute("UPDATE pump_cases SET jobber=? WHERE id=?", (P.json.dumps(
                {'quote': {'id': 'QDEL', 'number': '9149', 'status': 'draft'}}), cid))
            conn.execute("INSERT INTO pump_docs (kind, file_name, case_id, status, jobber) VALUES "
                         "('quote', 'q.pdf', ?, 'filed', ?)", (cid, P.json.dumps({'quote_id': 'QDEL', 'quote_number': '9149'})))
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, status, case_id) "
                         "VALUES ('QDEL', 'quote', '9149', 'draft', ?)", (cid,))
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, status, created_at) "
                         "VALUES ('QGONE2', 'quote', '9150', 'approved', ?)", (P._today().isoformat(),))
            conn.commit()

            class Gone(FakeJobber):
                def __call__(self, query, variables=None):
                    if variables and variables.get('id') == 'QDEL':
                        return {'quote': None}
                    if variables and variables.get('id') == 'QGONE2':
                        raise P.JobberError("Couldn't find Quote with 'id'=QGONE2")
                    return super().__call__(query, variables)
            P.jobber_gql = Gone()
            errors = P._refresh_linked_records(conn)
            conn.commit()
            self.assertEqual(errors, [])
            self.assertIsNone(conn.execute("SELECT 1 FROM pump_jobber_items WHERE jobber_id IN ('QDEL', 'QGONE2')").fetchone())
            doc_j = P.json.loads(conn.execute('SELECT jobber FROM pump_docs WHERE case_id=?', (cid,)).fetchone()[0])
            self.assertNotIn('quote_id', doc_j)
        finally:
            conn.close()
        case = self.case(cid)
        self.assertNotIn('quote', case['jobber'])
        self.assertTrue(any('#9149 was deleted' in (e.get('detail') or '') for e in case['events']))

    def test_undo_a_recent_change(self):
        j = self.c.post('/pumps/api/cases', json={'title': 'Undo me', 'client_name': 'Quail Run'}).get_json()
        cid = j.get('case_id') or j['case']['id']
        self.c.post(f'/pumps/api/cases/{cid}', json={'title': 'Renamed'})
        self.assertEqual(self.case(cid)['title'], 'Renamed')
        acts = self.c.get('/pumps/api/undo').get_json()['actions']
        self.assertEqual([a['label'] for a in acts[:2]], [f'Changed job #{cid}', 'Added a job'])
        # Undoing the add first asks first - the rename came after it.
        r = self.c.post(f"/pumps/api/undo/{acts[1]['id']}", json={})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.get_json()['blocked_by'], [f'Changed job #{cid}'])
        self.assertTrue(self.c.post(f"/pumps/api/undo/{acts[0]['id']}", json={}).get_json()['success'])
        self.assertEqual(self.case(cid)['title'], 'Undo me')
        self.assertEqual(self.c.post(f"/pumps/api/undo/{acts[0]['id']}", json={}).status_code, 400, 'only once')
        # Cancelling a job, undone: it's back, and so is everything about it.
        self.c.post(f'/pumps/api/cases/{cid}/delete', json={})
        self.assertEqual(self.case(cid)['status'], 'cancelled')
        top = self.c.get('/pumps/api/undo').get_json()['actions'][0]
        self.assertEqual(top['label'], f'Deleted job #{cid}')
        self.c.post(f"/pumps/api/undo/{top['id']}", json={})
        self.assertNotEqual(self.case(cid)['status'], 'cancelled')
        # Undoing the add removes the job (and its history).
        r = self.c.post(f"/pumps/api/undo/{acts[1]['id']}", json={}).get_json(); self.assertTrue(r['success'], r)
        self.assertEqual(self.c.get(f'/pumps/api/cases/{cid}').status_code, 404)
        # A to-do ticked by mistake comes back; Jobber drafts carry a warning.
        todo = self.c.post('/pumps/api/todos', json={'title': 'Call Tom'}).get_json()
        tid = [t for t in todo['todos'] if t['title'] == 'Call Tom'][0]['id']
        self.c.post(f'/pumps/api/todos/{tid}/done', json={'done': True})
        top = self.c.get('/pumps/api/undo').get_json()['actions'][0]
        self.c.post(f"/pumps/api/undo/{top['id']}", json={})
        open_titles = [t['title'] for t in self.c.get('/pumps/api/summary').get_json()['queue']['todos']]
        self.assertIn('Call Tom', open_titles)
        self.assertIn('stays', P._undo_label('/pumps/api/docs/4/quote')[1])
        # A PATCH (the SCADA and job edit forms) is undoable too.
        j2 = self.c.post('/pumps/api/cases', json={'title': 'Patch me', 'client_name': 'Quail Run'}).get_json()
        c2 = j2.get('case_id') or j2['case']['id']
        self.c.patch(f'/pumps/api/cases/{c2}', json={'title': 'Patched'})
        self.c.post(f'/pumps/api/cases/{c2}', json={'title': 'Patched again'})
        acts = self.c.get('/pumps/api/undo').get_json()['actions']
        self.assertEqual(acts[1]['label'], f'Changed job #{c2}')
        # Undoing the PATCH and, when asked, the later change on the same job too.
        r = self.c.post(f"/pumps/api/undo/{acts[1]['id']}", json={'also_later': True}).get_json()
        self.assertTrue(r['success'], r)
        self.assertEqual(self.case(c2)['title'], 'Patch me')
        # Background work (scan, sync) is never put on the undo list.
        self.assertEqual(P._UNDO_ACTION.get(), 0)

    def test_follow_up_before_a_service_comes_due(self):
        def todos():
            return {t['title']: t for t in self.c.get('/pumps/api/summary').get_json()['queue']['todos']}
        # Mid-November: nothing of these four is due (quarterly Jan/Apr/Jul/Oct; Hodges Jan/May/Sep).
        self.assertEqual(P.service_follow_ups(P.datetime(2026, 11, 10).date()), [])
        # A week before January: Sopra, Hodges (SiteOne), Warm Springs (Naples Electric) and Kurt Biggs' dive.
        added = P.service_follow_ups(P.datetime(2026, 12, 26).date())
        self.assertEqual(len(added), 4, added)
        t = todos()
        self.assertIn('lmleczek@davisdevelopment.com', t["Follow up before Sopra Luxury Living's January service"]['detail'])
        self.assertIn('PSochar@siteone.com', t["Follow up before Hodges Funeral Home's January service"]['detail'])
        self.assertIn('Ramon', t["Follow up before Kurt Biggs's January dive"]['detail'])
        # Once per service: the hourly run doesn't add it again, even once it's done.
        self.assertEqual(P.service_follow_ups(P.datetime(2027, 1, 5).date()), [])
        # Set on the Accounts tab: a new one follows the same rule.
        aid = next(a['id'] for a in self.c.get('/pumps/api/maint').get_json()['accounts'] if a['name'] == 'Allura')
        self.c.post('/pumps/api/maint', json={'id': aid, 'follow_up': 'Call the manager for gate access.'})
        self.assertEqual(len(P.service_follow_ups(P.datetime(2027, 1, 5).date())), 1)
        self.c.post('/pumps/api/maint', json={'id': aid, 'follow_up': ''})

    def test_huntington_6_two_prices_one_optional(self):
        """Wettech's Huntington #6 letter (Oct 8 2026): the control box, and a
        'Possibly needed' motor replacement - two prices, the second optional."""
        text = ('October 8, 2026\nStahlman England\nAttn: Simon\nRE: Huntington #6\n'
                'We are pleased to quote you on the following services\n'
                'Field service to check out #6 pump station, found all of the capacitors and potential relay blown, '
                'suggest starting with a control box replacement.\nFurnish and install new 10 HP deluxe control box, '
                'wire up and test.\n\t\t\t\t\t\tYour Cost ---------------- $ 1780.11\n'
                'Possibly needed- Field service to pull and inspect pump and motor, replace motor with new 10 HP 230 '
                'volt 1 PH motor reusing pump end, reinstall, wire up and test\n'
                '        Your Cost --------------- $ 4836.90\nPrices include Sales tax\nTerms: Net 10 days\n')
        x = P._clean_extraction(P._regex_extract(text, 'tomm@wettec.biz', 'Huntington #6'))
        self.assertEqual(x['total'], 1780.11, 'the possibly-needed work is not in the total')
        self.assertEqual([i.get('optional', False) for i in x['line_items']], [False, True])
        self.assertTrue(x['line_items'][1]['description'].startswith('Field service to pull and inspect'))
        self.assertIn('Optional (not in the total)', x['notes'])
        # Two quotes to the client, not one with an optional line: the motor
        # job is its own quote, marked "If needed".
        first, motor = P._letter_part(x, 0), P._letter_part(x, 1)
        self.assertEqual([(l['name'], l['unit_price']) for l in P.one_line_items(first, 30)],
                         [('Service Proposal Amount', 2314.14)])
        lines = P.one_line_items(motor, 30)
        self.assertEqual([(l['name'], l['unit_price']) for l in lines], [('Service Proposal Amount', 6287.97)])
        self.assertTrue(lines[0]['description'].startswith('If needed: Field service to pull'))
        self.assertEqual((first['total'], motor['total']), (1780.11, 4836.9))
        # The client: the Master Association, whatever Wettech calls it.
        master = 'Z2lkOi8vSm9iYmVyL0NsaWVudC83NTE2ODg4Nw=='
        for name in ('Huntington #6', 'Huntington Lakes Residence Assoc.', 'HUNTINGTON LAKES PHASE 5 C/O ABILITY'):
            self.assertEqual((P.match_site_alias({'client_name': name, 'file_name': 'q.docx'}) or {}).get('client_id'),
                             master, name)
        for name in ('Huntington II HOA @ Legends', 'Huntington I at the Legends'):
            self.assertNotEqual((P.match_site_alias({'client_name': name, 'file_name': 'q.docx'}) or {}).get('client_id'),
                                master, name)
        self.assertIsNone(P.match_site_alias({'client_name': 'Carlisle Golf Club', 'file_name': 'q.pdf'}),
                          'other site names still need the name itself')
        # The property: the one Jobber labels with that pump number.
        props = [{'id': 'P4', 'label': '2437 Millcreek Lane Pump #4'}, {'id': 'P6', 'label': '2500 Oak Lane Pump #6'},
                 {'id': 'PL6', 'label': '6585 Huntington Lakes Circle Pool #6'}, {'id': 'P10', 'label': 'Pump 10-Phase 4'}]
        self.assertEqual(P._pump_number_property(props, 'RE: Huntington #6 check out #6 pump station')['id'], 'P6')
        self.assertIsNone(P._pump_number_property(props, 'Huntington #8'))
        # Jobber without optional lines: the option goes in the text, never the total.
        sent = []

        def jobber(query, variables=None):
            items = variables['attributes']['lineItems']
            if any('optional' in li for li in items):
                raise P.JobberError('Variable $attributes: lineItems.1.optional is not defined')
            sent.append(items)
            return {'quoteCreate': {'quote': {'id': 'Q1'}, 'userErrors': []}}
        real = P.jobber_gql
        P.jobber_gql = jobber
        try:
            # (an optional line still happens: a letter quoting one job and its options, read as one)
            P.gql_with_lines(P.QUOTE_CREATE, {'attributes': {'lineItems': P._jobber_lines(P.one_line_items(x, 30),
                                                                                         'quote')}}, 'attributes')
        finally:
            P.jobber_gql = real
        self.assertEqual(len(sent[0]), 1)
        self.assertEqual(sent[0][0]['unitPrice'], 2314.14)
        self.assertIn('Optional, if needed (not included)', sent[0][0]['description'])
        self.assertIn('$6,287.97', sent[0][0]['description'])

    def test_repairs_go_to_whoever_looks_after_the_account(self):
        conn = P._conn()
        try:
            by = dict(conn.execute("SELECT name, repairs_by FROM pump_maint_accounts WHERE name IN "
                                   "('Hodges Funeral Home', 'Warm Springs Comm. Assoc.', 'Autumn Woods', "
                                   "'The Reserve @ Estero', 'Allura')").fetchall())
            self.assertEqual(by, {'Hodges Funeral Home': 'SiteOne', 'Warm Springs Comm. Assoc.': 'Naples Electric',
                                  'Autumn Woods': P.IN_HOUSE, 'The Reserve @ Estero': P.IN_HOUSE, 'Allura': ''})
            self.assertIn('Oscar (our technician)', conn.execute(
                "SELECT notes FROM pump_maint_accounts WHERE name='Autumn Woods'").fetchone()[0])
            # A repair at Autumn Woods (tracked from Jobber, which says Wettech) is Oscar's: no Wettech quote or bill.
            oscar = P.create_case(conn, {'title': 'Pump tripping', 'client_name': 'Autumn Woods', 'vendor': 'Wettech'},
                                  'test', source='jobber')
            site_one = P.create_case(conn, {'title': 'Pump repair', 'client_name': 'Hodges Funeral Home'}, 'test')
            # Wettech's own document stays Wettech's; so does the maintenance.
            wettech = P.create_case(conn, {'title': 'Repair', 'client_name': 'Autumn Woods', 'vendor': 'Wettech'},
                                    'test', source='email')
            maint = P.create_case(conn, {'title': 'Quarterly', 'client_name': 'Autumn Woods', 'category': 'maintenance'},
                                  'test', source='jobber')
            conn.commit()
        finally:
            conn.close()
        c = self.case(oscar)
        self.assertEqual(c['vendor'], P.IN_HOUSE)
        self.assertEqual(c['stage'], 'client_quote', 'straight to our quote')
        self.assertEqual(c['account']['repairs_by'], P.IN_HOUSE)
        self.assertEqual(self.case(site_one)['vendor'], 'SiteOne')
        self.assertEqual(self.c.get(f'/pumps/api/cases/{site_one}/vendor_email').get_json()['email']['to'],
                         'PSochar@siteone.com')
        self.assertEqual(self.case(wettech)['vendor'], 'Wettech')
        self.assertNotEqual(self.case(maint)['vendor'], P.IN_HOUSE)
        # Set on the Accounts tab.
        aid = next(a['id'] for a in self.c.get('/pumps/api/maint').get_json()['accounts'] if a['name'] == 'Allura')
        r = self.c.post('/pumps/api/maint', json={'id': aid, 'repairs_by': 'Naples Electric'})
        self.assertEqual(next(a for a in r.get_json()['accounts'] if a['id'] == aid)['repairs_by'], 'Naples Electric')
        self.c.post('/pumps/api/maint', json={'id': aid, 'repairs_by': ''})

    def test_master_list_contacts_show_on_the_job(self):
        conn = P._conn()
        try:
            notes = conn.execute("SELECT notes FROM pump_maint_accounts WHERE name='Barrington Cove'").fetchone()[0]
            self.assertIn('quotes only to John Rodriguez', notes)
            self.assertIn('Ramon', conn.execute("SELECT diver_notes FROM pump_dive_sites WHERE name='Kurt Biggs'").fetchone()[0])
            heritage = json.loads(conn.execute("SELECT years FROM pump_scada_accounts WHERE client='Heritage Stations'")
                                  .fetchone()[0])
            self.assertEqual((heritage['2023'], heritage['2024'], heritage['2025']), ('18456', '23846', '28165'))
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM pump_scada_accounts WHERE client LIKE '%HERITAGE%'")
                             .fetchone()[0], 1, 'no duplicate Heritage')
            fgcu = conn.execute("SELECT active FROM pump_scada_accounts WHERE client='FGCU Intermural Pump Station'").fetchone()
            self.assertEqual(fgcu[0], 0, 'added switched off - no renewal quote drafted on its own')
            # Run again (the other worker): nothing doubles.
            P._apply_master_list(conn.cursor(), P._now_text())
            conn.commit()
            self.assertEqual(conn.execute("SELECT notes FROM pump_maint_accounts WHERE name='Barrington Cove'").fetchone()[0],
                             notes)
            cid = P.create_case(conn, {'title': 'Well at lake #4', 'client_name': 'Barrington Cove'}, 'test')
            conn.commit()
        finally:
            conn.close()
        acct = self.case(cid)['account']
        self.assertEqual(acct['name'], 'Barrington Cove')
        self.assertIn('Invoices only to Paramount', acct['notes'])

    def test_who_to_follow_up_with(self):
        """The account's contact from the master list; else the client's AP/billing email in Jobber."""
        self.assertEqual(P.billing_emails([{'address': 'Board.VP@example.com', 'primary': True},
                                           {'address': 'ap@mgmt-example.com', 'primary': False},
                                           {'address': 'AP@mgmt-example.com', 'primary': False}]),
                         ['ap@mgmt-example.com'])
        self.assertEqual(P.billing_emails([{'address': 'x@example.com'}, {'address': 'owner@example.com', 'primary': True}]),
                         ['owner@example.com'])
        self.assertEqual(P.billing_emails([{'address': 'accountspayable@gc-example.com', 'primary': True},
                                           {'address': 'pm@gc-example.com'}]), ['accountspayable@gc-example.com'])
        conn = P._conn()
        try:
            full = P.create_case(conn, {'title': 'Pump repair', 'client_name': 'Cypress Legends'}, 'test')
            part = P.create_case(conn, {'title': 'Pump repair', 'client_name': 'Huntington Lakes Residence Assoc.'}, 'test')
            none = P.create_case(conn, {'title': 'Pump repair', 'client_name': 'Nowhere Example HOA'}, 'test')
            conn.execute("UPDATE pump_cases SET jobber_client_id='CL-HL' WHERE id=?", (part,))
            conn.execute("INSERT OR REPLACE INTO pump_client_contacts (client_id, name, emails, fetched_at) VALUES "
                         "('CL-HL', 'Huntington', ?, ?)", (json.dumps([{'address': 'vp@example.com', 'primary': True},
                                                                      {'address': 'ap@condo-example.com'}]), P._now_text()))
            conn.commit()
            rows = {r['id']: r for r in P.list_cases(conn, 'open')}
            fu = P.follow_up_for(conn, rows[full])
            self.assertEqual((fu['name'], fu['email'], fu['source']), ('Bridget Wooten', 'bwooten@northland.com', 'account'))
            fu = P.follow_up_for(conn, rows[part])
            self.assertEqual((fu['name'], fu['phone'], fu['email'], fu['email_from']),
                             ('Michael', '973-615-1427', 'ap@condo-example.com', 'jobber_ap'))
            fu = P.follow_up_for(conn, rows[none])
            self.assertEqual((fu['name'], fu['email']), ('', ''))
        finally:
            conn.close()

    def test_follow_the_quote_already_in_jobber_instead_of_the_apps_draft(self):
        """The Carlise: the app drafted #9146 under 'The Carlise', but the real
        quote is #9136 under Greenscapes, already out with them."""
        conn = P._conn()
        try:
            cid = P.create_case(conn, {'title': 'Yarrow Bend - Field service', 'client_name': 'Yarrow Bend',
                                       'vendor': 'Wettech'}, 'test')
            P._set_step(conn, cid, 'vendor_quote', at='2026-10-05')
            conn.execute('UPDATE pump_cases SET jobber=? WHERE id=?', (json.dumps(
                {'quote': {'id': 'QD9146', 'number': '9146', 'status': 'draft', 'uri': 'https://j/q/9146'}}), cid))
            conn.execute("INSERT INTO pump_docs (kind, status, vendor, doc_number, case_id, jobber) VALUES "
                         "('quote', 'filed', 'Wettech', 'Q-1', ?, ?)",
                         (cid, json.dumps({'quote_id': 'QD9146', 'quote_number': '9146'})))
            conn.commit()
        finally:
            conn.close()
        searched = []

        def jobber(query, variables=None):
            if 'quotes(searchTerm' in query:
                searched.append(variables['q'])
                return {'quotes': {'nodes': [
                    {'id': 'QX91360', 'quoteNumber': 91360, 'quoteStatus': 'draft'},
                    {'id': 'Q9136', 'quoteNumber': 9136, 'quoteStatus': 'awaiting_response', 'title': 'Proposal',
                     'jobberWebUri': 'https://j/q/9136', 'amounts': {'total': 1506.69},
                     'client': {'id': 'CGREEN', 'name': 'Greenscapes'}, 'property': {'id': 'PCARL'}}]}}
            return {}
        real, real_status = P.jobber_gql, P.jobber_status
        P.jobber_gql, P.jobber_status = jobber, lambda: {'connected': True}
        try:
            r = self.c.post(f'/pumps/api/cases/{cid}/jobber_quote', json={'number': '#9136'})
            self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
            self.assertEqual(self.c.post(f'/pumps/api/cases/{cid}/jobber_quote', json={'number': '7777'}).status_code, 400)
        finally:
            P.jobber_gql, P.jobber_status = real, real_status
        self.assertEqual(searched[0], '9136')
        case = self.case(cid)
        self.assertEqual(case['jobber']['quote']['number'], '9136')
        self.assertEqual(case['jobber']['client']['name'], 'Greenscapes')
        self.assertEqual(case['jobber_client_id'], 'CGREEN')
        self.assertEqual(case['stage'], 'client_approved', 'out with the client: waiting on their approval')
        doc = next(d for d in case['docs'] if d['kind'] == 'quote')
        self.assertEqual(doc['jobber']['quote_id'], 'Q9136')
        todos = [t['title'] for t in self.c.get('/pumps/api/summary').get_json()['queue']['todos']]
        self.assertIn('Delete the duplicate draft quote #9146 in Jobber', todos)

    def test_linked_quote_status_is_fetched_by_id(self):
        """Jobber's search can miss our own quote (it doesn't search titles), so
        a quote sent to the client still read 'draft'. Linked records are now
        fetched by id on each sync."""
        conn = P._conn()
        try:
            cid = P.create_case(conn, {'title': 'Zephyr Pointe - Field service', 'client_name': 'Zephyr Pointe',
                                       'vendor': 'Wettech'}, 'test')
            P._set_step(conn, cid, 'vendor_quote', at='2026-10-01')
            conn.execute('UPDATE pump_cases SET jobber=? WHERE id=?', (json.dumps(
                {'quote': {'id': 'Q9146', 'number': '9146', 'status': 'draft', 'total': 1506.69}}), cid))
            conn.commit()
        finally:
            conn.close()
        calls = []

        def jobber(query, variables=None):
            calls.append(variables)
            if 'quote(id' in query:
                return {'quote': {'id': 'Q9146', 'quoteNumber': 9146, 'quoteStatus': 'awaiting_response',
                                  'amounts': {'total': 1612.16}, 'updatedAt': '2026-10-06T15:00:00Z'}}
            return {}
        real = P.jobber_gql
        P.jobber_gql = jobber
        conn = P._conn()
        try:
            self.assertEqual(P._refresh_linked_records(conn), [])
            P._follow_quotes(conn)
            conn.commit()
        finally:
            conn.close()
            P.jobber_gql = real
        self.assertIn({'id': 'Q9146'}, calls)
        case = self.case(cid)
        self.assertEqual(case['jobber']['quote']['status'], 'awaiting_response')
        self.assertEqual(case['jobber']['quote']['total'], 1612.16)
        self.assertEqual(case['stage'], 'client_approved', 'sent to the client: now waiting on their approval')

    def test_homeowners_pump_work_in_jobber_is_not_followed(self):
        """Only our accounts (the sheets) and companies show as new Jobber work;
        a homeowner (a person in Jobber, not on the sheets) doesn't."""
        rows = [('H1', 'Pump not starting', 'John Smith', 0),            # homeowner
                ('H2', 'Pump service call', 'Barrington Cove HOA', 0),   # on the sheets
                ('H3', 'PO 323 Pump Service', 'Homewood Suites', 1),     # a company
                ('H4', 'Pump check', 'Jane Doe', None)]                  # not known yet
        conn = P._conn()
        try:
            for jid, title, client, company in rows:
                conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, job_type, "
                             "client_name, created_at, category, client_company) VALUES "
                             "(?, 'job', ?, ?, 'upcoming', 'one_off', ?, '2026-10-07T12:00:00Z', 'pump', ?)",
                             (jid, jid, title, client, company))
            conn.commit()
            shown = {r['jobber_id'] for r in P.untracked_jobber_items(conn)}
            hidden = {r['jobber_id'] for r in P.untracked_jobber_items(conn, others=True)}
        finally:
            conn.close()
        self.assertEqual(shown & {'H1', 'H2', 'H3', 'H4'}, {'H2', 'H3', 'H4'})
        self.assertEqual(hidden & {'H1', 'H2', 'H3', 'H4'}, {'H1'})
        items = {i['jobber_id']: i for i in self.c.get('/pumps/api/jobber/items?open=1&kind=job').get_json()['items']}
        self.assertFalse(items['H1']['on_sheet'])
        self.assertTrue(items['H2']['on_sheet'])

    def test_email_wettech_asks_for_what_the_job_is_waiting_on(self):
        conn = P._conn()
        try:
            cid = P.create_case(conn, {'title': 'Homewood Suites - PO 323 Pump Service', 'client_name': 'Homewood Suites',
                                       'po_number': '323', 'vendor': 'Wettech'}, 'test')
            P._set_assessment(conn, cid, '2026-10-13')
            conn.commit()
        finally:
            conn.close()

        def mail():
            return self.c.get(f'/pumps/api/cases/{cid}/vendor_email').get_json()['email']
        e = mail()
        self.assertEqual(e['to'], 'tomm@wettec.biz')
        self.assertTrue(e['body'].startswith('Hi Tom,'))
        self.assertIn('assess', e['body'])
        self.assertIn('Visit: 2026-10-13', e['body'])
        self.c.patch(f'/pumps/api/cases/{cid}', json={'steps': {'assessment': '2026-10-13'}})
        e = mail()
        self.assertTrue(e['subject'].startswith('Please quote: Homewood Suites - PO 323'), e['subject'])
        self.assertIn('send us your quote', e['body'])
        self.c.patch(f'/pumps/api/cases/{cid}', json={'vendor_bill_amount': 410, 'vendor_bill_number': '30501'})
        e = mail()
        self.assertIn('the quote that goes with it', e['body'])
        self.assertIn('Your invoice: #30501', e['body'])
        # Sent only when Send is clicked, from the PO mailbox, as edited.
        sent, real = [], P.graph_send
        P.graph_send = lambda to, subject, html, attachments=None, sender=None: sent.append((to, subject, html))
        try:
            self.assertEqual(sent, [])
            r = self.c.post(f'/pumps/api/cases/{cid}/vendor_email/send',
                            json={'to': 'tomm@wettec.biz', 'subject': 'Quote please', 'body': 'Hi Tom,\nQuote please.'})
            self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
            self.assertEqual(sent[0][:2], ('tomm@wettec.biz', 'Quote please'))
            self.assertIn('Quote please.', sent[0][2])
            self.assertEqual(self.c.post(f'/pumps/api/cases/{cid}/vendor_email/send', json={'to': ''}).status_code, 400)
        finally:
            P.graph_send = real
        self.assertTrue(any(ev['action'] == 'emailed the vendor' for ev in self.case(cid)['events']))

    def test_follow_up_with_the_client_on_our_quote(self):
        conn = P._conn()
        try:
            cid = P.create_case(conn, {'title': '3 in flow meter bad', 'client_name': 'Sanctuary at Blue Heron',
                                       'site': 'Clubhouse', 'vendor': 'Wettech'}, 'test')
            conn.execute('UPDATE pump_cases SET jobber=? WHERE id=?',
                         (json.dumps({'quote': {'id': 'Q1', 'number': '9191', 'total': 5724.0}}), cid))
            conn.commit()
        finally:
            conn.close()
        e = self.c.get(f'/pumps/api/cases/{cid}/client_email').get_json()['email']
        self.assertIn('#9191', e['subject'])
        self.assertIn('Quote: #9191 - $5,724.00', e['body'])
        self.assertIn('Property: Sanctuary at Blue Heron · Clubhouse', e['body'])
        sent, real = [], P.graph_send
        P.graph_send = lambda to, subject, html, attachments=None, sender=None: sent.append((to, subject, html))
        try:
            r = self.c.post(f'/pumps/api/cases/{cid}/client_email/send',
                            json={'to': 'board@example.com', 'subject': e['subject'], 'body': e['body']})
            self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
            self.assertEqual(sent[0][0], 'board@example.com')
            self.assertEqual(self.c.post(f'/pumps/api/cases/{cid}/client_email/send', json={'to': ''}).status_code, 400)
        finally:
            P.graph_send = real
        self.assertTrue(any(ev['action'] == 'followed up with the client' for ev in self.case(cid)['events']))

    def test_one_time_fixups_run_once_with_two_workers(self):
        conn = P._conn()
        try:
            conn.execute("DELETE FROM pump_state WHERE key='claim-test'")
            conn.commit()
            self.assertTrue(P._claim_once(conn, 'claim-test'))
            self.assertFalse(P._claim_once(conn, 'claim-test'), 'the second worker must not run it again')
            cid = P.create_case(conn, {'title': 'Twice noted', 'client_name': 'X'}, 'test')
            for _ in range(2):
                P._event(conn, 'Pumps', 'waiting on the vendor visit', 'Made in Jobber before any quote', case_id=cid)
            P._event(conn, 'Pumps', 'waiting on the vendor visit', 'A different note', case_id=cid)
            conn.execute("DELETE FROM pump_state WHERE key='startup_events_deduped'")
            conn.commit()
            P._dedupe_startup_events(conn)
            rows = conn.execute("SELECT detail FROM pump_events WHERE case_id=? AND action='waiting on the vendor visit'",
                                (cid,)).fetchall()
            self.assertEqual(sorted(r[0] for r in rows), ['A different note', 'Made in Jobber before any quote'])
        finally:
            conn.close()

    def test_the_apps_own_emails_are_not_service_calls(self):
        """The daily email ("Pumps today - 1 to do") names accounts and says
        "pump"; read back from the PO mailbox it must not open a service call."""
        for subject in ('Pumps today - 1 to do', 'FW: Pumps today - nothing urgent', 'Please pay Wettech invoice #29110',
                        'Diver schedule - October 2026 - Stahlman-England'):
            self.assertTrue(P.from_this_app('someone@example.com', subject), subject)
        self.assertFalse(P.from_this_app('manager@example.com', 'Pump at the front lake is down'))
        P.CFG['mail_from'], old = 'po@example.com', P.CFG.get('mail_from')
        try:
            self.assertTrue(P.from_this_app('PO <po@example.com>', 'anything'))
            self.assertIsNone(P.handle_service_call_email('u-own-1', 'po@example.com', 'Pumps today - 2 to do',
                                                          'Barrington Cove pump station - waiting on quote'))
        finally:
            P.CFG['mail_from'] = old
        # Ones opened before this was fixed are cancelled once, with their to-do.
        conn = P._conn()
        try:
            bad = P.create_case(conn, {'title': 'Service call - Pumps today - 1 to do', 'client_name': 'Barrington Cove'},
                                'email scan', source='service_call')
            real = P.create_case(conn, {'title': 'Service call - Front lake pump down', 'client_name': 'Barrington Cove'},
                                 'email scan', source='service_call')
            P.add_todo(conn, f'service-visit:{bad}', 'Add a "Service call - Pumps today - 1 to do" visit')
            conn.execute("DELETE FROM pump_state WHERE key='own_email_calls_removed_2'")
            conn.commit()
            P._remove_own_email_service_calls(conn)
            self.assertEqual(conn.execute('SELECT status FROM pump_cases WHERE id=?', (bad,)).fetchone()[0], 'cancelled')
            self.assertEqual(conn.execute('SELECT status FROM pump_cases WHERE id=?', (real,)).fetchone()[0], 'open')
            self.assertIsNotNone(conn.execute('SELECT done_at FROM pump_todos WHERE key=?', (f'service-visit:{bad}',)).fetchone()[0])
        finally:
            conn.close()

    def test_find_a_job_by_any_quote_or_invoice_number(self):
        conn = P._conn()
        try:
            cid = P.create_case(conn, {'title': 'Lift station repair', 'client_name': 'Quail Run', 'vendor': 'Wettech',
                                       'vendor_quote_number': 'Q-7731', 'vendor_bill_number': '30455',
                                       'sei_invoice_number': '36999'}, 'test')
            conn.execute("UPDATE pump_cases SET jobber=? WHERE id=?",
                         (json.dumps({'quote': {'id': 'Z1', 'number': '9188', 'total': 1235.0}}), cid))
            conn.execute("INSERT INTO pump_docs (kind, status, vendor, doc_number, case_id) "
                         "VALUES ('report', 'filed', 'Wettech', 'WO-5512', ?)", (cid,))
            conn.commit()
        finally:
            conn.close()
        for q in ('Q-7731', '#30455', '36999', '9188', 'WO-5512'):
            ids = [c['id'] for c in self.c.get('/pumps/api/cases?status=all&q=' + q.replace('#', '%23')).get_json()['cases']]
            self.assertIn(cid, ids, q)
        ids = [c['id'] for c in self.c.get('/pumps/api/cases?status=all&q=Z1').get_json()['cases']]
        self.assertNotIn(cid, ids, "Jobber's internal ids don't match")
        self.assertEqual(self.case(cid)['jobber']['quote']['total'], 1235.0)

    def test_sync_left_running_by_a_restart_reads_as_interrupted(self):
        P._state_set('jobber_sync', {'state': 'running', 'started_at': P._now_text(), 'errors': []})
        st = self.c.get('/pumps/api/jobber/items').get_json()['sync']
        self.assertEqual(st['state'], 'interrupted')
        self.assertTrue(st['errors'])
        # While a sync really holds the lock, it still reads as running.
        P._state_set('jobber_sync', {'state': 'running', 'started_at': P._now_text(), 'errors': []})
        with P._FileLock('jobber_sync', blocking=False):
            self.assertEqual(P.jobber_sync_state()['state'], 'running')

    # ── Dec 2026: one bad record stopped every Jobber sync for two weeks ─────────────────────────────────────
    def _sync_item(self, jid, **kw):
        it = {'jobber_id': jid, 'kind': 'quote', 'number': '', 'title': '', 'status': 'awaiting_response',
              'job_type': '', 'client_id': 'C-SYNCT', 'client_name': 'Synctest Gardens', 'property_id': '',
              'property_label': '', 'total': 100.0, 'created_at': '', 'updated_at': '2026-12-10T10:00:00Z',
              'start_at': '', 'completed_at': '', 'approved_at': '', 'web_uri': '', 'category': '', 'po_number': '',
              'client_company': 0}
        it.update(kw)
        return it

    def _run_sync(self, items, prev=None, patches=None):
        """_sync_jobber with Jobber stubbed: the searches return items, every other Jobber call fails."""
        def no_jobber(q, v=None):
            raise P.JobberError('offline in tests')
        base = {'_sync_search': lambda name, spec, sf, term, full: (spec, {i['jobber_id']: i for i in items
                                                                        if name.startswith(i['kind'])}, []),
                '_sync_recent_quotes': lambda seen: [], 'jobber_gql': no_jobber,
                'jobber_status': lambda: {'connected': False}}
        base.update(patches or {})
        saved = {k: getattr(P, k) for k in base}
        for k, v in base.items():
            setattr(P, k, v)
        if prev is not None:
            P._state_set('jobber_sync', prev)
        try:
            return P.sync_jobber()
        finally:
            for k, v in saved.items():
                setattr(P, k, v)

    def _cleanup_sync(self, *jids):
        conn = P._conn()
        conn.execute(f"DELETE FROM pump_jobber_items WHERE jobber_id IN ({','.join('?' * len(jids))})", jids)
        conn.execute("DELETE FROM pump_scada WHERE jobber_client_id='C-SYNCT'")
        conn.commit()
        conn.close()
        P._state_set('jobber_sync', {})
        P._state_set('jobber_sync_log', [])

    def test_rebuild_scada_open_quote_with_null_created_at(self):
        conn = P._conn()
        try:
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, client_id, client_name, "
                         "category, created_at, updated_at, web_uri) VALUES ('Q-SNULL', 'quote', '9901', "
                         "'SCADA renewal', 'awaiting_response', 'C-SYNCT', 'Synctest Gardens', 'scada', NULL, NULL, '')")
            P.rebuild_scada(conn)       # Dec 2026: 'NoneType' object is not subscriptable
            row = conn.execute("SELECT open_quote FROM pump_scada WHERE jobber_client_id='C-SYNCT'").fetchone()
            oq = json.loads(row['open_quote'])
            self.assertEqual((oq['number'], oq['created']), ('9901', ''))
        finally:
            conn.rollback()
            conn.close()
            self._cleanup_sync('Q-SNULL')

    def test_rebuild_scada_skips_ignored_rows(self):
        conn = P._conn()
        try:
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, client_id, client_name, "
                         "category, created_at, ignored) VALUES ('Q-SIGN', 'quote', '9902', 'SCADA renewal', "
                         "'awaiting_response', 'C-SYNCT', 'Synctest Gardens', 'scada', '2026-12-01', 1)")
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, client_id, client_name, "
                         "category, created_at, ignored) VALUES ('I-SIGN', 'invoice', '39902', 'SCADA renewal', "
                         "'awaiting_payment', 'C-SYNCT', 'Synctest Gardens', 'scada', '2026-11-01', 0)")
            P.rebuild_scada(conn)
            row = conn.execute("SELECT open_quote FROM pump_scada WHERE jobber_client_id='C-SYNCT'").fetchone()
            self.assertEqual(row['open_quote'], '', 'a dropped (ignored) quote is not the open quote')
        finally:
            conn.rollback()
            conn.close()
            self._cleanup_sync('Q-SIGN', 'I-SIGN')

    def test_sync_upsert_backfills_created_at(self):
        conn = P._conn()
        # As _refresh_linked_records used to write it: no date, no title, no category.
        conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, status, total, updated_at, synced_at) "
                     "VALUES ('Q-SFILL', 'quote', '9903', 'awaiting_response', 600, '', '2026-12-01 13:00:00')")
        conn.execute("UPDATE pump_jobber_items SET created_at=NULL WHERE jobber_id='Q-SFILL'")
        conn.commit()
        conn.close()
        try:
            self._run_sync([self._sync_item('Q-SFILL', number='9903', title='SCADA system renewal',
                                            created_at='2026-12-01T18:20:00Z', category='scada')])
            conn = P._conn()
            r = conn.execute("SELECT created_at, title, category FROM pump_jobber_items WHERE jobber_id='Q-SFILL'").fetchone()
            conn.close()
            self.assertEqual((r['created_at'], r['title'], r['category']),
                             ('2026-12-01T18:20:00Z', 'SCADA system renewal', 'scada'))
            # A later sync without them never wipes them.
            self._run_sync([self._sync_item('Q-SFILL', number='9903', title='', created_at='', category='scada')])
            conn = P._conn()
            r = conn.execute("SELECT created_at, title FROM pump_jobber_items WHERE jobber_id='Q-SFILL'").fetchone()
            conn.close()
            self.assertEqual((r['created_at'], r['title']), ('2026-12-01T18:20:00Z', 'SCADA system renewal'))
        finally:
            self._cleanup_sync('Q-SFILL')

    def test_one_failing_step_does_not_roll_back_the_sync(self):
        ran = []

        def boom(conn):
            conn.execute("UPDATE pump_jobber_items SET title='rolled back' WHERE jobber_id='Q-SSTEP'")
            raise TypeError("'NoneType' object is not subscriptable")
        try:
            st = self._run_sync([self._sync_item('Q-SSTEP', number='9904', title='Pump repair', created_at='2026-12-10')],
                                prev={'state': 'done', 'finished_at': P._now_text()},
                                patches={'rebuild_scada': boom, 'close_stale_todos': lambda conn: ran.append('before'),
                                         'check_all_irrigation': lambda: ran.append('after')})
            self.assertEqual(st['state'], 'done')
            self.assertTrue(st['partial'])
            self.assertEqual(st['fail_streak'], 0)
            err = next(e for e in st['errors'] if e.startswith('SCADA list: TypeError'))
            self.assertIn('test_pumps.py:', err)    # where it was raised
            self.assertEqual(ran, ['before', 'after'], 'the steps before and after still ran')
            conn = P._conn()
            r = conn.execute("SELECT title FROM pump_jobber_items WHERE jobber_id='Q-SSTEP'").fetchone()
            conn.close()
            self.assertEqual(r['title'], 'Pump repair', "the new record is saved; the failed step's change is not")
        finally:
            self._cleanup_sync('Q-SSTEP')

    def test_safe_logs_traceback(self):
        import contextlib
        def broken_job():
            return [][0]
        P._SAFE_SEEN.clear()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            P._safe(broken_job)()
            P._safe(broken_job)()   # the same error again within the hour: one line, no second traceback
        text = out.getvalue()
        self.assertIn('IndexError', text)
        self.assertRegex(text, r'test_pumps\.py:\d+ in broken_job')
        self.assertEqual(text.count('Traceback (most recent call last)'), 1)
        self.assertIn('failed again', text)

    def test_agent_sync_endpoint_is_read_only(self):
        saved = (P.PUMP_MANAGER_WEBHOOK_KEY, P.start_jobber_sync, P.sync_jobber, P._sync_jobber)
        P.PUMP_MANAGER_WEBHOOK_KEY = 'pm-key'
        def never(*a, **k):
            raise AssertionError('the agent endpoint must not start a sync')
        P.start_jobber_sync = P.sync_jobber = P._sync_jobber = never
        P._state_set('jobber_sync', {'state': 'failed', 'fail_streak': 3, 'where': 'TypeError: x (pumps.py:1 in f)',
                                     'errors': ['x']})
        try:
            self.assertEqual(self.c.get('/pumps/api/agent/sync').status_code, 401)
            r = self.c.get('/pumps/api/agent/sync', headers={'Authorization': 'Bearer pm-key'})
            self.assertEqual(r.status_code, 200)
            j = r.get_json()
            self.assertEqual((j['sync']['state'], j['sync']['fail_streak']), ('failed', 3))
            self.assertIn('pumps.py:1', j['sync']['where'])
            self.assertIn('scan', j)
            self.assertEqual(self.c.post('/pumps/api/agent/sync', headers={'Authorization': 'Bearer pm-key'}).status_code,
                             405)
        finally:
            P.PUMP_MANAGER_WEBHOOK_KEY, P.start_jobber_sync, P.sync_jobber, P._sync_jobber = saved
            P._state_set('jobber_sync', {})

    def test_catch_up_mode_after_long_outage_makes_no_jobber_changes(self):
        conn = P._conn()
        cid = P.create_case(conn, {'title': 'Synctest pump repair', 'client_name': 'Synctest Gardens'}, 'test')
        conn.commit()
        conn.close()
        calls = []
        real_gql = self._orig[2]   # the real one (an earlier test may have left a fake Jobber in place)

        def no_token(force=False):
            raise P.JobberError('offline in tests')

        def step_that_emails_and_mutates(conn):
            P.graph_send('office@example.com', 'Quote #9905 approved', '<p>hi</p>')
            try:
                P.jobber_gql('mutation { jobCreate(input: {}) { job { id } } }')
            except P.JobberError as e:
                calls.append(str(e))
        try:
            self.assertEqual(P.catch_up_days({'state': 'done', 'finished_at': '2026-12-01 13:00:00'},
                                             now=P.datetime(2026, 12, 17, 9, 0)), 16)
            self.assertEqual(P.catch_up_days({'state': 'done', 'finished_at': '2026-12-17 08:00:00'},
                                             now=P.datetime(2026, 12, 17, 9, 0)), 0)
            st = self._run_sync([self._sync_item('Q-SCATCH', number='9905', status='approved')],
                                prev={'state': 'failed', 'fail_streak': 1500, 'finished_at': P._now_text()},
                                patches={'jobber_gql': real_gql, '_access_token': no_token,   # the real hold
                                         '_follow_quotes': lambda conn: [cid],
                                         'close_stale_todos': step_that_emails_and_mutates,
                                         'on_quote_approved': lambda c: calls.append(('approved', c)),
                                         'make_job_from_quote': lambda c, *a: calls.append(('job', c))})
            self.assertEqual(st['state'], 'done')
            self.assertEqual(st['catch_up']['approvals'], [cid])
            self.assertNotIn(('approved', cid), calls)
            self.assertFalse([c for c in calls if isinstance(c, tuple)], 'no job made, no approval follow-up')
            self.assertIn('Held', calls[0])          # the Jobber change was refused before it reached Jobber
            conn = P._conn()
            t = conn.execute("SELECT title, detail FROM pump_todos WHERE key LIKE 'sync-catch-up:%' AND done_at IS NULL "
                             "ORDER BY id DESC").fetchone()
            conn.close()
            self.assertIn('Sync caught up after', t['title'])
            self.assertIn(f'Item {cid}', t['detail'])
            self.assertIn('Email: Quote #9905 approved', t['detail'])
            self.assertIn('Jobber change: jobCreate', t['detail'])
            self.assertTrue(st['last_ok_at'])         # the next sync runs normally
            self.assertEqual(P.catch_up_days(P._state_get('jobber_sync')), 0)
        finally:
            conn = P._conn()
            conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (cid,))
            conn.execute("DELETE FROM pump_todos WHERE key LIKE 'sync-catch-up:%'")
            conn.commit()
            conn.close()
            self._cleanup_sync('Q-SCATCH')

    def test_make_job_from_quote_skips_a_quote_already_a_job_in_jobber(self):
        """Dec 2026: the office converted quotes by hand while the sync was down - Jobber is asked first, and a quote
        that is already a job (or converted) is linked, never made into a second job."""
        conn = P._conn()
        cid = P.create_case(conn, {'title': 'Synctest convert', 'client_name': 'Synctest Gardens',
                                   'jobber': {'quote': {'id': 'Q-SCONV', 'number': '9907'}}}, 'test')
        conn.commit()
        conn.close()
        saved = (P.jobber_status, P.quote_job_in_jobber, P.try_mutation)
        made = []
        P.jobber_status = lambda: {'connected': True}
        P.try_mutation = lambda *a, **k: made.append(a) or {'job': {'id': 'J-NEW'}}
        try:
            P.quote_job_in_jobber = lambda qid: {'id': 'J-SCONV', 'number': '14999', 'uri': ''}
            self.assertEqual(P.make_job_from_quote(cid)['number'], '14999')
            self.assertEqual(made, [])
            self.assertEqual(self.case(cid)['jobber']['job']['id'], 'J-SCONV')
            P.quote_job_in_jobber = lambda qid: {'converted': True}
            P.make_job_from_quote(cid)
            self.assertEqual(made, [])
            def cannot_ask(qid):
                raise P.JobberError('offline')
            P.quote_job_in_jobber = cannot_ask    # can't check: nothing is made, a to-do says so
            P.make_job_from_quote(cid)
            self.assertEqual(made, [])
            P.quote_job_in_jobber = lambda qid: None
            P.make_job_from_quote(cid)
            self.assertEqual(len(made), 1, 'not a job yet: made as before')
        finally:
            P.jobber_status, P.quote_job_in_jobber, P.try_mutation = saved
            conn = P._conn()
            conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (cid,))
            conn.execute("DELETE FROM pump_todos WHERE key=?", (f'quote-to-job:{cid}',))
            conn.commit()
            conn.close()

    def test_init_db_backfills_null_created_at(self):
        conn = P._conn()
        conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, status, updated_at, synced_at) "
                     "VALUES ('Q-SINIT', 'quote', '9906', 'draft', '2026-12-01T18:20:00Z', '2026-12-01 13:30:00')")
        conn.execute("UPDATE pump_jobber_items SET created_at=NULL WHERE jobber_id='Q-SINIT'")
        conn.commit()
        conn.close()
        try:
            P.init_db()
            conn = P._conn()
            r = conn.execute("SELECT created_at FROM pump_jobber_items WHERE jobber_id='Q-SINIT'").fetchone()
            conn.close()
            self.assertEqual(r['created_at'], '2026-12-01T18:20:00Z')
        finally:
            self._cleanup_sync('Q-SINIT')

    def test_newest_note_is_the_pinned_one(self):
        """Dec 2026: a note just written showed under an older pinned "Waiting on the vendor ... expected Nov 25". The
        newest note is pinned (one note on the card); the status it replaced stays in the history, and the job still
        counts as in hand (not back on Schedule)."""
        conn = P._conn()
        cid = P.create_case(conn, {'title': 'Notetest pump', 'client_name': 'Notetest Gardens'}, 'test')
        for k in ('assessment', 'vendor_quote', 'client_quote', 'client_approved'):
            P._set_step(conn, cid, k, at='2026-11-20', by='test')
        P.set_job_status(conn, cid, 'test', 'waiting_vendor', 'waiting on it to be scheduled', '2026-11-25')
        conn.commit()
        conn.close()
        try:
            r = self.c.patch(f'/pumps/api/cases/{cid}', json={'note': 'should be done first of next week'})
            self.assertEqual(r.status_code, 200, r.get_json())
            c = self.case(cid)
            st = c['job_status']
            self.assertEqual((st['kind'], st['text']), ('note', 'should be done first of next week'))
            self.assertEqual(st['was']['kind'], 'waiting_vendor')
            self.assertTrue(P._waiting_on_work(c), 'still in hand - not back on Schedule')
            acts = [e['action'] for e in c['events']]
            self.assertIn('note', acts)
            self.assertIn('status', acts)          # the earlier status is still in the history
            self.c.patch(f'/pumps/api/cases/{cid}', json={'note': 'Tom confirmed Monday'})
            st = self.case(cid)['job_status']
            self.assertEqual((st['text'], st['was']['kind']), ('Tom confirmed Monday', 'waiting_vendor'))
        finally:
            conn = P._conn()
            conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (cid,))
            conn.commit()
            conn.close()

    def test_agent_reads_a_job_as_cases_too(self):
        """Dec 18 2026: Pump Manager asked for /agent/cases/<id> and /cases/<id>/thread and got 404 - the same as
        /jobs/<id>, read only, with the agent key."""
        saved = P.PUMP_MANAGER_WEBHOOK_KEY
        P.PUMP_MANAGER_WEBHOOK_KEY = 'pm-key'
        conn = P._conn()
        cid = P.create_case(conn, {'title': 'Aliastest pump', 'client_name': 'Aliastest Gardens'}, 'test')
        conn.commit()
        conn.close()
        H = {'Authorization': 'Bearer pm-key'}
        try:
            self.c.patch(f'/pumps/api/cases/{cid}', json={'note': 'checked the float switch'})
            a = self.c.get(f'/pumps/api/agent/cases/{cid}', headers=H).get_json()
            b = self.c.get(f'/pumps/api/agent/jobs/{cid}', headers=H).get_json()
            self.assertEqual(a['job']['id'], b['job']['id'])
            self.assertIn('checked the float switch', [h.get('detail') for h in a['job']['history']])
            self.assertEqual(self.c.get(f'/pumps/api/agent/cases/{cid}/thread', headers=H).status_code, 200)
            self.assertEqual(self.c.get(f'/pumps/api/agent/cases/{cid}').status_code, 401)
        finally:
            P.PUMP_MANAGER_WEBHOOK_KEY = saved
            conn = P._conn()
            conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (cid,))
            conn.commit()
            conn.close()

    # ── Dec 2026: the "Pumps today" email had stale and wrong lines ──────────────────────────────────────────
    def test_invoice_before_quote_clears_when_settled(self):
        conn = P._conn()
        ids = []
        for n, (status, jobber) in enumerate((('closed', {}), ('open', {'quote': {'id': 'Q-DG1', 'number': '9991'}}),
                                              ('open', {'invoice': {'id': 'I-DG1', 'number': '39991'}}), ('open', {}))):
            cid = P.create_case(conn, {'title': f'Digestissue {n}', 'client_name': 'Digestissue Gardens'}, 'test')
            conn.execute('UPDATE pump_cases SET status=?, jobber=? WHERE id=?', (status, json.dumps(jobber), cid))
            P.open_issue(conn, cid, 'no_quote', "Wettech's invoice came before their quote")
            ids.append(cid)
        conn.commit()
        try:
            q = P.work_queue(conn)
            listed = {i['case_id'] for i in q['issues']}
            self.assertEqual([c in listed for c in ids], [False, False, False, True])
            open_ = {r[0] for r in conn.execute("SELECT case_id FROM pump_issues WHERE kind='no_quote' AND resolved_at IS NULL")}
            self.assertEqual([c in open_ for c in ids], [False, False, False, True], 'settled ones are resolved')
            # The agent can resolve a false one.
            iid = conn.execute("SELECT id FROM pump_issues WHERE case_id=? AND resolved_at IS NULL", (ids[3],)).fetchone()[0]
            a = P.agent_action(conn, {'type': 'resolve_issue', 'issue_id': iid, 'resolution': 'T&M - no quote coming'})
            self.assertEqual((a['method'], a['path']), ('POST', f'/issues/{iid}/resolve'))
            self.assertFalse(P._AGENT_NEVER.search(a['path']))
            with self.assertRaises(ValueError):
                P.agent_action(conn, {'type': 'resolve_issue', 'issue_id': iid})
        finally:
            conn.execute(f"UPDATE pump_cases SET status='cancelled' WHERE id IN ({','.join('?' * len(ids))})", ids)
            conn.commit()
            conn.close()

    def test_monthly_invoice_flagged_only_after_the_jobber_visit(self):
        today = date(2026, 12, 21)
        visits = {'Visitlater Run': '2026-12-25'}
        row = lambda name: {'account': name, 'vendor': 'Wettech'}
        self.assertFalse(P._maint_due(row('Visitlater Run'), visits, today, False), 'visit on the 25th: not yet')
        self.assertFalse(P._maint_due(row('Visitlater Run'), visits, date(2026, 12, 28), False), 'grace days')
        self.assertTrue(P._maint_due(row('Visitlater Run'), visits, date(2026, 12, 29), False))
        self.assertTrue(P._maint_due(row('Novisit Lakes'), visits, today, False), 'no visit date: from the 20th')
        self.assertFalse(P._maint_due(row('Novisit Lakes'), visits, date(2026, 12, 19), False))
        saved = (P.maint_schedule, P.maint_visit_dates)
        mk = lambda name: {'account': name, 'vendor': 'Wettech', 'frequency': 'monthly', 'hold': '', 'done': None,
                           'billed': '', 'report': '', 'notified': None, 'what': 'Pump', 'where': ''}
        P.maint_schedule = lambda conn, m: [mk('Visitlater Run'), mk('Novisit Lakes')] if m.month == 12 else []
        P.maint_visit_dates = lambda conn, m, today=None: visits
        try:
            P.check_maintenance_done(today=today)
            conn = P._conn()
            t = conn.execute("SELECT detail FROM pump_todos WHERE key='maint-check:2026-12:Wettech:monthly'").fetchone()
            conn.close()
            self.assertIn('Novisit Lakes', t['detail'])
            self.assertNotIn('Visitlater Run', t['detail'])
        finally:
            P.maint_schedule, P.maint_visit_dates = saved
            conn = P._conn()
            conn.execute("DELETE FROM pump_todos WHERE key LIKE 'maint-check:2026-1%'")
            conn.commit()
            conn.close()

    def test_visit_dates_are_read_from_jobber(self):
        # Jobber's own answer, not a stand-in for the function: the dates were read under the wrong name (Dec 2026).
        saved = (P.jobber_status, P.accounts, P._gql_tolerant)
        down = []

        def gql(make, spec, variables, required=()):
            if variables['id'] in down:
                raise P.JobberError('maintenance')
            return {'job': {'visits': {'nodes': [{'id': 'V0', 'startAt': '2026-11-20T14:00:00Z'},
                                                 {'id': 'V1', 'startAt': '2026-12-25T14:00:00Z'}]}}}, spec
        P.jobber_status = lambda: {'connected': True}
        P.accounts = lambda conn: [{'name': 'Visitlater Run', 'pump': {'jobber_job_id': 'J-VD1'}}]
        P._gql_tolerant = gql
        conn = P._conn()
        month, key = date(2026, 12, 1), 'maint_visit_dates:2026-12'
        try:
            P._state_set(key, {}, conn=conn)
            want = {'Visitlater Run': '2026-12-25'}
            self.assertEqual(P.maint_visit_dates(conn, month, date(2026, 12, 21)), want)
            # Jobber down the next day: the last known date is kept, and the failed read isn't saved as the day's answer.
            down.append('J-VD1')
            self.assertEqual(P.maint_visit_dates(conn, month, date(2026, 12, 22)), want)
            self.assertEqual(P._state_get(key, conn=conn)['day'], '')
        finally:
            P.jobber_status, P.accounts, P._gql_tolerant = saved
            P._state_set(key, {}, conn=conn)
            conn.commit()
            conn.close()

    def test_scada_last_renewal_is_the_real_issue_date(self):
        conn = P._conn()
        try:
            r = {'id': 0, 'years': {'2026': '39992'}, 'renewal_date': '2026-03-08'}
            P._state_set('scada_invoice_dates', {}, conn=conn)
            self.assertEqual(P._scada_last_invoiced(conn, r), {'since': '2026-01-01', 'label': '2026 (date not recorded)'})
            P._state_set('scada_invoice_dates', {'39992': '2026-02-12'}, conn=conn)
            self.assertEqual(P._scada_last_invoiced(conn, r)['label'], '2026-02-12')
            self.assertEqual(P._scada_last_invoiced(conn, {'years': {}})['label'], '')
        finally:
            P._state_set('scada_invoice_dates', {}, conn=conn)
            conn.close()

    def test_follow_up_says_where_the_date_came_from(self):
        case = {'id': 1, 'status': 'open', 'stage': 'work_done', 'category': 'repair', 'vendor': 'Wettech',
                'opened_on': '2026-11-10', 'steps': {'client_approved': {'at': '2026-11-15'}},
                'vendor_follow': {'phase': 'job', 'at': '2026-11-20 10:00:00', 'by': 'Office', 'who': 'Tom', 'how': '',
                                  'said': 'Waiting on the vendor', 'expect_by': '2026-11-25', 'check_on': ''}}
        ch = P.vendor_chase(case, today=P.date(2026, 12, 1))
        self.assertNotIn('Tom said by', ch['reason'])
        self.assertIn('expected 2026-11-25 (status update)', ch['reason'])
        # A Jobber visit booked later wins, and a note since is the latest word.
        ch = P.vendor_chase({**case, 'visit_on': '2026-12-19',
                             'job_status': {'kind': 'note', 'text': 'should be done first of next week',
                                            'at': '2026-12-17 09:00:00'}}, today=P.date(2026, 12, 10))
        self.assertIn('visit 2026-12-19', ch['reason'])
        ch = P.vendor_chase({**case, 'job_status': {'kind': 'note', 'text': 'should be done first of next week',
                                                    'at': '2026-12-17 09:00:00'}}, today=P.date(2026, 12, 18))
        self.assertIn('note 2026-12-17: "should be done first of next week"', ch['reason'])
        vendor = {**case, 'vendor_follow': {**case['vendor_follow'], 'how': 'call'}}
        self.assertIn('Tom said by 2026-11-25', P.vendor_chase(vendor, today=P.date(2026, 11, 22))['reason'])

    def test_digest_amounts_names_cuts_and_subject(self):
        def q(**kw):
            base = {k: [] for k in ('todos', 'vendor_bills_to_pay', 'issues', 'needs_scheduling', 'vendor_follow_ups',
                                    'scada_attention', 'to_quote_client', 'waiting_approval', 'waiting_assessment',
                                    'waiting_vendor_quote', 'scheduling_asked', 'waiting_work', 'waiting_bill',
                                    'ready_to_close', 'review_docs')}
            base.update(open_count=7, **kw)
            return base
        long = ('Wettech (Justin / Tom). No invoice yet: Somewhere Lakes, Other Gardens, Third Place, Fourth Pines, '
                'Fifth Landing, Sixth Point, Seventh Cove, Eighth Harbor, Ninth Village, Tenth Reserve, Eleventh Park.')
        bills = [{'id': 1, 'title': 'x', 'client_name': 'intake screen at the Digest irrigation pump station as per',
                  'account_name': 'Digestspring Comm.', 'short_title': '', 'vendor': 'Naples Electric',
                  'vendor_bill_number': '28700', 'bill_amount': 2543.29, 'jobber': {}},
                 {'id': 2, 'title': 'y', 'client_name': 'Digestmemorial', 'short_title': 'Pump station PM',
                  'vendor': 'SiteOne', 'vendor_bill_number': '172800000-001', 'bill_amount': None, 'jobber': {}}]
        saved = P.work_queue
        P.work_queue = lambda conn: q(todos=[{'title': 'December monthly pump invoices: 11 not in', 'detail': long}],
                                      vendor_bills_to_pay=bills)
        try:
            d = P.build_digest(P._conn())
        finally:
            P.work_queue = saved
        self.assertEqual(d['subject'], 'Pumps today - 3 action items')
        self.assertIn('Digestspring Comm. - Naples Electric bill #28700', d['html'])
        self.assertNotIn('intake screen', d['html'])
        self.assertIn('Digestmemorial - Pump station PM - SiteOne bill #172800000-001', d['html'])
        self.assertIn('(amount missing - enter amount to include in pay email)', d['html'])
        self.assertEqual(d['html'].count('amount missing'), 1)
        self.assertEqual(P._clip(long, 60), 'Wettech (Justin / Tom). No invoice yet: Somewhere Lakes…')
        self.assertEqual(P._clip('short', 60), 'short')

    def test_failed_sync_does_not_stay_running(self):
        real = P._sync_jobber
        def boom(full=False, actor='system'):
            P._state_set('jobber_sync', {'state': 'running', 'started_at': P._now_text(), 'errors': []})
            raise RuntimeError('database is locked')
        P._sync_jobber = boom
        try:
            with self.assertRaises(RuntimeError):
                P.sync_jobber()
        finally:
            P._sync_jobber = real
        st = P._state_get('jobber_sync')
        self.assertEqual(st['state'], 'failed')
        self.assertIn('database is locked', st['errors'][-1])

    def test_job_made_in_jobber_shows_up_to_track(self):
        """A pump job made straight in Jobber (no request) is listed to track, and
        tracking it makes an item that is already scheduled."""
        # Pinned to before the Oct 13 visit: after it, the job is a follow-up instead (Nov 2026).
        today = P._today
        P._today = lambda: P.datetime(2026, 10, 8).date()
        try:
            self._job_made_in_jobber_shows_up_to_track()
        finally:
            P._today = today

    def _job_made_in_jobber_shows_up_to_track(self):
        conn = P._conn()
        try:
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, job_type, client_id, "
                         "client_name, property_id, created_at, start_at, category, po_number) VALUES "
                         "('J14542', 'job', '14542', 'Homewood Suites - PO 9323 Pump Service', 'upcoming', 'one_off', "
                         "'CHW', 'Homewood Suites', 'PHW', '2026-10-05T12:00:00Z', '2026-10-13T08:00:00Z', 'pump', '9323')")
            conn.commit()
        finally:
            conn.close()
        queue = self.c.get('/pumps/api/summary').get_json()['queue']
        self.assertIn('J14542', [i['jobber_id'] for i in queue['new_jobber_requests']])
        body = self.c.get('/pumps/api/jobber/items?open=1&kind=request,quote,job').get_json()
        items = body['items']
        self.assertIn('J14542', [i['jobber_id'] for i in items])
        cid = self.c.post('/pumps/api/jobber/items/J14542', json={'action': 'track'}).get_json()['case_id']
        case = self.case(cid)
        self.assertEqual(case['jobber']['job']['number'], '14542')
        # It waits on Wettech's visit to assess (Oct 13), not on a quote or a schedule.
        self.assertEqual(case['stage'], 'assessment')
        steps = {s['key']: s for s in case['step_list']}
        self.assertEqual(steps['assessment'].get('due'), '2026-10-13')
        self.assertFalse(steps['scheduled'].get('at'))
        self.assertFalse(steps['client_approved'].get('at'))
        queue = self.c.get('/pumps/api/summary').get_json()['queue']
        self.assertIn(cid, [c['id'] for c in queue['waiting_assessment']])
        # Wettech's quote coming in means the visit happened.
        self.c.patch(f'/pumps/api/cases/{cid}', json={'steps': {'vendor_quote': '2026-10-14'}})
        case = self.case(cid)
        self.assertEqual(case['stage'], 'client_quote')
        self.assertTrue({s['key']: s for s in case['step_list']}['assessment'].get('at'))
        # Items that never had the visit step don't get it.
        other = self.c.post('/pumps/api/cases', json={'title': 'Plain repair', 'client_name': 'X'}).get_json()
        self.assertEqual(self.case(other.get('case_id') or other['case']['id'])['stage'], 'vendor_quote')
        queue = self.c.get('/pumps/api/summary').get_json()['queue']
        self.assertNotIn('J14542', [i['jobber_id'] for i in queue['new_jobber_requests']])
        # A quote Jobber makes later for the same client and property joins that item by itself.
        conn = P._conn()
        try:
            conn.execute("UPDATE pump_cases SET jobber_property_id='PHW' WHERE id=?", (cid,))
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, client_id, "
                         "property_id, created_at, category, po_number, work_by) VALUES ('Q14600', 'quote', '14600', "
                         "'Extra pump work', 'awaiting_response', 'CHW', 'PHW', '2026-10-07T12:00:00Z', 'pump', '', 'vendor')")
            P._link_jobber_items(conn)
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(self.case(cid)['jobber']['quote']['number'], '14600')
        # A quote sent from Jobber and still out with the client isn't listed; once approved it is.
        conn = P._conn()
        try:
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, client_id, "
                         "created_at, category, po_number) VALUES ('Q14700', 'quote', '14700', 'Pump repair', "
                         "'awaiting_response', 'COTHER', '2026-10-07T12:00:00Z', 'pump', '')")
            conn.commit()
            self.assertNotIn('Q14700', [i['jobber_id'] for i in P.untracked_jobber_items(conn)])
            conn.execute("UPDATE pump_jobber_items SET status='approved' WHERE jobber_id='Q14700'")
            conn.commit()
            self.assertIn('Q14700', [i['jobber_id'] for i in P.untracked_jobber_items(conn)])
        finally:
            conn.close()

    def test_draft_quote_asks_which_property(self):
        self.extracts['q-0810.pdf'] = extraction('quote', 'Q-121', po='PO810', client='Lakeside Pines', subtotal=300)
        q = self.upload('q-0810.pdf')
        P.jobber_gql = FakeJobber(properties=[{'id': 'P1', 'address': {'street1': 'North gate'}},
                                              {'id': 'P2', 'address': {'street1': 'South gate'}}])
        r = self.c.post(f"/pumps/api/docs/{q['doc_id']}/quote", json={'client_id': 'C1'})
        self.assertEqual(r.status_code, 409)
        self.assertTrue(r.get_json()['needs_property'])
        self.assertEqual([p['id'] for p in r.get_json()['properties']], ['P1', 'P2'])
        r = self.c.post(f"/pumps/api/docs/{q['doc_id']}/quote", json={'client_id': 'C1', 'property_id': 'P2'})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))

    def test_non_draft_quote_status_raises_issue(self):
        self.extracts['q-0820.pdf'] = extraction('quote', 'Q-122', po='PO820', client='Sunset Cove', subtotal=400)
        q = self.upload('q-0820.pdf')
        P.jobber_gql = FakeJobber(quote_status='awaiting_response')
        body = self.c.post(f"/pumps/api/docs/{q['doc_id']}/quote", json={'client_id': 'C9', 'property_id': 'P9'}).get_json()
        self.assertTrue(body['success'], body)
        self.assertTrue(any(i['kind'] == 'not_draft' and not i['resolved_at'] for i in self.case(q['case_id'])['issues']))

    def test_draft_quote_like_jobber_quote_9136(self):
        """Tom's Carlise quote (Oct 5 2026), as Simon then entered it by hand: Greenscapes, the Carlisle Pump #1
        exit ("back station"), "Proposal to inspect suction line", one Service Proposal Amount line of
        $1,506.69 (Wettech's $1,158.99 tax included, plus 30%), not taxable."""
        work = ('Field service to check out pump station, found pipe had melted at the fitting going into the pump '
                'suction. Field service to pull and inspect suction line, clean screen and reinstall, furnish ans '
                'install PVC parts needed to repair suction line, prime and test.')
        name = 'Carslie Back Station .docx'
        self.extracts[name] = extraction('quote', '', client='The Carlise', items=[
            {'name': 'Pump station repair', 'description': work, 'quantity': 1, 'unit_price': 1158.99,
             'amount': 1158.99, 'taxable': False, 'is_tax': False}]) | {
            'subtotal': None, 'tax': None, 'total': 1158.99, 'tax_included': True,
            'proposal_title': 'Proposal to inspect suction line', 'doc_date': '2026-10-05'}
        fake = FakeJobber(quote_lines=[{'name': 'Service Proposal Amount', 'description': work, 'quantity': 1,
                                         'unitPrice': 1506.69, 'taxable': False}])
        P.jobber_gql = fake
        P.JOBBER_STATIC_TOKEN, saved = 'test-token', P.JOBBER_STATIC_TOKEN
        try:
            res = self.upload(name, data=b'docx bytes')
            self.assertIsNone(res['auto_quote'], 'nothing drafted on its own')
            self.assertEqual(self.draft(res['doc_id'])['quote']['quote_number'], '812')
            attrs = [v for q, v in fake.calls if 'quoteCreate(' in q][0]['attributes']
            self.assertEqual(attrs['clientId'], 'Z2lkOi8vSm9iYmVyL0NsaWVudC80OTAwNzI1OA==', '"Carlisle" is the Greenscapes account')
            self.assertEqual(attrs['propertyId'], 'Z2lkOi8vSm9iYmVyL1Byb3BlcnR5LzUyOTc4MjYw', '"back station" is the Pump #1 exit')
            self.assertEqual(attrs['title'], 'Proposal to inspect suction line')
            self.assertEqual(len(attrs['lineItems']), 1)
            li = attrs['lineItems'][0]
            self.assertEqual((li['name'], li['unitPrice'], li['quantity'], li['taxable']),
                             ('Service Proposal Amount', 1506.0, 1.0, False))
            self.assertEqual(li['description'], work)
            note = [v for q, v in fake.calls if 'quoteCreateNote' in q][0]
            self.assertEqual(note['id'], 'Q1')
            self.assertIn('Wettech quote', note['input']['message'])
            self.assertIn('$1,158.99 (includes sales tax)', note['input']['message'])
            self.assertIn('$1,506.00 (30% markup)', note['input']['message'])
            self.assertFalse(any(w in q for q, _ in fake.calls for w in ('Send', 'MarkAsSent')))
            queue = self.c.get('/pumps/api/summary').get_json()['queue']
            self.assertNotIn(res['doc_id'], [d['id'] for d in queue['quotes_to_draft']])
            # Wettech's bill matches its quote: the client is invoiced what they were quoted.
            self.extracts['b-carlise.pdf'] = extraction('bill', '29150', client='The Carlise', subtotal=1088.25,
                                                        tax=70.74)
            b = self.upload('b-carlise.pdf')
            self.assertEqual(b['case_id'], res['case_id'])
            sugg = self.c.get(f"/pumps/api/docs/{b['doc_id']}").get_json()['doc']['invoice_suggestion']
            self.assertEqual(sugg['from_quote'], '812')
            self.assertEqual([(l['name'], l['unit_price']) for l in sugg['line_items']],
                             [('Service Proposal Amount', 1507.0)])
        finally:
            P.JOBBER_STATIC_TOKEN = saved

    def test_carlise_quote_without_claude(self):
        """No Anthropic key: the built-in reader alone turns Tom's emailed Word quote into the 9136 draft."""
        self.assertFalse(P.USE_CLAUDE)
        from docx import Document
        d = Document()
        for t in ('of Southwest Florida LLC', 'Email: wettec@verizon.net', 'October 5, 2026', 'Stahlman England',
                  'Attn: Andrea', 'RE: The Carlise', 'We are pleased to quote you on the following services',
                  'Field service to check out pump station, found pipe had melted at the fitting going into the pump '
                  'suction.  Field service to pull and inspect suction line, clean screen and reinstall, furnish ans '
                  'install PVC parts needed to repair suction line, prime and test.',
                  'Your Cost --------------- $ 1158.99', 'Price includes Sales tax and in freight', 'Thank You'):
            d.add_paragraph(t)
        buf = io.BytesIO()
        d.save(buf)
        fake = FakeJobber()
        P.jobber_gql = fake
        P.JOBBER_STATIC_TOKEN, saved = 'test-token', P.JOBBER_STATIC_TOKEN
        try:
            form = {'file': (io.BytesIO(buf.getvalue()), 'Carslie Back Station .docx')}
            res = self.c.post('/pumps/api/docs', data=form, content_type='multipart/form-data').get_json()['results'][0]
            self.assertEqual(res['review'], '', 'a Wettech quote read cleanly is trusted')
            self.assertTrue(res['case_id'])
            self.assertEqual(self.draft(res['doc_id'])['quote']['quote_number'], '812')
        finally:
            P.JOBBER_STATIC_TOKEN = saved
        attrs = [v for q, v in fake.calls if 'quoteCreate(' in q][0]['attributes']
        self.assertEqual((attrs['clientId'], attrs['propertyId']), ('Z2lkOi8vSm9iYmVyL0NsaWVudC80OTAwNzI1OA==', 'Z2lkOi8vSm9iYmVyL1Byb3BlcnR5LzUyOTc4MjYw'))
        self.assertEqual(attrs['title'], 'Proposal to pull and inspect suction line')
        li = attrs['lineItems'][0]
        self.assertEqual((li['name'], li['unitPrice'], li['taxable']), ('Service Proposal Amount', 1506.0, False))
        self.assertTrue([v for q, v in fake.calls if 'quoteCreateNote' in q])
        self.c.post(f"/pumps/api/cases/{res['case_id']}/delete", json={'reason': 'test done'})

    def test_forwarded_quote_with_letterhead_in_page_header(self):
        """Simon forwards Tom's quote to PO@: the sender is one of us and Wettech's details are only in the
        Word page header - it must still be read as a Wettech quote."""
        from docx import Document
        d = Document()
        hdr = d.sections[0].header.paragraphs[0]
        hdr.text = 'Water Equipment Technologies of Southwest Florida LLC - Email: wettec@verizon.net'
        for t in ('October 6, 2026', 'Stahlman England', 'RE: Egret Landing',
                  'We are pleased to quote you on the following services',
                  'Field service to replace check valve on pump #1, prime and test.',
                  'Your Cost --------------- $ 840.00', 'Price includes Sales tax and in freight'):
            d.add_paragraph(t)
        buf = io.BytesIO()
        d.save(buf)
        text = P.extract_text('Egret.docx', buf.getvalue())
        self.assertIn('wettec@verizon.net', text)
        res = P.ingest_document('Egret Landing pump.docx', buf.getvalue(), source='email', actor='email scan',
                                email={'uid': 'fw-1', 'from': 'office@stahlman-england.com',
                                       'subject': 'FW: Egret Landing', 'preview': ''})
        self.assertEqual((res['kind'], res['review']), ('quote', ''), res)
        doc = self.c.get(f"/pumps/api/docs/{res['doc_id']}").get_json()['doc']
        self.assertEqual((doc['vendor'], doc['client_name'], doc['total']), ('Wettech', 'Egret Landing', 840.0))
        # A PDF forward whose only Wettech mark is the forwarded header in the email body.
        self.texts['fw-invoice.pdf'] = 'INVOICE\nBill To Stahlman-England\nRE: Egret Landing\nTotal $840.00'
        res = P.ingest_document('fw-invoice.pdf', b'%PDF fw', source='email', actor='email scan',
                                email={'uid': 'fw-2', 'from': 'office@stahlman-england.com', 'subject': 'FW: Invoice',
                                       'preview': 'From: Tom Morgan <tomm@wettec.biz> Sent: Monday'})
        doc = self.c.get(f"/pumps/api/docs/{res['doc_id']}").get_json()['doc']
        self.assertEqual(doc['vendor'], 'Wettech')

    def test_client_found_through_its_property_despite_typos(self):
        props = [{'id': 'PX1', 'address': {'street1': '1 Osprey Ct', 'street2': 'Osprey Point - Pump #1', 'city': 'Naples'}},
                 {'id': 'PX2', 'address': {'street1': '2 Osprey Ct', 'street2': 'Osprey Point - Pump #2', 'city': 'Naples'}}]
        fake = FakeJobber(properties=props, clients=[
            {'id': 'LS1', 'name': 'Sunrise Landscaping', 'isLead': False, 'isArchived': False, 'properties': props},
            {'id': 'XX', 'name': 'Bayview Towers', 'isLead': False, 'isArchived': False, 'properties': []}])
        P.jobber_gql = fake
        cands = P.search_clients('The Ospray Pointe')
        self.assertEqual(cands[0]['id'], 'LS1', 'the community is a property of the landscape company')
        self.assertEqual(len(cands[0]['matching_properties']), 2)
        t = P.resolve_quote_target({'client_name': 'Ospray Pointe', 'site': 'Pump #2', 'file_name': 'q.pdf'})
        self.assertEqual((t['client_id'], t['property_id']), ('LS1', 'PX2'))
        t = P.resolve_quote_target({'client_name': 'Ospray Pointe', 'file_name': 'q.pdf'})
        self.assertEqual((t['client_id'], t['property_id']), ('LS1', None), 'two pumps, no hint: a person picks')

    def test_approved_client_quote_is_not_waiting_on_the_vendor_quote(self):
        """Carlisle (Oct 2026): our quote #9136 approved, no Wettech quote filed
        here - not "Waiting on quote from Wettech"."""
        self.assertEqual(P._stage({'client_quote': {'at': '2026-10-01'}, 'client_approved': {'at': '2026-10-02'}}),
                         'scheduled')
        self.assertEqual(P._stage({'client_quote': {'at': '2026-10-01'}}), 'client_approved')
        self.assertEqual(P._stage({}), 'vendor_quote')
        self.assertEqual(P._stage({'vendor_bill': {'at': '2026-10-01'}}), 'vendor_quote', 'bill before quote still waits')
        # Homewood (Oct 2026): billed at the bill + 30% and our invoice drafted - not waiting on a quote.
        self.assertEqual(P._stage({'scheduled': {'at': '2026-10-01'}, 'work_done': {'at': '2026-10-01'},
                                   'vendor_bill': {'at': '2026-10-01'}, 'bill_checked': {'at': '2026-10-02'},
                                   'invoice_drafted': {'at': '2026-10-02'}}), 'report_logged')

    def test_job_takes_the_client_its_jobber_quote_and_documents_name(self):
        """University Highlands (Oct 2026): filed as "Village Walk", quoted in Jobber to University Highlands."""
        conn = P._conn()
        try:
            cid = P.create_case(conn, {'title': 'University Highlands- Field service to remove pump',
                                       'client_name': 'Village Walk', 'vendor': 'Wettech'}, 'test')
            keep = P.create_case(conn, {'title': 'Pump #2 rebuild', 'client_name': 'Osprey Point', 'vendor': 'Wettech'}, 'test')
            for case_id, qid, client, doc_client in ((cid, 'QUH', 'University Highlands', 'University Highlands'),
                                                     (keep, 'QOP', 'Sunrise Landscaping', 'Osprey Point')):
                conn.execute('UPDATE pump_cases SET jobber=? WHERE id=?', (json.dumps({'quote': {'id': qid}}), case_id))
                conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, client_name, status) "
                             "VALUES (?, 'quote', '1', ?, 'awaiting_response')", (qid, client))
                conn.execute("INSERT INTO pump_docs (kind, status, client_name, case_id, file_name) "
                             "VALUES ('quote', 'filed', ?, ?, 'q.docx')", (doc_client, case_id))
            self.assertEqual(P.reconcile_client_names(conn), [cid])
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(self.case(cid)['client_name'], 'University Highlands')
        self.assertEqual(self.case(keep)['client_name'], 'Osprey Point', 'a community quoted under its landscaper keeps its name')

    def test_parts_lead_waits_then_follow_up_after_14_days(self):
        """A quote saying "2-3 weeks": once approved the job waits on parts and comes up to follow up with Tom once
        they can be in (3 weeks after the approval - Dec 2026; with no lead time, 14 days)."""
        self.assertEqual(P.parts_lead_in('Delivery: 2-3 weeks after receipt of order'), '2-3 weeks')
        self.assertEqual(P.parts_lead_in('It will take 2-3 weeks to deliver after approval.'), '2-3 weeks')
        self.assertEqual(P.parts_lead_in('Delivery: 3-5 days after receipt of order'), '3-5 days')   # over 3 days counts (Oct 30 2026)
        case = {'id': 1, 'status': 'open', 'stage': 'scheduled', 'category': 'repair', 'vendor': 'Wettech',
                'parts_lead': '2-3 weeks', 'opened_on': '2026-09-20',
                'steps': {'client_approved': {'at': '2026-10-01'}}}
        # Dec 2026: not before the parts can be in - 3 weeks from the approval (Oct 22), asked the next workday.
        ch = P.vendor_chase(case, today=P.date(2026, 10, 14))
        self.assertEqual((ch['state'], ch['check_on'], ch['parts']), ('waiting', '2026-10-23', '2-3 weeks'))
        ch = P.vendor_chase(case, today=P.date(2026, 10, 23))
        self.assertEqual(ch['state'], 'follow_up')
        self.assertIn('parts', ch['reason'])
        # No lead time on the quote: still waiting on the parts, followed up the same.
        ch = P.vendor_chase({**case, 'parts_lead': ''}, today=P.date(2026, 10, 2))
        self.assertEqual((ch['state'], ch['parts_wait'], ch['check_on']), ('waiting', True, '2026-10-15'))
        self.assertIn('waiting on parts', ch['reason'])
        # Our own technician has no parts to wait on: schedule straight away.
        ch = P.vendor_chase({**case, 'vendor': P.IN_HOUSE}, today=P.date(2026, 10, 2))
        self.assertEqual((ch['state'], ch['parts_wait']), ('follow_up', False))

    def test_approved_quote_sent_by_hand_waits_on_tom(self):
        """Huntington #6 (quote 9160, Oct 2026): the office emailed the approved
        quote to Tom themselves - the to-do is done and the job waits on Tom's
        reply about when it'll be scheduled."""
        self.extracts['q-0916.pdf'] = extraction('quote', 'Q-916', po='PO916', client='Huntington Lakes')
        q = self.upload('q-0916.pdf')
        cid = q['case_id']
        self.c.patch(f'/pumps/api/cases/{cid}', json={'steps': {'client_quote': '2026-10-09',
                                                                'client_approved': '2026-10-14'}})
        conn = P._conn()
        try:
            P.add_sign_todo(conn, dict(conn.execute('SELECT * FROM pump_cases WHERE id=?', (cid,)).fetchone()))
            conn.commit()
        finally:
            conn.close()
        case = self.case(cid)
        self.assertEqual(case['stage'], 'scheduled')
        self.assertFalse(case['chase']['last_at'], 'not sent yet')
        r = self.c.post(f'/pumps/api/cases/{cid}/quote_sent', json={}).get_json()
        self.assertTrue(r['success'], r)
        case = self.case(cid)
        ch = case['chase']
        self.assertTrue(ch['last_at'])
        self.assertEqual(ch['state'], 'waiting')
        self.assertIn("when it'll be scheduled", ch['said'])
        todos = self.c.get('/pumps/api/summary').get_json()['queue']['todos']
        self.assertFalse([t for t in todos if t['key'] == f'sign-quote:{cid}'], 'the send-it-to-Tom to-do is done')
        doc = self.c.get(f"/pumps/api/docs/{q['doc_id']}").get_json()['doc']
        self.assertTrue(doc['jobber']['sent_by_hand'])

    def test_waiting_on_quote_catches_up_with_a_quote_sent_in_jobber(self):
        """Magnolia Cove (Oct 2026): "Quote is needed" kept waiting on Wettech's
        quote after quote #9186 went to the client from another job - it's
        merged into that job. With no job behind the quote, it's linked."""
        conn = P._conn()
        try:
            b = P.create_case(conn, {'title': 'Quote is needed', 'client_name': 'Magnolia Cove',
                                     'opened_on': '2026-10-07'}, 'test')
            a = P.create_case(conn, {'title': 'Pressure transducer', 'client_name': 'Magnolia Cove',
                                     'opened_on': '2026-10-13',
                                     'jobber': {'quote': {'id': 'QM9186', 'number': '9186'}}}, 'test')
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, client_id, "
                         "client_name, total, created_at) VALUES ('QM9186', 'quote', '9186', 'Proposal - transducer', "
                         "'awaiting_response', 'CMAG', 'MAGNOLIA COVE', 1022, '2026-10-14T16:28:48Z')")
            # A job opened after the quoting job, at the same client, is new work: left alone.
            later = P.create_case(conn, {'title': 'Motor', 'client_name': 'Magnolia Cove',
                                         'opened_on': '2026-10-14'}, 'test')
            done = P.reconcile_quote_waits(conn)
            self.assertIn(('merged', b, a), done)
            self.assertNotIn(later, [x[1] for x in done])
            self.assertEqual(conn.execute('SELECT status FROM pump_cases WHERE id=?', (b,)).fetchone()[0], 'cancelled')
            self.assertEqual(conn.execute('SELECT status FROM pump_cases WHERE id=?', (a,)).fetchone()[0], 'open')
            # And Wettech's quote read as "Magnolia Cove Pressure Transducer" files on that job, not a new one.
            e = P.create_case(conn, {'title': 'Quote is needed', 'client_name': 'Lakewood Ranch',
                                     'opened_on': '2026-10-07'}, 'test')
            self.assertEqual(P._find_case_for(conn, {'kind': 'quote', 'client_name': 'Lakewood Ranch Pressure '
                                                                                     'Transducer'})[0], e)
            # A quote made by hand in Jobber, on no job: linked to the job waiting on it.
            c = P.create_case(conn, {'title': 'Quote is needed', 'client_name': 'Pelican Sound Estates',
                                     'opened_on': '2026-10-07'}, 'test')
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, client_id, "
                         "client_name, total, created_at) VALUES ('QB1', 'quote', '9190', 'Proposal - valve', "
                         "'awaiting_response', 'CPEL', 'Pelican Sound Estates', 900, '2026-10-14T10:00:00Z')")
            self.assertIn(('linked', c, '9190'), P.reconcile_quote_waits(conn))
            P._follow_quotes(conn)
            self.assertEqual(conn.execute('SELECT stage FROM pump_cases WHERE id=?', (c,)).fetchone()[0],
                             'client_approved', 'quote sent: waiting on the client, not on Wettech')
            # An older quote (before the job opened) is not this work.
            d = P.create_case(conn, {'title': 'Quote is needed', 'client_name': 'Sunset Cove',
                                     'opened_on': '2026-10-10'}, 'test')
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, client_id, "
                         "client_name, total, created_at) VALUES ('QSUN8000', 'quote', '8000', 'Old', "
                         "'awaiting_response', 'CSUN', 'Sunset Cove', 500, '2026-09-01T10:00:00Z')")
            self.assertNotIn(d, [x[1] for x in P.reconcile_quote_waits(conn)])
            conn.rollback()
        finally:
            conn.close()

    def test_approved_quote_is_emailed_to_the_office_once(self):
        """Quote 9160 (Oct 2026): an approval is emailed to the office straight
        away - send the approved quote to Tom - once per job."""
        self.extracts['q-0931.pdf'] = extraction('quote', 'Q-931', po='PO931', client='Huntington Lakes')
        q = self.upload('q-0931.pdf')
        cid = q['case_id']
        conn = P._conn()
        try:
            conn.execute('UPDATE pump_cases SET jobber=? WHERE id=?', (json.dumps(
                {'quote': {'id': 'Q9160', 'number': '9160', 'total': 1884.14, 'uri': 'https://j/q/9160'}}), cid))
            conn.commit()
        finally:
            conn.close()
        sent = []
        P.graph_send, saved = (lambda to, subject, html, atts=None, sender=None: sent.append((to, subject, html))), P.graph_send
        P.jobber_gql = FakeJobber()
        try:
            P.on_quote_approved(cid)
            P.on_quote_approved(cid)
        finally:
            P.graph_send = saved
        self.assertEqual(len(sent), 1, 'once per job')
        # The mailbox scan doesn't read the approval email as a service call (Lely, quote 9152).
        self.assertTrue(P.from_this_app('Simon <office@stahlman-england.com>', sent[0][1]))
        self.assertIsNone(P.handle_service_call_email('m9152', 'office@stahlman-england.com', sent[0][1],
                                                      'Lely approved our quote #9152. Next: send the approved pump quote'))
        to, subject, html = sent[0]
        self.assertEqual(to, P.DIGEST_TO)
        self.assertIn('Quote #9160 approved - Huntington Lakes', subject)
        self.assertIn('I already sent it', html)
        self.assertIn('https://j/q/9160', html)

    def test_quick_check_sees_an_approval_without_the_full_sync(self):
        """Huntington #5 (quote 9149, Oct 2026): approved in Jobber - the
        5-minute check reads our open quotes straight from Jobber, ticks the
        approval, puts "send it to Tom" on To do and emails the office."""
        self.extracts['q-0949.pdf'] = extraction('quote', 'Q-949', po='PO949', client='Huntington Five')
        q = self.upload('q-0949.pdf')
        cid = q['case_id']
        conn = P._conn()
        try:
            conn.execute('UPDATE pump_cases SET jobber=? WHERE id=?', (json.dumps(
                {'quote': {'id': 'Q9149', 'number': '9149', 'status': 'awaiting_response', 'total': 1760.02}}), cid))
            conn.commit()
        finally:
            conn.close()

        class Fake(FakeJobber):
            def __call__(self, query, variables=None):
                if 'quote(id' in query and (variables or {}).get('id') == 'Q9149':
                    self.calls.append((query, variables))
                    return {'quote': {'id': 'Q9149', 'quoteNumber': 9149, 'quoteStatus': 'approved',
                                      'amounts': {'total': 1760.02}, 'jobberWebUri': 'https://j/q/9149',
                                      'updatedAt': '2026-10-14T14:25:18Z'}}
                return super().__call__(query, variables)
        sent = []
        P.jobber_gql = Fake()
        P.JOBBER_STATIC_TOKEN, saved_tok = 'test-token', P.JOBBER_STATIC_TOKEN
        P.graph_send, saved = (lambda to, subject, html, atts=None, sender=None: sent.append(subject)), P.graph_send
        try:
            self.assertIn(cid, P.check_quote_approvals())
            self.assertEqual(P.check_quote_approvals(), [], 'seen once')
        finally:
            P.graph_send, P.JOBBER_STATIC_TOKEN = saved, saved_tok
        case = self.case(cid)
        self.assertTrue({s['key']: s for s in case['step_list']}['client_approved'].get('at'))
        self.assertEqual(case['stage'], 'scheduled')
        self.assertEqual(sent, ['Quote #9149 approved - Huntington Five: send it to Tom'])
        todos = self.c.get('/pumps/api/summary').get_json()['queue']['todos']
        self.assertTrue(any(t['key'] == f'sign-quote:{cid}' for t in todos))

    def test_approval_reopens_a_job_closed_while_its_quote_was_out(self):
        """Huntington #5 / #6 (Oct 2026): their jobs were off the watchlist when
        the client approved quotes 9149 and 9160 - the approval reopens them.
        A finished job whose approval was already ticked stays closed."""
        conn = P._conn()
        try:
            gone = P.create_case(conn, {'title': 'Check out #5 pump station', 'client_name': 'Huntington Reopen',
                                        'jobber': {'quote': {'id': 'QR9149', 'number': '9149',
                                                             'status': 'awaiting_response'}}}, 'test')
            conn.execute("UPDATE pump_cases SET status='cancelled', stage='cancelled' WHERE id=?", (gone,))
            done = P.create_case(conn, {'title': 'Old finished job', 'client_name': 'Huntington Reopen',
                                        'jobber': {'quote': {'id': 'QR8000', 'number': '8000',
                                                             'status': 'awaiting_response'}}}, 'test')
            for k in P.STEP_KEYS:
                P._set_step(conn, done, k, at='2026-10-01', by='test')
            self.assertEqual(conn.execute('SELECT status FROM pump_cases WHERE id=?', (done,)).fetchone()[0], 'closed')
            conn.commit()
        finally:
            conn.close()
        statuses = {'QR9149': 'approved', 'QR8000': 'converted'}

        class Fake(FakeJobber):
            def __call__(self, query, variables=None):
                jid = (variables or {}).get('id')
                if 'quote(id' in query and jid in statuses:
                    return {'quote': {'id': jid, 'quoteNumber': jid[2:], 'quoteStatus': statuses[jid],
                                      'amounts': {'total': 100}, 'jobberWebUri': '', 'updatedAt': '2026-10-14T14:25:00Z'}}
                return super().__call__(query, variables)
        P.jobber_gql = Fake()
        P.JOBBER_STATIC_TOKEN, saved_tok = 'test-token', P.JOBBER_STATIC_TOKEN
        P.graph_send, saved = (lambda *a, **k: None), P.graph_send
        try:
            self.assertIn(gone, P.check_quote_approvals())
        finally:
            P.graph_send, P.JOBBER_STATIC_TOKEN = saved, saved_tok
        case = self.case(gone)
        self.assertEqual((case['status'], case['stage']), ('open', 'scheduled'))
        self.assertIn('reopened', [e['action'] for e in case['events']])
        self.assertEqual(self.case(done)['status'], 'closed', 'a finished job stays closed')

    def test_jobs_show_days_since_the_last_action(self):
        """Oct 2026: each job says how long since anything was done on it, and what."""
        conn = P._conn()
        try:
            cid = P.create_case(conn, {'title': 'Last action test', 'client_name': 'Idle Pines'}, 'test')
            conn.execute("UPDATE pump_events SET at='2026-01-02 09:00:00' WHERE case_id=?", (cid,))
            conn.commit()
        finally:
            conn.close()
        la = next(c for c in self.c.get('/pumps/api/cases?status=open').get_json()['cases'] if c['id'] == cid)['last_action']
        self.assertEqual((la['at'], la['action']), ('2026-01-02', 'created'))
        self.assertEqual(la['days'], (P._today() - P.date(2026, 1, 2)).days)
        self.c.patch(f'/pumps/api/cases/{cid}', json={'notes': 'Called the manager'})
        la = self.case(cid)['last_action']
        self.assertEqual(la['days'], 0, 'an edit is an action')

    def test_quote_drafted_from_an_unfiled_document_gets_a_job(self):
        """Homewood Suites (quote 9176, Oct 2026): drafted from a vendor quote that
        was on no job, so nothing followed it. Drafting now files it on a job;
        and those drafted before are filed once on start-up."""
        self.extracts['q-0976.pdf'] = extraction('quote', 'Q-976', po='PO976', client='Lakeside Pines')
        q = self.upload('q-0976.pdf')
        conn = P._conn()
        try:
            conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (q['case_id'],))
            conn.execute('UPDATE pump_docs SET case_id=NULL WHERE id=?', (q['doc_id'],))
            conn.commit()
        finally:
            conn.close()
        P.jobber_gql = FakeJobber()
        r = self.draft(q['doc_id'], client_id='C1', property_id='P1')
        self.assertTrue(r['success'], r)
        doc = self.c.get(f"/pumps/api/docs/{q['doc_id']}").get_json()['doc']
        self.assertTrue(doc['case_id'], 'filed on a job')
        case = self.case(doc['case_id'])
        self.assertEqual((case['status'], case['jobber']['quote']['number']), ('open', '812'))
        # Drafted before this: filed on start-up, the quote linked.
        conn = P._conn()
        try:
            conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (doc['case_id'],))
            conn.execute('UPDATE pump_docs SET case_id=NULL WHERE id=?', (q['doc_id'],))
            conn.execute("DELETE FROM pump_state WHERE key='file_quoted_docs'")
            conn.commit()
            P._file_quoted_docs(conn)
            cid = conn.execute('SELECT case_id FROM pump_docs WHERE id=?', (q['doc_id'],)).fetchone()[0]
        finally:
            conn.close()
        case = self.case(cid)
        self.assertEqual((case['status'], case['jobber']['quote']['number']), ('open', '812'))

    def test_short_job_names_to_skim(self):
        """Oct 2026: the watchlist names a job "Client · work" in a few words."""
        for title, client, short in (
                ('Magnolia Cove Pressure Transducer - Furnish and install new 0-150 Pressure transducer, wire up, '
                 'program and test', 'Magnolia Cove Pressure Transducer', 'Magnolia Cove · New 0-150 Pressure transducer'),
                ('Proposal to inspect suction line', 'Carlisle (The Carlisle)', 'Carlisle · Inspect suction line'),
                ('Proposal to check out #6 pump station', 'HUNTINGTON LAKES MASTER  ASSOCIATION  C/O Moore PM Services',
                 'Huntington Lakes · Check out #6 pump station'),
                ('Service call - Pump at the front lake is not running', 'Lely', 'Lely · Pump at the front lake'),
                ('Repairs as discussed', 'Quail Run', 'Quail Run · Repairs as discussed')):
            self.assertEqual(P.short_title({'title': title, 'client_name': client}), short)

    def test_homewood_optional_on_the_cost_line(self):
        """Wettech's Homewood Suites letter (Oct 14 2026): the option's work and
        its "Your Additional Cost" are on one line - an optional line, not in
        the total."""
        text = ('October 14, 2026\nStahlman England\nAttn: Andrea\nRE: Homewood Suites\n'
                'We are pleased to quote you on the following services\n'
                'Field service to check out well nor pumping, pulled with crane and crew, found pump had overheated '
                'and fell off pipe, we recovered all equipment from well and suggest the following\n'
                'Furnish and install new 5 HP pump, motor, 130 foot wire, 20 foot certalock pipe, drop nipple and '
                'coupling, wire up and test.\n                    Your Cost ---------------- $ 5427.63\n'
                'Optional ... replace all PVC pipe with galvanized pipe            Your Additional Cost ... $ 534.86\n'
                'Price includes Sales tax\nTerms: Net 10 days\n')
        x = P._clean_extraction(P._regex_extract(text, 'tomm@wettec.biz', 'Homewood Suites'))
        self.assertEqual(x['total'], 5427.63)
        self.assertEqual([(i['amount'], i.get('optional', False)) for i in x['line_items']],
                         [(5427.63, False), (534.86, True)])
        self.assertEqual(x['line_items'][1]['description'], 'Replace all PVC pipe with galvanized pipe')
        lines = P.one_line_items(x, 30)
        self.assertEqual([(l['unit_price'], bool(l.get('optional')), l['taxable']) for l in lines],
                         [(round(5427.63 * 1.3, 2), False, False), (round(534.86 * 1.3, 2), True, False)])
        # Our client quote in whole dollars, the cents dropped ($7,055.92 -> $7,055).
        self.assertEqual([l['unit_price'] for l in P.suggest_quote(x)['line_items']], [7055.0, 695.0])
        # Tom's typo ("well nor pumping") doesn't go to the client.
        s = P.suggest_quote(x)
        self.assertIn('check out well not pumping', s['line_items'][0]['description'])
        self.assertEqual(s['title'], 'Proposal to check out well not pumping')
        self.assertEqual(s['corrections'], ['"nor pumping" -> "not pumping"'])
        self.assertEqual(P.fix_typos('neither Wettech nor Gulfshore')[1], [], 'a real "nor" stays')

    def test_huntington_6_letter_is_one_quote_with_an_optional_line(self):
        """Wettech, Oct 8 2026: a control box at $1,780.11 and "Possibly
        needed" a new motor at $4,836.90 - one quote: the control box, and
        the motor as an optional line not in the total."""
        self.texts['huntington6.pdf'] = (
            "October 8, 2026\nStahlman England\nAttn: Simon\nRE: Huntington #6\n"
            "We are pleased to quote you on the following services\n"
            "Field service to check out #6 pump station, found all of the capacitors and potential relay blown, "
            "suggest starting with a control box replacement, and testing.\n\nFurnish and install new 10 HP deluxe "
            "control box, wire up and test.\n\n                Your Cost ---------------- $ 1780.11\n"
            "Possibly needed- Field service to pull and inspect pump and motor, replace motor with new 10 HP 230 "
            "volt 1 PH motor reusing pump end, reinstall, wire up and test\n"
            "                 Your Cost --------------- $ 4836.90\nPrices include Sales tax\n"
            "Terms: Net 10 days\nDelivery: 2-3 days after receipt of order\nPrices good for 30 days.\n")
        self.extracts['huntington6.pdf'] = extraction('quote', '', client='Huntington #6', subtotal=6616.01)
        fake = FakeJobber()
        P.jobber_gql = fake
        P.JOBBER_STATIC_TOKEN, saved = 'test-token', P.JOBBER_STATIC_TOKEN
        try:
            doc = self.upload('huntington6.pdf')
            self.assertFalse(doc.get('parts'))
            self.assertEqual(self.case(doc['case_id'])['vendor_quote_total'], 1780.11)
            self.draft(doc['doc_id'])
        finally:
            P.JOBBER_STATIC_TOKEN = saved
        made = [v['attributes'] for qq, v in fake.calls if 'quoteCreate(' in qq]
        self.assertEqual(len(made), 1, 'one quote')
        lines = made[0]['lineItems']
        self.assertEqual([(l['unitPrice'], bool(l.get('optional'))) for l in lines],
                         [(2314.0, False), (6287.0, True)])
        self.assertIn('motor', lines[1]['description'])

    def test_delete_from_to_do_list(self):
        """The ✕ on a To do row takes it off the list - the job is left as it
        is, Undo brings the row back, and the job's next step shows again."""
        self.extracts['q-0142.pdf'] = extraction('quote', 'Q-142', po='PO142', client='Lakeside Pines', subtotal=700)
        res = self.upload('q-0142.pdf', data=self._pdf())
        queue = lambda: self.c.get('/pumps/api/summary').get_json()['queue']
        row = next(d for d in queue()['quotes_to_draft'] if d['id'] == res['doc_id'])
        self.assertEqual(row['todo_key'], f"doc:{res['doc_id']}")
        self.assertTrue(self.c.post('/pumps/api/todos/hide', json={'key': row['todo_key']}).get_json()['success'])
        self.assertNotIn(res['doc_id'], [d['id'] for d in queue()['quotes_to_draft']])
        self.assertEqual(self.case(res['case_id'])['status'], 'open', 'the job itself is left alone')
        top = self.c.get('/pumps/api/undo').get_json()['actions'][0]
        self.assertEqual(top['label'], 'Took a row off the To do list')
        self.c.post(f"/pumps/api/undo/{top['id']}", json={})
        self.assertIn(res['doc_id'], [d['id'] for d in queue()['quotes_to_draft']])
        # An item's row: gone for this step only.
        j = self.c.post('/pumps/api/cases', json={'title': 'Hide me', 'client_name': 'Quail Run'}).get_json()
        cid = j.get('case_id') or j['case']['id']
        rows = lambda: [c for k, v in queue().items() if isinstance(v, list) for c in v
                        if isinstance(c, dict) and c.get('todo_key', '').startswith(f'case:{cid}:')]
        key = rows()[0]['todo_key']
        self.c.post('/pumps/api/todos/hide', json={'key': key})
        self.assertEqual(rows(), [])
        conn = P._conn()
        conn.execute("UPDATE pump_cases SET stage='scheduled' WHERE id=?", (cid,))
        conn.commit()
        conn.close()
        self.assertEqual([r['todo_key'] for r in rows()], [f'case:{cid}:scheduled'])
        self.assertEqual(self.c.post('/pumps/api/todos/hide', json={'key': "x'; DROP"}).status_code, 400)
        # Deleted from the list, then the same letter uploaded again: it's back.
        self.c.post('/pumps/api/todos/hide', json={'key': row['todo_key']})
        self.assertNotIn(res['doc_id'], [d['id'] for d in queue()['quotes_to_draft']])
        self.upload('q-0142.pdf', data=self._pdf())
        self.assertIn(res['doc_id'], [d['id'] for d in queue()['quotes_to_draft']])

    def test_ready_client_approved(self):
        """Sopra called: ready for their maintenance. Off hold for the diver,
        followed under Waiting on others until both service reports are in."""
        acc = lambda: next(x for x in self.c.get('/pumps/api/accounts').get_json()['accounts']
                           if x['name'] == 'Sopra Luxury Living')
        self.assertEqual(acc()['lake']['status'], 'hold')
        r = self.c.post('/pumps/api/accounts/ready', json={'name': 'Sopra Luxury Living'}).get_json()
        self.assertEqual((r['vendors'], r['unheld']), (['Wettech', 'Gulfshore'], True))
        self.assertEqual(acc()['lake']['status'], 'active')
        self.assertEqual(acc()['visit']['link']['vendors'], ['Wettech', 'Gulfshore'])
        q = self.c.get('/pumps/api/summary').get_json()['queue']
        self.assertEqual([v['link']['account'] for v in q['waiting_visits']], ['Sopra Luxury Living'])
        self.assertNotIn('visit', [t['kind'] for t in q['todos']])
        self.assertEqual(self.c.get('/pumps/api/undo').get_json()['actions'][0]['label'], 'Client ready for maintenance')

        def report(vendor):
            conn = P._conn()
            conn.execute("INSERT INTO pump_docs (kind, status, vendor, client_name, file_name, created_at) "
                         "VALUES ('report', 'filed', ?, 'Sopra Luxury Living', 'r.docx', ?)", (vendor, P._now_text()))
            conn.commit()
            conn.close()
        report('Wettech')
        q = self.c.get('/pumps/api/summary').get_json()['queue']
        self.assertEqual(q['waiting_visits'][0]['link']['reported'], ['Wettech'])
        report('Gulfshore')
        self.assertEqual(self.c.get('/pumps/api/summary').get_json()['queue']['waiting_visits'], [])
        self.assertIsNone(acc()['visit'])
        self.assertEqual(self.c.post('/pumps/api/accounts/ready', json={'name': 'Nobody'}).status_code, 400)

    def test_dismissed_quote_sent_again_is_read_again(self):
        self.extracts['q-0143.pdf'] = extraction('quote', 'Q-143', po='PO143', client='Lakeside Pines', subtotal=700)
        res = self.upload('q-0143.pdf', data=self._pdf())
        self.c.post(f"/pumps/api/docs/{res['doc_id']}", json={'status': 'dismissed'})
        self.extracts['q-0143.pdf'] = extraction('quote', 'Q-143', po='PO143', client='Lakeside Pines', subtotal=750)
        again = self.upload('q-0143.pdf', data=self._pdf())
        self.assertTrue(again.get('read_again'), again)
        doc = self.c.get(f"/pumps/api/docs/{res['doc_id']}").get_json()['doc']
        self.assertEqual((doc['status'], doc['subtotal']), ('filed', 750))
        q = self.c.get('/pumps/api/summary').get_json()['queue']
        self.assertIn(res['doc_id'], [d['id'] for d in q['quotes_to_draft']])

    def test_page_knows_its_version(self):
        """An open page compares its version with the server's and reloads
        itself after a new deployment."""
        v = self.c.get('/pumps/api/summary').get_json()['version']
        self.assertEqual(v, P.APP_VERSION)
        self.assertIn(f'const APP_VERSION = "{v}"', self.c.get('/pumps').get_data(as_text=True))

    def test_pump_quote_goes_on_the_maintenance_jobs_property(self):
        """Anna's Place (Oct 2026): two properties - the billing P.O. Box and
        the one on the recurring "Quarterly 400" job. Our quote goes on the
        job's; a pump the vendor names is said in the title."""
        props = [{'id': 'PBILL', 'address': {'street1': 'C/O Advanced Property Management Services',
                                             'street2': 'P.O. Box 37296', 'city': 'Charlotte'}},
                 {'id': 'PJOB', 'address': {'street1': 'C/O Advanced Property Management Services',
                                            'street2': '1035 Collier Center Way, Suite #7', 'city': 'Naples'}}]
        jobs = [{'id': 'J475', 'jobNumber': 475, 'title': 'Quarterly 400', 'jobStatus': 'upcoming',
                 'jobType': 'RECURRING', 'property': {'id': 'PJOB'}},
                {'id': 'J7018', 'jobNumber': 7018, 'title': "Anna's Place- **WET**PO-0010", 'jobStatus': 'archived',
                 'jobType': 'ONE_OFF', 'property': {'id': 'PJOB'}}]

        class Fake(FakeJobber):
            def __call__(self, query, variables=None):
                if 'client(id' in query:
                    return {'client': {'id': variables['id'], 'name': "INC ANA'S PLACE HOMEOWNER'S ASSOCIATION",
                                       'properties': props, 'jobs(first: 40)': {'nodes': jobs}}}
                return super().__call__(query, variables)
        P.jobber_gql = Fake(clients=[{'id': 'CANA', 'name': "INC ANA'S PLACE HOMEOWNER'S ASSOCIATION",
                                      'isLead': False, 'isArchived': False, 'properties': props}])
        doc = {'client_name': "Anna's Place", 'file_name': 'Annas Place tank.docx',
               'description': 'Furnish and install new bladder tank, set to correct air pressure and test.'}
        t = P.resolve_quote_target(doc, {'jobber_client_id': 'CANA', 'jobber': '{}'})
        self.assertEqual((t['client_id'], t['property_id']), ('CANA', 'PJOB'))
        # The item remembers the billing address from an earlier quote: still the job's.
        t = P.resolve_quote_target(doc, {'jobber_client_id': 'CANA', 'jobber_property_id': 'PBILL', 'jobber': '{}'})
        self.assertEqual(t['property_id'], 'PJOB')
        # A big client (Autumn Woods HOA): the monthly job isn't in the first 40
        # jobs - it's asked for among the recurring ones.
        aw_props = [{'id': 'P6416', 'address': {'street1': '6416 Autumn Woods Boulevard', 'city': 'Naples'}},
                    {'id': 'P6721', 'address': {'street1': 'AUTUMN WOODS COMMUNITY', 'street2': '6721 AUTUMN WOODS BLVD',
                                                'city': 'Naples'}}]
        old = [{'id': f'JO{n}', 'jobNumber': n, 'title': 'Irrigation repair', 'jobStatus': 'archived',
                'jobType': 'ONE_OFF', 'property': {'id': 'P6416'}} for n in range(40)]

        class Big(FakeJobber):
            def __call__(self, query, variables=None):
                if 'jobType: RECURRING' in query:
                    return {'client': {'id': variables['id'], 'jobs': {'nodes': [
                        {'id': 'J9659', 'jobNumber': 9659, 'title': 'Monthly 3605', 'jobStatus': 'upcoming',
                         'jobType': 'RECURRING', 'property': {'id': 'P6721', 'address': {
                             'street1': 'AUTUMN WOODS COMMUNITY', 'street2': '6721 AUTUMN WOODS BLVD', 'city': 'Naples'}}}]}}}
                if 'client(id' in query:
                    return {'client': {'id': variables['id'], 'name': 'AUTUMN WOODS HOA COMMUNITY',
                                       'properties': aw_props, 'jobs(first: 40)': {'nodes': old}}}
                return super().__call__(query, variables)
        P.jobber_gql = Big()
        t = P.resolve_quote_target({'client_name': 'Autumn Woods 1', 'file_name': 'aw.docx'},
                                   {'jobber_client_id': 'CAW', 'jobber': '{}'})
        self.assertEqual(t['property_id'], 'P6721')
        # A home on Autumn Woods remembered for "Autumn Woods" from an earlier
        # quote: still the monthly job's property.
        conn = P._conn()
        conn.execute("INSERT INTO pump_site_aliases (place, area, client_id, client_name, property_id, property_label) "
                     "VALUES ('Autumn Woods', '', 'CAW', 'AUTUMN WOODS HOA COMMUNITY', 'P6416', '6416 Autumn Woods Boulevard')")
        conn.commit()
        conn.close()
        t = P.resolve_quote_target({'client_name': 'Autumn Woods', 'file_name': 'aw.docx'})
        self.assertEqual((t['client_id'], t['property_id']), ('CAW', 'P6721'))
        # The job's property isn't in the client's property list: the job says what it is.
        aw_props[1] = {'id': 'P6537', 'address': {'street1': '6537 Chestnut Circle', 'city': 'Naples'}}
        t = P.resolve_quote_target({'client_name': 'Autumn Woods 1', 'file_name': 'aw.docx'},
                                   {'jobber_client_id': 'CAW', 'jobber': '{}'})
        self.assertEqual((t['property_id'], t['property_label']),
                         ('P6721', 'AUTUMN WOODS COMMUNITY, 6721 AUTUMN WOODS BLVD, Naples'))
        P.jobber_gql = Fake()
        # Which pump goes in the title.
        self.assertEqual(P.suggest_quote({**doc, 'description': 'Field service to replace check valve, pump #4 '
                                                             'station', 'line_items': []})['title'],
                         'Proposal to replace check valve - Pump #4')
        self.assertEqual(P.suggest_quote({**doc, 'description': 'Furnish and install new check valve on pump #4',
                                          'line_items': []})['title'],
                         'Proposal - Furnish and install new check valve on pump #4', 'already says which pump')
        self.assertNotIn('Pump #', P.suggest_quote({**doc, 'line_items': []})['title'])

    def test_quote_is_never_drafted_on_its_own(self):
        """A vendor quote that reads cleanly waits in To do for the office to
        click Draft quote - nothing is made in Jobber until then."""
        self.extracts['q-0141.pdf'] = extraction('quote', 'Q-141', po='PO141', client='Lakeside Pines', subtotal=700)
        fake = FakeJobber()
        P.jobber_gql = fake
        P.JOBBER_STATIC_TOKEN, saved = 'test-token', P.JOBBER_STATIC_TOKEN
        try:
            res = self.upload('q-0141.pdf', data=self._pdf())
            self.c.post(f"/pumps/api/docs/{res['doc_id']}/read_again", json={})
        finally:
            P.JOBBER_STATIC_TOKEN = saved
        self.assertTrue(res['case_id'])
        self.assertEqual([q for q, _ in fake.calls if 'quoteCreate(' in q], [])
        queue = self.c.get('/pumps/api/summary').get_json()['queue']
        self.assertIn(res['doc_id'], [d['id'] for d in queue['quotes_to_draft']])

    def test_miramar_is_miromar(self):
        a = P.match_site_alias({'client_name': 'Miramar Lakes', 'file_name': 'Inv_29100.pdf'})
        self.assertEqual((a['client_name'], a['property_id']),
                         ('MIROMAR LAKES', 'Z2lkOi8vSm9iYmVyL1Byb3BlcnR5LzM4MTYzODEy'))
        self.assertEqual(P.match_site_alias({'client_name': 'Miromar Lakes', 'file_name': 'x.pdf'})['client_name'],
                         'MIROMAR LAKES')
        for other in ('Miramar Lakes Beach and Gulf Club', 'Miramar Lakes CDD', 'Miramar Lakes Golf & Country Club'):
            self.assertIsNone(P.match_site_alias({'client_name': other, 'file_name': 'x.pdf'}), other)
        # The Carlisle names still apply ("The Carlise" adds nothing of its own).
        self.assertEqual(P.match_site_alias({'client_name': 'The Carlise', 'file_name': 'Carslie Back Station .docx'})
                         ['area'], 'back station')

    def test_site_names(self):
        names = self.c.get('/pumps/api/site-names').get_json()['site_names']
        self.assertIn(('Carlisle', 'back station', 'Z2lkOi8vSm9iYmVyL1Byb3BlcnR5LzUyOTc4MjYw'), [(n['place'], n['area'], n['property_id']) for n in names])
        r = self.c.post('/pumps/api/site-names', json={'place': 'Heron Bay', 'area': 'front pump', 'client_id': 'C7',
                                                       'client_name': 'Heron Bay HOA', 'property_id': 'P7'})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        a = P.match_site_alias({'client_name': 'Heron Bay', 'file_name': 'Heron Bay front pump quote.pdf'})
        self.assertEqual(a['property_id'], 'P7')
        self.assertIsNone(P.match_site_alias({'client_name': 'Heron Glen', 'file_name': 'x.pdf'}))
        aid = [n['id'] for n in r.get_json()['site_names'] if n['place'] == 'Heron Bay'][0]
        bot = A.app.test_client()
        h = {'Authorization': 'Bearer test-openclaw-key'}
        self.assertEqual(bot.post('/api/pumps/site-names', json={'place': 'X', 'client_id': 'Y'}, headers=h).status_code, 403)
        self.assertEqual(bot.post(f'/api/pumps/site-names/{aid}/delete', json={}, headers=h).status_code, 403)
        self.c.post(f'/pumps/api/site-names/{aid}/delete', json={})
        self.assertIsNone(P.match_site_alias({'client_name': 'Heron Bay', 'file_name': 'Heron Bay front pump.pdf'}))

    def test_openclaw_cannot_draft_client_quotes(self):
        self.extracts['q-0830.pdf'] = extraction('quote', 'Q-123', po='PO830', client='Lakeside Pines', subtotal=500)
        q = self.upload('q-0830.pdf')
        fake = FakeJobber()
        P.jobber_gql = fake
        r = A.app.test_client().post(f"/api/pumps/docs/{q['doc_id']}/quote", json={'client_id': 'C1', 'property_id': 'P1'},
                                     headers={'Authorization': 'Bearer test-openclaw-key'})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(fake.calls, [])

    def test_vendor_bill_due_once_client_pays(self):
        self.extracts['q-0900.pdf'] = extraction('quote', 'Q-130', po='PO900', client='Lakeside Pines', subtotal=900)
        self.extracts['b-0900.pdf'] = extraction('bill', '30100', po='PO900', client='Lakeside Pines', subtotal=900)
        self.upload('q-0900.pdf')
        b = self.upload('b-0900.pdf')
        cid = b['case_id']
        self.assertEqual(self.case(cid)['vendor_pay']['state'], 'unpaid')
        P.jobber_gql = FakeJobber()
        self.assertTrue(self.c.post(f"/pumps/api/docs/{b['doc_id']}/invoice", json={'client_id': 'C1'}).get_json()['success'])

        def jobber_says(status):
            conn = P._conn()
            try:
                conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status) "
                             "VALUES ('INV1', 'invoice', '5001', 'Pump service', ?) "
                             "ON CONFLICT(jobber_id) DO UPDATE SET status=excluded.status", (status,))
                P._follow_invoices(conn)
                conn.commit()
            finally:
                conn.close()

        def to_pay():
            return [c['id'] for c in self.c.get('/pumps/api/summary').get_json()['queue']['vendor_bills_to_pay']]
        jobber_says('awaiting_payment')
        self.assertEqual(self.case(cid)['vendor_pay']['state'], 'unpaid', 'sent, not paid yet')
        self.assertNotIn(cid, to_pay())
        # The item closes before the client pays; the alert must still come.
        conn = P._conn()
        try:
            conn.execute("UPDATE pump_cases SET status='closed' WHERE id=?", (cid,))
            conn.commit()
        finally:
            conn.close()
        jobber_says('paid')
        case = self.case(cid)
        self.assertEqual(case['vendor_pay']['state'], 'due')
        self.assertIn(cid, to_pay())
        self.assertTrue(any(e['action'] == 'pay vendor' for e in case['events']))
        # A ready-to-paste email asks Christian to pay it.
        conn = P._conn()
        try:
            conn.execute("CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT)")
            conn.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('christian_email', 'christian@example.com')")
            conn.commit()
        finally:
            conn.close()
        mail = self.c.get(f'/pumps/api/cases/{cid}/pay_email').get_json()['email']
        self.assertEqual(mail['to'], 'christian@example.com')
        self.assertIn('Wettech invoice #30100', mail['subject'])
        self.assertIn('Please pay Wettech invoice #30100 for $', mail['body'])
        self.assertIn('Jobber invoice #5001', mail['body'])
        self.assertEqual(mail['bill_doc_id'], b['doc_id'])
        # Clicking Send emails it from the PO mailbox with the bill attached - only when clicked.
        sent, real_send = [], P.graph_send
        P.graph_send = lambda to, subject, html, attachments=None, sender=None: sent.append((to, subject, html, attachments))
        try:
            self.assertEqual(sent, [], 'nothing goes out on its own')
            r = self.c.post(f'/pumps/api/cases/{cid}/pay_email/send', json={'body': 'Hi Christian,\nPlease pay it.'})
            self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
            self.assertEqual(len(sent), 1)
            self.assertEqual(sent[0][0], 'christian@example.com')
            self.assertIn('Please pay it.', sent[0][2])
            self.assertEqual(len(sent[0][3]), 1)
            # Sent = paid (Oct 19 2026): off the list.
            q = self.c.get('/pumps/api/summary').get_json()['queue']['vendor_bills_to_pay']
            self.assertNotIn(cid, [c['id'] for c in q])
            self.assertEqual(self.case(cid)['vendor_paid_on'], P._today().isoformat())

            # Sent once: never again (Dec 2026).
            r = self.c.post(f'/pumps/api/cases/{cid}/pay_email/send', json={})
            self.assertEqual(r.status_code, 400)
            self.assertIn('already emailed to Christian', r.get_json()['error'])
            self.assertEqual(len(sent), 1)
            P._state_set('pay_emailed', {})

            def refuse(*a, **k):
                raise RuntimeError('Microsoft 365 said HTTP 403: Access is denied.')
            P.graph_send = refuse
            r = self.c.post(f'/pumps/api/cases/{cid}/pay_email/send', json={})
            self.assertEqual(r.status_code, 502)
            self.assertIn('Access is denied', r.get_json()['error'])
        finally:
            P.graph_send = real_send
        # OpenClaw may not say a vendor was paid.
        r = A.app.test_client().patch(f'/api/pumps/cases/{cid}', json={'vendor_paid_on': '2026-10-08'},
                                      headers={'Authorization': 'Bearer test-openclaw-key'})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.c.patch(f'/pumps/api/cases/{cid}', json={'vendor_paid_on': 'soon'}).status_code, 400)
        r = self.c.patch(f'/pumps/api/cases/{cid}', json={'vendor_paid_on': '2026-10-08'})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        pay = r.get_json()['case']['vendor_pay']
        self.assertEqual((pay['state'], pay['paid_on'], pay['paid_by']), ('paid', '2026-10-08', 'Office Tester'))
        self.assertNotIn(cid, to_pay())
        # Undo.
        self.c.patch(f'/pumps/api/cases/{cid}', json={'vendor_paid_on': ''})
        self.assertIn(cid, to_pay())

    # ── the diver ───────────────────────────────────────────────────────────
    def test_diver_sites_and_monthly_email(self):
        j = self.c.get('/pumps/api/dives').get_json()
        names = {x['name']: x for x in j['sites']}
        self.assertTrue({"Anna's Place", 'Spanish Wells Lake Club', 'Clubside', 'Riviera Golf Estates 2'} <= set(names))
        # From the lake sheet: quarterly, January only, April/October; former accounts kept but off the lists.
        self.assertEqual(names["Anna's Place"]['months'], '1,4,7,10')
        self.assertEqual((names["Anna's Place"]['diver_cost'], names["Anna's Place"]['our_bill']), ('$125.00', '$400.00'))
        self.assertEqual(names['Evergreen (Bradenton)']['months'], '1')
        self.assertEqual(names['Riviera Golf Estates 2']['months'], '4,10')
        self.assertEqual(names['Bentley Village']['active'], 0)
        self.assertEqual(names['Warm Springs Comm. Assoc.']['needs_dive'], 0, 'Naples Electric does it')
        self.assertEqual(names['Spanish Wells Lake Club']['status'], 'meet')
        self.assertEqual(names['Sopra Luxury Living']['status'], 'hold')
        self.assertEqual(j['settings']['to'], 'Gulfshoreyachts@gmail.com')
        # A site that doesn't need diving, one only in some months, and a one-time note.
        r = self.c.post('/pumps/api/dives/sites', json={'name': 'Lely Pump Station', 'equipment': '1 Pump',
                                                         'needs_dive': False})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.c.post('/pumps/api/dives/sites', json={'id': names['Morton Grove']['id'], 'months': '4,7,10'})
        self.c.post('/pumps/api/dives/sites', json={'id': names['Caymas']['id'],
                                                     'month_note': 'Gate is being replaced - call the office.'})
        self.assertEqual(self.c.get('/pumps/api/dives/preview?month=2026-11-01').get_json()['sites'], 0,
                         'nobody is due in November')
        p = self.c.get('/pumps/api/dives/preview?month=2027-01-01').get_json()
        self.assertEqual(p['subject'], 'Diver schedule - January 2027 - Stahlman-England')
        t = p['text']
        self.assertTrue(t.startswith('Hi Jordan!'))
        for name in ("Anna's Place", 'Clubside', 'Evergreen (Bradenton)', 'The Reserve @ Estero'):
            self.assertIn(name, t)
        for name in ('Riviera Golf Estates 2', 'Bentley Village', 'Warm Springs', 'Morton Grove'):
            self.assertNotIn(name, t)
        self.assertIn('Please see the attached list for January. Please note that Spanish Wells Lake Club has '
                      'requested to meet with you onsite.', t)
        self.assertIn('HOLD OFF - Called client to set up visit - waiting on approval. - Sopra Luxury Living', t)
        self.assertIn('Diver to check the rope that holds the float and filter.', t)
        self.assertIn('Gate code #0422', t)
        self.assertIn('Gate is being replaced', t)
        self.assertNotIn('Lely', t)
        self.assertIn('Andrea Mitchell', t)
        self.assertIn('<b>Anna&#x27;s Place</b>' if '&#x27;' in p['html'] else "<b>Anna's Place</b>", p['html'])
        october = self.c.get('/pumps/api/dives/preview?month=2026-10-01').get_json()['text']
        self.assertIn('Morton Grove', october)
        self.assertNotIn('Riviera Golf Estates 2', october)   # not tracked since Nov 3 2026

        # Sending: once a month, from the PO mailbox, copied to Andrea, Word list attached.
        sent = []

        class Resp:
            status_code, content = 202, b''

        real_post = P.http_requests.post
        P.http_requests.post = lambda url, **kw: (sent.append((url, kw['json'])), Resp())[1]
        P.CFG['graph_token'], P.CFG['mail_from'] = (lambda: 'tok'), 'PO@stahlman-england.com'
        try:
            res = P.send_dive_email(P.datetime(2027, 1, 1).date())
            self.assertTrue(res['sent'])
            url, body = sent[0]
            self.assertIn('/users/PO@stahlman-england.com/sendMail', url)
            m = body['message']
            self.assertEqual([r['emailAddress']['address'] for r in m['toRecipients']], ['Gulfshoreyachts@gmail.com'])
            self.assertEqual([r['emailAddress']['address'] for r in m['ccRecipients']], ['Andrea@stahlman-england.com'])
            self.assertEqual([r['emailAddress']['address'] for r in m['replyTo']], ['Andrea@stahlman-england.com'])
            self.assertEqual(m['attachments'][0]['name'], 'Diver schedule January 2027.docx')
            self.assertGreater(len(m['attachments'][0]['contentBytes']), 1000)
            # The one-time note was for that email only; the month is not sent twice.
            caymas = [x for x in self.c.get('/pumps/api/dives').get_json()['sites'] if x['name'] == 'Caymas'][0]
            self.assertEqual(caymas['month_note'], '')
            self.assertEqual(P.send_dive_email(P.datetime(2027, 1, 1).date()), {'skipped': 'already sent this month'})
            self.assertEqual(len(sent), 1)
            # Switched off, the 1st only adds the to-do.
            P._now, real_now = (lambda: P.datetime(2027, 4, 1, 8, 5, tzinfo=P.TZ)), P._now
            try:
                self.c.post('/pumps/api/dives/settings', json={'auto': False})
                P._scheduled_dive_email()
                self.assertEqual(len(sent), 1)
                # Switched on (the default), the hourly check sends the month once; mid-month it does nothing.
                self.c.post('/pumps/api/dives/settings', json={'auto': True})
                P._scheduled_dive_email()
                P._scheduled_dive_email()
                self.assertEqual(len(sent), 2)
                self.assertIn('April 2027', sent[1][1]['message']['subject'])
                P._now = lambda: P.datetime(2027, 4, 15, 8, 5, tzinfo=P.TZ)
                P._scheduled_dive_email()
                self.assertEqual(len(sent), 2)
            finally:
                P._now = real_now
                self.c.post('/pumps/api/dives/settings', json={'auto': False})
            # A failed send is logged and tried again later.
            class Bad:
                status_code, content, text = 403, b'x', 'Access denied'

                def json(self):
                    return {'error': {'message': 'Access is denied'}}
            P.http_requests.post = lambda url, **kw: Bad()
            with self.assertRaises(RuntimeError):
                P.send_dive_email(P.datetime(2027, 7, 1).date())
            self.assertIsNone(P._state_get('dive_email:2027-07'))
            log = self.c.get('/pumps/api/dives').get_json()['sent']
            self.assertIn('Access is denied', log[0]['error'])
        finally:
            P.http_requests.post = real_post
            P.CFG['graph_token'] = None
        # OpenClaw can't change the list or email the diver.
        bot = A.app.test_client()
        h = {'Authorization': 'Bearer test-openclaw-key'}
        self.assertEqual(bot.post('/api/pumps/dives/send', json={}, headers=h).status_code, 403)
        self.assertEqual(bot.post('/api/pumps/dives/sites', json={'name': 'X'}, headers=h).status_code, 403)

    def test_todo_list_and_diver_email_todo(self):
        P.ensure_monthly_todos(P.datetime(2026, 11, 1).date())
        self.assertFalse([t for t in self.c.get('/pumps/api/todos').get_json()['todos']
                          if t['key'] == 'diver-email:2026-11'], 'no sites due in November - no to-do')
        P.ensure_monthly_todos(P.datetime(2027, 1, 1).date())
        P.ensure_monthly_todos(P.datetime(2027, 1, 1).date())
        todos = self.c.get('/pumps/api/summary').get_json()['queue']['todos']
        nov = [t for t in todos if t['key'] == 'diver-email:2027-01']
        self.assertEqual(len(nov), 1, 'one per month')
        self.assertEqual(nov[0]['title'], 'Email Jordan the January diver list')
        self.assertIn('Gulfshoreyachts@gmail.com', nov[0]['detail'])
        # The list is ready to attach.
        r = self.c.get('/pumps/api/dives/docx?month=2027-01-01')
        self.assertEqual(r.status_code, 200)
        self.assertIn('Diver schedule January 2027.docx', r.headers['Content-Disposition'])
        # Ticked off, and back again.
        j = self.c.post(f"/pumps/api/todos/{nov[0]['id']}/done", json={'done': True}).get_json()
        self.assertTrue([t for t in j['todos'] if t['id'] == nov[0]['id']][0]['done_at'])
        self.assertNotIn(nov[0]['id'], [t['id'] for t in self.c.get('/pumps/api/summary').get_json()['queue']['todos']])
        self.c.post(f"/pumps/api/todos/{nov[0]['id']}/done", json={'done': False})
        self.assertIn(nov[0]['id'], [t['id'] for t in self.c.get('/pumps/api/summary').get_json()['queue']['todos']])
        # The office's own to-dos.
        j = self.c.post('/pumps/api/todos', json={'title': 'Call Spanish Wells HOA about the dive'}).get_json()
        mine = [t for t in j['todos'] if t['title'] == 'Call Spanish Wells HOA about the dive'][0]
        self.assertEqual(self.c.post('/pumps/api/todos', json={'title': ' '}).status_code, 400)
        self.c.post(f"/pumps/api/todos/{mine['id']}/delete", json={})
        self.assertNotIn(mine['id'], [t['id'] for t in self.c.get('/pumps/api/todos').get_json()['todos']])

    def test_pipeline_dashboard(self):
        sample = self.c.get('/pumps/api/pipeline?sample=1').get_json()
        self.assertTrue(sample['sample'])
        self.assertEqual([st['key'] for st in sample['stages']],
                         ['quote', 'approval', 'scheduling', 'work', 'billing', 'payment'])
        self.assertEqual(sum(st['count'] for st in sample['stages']), sample['kpis']['open'])
        self.assertEqual(len(sample['weeks']), 8)
        # Live: a real item lands in its stage, with what's next.
        self.extracts['q-pl.pdf'] = extraction('quote', 'Q-150', po='PO990', client='Pipeline Pines', subtotal=700)
        q = self.upload('q-pl.pdf')
        live = self.c.get('/pumps/api/pipeline').get_json()
        self.assertFalse(live['sample'])
        quote = [st for st in live['stages'] if st['key'] == 'quote'][0]
        mine = [j for j in quote['jobs'] if j['id'] == q['case_id']][0]
        self.assertEqual(mine['next'], 'Quote sent to client')
        self.assertEqual(mine['jobber_uri'], '', 'not linked to Jobber yet')
        # Once linked, the job opens its Jobber record - the quote while quoting.
        self.c.patch(f"/pumps/api/cases/{q['case_id']}", json={'jobber': {
            'quote': {'id': 'QX', 'number': '9136', 'uri': 'https://secure.getjobber.com/quotes/66752875'},
            'job': {'id': 'JX', 'number': '1609', 'uri': 'https://secure.getjobber.com/work_orders/41420018'}}})
        live = self.c.get('/pumps/api/pipeline').get_json()
        mine = [j for st in live['stages'] for j in st['jobs'] if j['id'] == q['case_id']][0]
        self.assertEqual((mine['jobber_uri'], mine['jobber_label']),
                         ('https://secure.getjobber.com/quotes/66752875', 'quote #9136'))
        self.assertTrue(any(j['jobber_uri'] for st in sample['stages'] for j in st['jobs']))
        # Scheduled work shows up in the weeks ahead.
        when = (P._today() + P.timedelta(days=3)).isoformat()
        self.c.patch(f"/pumps/api/cases/{q['case_id']}", json={'scheduled_for': when})
        live = self.c.get('/pumps/api/pipeline').get_json()
        self.assertIn(when, [e['date'] for w in live['weeks'] for e in w['events']])
        ev = [e for w in live['weeks'] for e in w['events'] if e['date'] == when][0]
        self.assertEqual(ev['jobber_uri'], 'https://secure.getjobber.com/work_orders/41420018', 'the job, for a visit')

    # ── who can get in ───────────────────────────────────────────────────────
    def test_access(self):
        anon = A.app.test_client()
        self.assertEqual(anon.get('/pumps/api/summary').status_code, 401)
        self.assertEqual(anon.get('/api/pumps/summary').status_code, 401)
        self.assertEqual(anon.get('/api/pumps/summary', headers={'Authorization': 'Bearer wrong'}).status_code, 401)
        self.assertEqual(anon.get('/api/pumps/summary',
                                  headers={'Authorization': 'Bearer test-openclaw-key'}).status_code, 200)
        tech = A.app.test_client()
        with tech.session_transaction() as s:
            s['username'], s['role'] = 'tech1', 'technician'
        self.assertEqual(tech.get('/pumps/api/summary').status_code, 401)
        self.assertEqual(tech.get('/pumps').status_code, 302)
        self.assertEqual(self.c.get('/pumps').status_code, 200)
        # The job panel's script uses these; a page without them can't open a job.
        page = self.c.get('/pumps').get_data(as_text=True)
        for name in ('MONEY', 'CATS', 'STEPS'):
            self.assertRegex(page, rf'\bconst {name}\s*=', name)
        self.assertIn('function journeyHtml', page)

    def test_office_writes_need_csrf_but_openclaw_does_not(self):
        A.app.config['WTF_CSRF_ENABLED'] = True
        try:
            r = self.c.post('/pumps/api/cases', json={'title': 'CSRF probe'})
            self.assertIn(r.status_code, (400, 302), 'refused (the app redirects on a bad CSRF token)')
            A.app.config['WTF_CSRF_ENABLED'] = False
            self.assertEqual(self.c.get('/pumps/api/cases?status=all&q=CSRF probe').get_json()['cases'], [])
            A.app.config['WTF_CSRF_ENABLED'] = True
            bot = A.app.test_client()
            r = bot.post('/api/pumps/cases', json={'title': 'Pump #3 tripping', 'client_name': 'Gulf Harbor'},
                         headers={'Authorization': 'Bearer test-openclaw-key'})
            self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
            self.assertEqual(r.get_json()['case']['source'], 'openclaw')
        finally:
            A.app.config['WTF_CSRF_ENABLED'] = False

    def test_openclaw_is_off_unless_switched_on(self):
        """The office uses Pumps on its own: the bot door answers only with PUMPS_OPENCLAW on."""
        bot = A.app.test_client()
        h = {'Authorization': 'Bearer test-openclaw-key'}
        self.assertEqual(bot.get('/api/pumps/summary', headers=h).status_code, 200)
        P.OPENCLAW_ENABLED = False
        try:
            self.assertEqual(bot.get('/api/pumps/summary', headers=h).status_code, 401)
        finally:
            P.OPENCLAW_ENABLED = True

    def test_dashboard_tile_is_live(self):
        html = self.c.get('/dashboard').get_data(as_text=True)
        self.assertIn('href="/pumps"', html)
        folder = html.split('Features Coming Soon', 1)[1] if 'Features Coming Soon' in html else ''
        self.assertNotIn('/pumps"', folder)

    # ── sheet, checklist, SCADA ──────────────────────────────────────────────
    def test_old_sheet_rows_became_items(self):
        cases = self.c.get('/pumps/api/cases?status=all&q=Old Sheet').get_json()['cases']
        self.assertEqual(len(cases), 1)
        self.assertEqual(cases[0]['po_number'], '0290')
        self.assertEqual(cases[0]['compare']['state'], 'match')

    def test_sheet_edit_and_steps(self):
        r = self.c.post('/pumps/api/sheet/save', json={'month': 'October 2026', 'po_number': '0333',
                                                       'client_name': 'Mangrove Bay', 'vendor': 'Wettech',
                                                       'vendor_quote_amount': '$1,200.00'})
        cid = r.get_json()['id']
        case = self.case(cid)
        self.assertEqual(case['vendor_quote_amount'], 1200.0)
        self.assertTrue({s['key']: s for s in case['step_list']}['vendor_quote'].get('at'),
                        'an amount in the sheet ticks the step')
        # Approved today: dates fixed in the past would turn into a follow-up as the days go by.
        today = P._today().isoformat()
        self.c.patch(f'/pumps/api/cases/{cid}', json={'steps': {'vendor_quote': today, 'client_quote': 'na',
                                                                'client_approved': today}})
        case = self.case(cid)
        self.assertEqual(case['stage'], 'scheduled')
        self.assertIn('mailto:', case['schedule_email'])
        summary = self.c.get('/pumps/api/summary').get_json()
        # Approved: waiting on the vendor's parts, under Waiting on others.
        self.assertTrue(any(c['id'] == cid for c in summary['queue']['scheduling_asked']))
        r = self.c.get('/pumps/api/export.xlsx?month=October 2026')
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.data[:2] == b'PK')

    def test_scada_sheet(self):
        """The office's SCADA sheet: renewal date = when it's next due; a year's cell holds the invoice # or a note."""
        today = P._today
        P._today = lambda: P.datetime(2026, 10, 5).date()
        try:
            j = self.c.get('/pumps/api/scada').get_json()
            rows = {r['client']: r for r in j['scada']}
            self.assertEqual(len(rows), 21)  # the sheet's 16 + 3 found in Jobber + 2 FGCU from the master list
            self.assertEqual(j['years'], ['2023', '2024', '2025', '2026'])
            allure = rows['ALLURE']
            self.assertEqual((allure['vendor_cost'], allure['our_bill'], allure['years']['2025']), (428.0, '$482.00', '29448'))
            # The sheet stopped at 2025; Jobber's invoices fill 2026.
            self.assertEqual((allure['years']['2026'], allure['next_due_on'], allure['state']), ('35944', '2027-08-28', 'current'))
            self.assertEqual(rows['LELY']['years'], {'2024': '19236', '2025': '25555', '2026': '32638'})
            self.assertEqual((rows['LELY']['next_due_on'], rows['LELY']['state']), ('2027-01-09', 'current'))
            self.assertEqual(rows['Heritage Stations']['years']['2026'], '33405')
            self.assertEqual(rows['OLD COLLIER']['next_due_on'], '2025-10-04')
            self.assertEqual(rows['AUTUMN WOODS']['years']['2024'], 'SEI pays for SCADA')
            self.assertEqual(rows['Tuscany Point']['vendor_cost'], 855.99)
            states = [r['state'] for r in j['scada']]
            # Old Collier and Camas Willows are off SCADA; Autumn Woods and Reserve are complimentary.
            self.assertEqual((states.count('overdue'), states.count('due_soon'), states.count('inactive')), (2, 0, 4))
            self.assertEqual((rows['AUTUMN WOODS']['complimentary'], rows['RESERVE AT ESTERO']['complimentary']), (1, 1))
            self.assertEqual(rows['CORSA (formerly Estero Crossing)']['state'], 'current')  # 46 days out
            # Renewed: the invoice goes in the year it was due, and the date moves on a year.
            sid = rows['CORSA (formerly Estero Crossing)']['id']
            j = self.c.post(f'/pumps/api/scada/{sid}', json={'action': 'renewed', 'value': '36800'}).get_json()
            corsa = [r for r in j['scada'] if r['id'] == sid][0]
            self.assertEqual((corsa['years']['2026'], corsa['next_due_on'], corsa['state']),
                             ('36800', '2027-11-20', 'current'))
            # A Jobber sync finds next year's renewal invoices by themselves.
            P.jobber_gql = lambda q, v=None: {'invoices': {'nodes': [
                {'invoiceNumber': 40001, 'invoiceStatus': 'paid', 'issuedDate': '2027-01-20T00:00:00Z',
                 'client': {'name': 'LELY CDD'}, 'lineItems': {'nodes': [{'name': 'PUMP SERVICE', 'description':
                 '2027 Renewal Annual Cellular and cloud subscription for SCADA system on irrigation pump station'}]}},
                {'invoiceNumber': 40002, 'invoiceStatus': 'awaiting_payment', 'issuedDate': '2027-03-02T00:00:00Z',
                 'client': {'name': 'MEDALLION HOME'}, 'lineItems': {'nodes': [{'name': 'PUMP SERVICE', 'description':
                 'Renewal of Annual Cellular and cloud subscription for SCADA system on irrigation pump station for '
                 'Cross Creek completed. 2027-2028'}]}},
                {'invoiceNumber': 40003, 'invoiceStatus': 'draft', 'issuedDate': '2027-03-02T00:00:00Z',
                 'client': {'name': 'CLUB CARE'}, 'lineItems': {'nodes': [{'description': 'SCADA subscription renewal'}]}},
                {'invoiceNumber': 40004, 'invoiceStatus': 'paid', 'issuedDate': '2027-02-02T00:00:00Z',
                 'client': {'name': 'Pebblebrook HOA'}, 'amounts': {'total': 600}, 'lineItems': {'nodes': [
                     {'description': 'Renewal of Annual Cellular and cloud subscription for SCADA system'}]}},
                {'invoiceNumber': 40005, 'invoiceStatus': 'paid', 'issuedDate': '2027-02-02T00:00:00Z',
                 'client': {'name': 'Barrington Cove'}, 'lineItems': {'nodes': [{'description': 'Pump Maintenance Complete'}]}},
            ], 'pageInfo': {'hasNextPage': False}}}
            conn = P._conn()
            self.assertEqual({k: v for k, v in P.scan_scada_invoices(conn).items() if v}, {'added': 1, 'recorded': 2})
            self.assertEqual({k: v for k, v in P.scan_scada_invoices(conn).items() if v and k != 'status'}, {})  # once only
            conn.commit(); conn.close()
            rows = {r['client']: r for r in self.c.get('/pumps/api/scada').get_json()['scada']}
            self.assertEqual(rows['LELY']['years']['2027'], '40001')
            self.assertEqual(rows['CROSS CREEK']['years']['2027'], '40002')
            self.assertNotIn('2027', rows['CLUBCARE']['years'])  # drafts don't count
            self.assertEqual((rows['Pebblebrook HOA']['years'], rows['Pebblebrook HOA']['our_bill']), ({'2027': '40004'}, '$600.00'))
            # Edit and switch off.
            self.c.patch(f"/pumps/api/scada/{rows['CLUBCARE']['id']}", json={'active': False, 'notes': 'Left'})
            j = self.c.get('/pumps/api/scada').get_json()
            self.assertEqual([r for r in j['scada'] if r['client'] == 'CLUBCARE'][0]['state'], 'inactive')
            # A renewal item, one at a time.
            oc = rows['AUTUMN WOODS']['id']
            cid = self.c.post(f'/pumps/api/scada/{oc}', json={'action': 'renewal_item'}).get_json()['case_id']
            self.assertEqual(self.case(cid)['category'], 'scada')
            self.assertEqual(cid, self.c.post(f'/pumps/api/scada/{oc}', json={'action': 'renewal_item'}).get_json()['case_id'])
            self.assertIn('AUTUMN WOODS', [s['client_name'] for s in self.c.get('/pumps/api/summary').get_json()['queue']['scada_attention']])
        finally:
            P._today = today
            P.jobber_gql = self._orig[2]

    # ── the office's flow (Oct 2026) ────────────────────────────────────────
    def _pdf(self):
        from PyPDF2 import PdfWriter
        w, out = PdfWriter(), io.BytesIO()
        w.add_blank_page(width=612, height=792)
        w.write(out)
        return out.getvalue()

    def test_approved_quote_is_signed_sent_to_the_vendor_and_invoiced_at_the_quoted_price(self):
        self.as_if_clicked()   # the Jobber mechanics, as when a person clicks its button
        self.extracts['q-0950.pdf'] = extraction('quote', 'Q-950', po='PO951', client='Lakeside Pines', subtotal=1000)
        self.extracts['b-0950.pdf'] = extraction('bill', '30950', po='PO951', client='Lakeside Pines', subtotal=1100)
        fake = FakeJobber(quote_lines=[{'name': 'Service Proposal Amount', 'description': 'Replace check valve',
                                        'quantity': 1, 'unitPrice': 1300, 'taxable': False}])
        P.jobber_gql = fake
        P.JOBBER_STATIC_TOKEN, saved = 'test-token', P.JOBBER_STATIC_TOKEN
        try:
            q = self.upload('q-0950.pdf', data=self._pdf())
            self.assertEqual(self.draft(q['doc_id'])['quote']['quote_number'], '812')
            cid = q['case_id']
            # The client approves quote #812 in Jobber (the sync calls the same thing).
            r = self.c.post(f'/pumps/api/cases/{cid}/approved', json={}).get_json()
            self.assertTrue(r['approval']['todo'], r)
            todos = {t['kind']: t for t in self.c.get('/pumps/api/summary').get_json()['queue']['todos']
                     if t['link'].get('case_id') == cid}
            self.assertEqual(todos['approved_quote']['title'], 'Sign the approved quote and send it to Tom - Lakeside Pines')
            self.assertEqual(todos['approved_quote']['link']['to'], 'tomm@wettec.biz')
            # Sign quote: signed (a PDF quote is stamped), on the Jobber quote, emailed to Tom.
            sent = []
            P.graph_send, saved_send = (lambda to, subject, html, atts=None, sender=None: sent.append((to, subject, html, atts))), P.graph_send
            try:
                prev = self.c.get(f'/pumps/api/cases/{cid}/sign_quote').get_json()
                self.assertIn(f'[P{cid}]', prev['email']['subject'])
                self.assertIn('When can we expect it to be done?', prev['email']['body'])
                r = self.c.post(f'/pumps/api/cases/{cid}/sign_quote', json={}).get_json()
            finally:
                P.graph_send = saved_send
            self.assertEqual(r['emailed'], 'tomm@wettec.biz', r)
            self.assertEqual(sent[0][0], 'tomm@wettec.biz')
            self.assertTrue(sent[0][3][0]['name'].endswith('SIGNED.pdf'))
            doc = self.c.get(f"/pumps/api/docs/{q['doc_id']}").get_json()['doc']
            self.assertEqual(doc['jobber']['approved_by'], 'Simon Weardon')
            self.assertTrue(doc['jobber']['signed_sent_at'])
            pdf = self.c.get(f"/pumps/api/docs/{q['doc_id']}/file?version=approved")
            self.assertEqual(pdf.status_code, 200)
            import pdfplumber
            with pdfplumber.open(io.BytesIO(pdf.data)) as f:
                text = f.pages[0].extract_text()
            self.assertIn('Simon Weardon', text)
            notes = [v for qq, v in fake.calls if 'quoteCreateNote' in qq]
            self.assertTrue(any('SIGNED.pdf' in json.dumps(v) for v in notes), 'signed copy on the Jobber quote')
            todos = {t['kind']: t for t in self.c.get('/pumps/api/summary').get_json()['queue']['todos']
                     if t['link'].get('case_id') == cid}
            self.assertNotIn('approved_quote', todos)
            # Tom answers with a date: on the item, and noted in Jobber.
            rep = P.handle_signed_quote_reply('m77', 'Tom <tomm@wettec.biz>', f'RE: {sent[0][1]}',
                                              'We can have it done by Oct 20th.\nFrom: PO <po@example.com>')
            self.assertEqual(rep['expect_by'][5:], '10-20', rep)
            case = self.c.get(f'/pumps/api/cases/{cid}').get_json()['case']
            self.assertEqual(case['scheduled_for'], rep['expect_by'])
            self.assertTrue(any('expects it done by 10/20' in json.dumps(v) for qq, v in fake.calls if 'CreateNote' in qq))
            self.assertIsNone(P.handle_signed_quote_reply('m77', 'tomm@wettec.biz', f'RE: {sent[0][1]}', 'Oct 20'))
            # This Jobber has no way to make a job from a quote: a to-do instead.
            self.assertTrue(any(t['title'].startswith('Convert quote for ') and t['title'].endswith(' (#812) to a job') for t in todos.values()), todos)
            # Wettech bills $1,100 against a $1,000 quote: the client is invoiced the quoted $1,300.
            b = self.upload('b-0950.pdf')
            self.assertEqual(b['case_id'], cid)
            inv = [v for qq, v in fake.calls if 'invoiceCreate' in qq][0]['input']
            self.assertEqual([(l['name'], l['unitPrice']) for l in inv['lineItems']], [('Service Proposal Amount', 1300)])
            todos = self.c.get('/pumps/api/summary').get_json()['queue']['todos']
            self.assertTrue(any(t['link'].get('case_id') == cid and t['title'].startswith('Check with Tom') for t in todos))
        finally:
            P.JOBBER_STATIC_TOKEN = saved

    def test_approved_quote_typed_by_hand_joins_the_vendor_quotes_job(self):
        j = self.c.post('/pumps/api/cases', json={'title': 'Carlisle back station', 'client_name': 'Greenscapes',
                                                  'vendor_quote_total': 1158.99}).get_json()
        cid = j.get('case_id') or j['case']['id']
        today = P._today().isoformat()
        conn = P._conn()
        try:
            for jid, title, total, client in (('Q9136', 'Proposal to inspect suction line', 1506.69, 'Greenscapes'),
                                              ('Q9200', 'Irrigation repairs as well', 800.0, 'Greenscapes'),
                                              ('Q9201', 'Replace pump motor', 2600.0, 'Greenscapes')):
                conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, total, client_name, "
                             "client_company, created_at, updated_at, category) VALUES (?, 'quote', ?, ?, 'approved', ?, ?, 1, ?, ?, ?)",
                             (jid, jid[1:], title, total, client, today, today, P._category(title)))
            got = P.auto_track_approved(conn)
            conn.commit()
            linked = conn.execute("SELECT case_id FROM pump_jobber_items WHERE jobber_id='Q9136'").fetchone()[0]
            other = conn.execute("SELECT case_id FROM pump_jobber_items WHERE jobber_id='Q9200'").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(linked, cid, 'joins the Wettech quote job by price')
        self.assertIsNone(other, 'not pump work, no vendor quote, not an account we follow - left alone')
        self.assertEqual(len(got), 2)
        # The same kind of quote for an account we follow is followed.
        conn = P._conn()
        try:
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, total, client_name, "
                         "client_company, created_at, updated_at, category) VALUES ('Q9300', 'quote', '9300', "
                         "'Repairs as discussed', 'approved', 450, 'Quail Run', 1, ?, ?, '')", (today, today))
            P.auto_track_approved(conn)
            conn.commit()
            self.assertTrue(conn.execute("SELECT case_id FROM pump_jobber_items WHERE jobber_id='Q9300'").fetchone()[0])
        finally:
            conn.close()
        self.assertTrue(self.case(cid)['steps']['client_approved']['at'])
        # Tracked from Jobber's Greenscapes: on the job it's the pump account, The Carlisle.
        conn = P._conn()
        try:
            gid = conn.execute("SELECT client_id FROM pump_site_aliases WHERE place='Carlisle' LIMIT 1").fetchone()[0]
            self.assertEqual(P.account_for_jobber(conn, {'client_id': gid, 'client_name': 'Greenscapes'}),
                             'Carlisle (The Carlisle)')
        finally:
            conn.close()
        # A quote whose title says nothing: Wettech in a note on it is enough.
        saved = (P.jobber_status, P.fetch_quote_lines, P.jobber_gql)
        try:
            P.jobber_status = lambda: {'connected': True}
            P.fetch_quote_lines = lambda q: {'line_items': [{'name': 'Service Proposal Amount', 'description': 'Inspect suction line'}]}
            P.jobber_gql = lambda q, v=None: {'quote': {'notes': {'nodes': [{'message': 'Wettech quote dated 10/05/2026'}]}}}
            self.assertTrue(P._quote_is_pump_work('Q1'))
            P.jobber_gql = lambda q, v=None: {'quote': {'notes': {'nodes': [{'message': 'Client asked for Tuesday'}]}}}
            self.assertFalse(P._quote_is_pump_work('Q1'))
        finally:
            P.jobber_status, P.fetch_quote_lines, P.jobber_gql = saved
        self.assertFalse(P._category('Irrigation repairs as well'))
        self.assertEqual(P._category('Well pump motor replacement'), 'pump')

    def test_new_pump_account_linked_to_jobber(self):
        r = self.c.post('/pumps/api/maint', json={'name': 'XYZ Community', 'kind': 'Pump', 'months': '1,4,7,10',
                                                  'our_bill': '$300.00', 'active': True,
                                                  'jobber_client_id': 'C77', 'jobber_client_name': 'XYZ HOA',
                                                  'jobber_property_id': 'P77', 'jobber_property_label': '1 XYZ Way, Naples'}).get_json()
        self.assertTrue(r['success'], r)
        acct = [a for a in r['accounts'] if a['name'] == 'XYZ Community'][0]
        self.assertEqual(acct['jobber_client_id'], 'C77')
        conn = P._conn()
        try:
            alias = conn.execute("SELECT client_id, property_id FROM pump_site_aliases WHERE place='XYZ Community'").fetchone()
            self.assertEqual(tuple(alias), ('C77', 'P77'))
            self.assertTrue(P._tracked_account(conn, {'client_id': 'C77', 'client_name': 'XYZ HOA'}))
        finally:
            conn.close()
        todos = [t['title'] for t in self.c.get('/pumps/api/summary').get_json()['queue']['todos']]
        self.assertIn("Set up XYZ Community's pump maintenance job in Jobber", todos)
        # Picking the job later clears that to-do, and the account page links it.
        self.c.post('/pumps/api/maint', json={'id': acct['id'], 'jobber_client_id': 'C77', 'jobber_client_name': 'XYZ HOA',
                                              'jobber_job_id': 'J77', 'jobber_job_label': '#1700 Quarterly Pump'})
        todos = [t['title'] for t in self.c.get('/pumps/api/summary').get_json()['queue']['todos']]
        self.assertNotIn("Set up XYZ Community's pump maintenance job in Jobber", todos)
        h = self.c.get('/pumps/api/accounts/history?name=XYZ Community').get_json()
        self.assertEqual(h['jobber']['client']['id'], 'C77')
        self.assertEqual(h['jobber']['recurring'][0]['id'], 'J77')

    def test_edit_a_todo_and_stale_todos_close_themselves(self):
        todo = self.c.post('/pumps/api/todos', json={'title': 'Call Tom'}).get_json()
        tid = [t for t in todo['todos'] if t['title'] == 'Call Tom'][0]['id']
        r = self.c.post(f'/pumps/api/todos/{tid}/edit', json={'title': 'Call Tom about Lely', 'due_on': '2026-10-20'})
        self.assertEqual(r.status_code, 200)
        t = [t for t in self.c.get('/pumps/api/todos').get_json()['todos'] if t['id'] == tid][0]
        self.assertEqual((t['title'], t['due_on']), ('Call Tom about Lely', '2026-10-20'))
        self.assertEqual(self.c.post(f'/pumps/api/todos/{tid}/edit', json={'title': ''}).status_code, 400)
        # The county's WO/PO to-do goes once both are on the job.
        j = self.c.post('/pumps/api/cases', json={'title': 'Twin Lakes motor', 'client_name': 'SARASOTA COUNTY'}).get_json()
        cid = j.get('case_id') or j['case']['id']
        P._gov_refs_todo({'id': cid, 'title': 'Twin Lakes motor'}, 'SARASOTA COUNTY')
        titles = lambda: [t['title'] for t in self.c.get('/pumps/api/summary').get_json()['queue']['todos']]
        self.assertTrue(any('WO # and PO #' in x for x in titles()))
        self.c.post(f'/pumps/api/cases/{cid}', json={'po_number': '260904', 'wo_number': 'WO2143416'})
        self.assertFalse(any('WO # and PO #' in x for x in titles()))
        # Quote converted to a job by hand in Jobber: the sync sees it, the to-do goes.
        conn = P._conn()
        conn.execute('UPDATE pump_cases SET jobber=? WHERE id=?', (json.dumps({'quote': {'id': 'Q9186', 'number': '9186'}}), cid))
        P.add_todo(conn, f'quote-to-job:{cid}', P.quote_to_job_title('Magnolia Cove', '9186'), '', {'case_id': cid})
        conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, status) VALUES ('Q9186', 'quote', '9186', 'approved')")
        conn.commit()
        conn.close()
        self.assertIn('Convert quote for Magnolia Cove (#9186) to a job', titles())
        conn = P._conn()
        conn.execute("UPDATE pump_jobber_items SET status='converted' WHERE jobber_id='Q9186'")
        conn.commit()
        conn.close()
        self.assertNotIn('Convert quote for Magnolia Cove (#9186) to a job', titles())

    def test_sync_finds_approved_quotes_whose_title_says_nothing(self):
        today = P._today().isoformat()
        node = lambda i, title, desc, client: {
            'id': i, 'quoteNumber': i[1:], 'title': title, 'quoteStatus': 'APPROVED', 'createdAt': today, 'updatedAt': today,
            'jobberWebUri': '', 'amounts': {'total': 1506.69}, 'client': {'id': 'CX' + i, 'name': client, 'isCompany': True},
            'property': None, 'lineItems': {'nodes': [{'name': 'Service Proposal Amount', 'description': desc}]}}
        calls = []

        def fake(q, v=None):
            calls.append(q)
            if 'filter: { status: approved }' in q:
                return {'quotes': {'nodes': [node('Q9136', 'Proposal to inspect suction line',
                                                  'Field service to check out pump station, found pipe had melted', 'Greenscapes'),
                                             node('Q9500', 'Sod and irrigation repairs', 'Replace sod by the clubhouse', 'Some HOA'),
                                             node('Q8443', 'Estimate to replace broken valve boxes and a gate valve',
                                                  'Irrigation Valve Box Inspection Report', 'Barrington Cove'),
                                             node('Q8444', 'Proposal', 'Replace the float switch', 'Barrington Cove')],
                                   'pageInfo': {'hasNextPage': False}}}
            return {'quotes': {'nodes': [], 'pageInfo': {'hasNextPage': False}}}
        saved = P.jobber_gql
        P.jobber_gql = fake
        try:
            seen = {}
            errs = P._sync_recent_quotes(seen)
        finally:
            P.jobber_gql = saved
        self.assertEqual(errs, [])
        self.assertIn('Q9136', seen, 'pump station in the line - kept')
        self.assertEqual((seen['Q9136']['status'], seen['Q9136']['category']), ('approved', 'pump'))
        self.assertNotIn('Q9500', seen, 'sod work for someone else - left out')
        # One of our accounts (Oct 19 2026): only when it's about pump equipment, not their valve boxes.
        self.assertNotIn('Q8443', seen, "The Reserve @ Estero's valve boxes - irrigation work, not pumps")
        self.assertIn('Q8444', seen, 'a float switch at one of our accounts - kept')

    def test_sarasota_county_is_billed_the_county_way(self):
        doc = {'line_items': [{'description': 'Field service to furnish and install new 15 HP vertical hollow shaft '
                                              'motor on pump #1 at Twin Lakes, wired up and tested.', 'amount': 5226.24}],
               'subtotal': 5226.24, 'client_name': 'Twin Lakes Park', 'description': ''}
        case = {'id': 0, 'client_name': 'SARASOTA COUNTY', 'po_number': '260904', 'wo_number': 'WO2143416'}
        s = P.suggest_invoice(doc, case)
        self.assertEqual(s['subject'], 'Invoice-PO260904')
        li = s['line_items']
        self.assertEqual(len(li), 1)
        self.assertEqual((li[0]['name'], li[0]['unit_price'], li[0]['taxable']), ('PUMP SERVICE', 5748.86, False))
        self.assertIn('WO2143416  PO260904', li[0]['description'])
        self.assertIn('Subcontractor Cost: $5,226.24\nVendor 10% Markup: $522.62\nTotal Cost: $5,748.86', li[0]['description'])
        q = P.suggest_quote(doc, case)
        self.assertEqual((q['line_items'][0]['unit_price'], q['markup_pct']), (5748.86, 10))
        # Everyone else: still one Service Proposal Amount line at +30%.
        other = P.suggest_invoice(doc, {'client_name': 'Quail Run'})
        self.assertEqual((other['line_items'][0]['name'], other['line_items'][0]['unit_price']),
                         ('Service Proposal Amount', 6794.11))
        self.assertEqual(P.gov_missing_refs({'po_number': '1'}), ['WO #'])

    def test_search_jobber_jobs_by_number_or_client(self):
        """Oct 2026: a service call is found by its job number or the client's name - their recent jobs listed to pick."""
        nodes = [{'id': 'J1', 'jobNumber': 14592, 'title': 'Pump Service call', 'jobStatus': 'UPCOMING',
                  'createdAt': '2026-10-15T10:00:00Z', 'startAt': '2026-10-20T13:00:00Z', 'jobberWebUri': 'u1',
                  'client': {'id': 'C1', 'name': 'Woodmere Lake Club'}},
                 {'id': 'J2', 'jobNumber': 14001, 'title': 'Irrigation repair', 'jobStatus': 'ARCHIVED',
                  'createdAt': '2026-08-01T10:00:00Z', 'startAt': None, 'jobberWebUri': 'u2',
                  'client': {'id': 'C1', 'name': 'Woodmere Lake Club'}}]
        saved = (P.jobber_gql, P.jobber_status)
        P.jobber_status = lambda: {'connected': True}
        P.jobber_gql = lambda q, v=None: {'jobs': {'nodes': nodes}}
        try:
            r = self.c.get('/pumps/api/jobber/jobs?q=Woodmere').get_json()
        finally:
            P.jobber_gql, P.jobber_status = saved
        self.assertEqual([j['number'] for j in r['jobs']], ['14592', '14001'], 'newest first')
        self.assertEqual(r['jobs'][0]['client_name'], 'Woodmere Lake Club')

    def test_rename_an_item(self):
        """Banyan Bay (Oct 2026): an item's title, made from a report's comments, can be renamed."""
        j = self.c.post('/pumps/api/cases', json={'title': 'COMMENTS: Input line reactor bad, jumped wires', 'client_name': 'Rename Bay'}).get_json()
        cid = j.get('case_id') or j['case']['id']
        r = self.c.patch(f'/pumps/api/cases/{cid}', json={'title': 'New input line reactor and surge arrestor'}).get_json()
        self.assertTrue(r['success'], r)
        self.assertEqual(self.case(cid)['title'], 'New input line reactor and surge arrestor')

    def test_recurring_job_with_a_price_and_one_picked(self):
        """Caymas (Oct 2026): the invoice took "#10912 Monthly Water Reading" at $0 - a priced recurring job is taken over a
        $0 one, and the office can put it on a different recurring job of the client's."""
        jobs = {'J0': {'id': 'J0', 'number': '10912', 'title': 'Monthly Water Reading', 'type': 'recurring', 'status': 'upcoming',
                       'uri': '', 'total': 0, 'instructions': '', 'property_label': '',
                       'line_items': [{'name': 'PUMP SERVICE', 'description': 'Water reading', 'quantity': 1, 'unit_price': 0, 'taxable': False}]},
                'J1': {'id': 'J1', 'number': '9654', 'title': 'Quarterly Pump Maintenance', 'type': 'recurring', 'status': 'upcoming',
                       'uri': '', 'total': 3706.25, 'instructions': '', 'property_label': '',
                       'line_items': [{'name': 'PUMP SERVICE', 'description': 'Quarterly pump service', 'quantity': 1,
                                       'unit_price': 3706.25, 'taxable': False}]}}
        saved = (P.recurring_jobs, P.job_detail, P.jobber_status)
        P.recurring_jobs = lambda cid: [{'id': 'J0', 'number': 10912, 'title': 'Monthly Water Reading', 'status': 'upcoming',
                                         'type': 'recurring'},
                                        {'id': 'J1', 'number': 9654, 'title': 'Quarterly Pump Maintenance', 'status': 'upcoming',
                                         'type': 'recurring'}]
        P.job_detail = lambda jid: dict(jobs[jid])
        P.jobber_status = lambda: {'connected': True}
        try:
            self.assertEqual(P.recurring_job_price({}, {}, 'CC')['number'], '9654', 'the priced one')
            self.assertEqual(P.recurring_job_price({}, {}, 'CC', 'J0')['number'], '10912', 'the one picked')
            r = self.c.get('/pumps/api/jobber/recurring_jobs?client_id=CC').get_json()
            self.assertEqual([(j['number'], j['price']) for j in r['jobs']], [('10912', 0.0), ('9654', 3706.25)])
        finally:
            P.recurring_jobs, P.job_detail, P.jobber_status = saved

    def test_reports_saying_a_quote_is_coming_are_all_caught(self):
        """Wild Blue PS1 (Oct 2026): "quote to follow for repairs" on the report - nothing, as Wild Blue's quotes go to
        Beatriz. Now a to-do says one is coming, to send her; and reports filed before that never got their item do."""
        comment = ('COMMENTS: This panel appears to have been hit by lightning or has taken a very large surge - all '
                   'electronics are blown and shorted, motors are questionable and can not be tested further\nwithout '
                   'replacement of the electrical components - quote to follow for repairs')
        conn = P._conn()
        try:
            ids = []
            for client in ('Wild Blue', 'Sweepside Lakes'):
                conn.execute("INSERT INTO pump_docs (kind, status, vendor, client_name, site, doc_date, file_name, "
                             "text_excerpt, created_at) VALUES ('report', 'filed', 'Wettech', ?, 'PS1', '2026-10-01', "
                             "'r.pdf', ?, ?)", (client, comment, P._now_text()))
                ids.append(conn.execute('SELECT last_insert_rowid()').fetchone()[0])
            conn.commit()
        finally:
            conn.close()
        P.sweep_quote_needed()
        todos = self.c.get('/pumps/api/summary').get_json()['queue']['todos']
        self.assertIn(f'beatriz-quote:{ids[0]}', [t['key'] for t in todos])
        self.assertTrue(any('Wild Blue' in t['title'] and 'Beatriz' in t['title'] for t in todos))
        cases = self.c.get('/pumps/api/cases?status=open&q=Sweepside').get_json()['cases']
        self.assertTrue(any('quote to follow' in c['title'] for c in cases), [c['title'] for c in cases])
        n = len(cases)
        P.sweep_quote_needed()
        self.assertEqual(len(self.c.get('/pumps/api/cases?status=open&q=Sweepside').get_json()['cases']), n, 'once')

    def test_account_page_shows_its_jobber_history_and_vendor_invoices(self):
        """Oct 2026: an account shows every invoice, job and service request in Jobber, and every vendor invoice."""
        self.extracts['b-acct1.pdf'] = extraction('bill', '40051', client='Banyan Bay', subtotal=320)
        b = self.upload('b-acct1.pdf')
        h = self.c.get('/pumps/api/accounts/history?name=Banyan Bay').get_json()
        self.assertIn('40051', [x['number'] for x in h['vendor_bills']])
        def fake(q, v=None):
            if 'invoices(' in q:
                return {'client': {'id': 'C', 'invoices': {'nodes': [
                    {'id': 'I1', 'invoiceNumber': 36001, 'subject': 'October Pump Maintenance', 'invoiceStatus': 'PAID',
                     'issuedDate': '2026-10-02', 'createdAt': '2026-10-01', 'jobberWebUri': 'u', 'amounts': {'total': 450}},
                    {'id': 'I2', 'invoiceNumber': 36500, 'subject': 'Repair', 'invoiceStatus': 'AWAITING_PAYMENT',
                     'issuedDate': '2026-10-15', 'createdAt': '2026-10-15', 'jobberWebUri': 'u', 'amounts': {'total': 900}}]}}}
            if 'jobs(' in q:
                return {'client': {'id': 'C', 'jobs': {'nodes': [{'id': 'J', 'jobNumber': 14000, 'title': 'Quarterly 400',
                        'jobStatus': 'ACTIVE', 'jobType': 'RECURRING', 'startAt': '2026-01-01', 'createdAt': '2026-01-01',
                        'total': 400, 'jobberWebUri': 'u'}]}}}
            return {'client': {'id': 'C', 'requests': {'nodes': [{'id': 'R', 'title': 'Pump not running',
                    'requestStatus': 'NEW', 'createdAt': '2026-10-18T10:00:00Z', 'jobberWebUri': 'u'}]}}}
        saved = (P.jobber_gql, P.jobber_status)
        P.jobber_gql, P.jobber_status = fake, (lambda: {'connected': True})
        try:
            r = self.c.get('/pumps/api/accounts/jobber_history?client_id=C').get_json()
        finally:
            P.jobber_gql, P.jobber_status = saved
        self.assertEqual([x['number'] for x in r['invoices']], ['36500', '36001'], 'newest first')
        self.assertEqual((r['jobs'][0]['type'], r['requests'][0]['title']), ('recurring', 'Pump not running'))

    def test_approved_quote_needs_the_same_client_not_just_the_price(self):
        """CORSA (Oct 2026): Maria Peralta's approved $556.40 quote #9175 went on CORSA's SCADA renewal ($428 + 30%) on price
        alone - Sign quote and Convert quote to-dos for the wrong client. The client must match too; one put on wrong is
        taken off once."""
        conn = P._conn()
        try:
            cid = P.create_case(conn, {'title': 'SCADA annual renewal - CORSA', 'client_name': 'CORSA (formerly Estero Crossing)',
                                       'category': 'scada', 'vendor_quote_amount': 428.0}, 'test', source='scada')
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, client_id, client_name, "
                         "total, created_at, updated_at) VALUES ('Q9175', 'quote', '9175', 'New Irrigation System Installation', "
                         "'approved', 'CMP', 'Maria Peralta', 556.4, ?, ?)", (P._now_text(), P._now_text()))
            it = dict(conn.execute("SELECT * FROM pump_jobber_items WHERE jobber_id='Q9175'").fetchone())
            self.assertIsNone(P.job_for_quote_price(conn, it), "Maria Peralta's quote isn't CORSA's")
            # Linked wrongly before: taken off, its to-dos done.
            P._link_item(conn, 'Q9175', cid, 'Jobber sync')
            P.add_todo(conn, f'sign-quote:{cid}', 'Sign the approved quote and send it to Tom - CORSA', '', {'case_id': cid})
            conn.execute("DELETE FROM pump_state WHERE key='unhook_wrong_client_oct26'")
            P._unhook_wrong_client_quotes(conn.cursor(), P._now_text())
            conn.commit()
            back = conn.execute("SELECT case_id FROM pump_jobber_items WHERE jobber_id='Q9175'").fetchone()[0]
        finally:
            conn.close()
        self.assertIsNone(back)
        self.assertFalse((self.case(cid)['jobber'] or {}).get('quote'))
        titles = [t['title'] for t in self.c.get('/pumps/api/summary').get_json()['queue']['todos']]
        self.assertNotIn('Sign the approved quote and send it to Tom - CORSA', titles)

    def test_siteone_store_invoices_are_not_pump_work(self):
        """Oct 2026: SiteOne's store invoices (siteoneus_15664_...) landed on "Look at" with no amount - parts bought, not
        pump work: skipped from the mailbox, and ones already waiting dismissed once."""
        name = 'siteoneus_15664_20261022_32529838_154539194.pdf'
        self.texts[name] = 'INVOICE SiteOne Landscape Supply submersible pump 1 ea'
        r = P.ingest_document(name, b'%PDF-1.4 siteone', source='email', actor='email scan',
                              email={'uid': 's1', 'from': 'noreply@siteone.com', 'subject': 'Your SiteOne invoice'})
        self.assertIn('SiteOne store invoice', r.get('skipped', ''), r)
        conn = P._conn()
        try:
            conn.execute("INSERT INTO pump_docs (kind, status, file_name, source, created_at) VALUES ('bill', 'review', ?, "
                         "'email', ?)", ('siteoneus_15664_old.pdf', P._now_text()))
            did = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
            conn.execute("DELETE FROM pump_state WHERE key='siteone_store_oct26'")
            P._dismiss_siteone_store(conn.cursor(), P._now_text())
            conn.commit()
            st = conn.execute('SELECT status FROM pump_docs WHERE id=?', (did,)).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(st, 'dismissed')

    def test_short_titles_end_cleanly(self):
        """Oct 2026: titles cut mid-phrase on the lists - "...Field service to furnish", "...on Pump #3 &"."""
        st = lambda client, title: P.short_title({'client_name': client, 'title': title})
        self.assertEqual(st('Pebble Brook 1, 3, and 4', 'Fountian #1... Field service to furnish and install new pump'),
                         'Pebble Brook 1, 3, and 4 · Fountian #1')
        self.assertFalse(st('Huntington #6', 'Pump Maintenance on Pump #3 & Pool #2 at 6585 Huntington').endswith('&'))
        self.assertEqual(st('Banyan Bay', 'Banayn Bay quote for fiberglass enclosure'), 'Banyan Bay · Fiberglass enclosure')

    def test_jobber_is_only_changed_by_a_persons_click(self):
        """The office (Oct 22 2026): "human involved and confirm every move - 100% of the time" - University Village's
        October invoice was drafted by itself. Nothing but a person's click on a Jobber button changes Jobber: not the
        mailbox, the sync, the schedule, an upload, or the bot."""
        self.assertFalse(P.AUTO_DRAFT_INVOICES)
        with self.assertRaisesRegex(P.JobberError, 'only changes Jobber when you click'):
            P.check_mutation_allowed(P.INVOICE_CREATE)
        P.check_mutation_allowed('query { quotes { nodes { id } } }')   # reading is fine
        self.assertTrue(getattr(P.h_doc_invoice, '_jobber_button', False))
        self.assertFalse(getattr(P.h_doc_upload, '_jobber_button', False))
        self.assertFalse(getattr(P.h_jobber_sync, '_jobber_button', False))
        # A Jobber button through the bot's door is still no person's click.
        r = self.c.post('/api/pumps/docs/1/invoice', json={})
        self.assertIn(r.status_code, (401, 403))

    def test_urgent_quote_moves_up(self):
        """Oct 2026: quotes wait under "Quotes - not urgent" unless marked urgent."""
        j = self.c.post('/pumps/api/cases', json={'title': 'Surge arrestor', 'client_name': 'Urgent Lakes'}).get_json()
        cid = j.get('case_id') or j['case']['id']
        r = self.c.post(f'/pumps/api/cases/{cid}/urgent', json={'on': True}).get_json()
        self.assertTrue(r['success'], r)
        self.assertTrue(self.case(cid)['urgent'])
        self.c.post(f'/pumps/api/cases/{cid}/urgent', json={'on': False})
        self.assertFalse(self.case(cid)['urgent'])

    def test_invoiced_jobs_get_closed(self):
        """Oct 2026: one-off pump jobs we link sat open in Jobber after they were invoiced. A to-do to close each, with a
        Close job button; it goes once Jobber shows it closed. Recurring jobs never."""
        conn = P._conn()
        try:
            cid = P.create_case(conn, {'title': 'Control box', 'client_name': 'Closeout Lakes'}, 'test')
            rid = P.create_case(conn, {'title': 'Monthly', 'client_name': 'Recurring Pines'}, 'test')
            for c, jid in ((cid, 'JC1'), (rid, 'JR1')):
                conn.execute('UPDATE pump_cases SET jobber=? WHERE id=?', (json.dumps(
                    {'job': {'id': jid, 'number': jid}, 'invoice': {'id': 'I' + jid, 'number': '37' + jid[-1], 'status': 'awaiting_payment'}}), c))
            # Only the invoice linked (Ana's Place, Oct 29 2026): its job comes from Jobber.
            aid = P.create_case(conn, {'title': 'Pump service', 'client_name': 'Annas Closeout'}, 'test')
            conn.execute('UPDATE pump_cases SET jobber=? WHERE id=?', (json.dumps(
                {'invoice': {'id': 'IANA', 'number': '37097', 'status': 'awaiting_payment'}}), aid))
            # Ana's Place #14622 (Oct 29 2026): $125 invoiced on a $756.25 job - work still to bill, no close.
            bid = P.create_case(conn, {'title': 'Bladder tank', 'client_name': 'Big Job Lakes'}, 'test')
            conn.execute('UPDATE pump_cases SET jobber=? WHERE id=?', (json.dumps(
                {'job': {'id': 'JBIG', 'number': '14622'}, 'invoice': {'id': 'IBIG', 'number': '37097', 'status': 'awaiting_payment',
                                                                     'total': 125}}), bid))
            conn.commit()
        finally:
            conn.close()
        status = {'JC1': ('REQUIRES_INVOICING', 'ONE_OFF'), 'JR1': ('ACTIVE', 'RECURRING'), 'JANA': ('REQUIRES_INVOICING', 'ONE_OFF'),
                  'JBIG': ('REQUIRES_INVOICING', 'ONE_OFF')}
        saved = (P.jobber_gql, P.try_mutation)
        st = lambda i: status.get(i, ('ARCHIVED', 'ONE_OFF'))   # other tests' jobs: closed already
        P.jobber_gql = lambda q, v=None: ({'invoice': {'id': v['id'], 'jobs': {'nodes': [{'id': 'JANA', 'jobNumber': 14622}]}}}
                                          if 'invoice(id' in q else
                                          {'job': {'jobNumber': v['id'], 'jobStatus': st(v['id'])[0],
                                                   'jobType': st(v['id'])[1], 'jobberWebUri': 'u',
                                                   'total': 756.25 if v['id'] == 'JBIG' else None}})
        closed = []
        P.try_mutation = lambda names, vals, want=None, prefer=None: closed.append(vals['jobId']) or {'mutation': names[0], 'job': {'jobNumber': 'JC1'}}
        try:
            P.jobs_to_close()
            keys = lambda: [t['key'] for t in self.c.get('/pumps/api/summary').get_json()['queue']['todos']]
            self.assertIn('close-job:JC1', keys())
            self.assertNotIn('close-job:JR1', keys(), 'a recurring job stays open')
            self.assertIn('close-job:JANA', keys(), "the invoice's job, found from the invoice")
            self.assertNotIn('close-job:JBIG', keys(), 'the job is worth more than what is invoiced')
            r = self.c.post('/pumps/api/jobber/jobs/close', json={'job_id': 'JC1'}).get_json()
            self.assertTrue(r['success'], r)
            self.assertEqual(closed, ['JC1'])
            self.assertNotIn('close-job:JC1', keys())
            # Closed by hand in Jobber instead: the to-do goes on the next sync.
            conn = P._conn()
            conn.execute("UPDATE pump_todos SET done_at=NULL WHERE key='close-job:JC1'")
            conn.commit()
            conn.close()
            status['JC1'] = ('ARCHIVED', 'ONE_OFF')
            P.jobs_to_close()
            self.assertNotIn('close-job:JC1', keys())
        finally:
            P.jobber_gql, P.try_mutation = saved

    def test_service_call_turned_quote_prompts_closing_its_jobber_job(self):
        """Nov 3 2026, the office: "remember to prompt me to close the service call's job in Jobber". A service call
        whose follow-up work went to a quote gets a Close job to-do while its job is open in Jobber; it goes away once
        Jobber shows it closed."""
        conn = P._conn()
        try:
            cid = P.create_case(conn, {'title': 'Pump not running', 'client_name': 'Closecall Lakes', 'vendor': 'Wettech'}, 'test')
            P.service_call_steps(conn, cid, {'number': '14700', 'title': 'Service call', 'created_at': '2026-10-30'}, 'test')
            j = json.loads(conn.execute('SELECT jobber FROM pump_cases WHERE id=?', (cid,)).fetchone()[0] or '{}')
            j['job'] = {'id': 'JSC1', 'number': '14700'}
            j['quote'] = {'id': 'QSC1', 'number': '9260', 'status': 'awaiting_response'}
            conn.execute('UPDATE pump_cases SET jobber=? WHERE id=?', (json.dumps(j), cid))
            P._set_step(conn, cid, 'work_done', at='2026-10-30', by='test')
            P.needs_quote_followup(conn, cid, 'test')
            conn.commit()
        finally:
            conn.close()
        state = {'JSC1': 'REQUIRES_INVOICING'}
        saved = P.jobber_gql
        P.jobber_gql = lambda q, v=None: {'job': {'jobNumber': '14700' if v['id'] == 'JSC1' else v['id'],
                                                  'jobStatus': state.get(v['id'], 'ARCHIVED'), 'jobType': 'ONE_OFF',
                                                  'jobberWebUri': 'u', 'total': 0}}
        try:
            P.jobs_to_close()
            todos = {t['key']: t for t in self.c.get('/pumps/api/summary').get_json()['queue']['todos']}
            t = todos.get('close-job:JSC1')
            self.assertTrue(t, 'a Close job to-do for the service call')
            self.assertEqual(t['title'], 'Close service call job #14700 in Jobber - Closecall Lakes')
            self.assertIn('quote #9260', t['detail'])
            self.assertEqual(t['link']['close_job'], 'JSC1')
            state['JSC1'] = 'ARCHIVED'
            P.jobs_to_close()
            self.assertNotIn('close-job:JSC1', [t['key'] for t in self.c.get('/pumps/api/summary').get_json()['queue']['todos']])
        finally:
            P.jobber_gql = saved
        conn = P._conn()
        conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (cid,))
        conn.commit()
        conn.close()

    def test_our_own_crews_quote_is_not_linked_to_a_pump_job(self):
        """Nov 4 2026, FSW #14657: our quote #9243 "Pump Suction Line Repair and Filter Inspection" - a LABOR CREW
        HALF DAY line (Oli, Ramon and a helper) and our parts - was linked to the service call waiting on Wettech's
        quote ("still picking up non pump quotes"). Our crew's quotes are never linked by themselves; one already
        linked comes off and the job goes back to waiting on Wettech's quote. A lump-sum quote (Wettech's) still links."""
        lines = {'Q-FSW9243': [{'name': 'Service Proposal Amount', 'description': 'Pull the broken 3" suction line',
                                'totalPrice': 0},
                               {'name': "3'' 45 Schedule 40", 'description': '3" 45 fittings', 'totalPrice': 140},
                               {'name': 'LABOR CREW HALF DAY', 'description': 'Crew of 3 (Oli, Ramon and a helper)',
                                'totalPrice': 1375}],
                 'Q-FSW9301': [{'name': 'Service Proposal Amount', 'description': 'Replace the pump motor',
                                'totalPrice': 2400}]}
        saved = P.jobber_gql
        P.jobber_gql = lambda q, v=None: {'quote': {'lineItems': {'nodes': lines[v['id']]}}}
        conn = P._conn()
        try:
            cid = P.create_case(conn, {'title': 'Pump is not functioning properly', 'client_name': 'FSW Owntest',
                                       'vendor': 'Wettech', 'opened_on': '2026-10-28'}, 'test')
            P.service_call_steps(conn, cid, {'number': '14657', 'title': 'Pump service', 'created_at': '2026-10-28'}, 'test')
            conn.execute("UPDATE pump_cases SET jobber_client_id='C-FSW', jobber_property_id='P-FSW' WHERE id=?", (cid,))
            P._set_step(conn, cid, 'work_done', at='2026-10-30', by='test')
            P.set_job_status(conn, cid, 'Simon', 'waiting_quote', 'went out today, will send a quote')
            ins = ("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, client_id, client_name, property_id, "
                   "property_label, total, created_at, updated_at, category, ignored) VALUES (?, 'quote', ?, ?, ?, 'C-FSW', "
                   "'FLORIDA SOUTHWESTERN STATE COLLEGE', 'P-FSW', '8099 College Pkwy', ?, ?, ?, 'pump', 0)")
            conn.execute(ins, ('Q-FSW9243', '9243', 'Pump Suction Line Repair and Filter Inspection', 'draft', 1904,
                               '2026-11-02T16:32:34Z', '2026-11-03T13:19:44Z'))
            self.assertNotIn(cid, [c for c, _ in P.auto_link_quotes(conn)])
            self.assertEqual(conn.execute("SELECT work_by FROM pump_jobber_items WHERE jobber_id='Q-FSW9243'").fetchone()[0], 'ours')
            conn.commit()
            self.assertEqual(self.case(cid)['quote_suggestions'], [], 'not even suggested')
            # As it went live: linked by the sync before this check - it comes off, the job waits on Wettech again.
            conn.execute("UPDATE pump_jobber_items SET work_by='vendor' WHERE jobber_id='Q-FSW9243'")
            P.link_quote_to_case(conn, conn.execute("SELECT * FROM pump_jobber_items WHERE jobber_id='Q-FSW9243'").fetchone(),
                                 cid, 'Jobber sync', 'auto-linked: matched client + property (FSW)')
            self.assertEqual(json.loads(conn.execute('SELECT job_status FROM pump_cases WHERE id=?', (cid,)).fetchone()[0])['kind'],
                             'quote_received')
            conn.execute("UPDATE pump_jobber_items SET work_by='' WHERE jobber_id='Q-FSW9243'")
            self.assertEqual(P.drop_our_own_quotes(conn), [(cid, '9243')])
            conn.commit()
        finally:
            conn.close()
        c = self.case(cid)
        self.assertNotIn('quote', c['jobber'])
        self.assertEqual(c['stage'], 'vendor_quote')
        self.assertEqual(c['job_status']['kind'], 'waiting_quote')
        self.assertFalse((c['steps'].get('vendor_quote') or {}).get('at'))
        self.assertTrue(any("our own crew's work" in e['detail'] for e in c['events']))
        # Wettech's lump-sum quote still links by itself.
        conn = P._conn()
        try:
            conn.execute(ins, ('Q-FSW9301', '9301', 'Proposal to replace the pump motor', 'draft', 2400,
                               '2026-11-04T10:00:00Z', '2026-11-04T10:00:00Z'))
            self.assertIn((cid, '9301'), P.auto_link_quotes(conn))
            conn.commit()
        finally:
            conn.close()
            P.jobber_gql = saved
        self.assertEqual(self.case(cid)['jobber']['quote']['number'], '9301')
        conn = P._conn()
        conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (cid,))
        conn.execute("DELETE FROM pump_jobber_items WHERE jobber_id LIKE 'Q-FSW%'")
        conn.commit()
        conn.close()

    def test_duplicate_vendor_bills_are_held_or_flagged(self):
        """Nov 4 2026, the office's ideas: a vendor bill whose vendor and number - or vendor, site, date and amount -
        match one already in the app is held from Bills to pay until someone confirms it, so Christian never sees one
        bill twice; a second vendor bill on a Jobber invoice that has one is a warning."""
        conn = P._conn()
        try:
            mk = lambda t: P.create_case(conn, {'title': t, 'client_name': 'Dupcheck Lakes', 'vendor': 'Wettech'}, 'test')
            a, b, c, d = mk('Check valve'), mk('Check valve again'), mk('Check valve resent'), mk('Other work')
            conn.commit()
        finally:
            conn.close()
        self.extracts['dup-a.pdf'] = extraction('bill', 'DUP-29400', client='Dupcheck Lakes', subtotal=500)
        self.upload('dup-a.pdf', case_id=a)
        self.assertFalse({i['kind'] for i in self.case(a)['issues'] if not i['resolved_at']} &
                         {'duplicate_bill', 'resent_bill', 'invoice_two_bills'}, 'the first bill is fine')
        # (1) The same number again, uploaded straight onto another job: held.
        self.extracts['dup-b.pdf'] = extraction('bill', 'DUP-29400', client='Dupcheck Lakes', subtotal=500)
        self.upload('dup-b.pdf', case_id=b)
        iss = [i for i in self.case(b)['issues'] if i['kind'] == 'duplicate_bill' and not i['resolved_at']]
        self.assertEqual(len(iss), 1)
        self.assertIn('bill #DUP-29400 is already in the app (job #%d' % a, iss[0]['message'])
        conn = P._conn()
        try:
            rows = {x['case_id']: x for g in P.bills_to_pay(conn) for x in g['bills']}
        finally:
            conn.close()
        self.assertFalse(rows[b]['ready'])
        self.assertIn('possible duplicate', rows[b]['why'])
        self.assertNotIn('possible duplicate', rows[a]['why'])
        # Confirmed (the issue resolved): no longer held.
        r = self.c.post(f"/pumps/api/issues/{iss[0]['id']}/resolve", json={'resolution': 'Two different visits'})
        self.assertTrue(r.get_json()['success'], r.get_data(as_text=True))
        conn = P._conn()
        try:
            rows = {x['case_id']: x for g in P.bills_to_pay(conn) for x in g['bills']}
        finally:
            conn.close()
        self.assertNotIn('possible duplicate', rows[b]['why'])
        # (2) Same site, amount and date, a new number: held too (Nov 4: "so Christian never sees the same bill twice").
        self.extracts['dup-c.pdf'] = extraction('bill', 'DUP-29455', client='Dupcheck Lakes', subtotal=500)
        self.upload('dup-c.pdf', case_id=c)
        kinds = [i['kind'] for i in self.case(c)['issues'] if not i['resolved_at']]
        self.assertIn('resent_bill', kinds)
        self.assertNotIn('duplicate_bill', kinds)
        conn = P._conn()
        try:
            rows = {x['case_id']: x for g in P.bills_to_pay(conn) for x in g['bills']}
            self.assertFalse(rows[c]['ready'])
            self.assertIn('possible duplicate', rows[c]['why'])
        finally:
            conn.close()
        # (3) Two jobs, each with a bill, on one Jobber invoice.
        self.extracts['dup-d.pdf'] = extraction('bill', 'DUP-30001', client='Other Place', subtotal=777)
        self.upload('dup-d.pdf', case_id=d)
        conn = P._conn()
        try:
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, client_id, client_name, "
                         "total, created_at, category, ignored) VALUES ('I-DUP1', 'invoice', '37500', 'Pump repair', "
                         "'awaiting_payment', 'C-DUP', 'Dupcheck Lakes', 565, '2026-11-01', 'pump', 0)")
            P._link_item(conn, 'I-DUP1', a, 'test')
            self.assertFalse([i for i in conn.execute("SELECT kind FROM pump_issues WHERE case_id=? AND kind='invoice_two_bills'",
                                                      (a,))], 'one bill on the invoice is fine')
            conn.execute("UPDATE pump_jobber_items SET case_id=NULL WHERE jobber_id='I-DUP1'")
            P._link_item(conn, 'I-DUP1', d, 'test')
            conn.commit()
        finally:
            conn.close()
        msg = [i['message'] for i in self.case(d)['issues'] if i['kind'] == 'invoice_two_bills' and not i['resolved_at']]
        self.assertEqual(len(msg), 1)
        self.assertIn('invoice #37500 already has a vendor bill (#DUP-29400', msg[0])
        conn = P._conn()
        conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id IN (?,?,?,?)", (a, b, c, d))
        conn.execute("UPDATE pump_docs SET status='dismissed' WHERE doc_number LIKE 'DUP-%'")
        conn.execute("DELETE FROM pump_jobber_items WHERE jobber_id='I-DUP1'")
        conn.commit()
        conn.close()

    def test_older_bills_checked_once_for_duplicates(self):
        """Nov 4 2026, the office: "run the duplicate check once over bills filed before Nov 4". The later copy of a
        bill not paid yet is held; both copies already paid make one to-do; it runs once."""
        conn = P._conn()
        try:
            conn.execute("DELETE FROM pump_state WHERE key='bill_dup_backfill_nov26'")
            mk = lambda t: P.create_case(conn, {'title': t, 'client_name': 'Backfill Lakes', 'vendor': 'Wettech'}, 'test')
            a, b, c, d = mk('First'), mk('Second copy'), mk('Paid once'), mk('Paid again')
            ins = ("INSERT INTO pump_docs (kind, status, vendor, doc_number, doc_date, client_name, total, file_name, case_id, "
                   "created_at) VALUES ('bill', 'filed', 'Wettech', ?, '2026-10-01', 'Backfill Lakes', ?, 'bf.pdf', ?, '2026-10-02')")
            for num, amt, cid in (('BF-100', 400, a), ('BF-100', 400, b), ('BF-200', 900, c), ('BF-200', 900, d)):
                conn.execute(ins, (num, amt, cid))
            conn.execute("UPDATE pump_cases SET vendor_paid_on='2026-10-10' WHERE id IN (?, ?)", (c, d))
            conn.execute("UPDATE pump_cases SET vendor_bill_number='BF-100', vendor_bill_total=400 WHERE id IN (?, ?)", (a, b))
            conn.commit()
        finally:
            conn.close()
        held, paid = P.backfill_bill_duplicates()
        self.assertGreaterEqual(held, 1)
        issues = lambda cid: {i['kind'] for i in self.case(cid)['issues'] if not i['resolved_at']}
        self.assertIn('duplicate_bill', issues(b), 'the later copy is held')
        self.assertNotIn('duplicate_bill', issues(a), 'the first one is fine')
        self.assertTrue(any('#BF-200' in p for p in paid))
        conn = P._conn()
        try:
            t = conn.execute("SELECT title FROM pump_todos WHERE key='bills-paid-twice:nov26'").fetchone()
            self.assertIn("weren't paid twice", t['title'])
            rows = {x['case_id']: x for g in P.bills_to_pay(conn) for x in g['bills']}
            self.assertIn('possible duplicate', rows[b]['why'])
        finally:
            conn.close()
        self.assertEqual(P.backfill_bill_duplicates(), (0, []), 'once only')
        conn = P._conn()
        conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id IN (?,?,?,?)", (a, b, c, d))
        conn.execute("UPDATE pump_docs SET status='dismissed' WHERE file_name='bf.pdf'")
        conn.execute("DELETE FROM pump_todos WHERE key='bills-paid-twice:nov26'")
        conn.commit()
        conn.close()

    def test_our_invoices_billed_twice_on_one_job(self):
        """Nov 4 2026, the office: a duplicate warning for our own Jobber invoices - two on the same job for the same
        amount and month. The same job billed for two months (a monthly contract) is not one."""
        conn = P._conn()
        try:
            conn.execute("DELETE FROM pump_todos WHERE key LIKE 'dup-invoice:I-DB%'")
            ins = ("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, client_id, client_name, total, "
                   "created_at, start_at, category, ignored, job_id, job_number) VALUES (?, 'invoice', ?, ?, 'awaiting_payment', "
                   "?, ?, ?, ?, ?, 'pump', 0, ?, ?)")
            # Same job, both October, same amount: billed twice.
            conn.execute(ins, ('I-DB1', '38001', 'October pump maintenance', 'C-DB', 'Doublebill HOA', 450,
                               '2026-10-05', '2026-10-05', 'J-DB', '14800'))
            conn.execute(ins, ('I-DB2', '38044', 'October pump maintenance', 'C-DB', 'Doublebill HOA', 450,
                               '2026-10-20', '2026-10-20', 'J-DB', '14800'))
            # A monthly contract: same job and amount, October then November, 26 days apart - fine.
            conn.execute(ins, ('I-DB3', '38101', 'October maintenance', 'C-DB2', 'Monthly Lakes', 300,
                               '2026-10-30', '2026-10-30', 'J-DB2', '14801'))
            conn.execute(ins, ('I-DB4', '38150', 'November maintenance', 'C-DB2', 'Monthly Lakes', 300,
                               '2026-11-25', '2026-11-25', 'J-DB2', '14801'))
            found = P.duplicate_jobber_invoices(conn)
            conn.commit()
            self.assertIn('dup-invoice:I-DB1:I-DB2', found)
            self.assertNotIn('dup-invoice:I-DB3:I-DB4', found)
            t = conn.execute("SELECT title, detail FROM pump_todos WHERE key='dup-invoice:I-DB1:I-DB2'").fetchone()
            self.assertEqual(t['title'], 'Possible double billing: invoices #38001 and #38044 on job #14800 '
                                         '(Doublebill HOA, $450.00)')
            self.assertIn('both for October 2026', t['detail'])
            self.assertEqual(P.invoice_month({'title': 'December maintenance', 'start_at': '2027-01-04'}), (2026, 12))
            conn.execute("DELETE FROM pump_jobber_items WHERE jobber_id LIKE 'I-DB%'")
            conn.execute("DELETE FROM pump_todos WHERE key LIKE 'dup-invoice:I-DB%'")
            conn.commit()
        finally:
            conn.close()

    def test_quote_uploaded_onto_a_job_goes_there_even_if_already_in_the_app(self):
        """Nov 4 2026, Rosewood #14647: Wettech's quote (Rosewood _ Falling Waters .docx) sat on the control box item,
        since removed, with our wrong-client #9244. Uploading it onto #14647 said "already have this file" and left it
        there; it "would not open and says it does not exist" (its file was gone). Now it goes on the job, pointing at
        the job's quote #9245, its file is kept again, and the sync's hand-over covers removed items too."""
        conn = P._conn()
        try:
            a = P.create_case(conn, {'title': 'Lake Level is low', 'client_name': 'Rosewood Uptest', 'vendor': 'Wettech'}, 'test')
            b = P.create_case(conn, {'title': 'Control box', 'client_name': 'Rosewood Uptest', 'vendor': 'Wettech'}, 'test')
            conn.execute('UPDATE pump_cases SET jobber=? WHERE id=?', (json.dumps(
                {'quote': {'id': 'Q-UP9245', 'number': '9245', 'status': 'approved', 'uri': 'https://j/q/9245'}}), a))
            conn.commit()
        finally:
            conn.close()
        self.extracts['rosewood-up.pdf'] = extraction('quote', 'WQ-77', client='Rosewood Uptest', subtotal=1202.79)
        first = self.upload('rosewood-up.pdf', case_id=b)
        did = first['doc_id']
        conn = P._conn()
        try:
            conn.execute("UPDATE pump_docs SET case_id=?, jobber=?, file_path='/nonexistent/rosewood.docx' WHERE id=?",
                         (b, json.dumps({'quote_id': 'Q-UP9244', 'quote_number': '9244'}), did))
            conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (b,))
            conn.commit()
        finally:
            conn.close()
        again = self.upload('rosewood-up.pdf', case_id=a)
        self.assertEqual((again['doc_id'], again['case_id']), (did, a))
        c = self.case(a)
        self.assertEqual([d['id'] for d in c['docs']], [did])
        self.assertEqual(c['docs'][0]['jobber']['quote_number'], '9245')
        self.assertEqual(c['vendor_quote_number'], 'WQ-77')
        self.assertEqual(c['jobber']['quote']['number'], '9245', 'its Jobber quote untouched')
        r = self.c.get(f'/pumps/api/docs/{did}/file')
        self.assertEqual(r.status_code, 200, 'the file opens again')
        # The sync's hand-over: a removed item that gave up a wrong-client quote still hands its vendor quote over.
        conn = P._conn()
        try:
            c2 = P.create_case(conn, {'title': 'Old item', 'client_name': 'Rosewood Uptest'}, 'test')
            conn.execute("UPDATE pump_cases SET status='closed', jobber=? WHERE id=?", (json.dumps(
                {'quote_gone': {'number': '9300', 'why': 'wrong client', 'replaced_by': '9301', 'on_case': a}}), c2))
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, case_id, web_uri) "
                         "VALUES ('Q-UP9301', 'quote', '9301', 'Resent', 'awaiting_response', ?, '')", (a,))
            conn.execute("INSERT INTO pump_docs (kind, status, vendor, doc_number, file_name, case_id, jobber, created_at) "
                         "VALUES ('quote', 'filed', 'Wettech', 'WQ-88', 'second.docx', ?, ?, '2026-11-02')",
                         (c2, json.dumps({'quote_number': '9300'})))
            P._move_wrong_client_docs(conn, 'Jobber sync')
            self.assertEqual(conn.execute("SELECT case_id FROM pump_docs WHERE file_name='second.docx'").fetchone()[0], a)
            conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id IN (?, ?)", (a, c2))
            conn.execute("DELETE FROM pump_jobber_items WHERE jobber_id='Q-UP9301'")
            conn.execute("UPDATE pump_docs SET status='dismissed' WHERE file_name='second.docx' OR id=?", (did,))
            conn.commit()
        finally:
            conn.close()

    def test_service_calls_are_followed_from_jobber_requests(self):
        """Nov 5 2026, the office: "for service calls we're going to start tracking them via requests on Jobber, no
        longer jobs". New > A service call picks a Jobber request (no number - by client, title or address); a request
        titled as a service call ("- SC -") is one when tracked; a request can be linked to an item as its service call."""
        conn = P._conn()
        try:
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, client_id, client_name, "
                         "property_id, property_label, created_at, updated_at, web_uri, category, ignored) VALUES "
                         "('R-SC1', 'request', '', 'Pump not running', 'unscheduled', 'C-SCR', 'Reqcall Lakes HOA', 'P-SCR', "
                         "'100 Reqcall Way, Naples', '2026-11-05 09:00:00', '2026-11-05 09:00:00', 'https://j/work_requests/1', "
                         "'pump', 0)")
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, client_id, client_name, "
                         "property_id, property_label, created_at, updated_at, web_uri, category, ignored) VALUES "
                         "('R-SC2', 'request', '', 'REQCALL TWO - SC - PUMP', 'assessment_completed', 'C-SCR2', 'Reqcall Two', "
                         "'P-SCR2', '2 Reqcall Way', '2026-11-04 09:00:00', '2026-11-05 10:00:00', '', 'pump', 0)")
            conn.commit()
        finally:
            conn.close()
        found = self.c.get('/pumps/api/jobber/requests?q=Reqcall Lakes').get_json()['requests']
        self.assertEqual([r['jobber_id'] for r in found], ['R-SC1'])
        self.assertEqual(found[0]['site'], '100 Reqcall Way, Naples')
        r = self.c.post('/pumps/api/service_call', json={'jobber_id': 'R-SC1'}).get_json()
        self.assertTrue(r['success'], r)
        c = self.case(r['case_id'])
        self.assertEqual(c['jobber']['request']['id'], 'R-SC1')
        for k in ('vendor_quote', 'client_quote'):
            self.assertTrue(c['steps'][k].get('na'), k)
        self.assertTrue(c['steps']['client_approved']['at'])
        self.assertTrue(any(e['action'] == 'service call' and 'Jobber request' in e['detail'] for e in c['events']))
        again = self.c.post('/pumps/api/service_call', json={'jobber_id': 'R-SC1'}).get_json()
        self.assertTrue(again.get('already'))
        # Tracked from the list: "- SC -" in the title makes it a service call; Jobber shows the visit done, but
        # Work done waits for Wettech's report or bill.
        t = self.c.post('/pumps/api/jobber/items/R-SC2', json={'action': 'track'}).get_json()
        c2 = self.case(t['case_id'])
        self.assertTrue(c2['steps']['vendor_quote'].get('na'))
        self.assertFalse((c2['steps'].get('work_done') or {}).get('at'))
        self.assertTrue(P.is_service_call_title('DAVID HANNUM - SC - LIGHTING'))
        self.assertFalse(P.is_service_call_title('SCADA quarterly'))
        # A request not synced yet comes from Jobber, and links to an existing item as its service call.
        saved = (P.jobber_gql, P.jobber_status)
        P.jobber_status = lambda: {'connected': True}
        P.jobber_gql = lambda q, v=None: {'request': {'id': 'R-SC3', 'title': 'Lake pump down', 'requestStatus': 'new',
                                                      'createdAt': '2026-11-05T12:00:00Z', 'jobberWebUri': 'https://j/r/3',
                                                      'client': {'id': 'C-SC3', 'name': 'Third Lakes'},
                                                      'property': {'id': 'P-SC3', 'address': {'street1': '3 Third St'}}}}
        try:
            j = self.c.post('/pumps/api/cases', json={'title': 'Pump down', 'client_name': 'Third Lakes'}).get_json()
            cid = j.get('case_id') or j['case']['id']
            r = self.c.post(f'/pumps/api/cases/{cid}/jobber_request', json={'jobber_id': 'R-SC3', 'service_call': True}).get_json()
            self.assertTrue(r['success'], r)
        finally:
            P.jobber_gql, P.jobber_status = saved
        c3 = self.case(cid)
        self.assertEqual(c3['jobber']['request']['id'], 'R-SC3')
        self.assertTrue(c3['steps']['vendor_quote'].get('na'))
        conn = P._conn()
        conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id IN (?,?,?)", (c['id'], c2['id'], cid))
        conn.execute("DELETE FROM pump_jobber_items WHERE jobber_id LIKE 'R-SC%'")
        conn.commit()
        conn.close()

    def test_scada_renewal_invoiced_once_a_year(self):
        """Nov 5 2026, the office: no second SCADA renewal invoice in a year for an account/site already invoiced
        (paid or awaiting payment); and an approved SCADA quote's "convert" to-do names the invoice already made."""
        conn = P._conn()
        try:
            ins = ("INSERT INTO pump_scada_accounts (client, renewal_date, product, our_bill, vendor, years, jobber_names, "
                   "notes, updated_by, updated_at, quote) VALUES (?, '2026-11-01', 'Annual Subscription - SCADA', '$600.00', "
                   "'Wettech', ?, ?, '', 'test', '2026-11-01', ?)")
            cur = conn.execute(ins, ('Scadaonce Lakes - North', json.dumps({'2026': '37900'}), 'Scadaonce Lakes - North',
                                     json.dumps({'id': 'Q-SC1', 'number': '9400', 'status': 'approved', 'year': '2026'})))
            north = cur.lastrowid
            cur = conn.execute(ins, ('Scadaonce Lakes - South', json.dumps({}), 'Scadaonce Lakes - South',
                                     json.dumps({'id': 'Q-SC2', 'number': '9401', 'status': 'approved', 'year': '2026'})))
            south = cur.lastrowid
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, client_name, total, "
                         "created_at, category, ignored) VALUES ('I-SC1', 'invoice', '37900', 'SCADA Annual Subscription "
                         "Renewal 2026-2027', 'awaiting_payment', 'Scadaonce Lakes - North', 600, '2026-11-02', 'scada', 0)")
            conn.commit()
        except Exception:
            conn.close()
            raise
        try:
            self._scada_once(conn, north, south)
        finally:
            conn.execute('DELETE FROM pump_scada_accounts WHERE id IN (?, ?)', (north, south))
            conn.execute("DELETE FROM pump_jobber_items WHERE jobber_id='I-SC1'")
            conn.execute("DELETE FROM pump_todos WHERE key LIKE 'scada-convert:%'")
            conn.commit()
            conn.close()

    def _scada_once(self, conn, north, south):
        if True:
            cid = P.create_case(conn, {'title': 'SCADA renewal', 'client_name': 'Scadaonce Lakes - North'}, 'test')
            conn.execute("INSERT INTO pump_docs (kind, status, vendor, doc_number, client_name, total, file_name, case_id, "
                         "created_at) VALUES ('bill', 'filed', 'Wettech', 'W-SC1', 'Scadaonce Lakes - North', 400, 'sc.pdf', ?, "
                         "'2026-11-03')", (cid,))
            did = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
            conn.commit()
            lines = [{'name': 'SCADA', 'description': 'SCADA Annual Subscription Renewal 2026-2027', 'quantity': 1,
                      'unit_price': 600}]
            with self.assertRaises(ValueError) as e:
                P.create_draft_invoice(did, 'C-SC', lines, 'SCADA renewal', force=True)
            self.assertIn('already invoiced: #37900 (awaiting payment)', str(e.exception))
            self.assertIsNone(P.scada_already_invoiced(conn, 'Scadaonce Lakes - South', lines[0]['description']),
                              'the other site is not invoiced yet')
            self.assertIsNone(P.scada_already_invoiced(conn, 'Scadaonce Lakes - North', 'Pump repair'), 'not SCADA')
            P.scada_convert_todos()
            t1 = conn.execute('SELECT title, detail FROM pump_todos WHERE key=?', (f'scada-convert:{north}:2026',)).fetchone()
            t2 = conn.execute('SELECT title FROM pump_todos WHERE key=?', (f'scada-convert:{south}:2026',)).fetchone()
            self.assertIn('already invoiced for 2026', t1['title'])
            self.assertIn('#37900 (awaiting payment)', t1['detail'])
            self.assertEqual(t2['title'], 'Convert SCADA quote #9401 to a job and invoice - Scadaonce Lakes - South')
            conn.execute("UPDATE pump_scada_accounts SET quote=? WHERE id=?",
                         (json.dumps({'id': 'Q-SC2', 'number': '9401', 'status': 'converted', 'year': '2026'}), south))
            conn.commit()
            P.scada_convert_todos()
            self.assertIsNotNone(conn.execute('SELECT done_at FROM pump_todos WHERE key=?',
                                              (f'scada-convert:{south}:2026',)).fetchone()[0])
            conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (cid,))
            conn.execute("UPDATE pump_docs SET status='dismissed' WHERE id=?", (did,))
            conn.commit()

    def test_scada_draft_not_issued_and_client_mismatch(self):
        """Nov 24 2026, Corsa: the tab's #37401 was still a draft in Jobber - it isn't "already invoiced"; drafting
        Wettech's bill answers "Draft #37401 already exists" (open / link). And a row whose quote is under another
        client than that year's invoice is flagged and gets a to-do."""
        conn = P._conn()
        ins = ("INSERT INTO pump_scada_accounts (client, renewal_date, product, our_bill, vendor, years, jobber_names, "
               "notes, updated_by, updated_at, quote) VALUES (?, '2026-11-01', 'Annual Subscription - SCADA', '$600.00', "
               "'Wettech', ?, ?, '', 'test', '2026-11-01', ?)")
        cur = conn.execute(ins, ('Corsadraft Condos', json.dumps({'2026': '37401'}), 'Corsadraft Condos',
                                 json.dumps({'id': 'Q-CD1', 'number': '9203', 'status': 'approved', 'year': '2026'})))
        sid = cur.lastrowid
        conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, client_name, total, created_at, "
                     "category, ignored, web_uri) VALUES ('I-CD1', 'invoice', '37401', 'SCADA Annual Subscription Renewal "
                     "2026-2027', 'draft', 'Corsadraft Condos', 600, '2026-11-02', 'scada', 0, 'https://jobber/i/37401')")
        conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, client_name, total, created_at, "
                     "category, ignored) VALUES ('Q-CD1', 'quote', '9203', 'SCADA renewal', 'approved', "
                     "'Stockdraft Development', 600, '2026-10-02', 'scada', 0)")
        cid = P.create_case(conn, {'title': 'SCADA renewal', 'client_name': 'Corsadraft Condos'}, 'test')
        conn.execute("INSERT INTO pump_docs (kind, status, vendor, doc_number, client_name, total, file_name, case_id, "
                     "created_at) VALUES ('bill', 'filed', 'Wettech', 'W-CD1', 'Corsadraft Condos', 400, 'cd.pdf', ?, "
                     "'2026-11-03')", (cid,))
        did = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
        conn.commit()
        try:
            row = dict(conn.execute('SELECT * FROM pump_scada_accounts WHERE id=?', (sid,)).fetchone())
            self.assertEqual(P.scada_year_invoices(conn, row, '2026'), [], 'a draft is not issued')
            lines = [{'name': 'SCADA', 'description': 'SCADA Annual Subscription Renewal 2026-2027', 'quantity': 1,
                      'unit_price': 600}]
            with self.assertRaises(P.ExistingDraft) as e:
                P.create_draft_invoice(did, 'C-CD', lines, 'SCADA renewal', force=True)
            self.assertIn('Draft #37401 already exists', str(e.exception))
            self.assertEqual(e.exception.rec['uri'], 'https://jobber/i/37401')
            r = self.c.post(f'/pumps/api/docs/{did}/invoice', json={'client_id': 'C-CD', 'line_items': lines,
                                                                   'subject': 'SCADA renewal'})
            self.assertEqual(r.status_code, 409)
            self.assertEqual(r.get_json()['existing_draft']['number'], '37401')
            # issued now: counted, and the quote under Stock Development is flagged
            conn.execute("UPDATE pump_jobber_items SET status='awaiting_payment' WHERE jobber_id='I-CD1'")
            conn.commit()
            self.assertEqual([i['number'] for i in P.scada_year_invoices(conn, row, '2026')], ['37401'])
            mine = next(d for d in P.scada_rows(conn) if d['id'] == sid)
            self.assertEqual(mine['client_mismatch']['quote_client'], 'Stockdraft Development')
            self.assertEqual(mine['client_mismatch']['invoice'], '37401')
        finally:
            conn.execute('DELETE FROM pump_scada_accounts WHERE id=?', (sid,))
            conn.execute("DELETE FROM pump_jobber_items WHERE jobber_id IN ('I-CD1', 'Q-CD1')")
            conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (cid,))
            conn.execute("UPDATE pump_docs SET status='dismissed' WHERE id=?", (did,))
            conn.commit()
            conn.close()

    def test_bill_matched_to_job_links_its_invoice(self):
        """Nov 24 2026, Wettech #29386 matched to Corsa's job #14766 kept a blank invoice: the job's invoice (not on
        another item, nearest the bill's date, not voided) is linked on the Pumps job and the bill too."""
        conn = P._conn()
        cid = P.create_case(conn, {'title': 'Corsa pump', 'client_name': 'Corsalink'}, 'test')
        conn.execute("INSERT INTO pump_docs (kind, status, vendor, doc_number, client_name, total, file_name, case_id, "
                     "doc_date, created_at) VALUES ('bill', 'filed', 'Wettech', '29386', 'Corsalink', 400, 'cl.pdf', ?, "
                     "'2026-11-10', '2026-11-12')", (cid,))
        did = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
        conn.commit()
        conn.close()
        saved = (P.job_invoices, P.link_jobber_invoice, P.find_job_by_number, P._link_item)
        got = []
        P.job_invoices = lambda jid: [{'id': 'I-V', 'number': '37500', 'status': 'voided', 'date': '2026-11-10'},
                                      {'id': 'I-N', 'number': '37401', 'status': 'draft', 'date': '2026-11-09'},
                                      {'id': 'I-O', 'number': '36000', 'status': 'paid', 'date': '2025-11-01'}]
        P.link_jobber_invoice = lambda c, n, a: got.append((c, n, a))
        P.find_job_by_number = lambda n: {'jobber_id': 'J14766', 'number': '14766', 'title': 'Corsa'}
        P._link_item = lambda conn, jid, c, a: None
        try:
            P.pm_apply_match(did, 'job', '14766', 'Pump Manager')
            self.assertEqual(got, [(cid, '37401', 'Pump Manager')])
        finally:
            P.job_invoices, P.link_jobber_invoice, P.find_job_by_number, P._link_item = saved
            conn = P._conn()
            conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (cid,))
            conn.execute("UPDATE pump_docs SET status='dismissed' WHERE id=?", (did,))
            conn.commit()
            conn.close()

    def test_wettech_letter_quote_without_pleased_to_quote(self):
        """Nov 5 2026, FSW Ft Myers: Wettech's letter went "RE: FSW Ft Myers", the work, "Your Cost ---- $ 1338.98" -
        no "We are pleased to quote you". Read as "other" with no description (PO@ left it for a person, and our
        Jobber quote #9262 said only "Pump service"). It's a quote, and the work is its description."""
        import docx as _docx
        d = _docx.Document()
        for line in ['of Southwest Florida LLC', 'Email: wettec@verizon.net', '', 'November 3, 2026', '', 'Stahlman England',
                     'Attn: Simon', 'RE: FSW Ft Myers', '',
                     'Field service to check out pump system, found suction line broke and check valve bad. Field service '
                     'to furnish and install new 3 inch inline check valve and PVC parts needed to repair line, prime and '
                     'test system.', '', 'Your Cost ---- $ 1338.98', '', 'Price includes labor to date',
                     'Price includes Sales tax', 'Terms:  Net 10 days', 'Delivery: 3-5 days after receipt of order',
                     'Prices good for 30 days.', '', 'Thank You', 'H. H. (Tom) Morgan III']:
            d.add_paragraph(line)
        buf = io.BytesIO()
        d.save(buf)
        text = P.extract_text('FSW.docx', buf.getvalue())
        x = P._letter_prices(text, P._clean_extraction(P._regex_extract(text, 'tomm@wettec.biz', 'RE: Awaiting a quote', 'FSW.docx')))
        self.assertEqual(x['kind'], 'quote')
        self.assertEqual(x['client_name'], 'FSW Ft Myers')
        self.assertEqual(x['total'], 1338.98)
        self.assertTrue(x['description'].startswith('Field service to check out pump system, found suction line broke'))
        self.assertIn('prime and test system.', x['line_items'][0]['description'])
        self.assertNotEqual(x['line_items'][0]['name'], 'Pump service')

    def test_invoice_on_a_one_off_job_picked_by_hand(self):
        """Nov 6 2026, The Retreat at Ft Myers (Wettech bill #29282): "connect this to an existing job that is not
        recurring". The Draft invoice dialog lists the client's open one-off jobs too; picked, the invoice goes on
        that job - the bill + 30% when the job has no prices, the job's own lines when it has."""
        saved = (P.jobber_status, P.client_jobs, P.recurring_jobs, P.job_detail)
        P.jobber_status = lambda: {'connected': True}
        P.client_jobs = lambda cid: {'jobs': [
            {'id': 'J-ONE1', 'number': '14701', 'title': 'Retreat pump service call', 'status': 'requires_invoicing',
             'type': 'one_off', 'created': '2026-11-03', 'uri': 'https://j/1'},
            {'id': 'J-OLD', 'number': '14000', 'title': 'Old job', 'status': 'archived', 'type': 'one_off', 'created': '2026-01-01'},
            {'id': 'J-REC', 'number': '9000', 'title': 'Monthly', 'status': 'active', 'type': 'recurring', 'created': '2025-01-01'}],
            'properties': []}
        P.recurring_jobs = lambda cid: []
        details = {'J-ONE1': {'id': 'J-ONE1', 'number': '14701', 'title': 'Retreat pump service call', 'status': 'requires_invoicing',
                              'type': 'one_off', 'uri': 'https://j/1', 'total': 0, 'line_items': [], 'instructions': ''},
                   'J-ONE2': {'id': 'J-ONE2', 'number': '14702', 'title': 'Check valve', 'status': 'active', 'type': 'one_off',
                              'uri': 'https://j/2', 'total': 1200, 'instructions': '',
                              'line_items': [{'name': 'Check valve', 'description': 'Replace', 'quantity': 1, 'unit_price': 1200,
                                              'taxable': True}]}}
        P.job_detail = lambda jid: details[jid]
        try:
            j = self.c.get('/pumps/api/jobber/recurring_jobs?client_id=C-RET').get_json()
            self.assertEqual([x['number'] for x in j['one_off']], ['14701'], 'open one-off jobs only')
            doc = {'id': 0, 'kind': 'bill', 'vendor': 'Wettech', 'doc_number': '29282', 'subtotal': 803.76, 'total': 856.0,
                   'client_name': 'The Retreat at Ft Myers', 'line_items': [{'name': 'Service call', 'description': 'Pump service',
                   'quantity': 1, 'unit_price': 803.76, 'amount': 803.76}], 'jobber': {}}
            s1 = P.invoice_suggestion(doc, None, 'C-RET', 'J-ONE1')
            self.assertEqual((s1['job']['number'], s1['job']['priced']), ('14701', False))
            self.assertNotIn('recurring', s1)
            self.assertAlmostEqual(sum(li['unit_price'] * li.get('quantity', 1) for li in s1['line_items']), 1045, delta=1)
            s2 = P.invoice_suggestion(doc, None, 'C-RET', 'J-ONE2')
            self.assertEqual((s2['job']['number'], s2['line_items'][0]['name']), ('14702', 'Check valve'))
        finally:
            P.jobber_status, P.client_jobs, P.recurring_jobs, P.job_detail = saved

    def test_scada_renewal_bill_invoice_subject(self):
        """Nov 6 2026, The Retreat at Ft Myers: the SCADA renewal bill's invoice was titled "Pump service - ..." and
        retyped as "SCADA Renewal - The Retreat at Ft Myers". It's titled that way now."""
        doc = {'kind': 'bill', 'vendor': 'Wettech', 'client_name': 'The Retreat at Ft Myers', 'subtotal': 803.76,
               'total': 856.0, 'description': '', 'line_items': [
                   {'name': 'SCADA', 'description': 'Annual SCADA cellular subscription renewal 2026-2027', 'quantity': 1,
                    'unit_price': 803.76, 'amount': 803.76}]}
        self.assertEqual(P.suggest_invoice(doc)['subject'], 'SCADA Renewal - The Retreat at Ft Myers')
        doc['line_items'][0]['description'] = 'Replace check valve'
        self.assertEqual(P.suggest_invoice(doc)['subject'], 'Pump service - The Retreat at Ft Myers')

    def test_scada_renewal_invoiced_early_counts_this_year_and_awaits_payment(self):
        """Nov 2026, the office: a SCADA renewal invoiced within a few weeks of its due date counts for that year's
        renewal, not the year before; and an issued, unpaid renewal shows "Awaiting payment", not Overdue."""
        self.assertEqual(P.scada_invoice_year('Annual SCADA subscription renewal', '2025-12-15', '2024-01-05'), '2026')
        self.assertEqual(P.scada_invoice_year('Annual SCADA subscription renewal', '2025-10-01', '2024-01-05'), '2025')
        self.assertEqual(P.scada_invoice_year('SCADA 2025-2026 Renewal', '2026-01-10', '2024-01-05'), '2025')
        self.assertEqual(P.scada_invoice_year('Annual SCADA subscription renewal', '2026-03-01', ''), '2026')
        conn = P._conn()
        try:
            cur = conn.execute("INSERT INTO pump_scada_accounts (client, renewal_date, product, our_bill, vendor, years, "
                               "jobber_names, notes, updated_by, updated_at) VALUES ('Earlybird Lakes', '2024-01-05', "
                               "'Annual Subscription - SCADA', '$600.00', 'Wettech', ?, 'Earlybird Lakes', '', 'test', "
                               "'2026-01-01')", (json.dumps({'2025': '30001', '2026': '38001'}),))
            sid = cur.lastrowid
            conn.commit()
            inv = lambda num, issued, status: {
                'invoiceNumber': num, 'invoiceStatus': status, 'issuedDate': issued, 'client': {'name': 'Earlybird Lakes'},
                'lineItems': {'nodes': [{'name': 'SCADA', 'description': 'Renewal of annual cellular subscription for SCADA'}]}}
            # Filed under 2026 by the old rule, issued Dec 15 2026 for the Jan 5 2027 renewal: moves to 2027.
            self.assertEqual(P.record_scada_invoice(conn, inv('38001', '2026-12-15', 'awaiting_payment')), 'moved')
            row = dict(conn.execute('SELECT years, year_status FROM pump_scada_accounts WHERE id=?', (sid,)).fetchone())
            self.assertEqual(json.loads(row['years']), {'2025': '30001', '2027': '38001'})
            self.assertEqual(json.loads(row['year_status']), {'2027': 'awaiting_payment'})
            today = P._today
            P._today = lambda: date(2026, 12, 20)
            try:
                r = next(x for x in P.scada_rows(conn) if x['id'] == sid)
                self.assertEqual(r['state'], 'awaiting_payment')
                self.assertEqual(r['awaiting'], {'year': '2027', 'number': '38001', 'status': 'awaiting_payment'})
                # Paid: no longer awaiting.
                self.assertEqual(P.record_scada_invoice(conn, inv('38001', '2026-12-15', 'paid')), 'status')
                r = next(x for x in P.scada_rows(conn) if x['id'] == sid)
                self.assertNotEqual(r['state'], 'awaiting_payment')
            finally:
                P._today = today
        finally:
            conn.execute("DELETE FROM pump_scada_accounts WHERE client='Earlybird Lakes'")
            conn.commit()
            conn.close()

    def test_maintenance_visit_shows_our_invoice_and_counts_as_told(self):
        """Nov 24 2026 (1, 2): a visit's own Jobber job invoiced in the month shows our invoice # (Sunshine Lake
        Park #37235) and the visit is done; a # can be typed by hand; a done or billed visit is told on its own.
        The vendor's invoice in stays its own status."""
        acct = 'Charlotte County - Sunshine Lake Park'
        conn = P._conn()
        try:
            was = conn.execute('SELECT jobber_job_id FROM pump_maint_accounts WHERE name=?', (acct,)).fetchone()[0]
            conn.execute("UPDATE pump_maint_accounts SET jobber_job_id='J-SLP' WHERE name=?", (acct,))
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, total, created_at, start_at, "
                         "web_uri, category, ignored, job_id) VALUES ('I-SLP', 'invoice', '37235', 'October Pump Maintenance', "
                         "'awaiting_payment', 450, '2026-10-21', '2026-10-21', 'https://j/i/37235', 'pump', 0, 'J-SLP')")
            conn.commit()
            rows = {(r['account'], r['vendor']): r for r in P.maint_schedule(conn, date(2026, 10, 1))}
            r = rows[(acct, 'Wettech')]
            self.assertEqual((r['our_invoice']['number'], r['our_invoice']['how']), ('37235', 'jobber'))
            self.assertTrue(r['visit_done'])
            self.assertTrue(r['notified']['auto'], 'a done visit counts as told')
            self.assertIn('our invoice #37235', r['notified']['how'])
            # By hand, for an account whose job isn't found.
            other = next(a for (a, v), x in rows.items() if v == 'Wettech' and not x['our_invoice'] and a != acct)
            j = self.c.post('/pumps/api/maint/our_invoice', json={'month': '2026-10', 'account': other, 'number': '#37206'}).get_json()
            mine = {(x['account'], x['vendor']): x for x in j['rows']}[(other, 'Wettech')]
            self.assertEqual((mine['our_invoice']['number'], mine['our_invoice']['how']), ('37206', 'by hand'))
            self.c.post('/pumps/api/maint/our_invoice', json={'month': '2026-10', 'account': other, 'number': ''})
        finally:
            conn.execute('UPDATE pump_maint_accounts SET jobber_job_id=? WHERE name=?', (was, acct))
            conn.execute("DELETE FROM pump_jobber_items WHERE jobber_id='I-SLP'")
            conn.commit()
            conn.close()

    def test_sync_errors_are_kept_with_record_and_time(self):
        """Nov 24 2026 (3): "Last sync did not finish · 1 errors" said nothing - each error is kept with its record,
        message and time, the last 30."""
        P._state_set('jobber_sync_log', [])
        P._log_sync_errors(['quotes "pump": Jobber timed out', 'plain failure'], '2026-11-24 09:00:00')
        log = P.jobber_sync_state()['log']
        self.assertEqual(log[0], {'at': '2026-11-24 09:00:00', 'record': '', 'message': 'plain failure'})
        self.assertEqual(log[1], {'at': '2026-11-24 09:00:00', 'record': 'quotes "pump"', 'message': 'Jobber timed out'})
        P._log_sync_errors([f'e{i}: x' for i in range(40)])
        self.assertEqual(len(P._state_get('jobber_sync_log')), P.SYNC_LOG_KEEP)
        P._state_set('jobber_sync_log', [])

    def test_scada_renewed_form_and_renewals_found_in_jobber(self):
        """Nov 24 2026 (4): Renewed takes the year, quote #, job # and invoice #; one invoice sits in one year
        (CH Realty #37209 was under 2025 and 2026); an approved SCADA quote at the client is suggested over a stale
        draft (Corsa #8909 vs #9203)."""
        conn = P._conn()
        try:
            ins = ("INSERT INTO pump_scada_accounts (client, renewal_date, product, our_bill, vendor, years, jobber_names, "
                   "notes, updated_by, updated_at, quote) VALUES (?, ?, 'Annual Subscription - SCADA', '$600.00', 'Wettech', "
                   "?, ?, '', 'test', '2026-01-01', ?)")
            ch = conn.execute(ins, ('CH Realty Testsite', '2026-11-01', json.dumps({'2025': '37209', '2026': '37209'}),
                                    'CH Realty Testsite', '')).lastrowid
            co = conn.execute(ins, ('Corsa Testsite', '2026-12-15', json.dumps({}), 'Corsa Testsite',
                                    json.dumps({'id': 'Q-9203', 'number': '9203', 'status': 'draft', 'year': '2026'}))).lastrowid
            conn.commit()
            # The same invoice under two years is flagged on the row (not moved by the sync - Nov 24 2026).
            inv = {'invoiceNumber': '37209', 'invoiceStatus': 'awaiting_payment', 'issuedDate': '2026-11-06',
                   'client': {'name': 'CH Realty Testsite'},
                   'lineItems': {'nodes': [{'name': 'SCADA', 'description': 'SCADA Renewal annual subscription'}]}}
            self.assertIsNone(P.record_scada_invoice(conn, inv))
            conn.commit()
            row = next(x for x in P.scada_rows(conn) if x['id'] == ch)
            self.assertEqual(row['duplicates'], {'37209': ['2025', '2026']})
        finally:
            conn.close()
        r = self.c.post(f'/pumps/api/scada/{ch}', json={'action': 'renewed', 'year': '2026', 'quote': '9300', 'job': '14800',
                                                        'invoice': '37209'}).get_json()
        self.assertTrue(r['success'], r)
        row = next(x for x in r['scada'] if x['id'] == ch)
        self.assertEqual(row['renewal_refs']['2026'], {'quote': '9300', 'job': '14800', 'invoice': '37209'})
        self.assertEqual(row['years'], {'2026': '37209'})
        # Corsa: an approved SCADA quote at the client in Jobber is suggested.
        saved = (P.jobber_status, P.jobber_gql)
        P.jobber_status = lambda: {'connected': True}

        def gql(q, v=None):
            if 'quotes(' in q:
                return {'quotes': {'nodes': [
                    {'id': 'Q-8909', 'quoteNumber': '8909', 'title': 'Proposal', 'quoteStatus': 'approved',
                     'createdAt': '2026-10-01T10:00:00Z', 'jobberWebUri': 'https://j/q/8909', 'client': {'name': 'Corsa Testsite'},
                     'lineItems': {'nodes': [{'name': 'Service', 'description': 'Renew the SCADA cellular subscription'}]}},
                    {'id': 'Q-OTHER', 'quoteNumber': '8000', 'title': 'Irrigation repair', 'quoteStatus': 'approved',
                     'createdAt': '2026-10-01T10:00:00Z', 'jobberWebUri': '', 'client': {'name': 'Corsa Testsite'},
                     'lineItems': {'nodes': [{'name': 'Valve', 'description': 'Replace valve'}]}}]}}
            return {'jobs': {'nodes': []}}
        P.jobber_gql = gql
        try:
            found = P.scada_find_renewals(force=True)
        finally:
            P.jobber_status, P.jobber_gql = saved
        self.assertIn((co, '8909'), found)
        conn = P._conn()
        try:
            sug = json.loads(conn.execute('SELECT suggestion FROM pump_scada_accounts WHERE id=?', (co,)).fetchone()[0])
            self.assertEqual((sug['kind'], sug['number'], sug['status']), ('quote', '8909', 'approved'))
            self.assertTrue(conn.execute("SELECT 1 FROM pump_todos WHERE key=? AND done_at IS NULL",
                                         (f'scada-renewal:{co}:8909',)).fetchone())
        finally:
            conn.close()
        r = self.c.post(f'/pumps/api/scada/{co}', json={'action': 'renewed', 'year': '2026', 'quote': '8909',
                                                        'suggestion_used': True}).get_json()
        row = next(x for x in r['scada'] if x['id'] == co)
        self.assertIsNone(row['suggestion'])
        self.assertEqual(row['renewal_quote']['number'], '8909')
        conn = P._conn()
        conn.execute('DELETE FROM pump_scada_accounts WHERE id IN (?, ?)', (ch, co))
        conn.execute("DELETE FROM pump_todos WHERE key LIKE 'scada-%'")
        conn.commit()
        conn.close()

    def test_scada_renewal_todos_only_for_new_unrecorded_work(self):
        """Nov 24 2026: 14 wrong "SCADA renewal in Jobber" to-dos pointed at OLD converted quotes for sites already
        invoiced for 2026 (Current, next due 2027). Only a quote/job newer than the last recorded renewal invoice, not
        on the row and not converted into an invoice that is, makes one; "Not it" is remembered; a $0 renewal invoice
        (FGCU PGA #37203 from #9242 / job #14684) makes "SCADA renewal invoice is $0"; a duplicate is flagged."""
        conn = P._conn()
        try:
            ins = ("INSERT INTO pump_scada_accounts (client, renewal_date, product, our_bill, vendor, years, jobber_names, "
                   "notes, updated_by, updated_at) VALUES (?, ?, 'Annual Subscription - SCADA', '$600.00', 'Wettech', ?, ?, '', "
                   "'test', '2026-01-01')")
            # Invoiced for 2026 already (Feb 2026); next due Feb 2027.
            cur = conn.execute(ins, ('Oldquote Lakes', '2026-02-15', json.dumps({'2025': '28001', '2026': '33001'}), 'Oldquote Lakes')).lastrowid
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, total, created_at, start_at, "
                         "category, ignored) VALUES ('I-OQ', 'invoice', '33001', 'SCADA renewal', 'paid', 600, '2026-02-10', "
                         "'2026-02-10', 'scada', 0)")
            # FGCU PGA-like: converted quote #9242 -> job #14684 -> invoice #37203 at $0; due Dec 1.
            pga = conn.execute(ins, ('Zero Testsite', '2025-12-01', json.dumps({'2025': '32130'}), 'Zero Testsite')).lastrowid
            # Duplicate across years (ClubCare #19732 under 2023 and 2024).
            dup = conn.execute(ins, ('Dup Testsite', '2027-06-01', json.dumps({'2023': '19732', '2024': '19732', '2025': '27166',
                                                                               '2026': '32861'}), 'Dup Testsite')).lastrowid
            conn.commit()
        finally:
            conn.close()
        node = lambda i, num, st, created, client, title='SCADA renewal': {
            'id': i, 'quoteNumber': num, 'jobNumber': num, 'title': title, 'quoteStatus': st, 'jobStatus': st,
            'createdAt': created + 'T10:00:00Z', 'jobberWebUri': '', 'client': {'name': client},
            'lineItems': {'nodes': [{'name': 'SCADA', 'description': 'Annual cellular subscription for SCADA'}]}}

        def gql(q, v=None):
            who = (v or {}).get('q') or ''
            if 'quotes(' in q:
                return {'quotes': {'nodes': {
                    'Oldquote Lakes': [node('Q-OLD', '8700', 'converted', '2025-12-20', 'Oldquote Lakes')],
                    'Zero Testsite': [node('Q-9242', '9242', 'converted', '2026-11-02', 'Zero Testsite')]}.get(who, [])}}
            return {'jobs': {'nodes': {'Zero Testsite': [node('J-14684', '14684', 'requires_invoicing', '2026-11-04',
                                                              'Zero Testsite')]}.get(who, [])}}
        saved = (P.jobber_status, P.jobber_gql, P.job_invoices, P._today)
        P.jobber_status = lambda: {'connected': True}
        P.jobber_gql = gql
        P.job_invoices = lambda jid: [{'id': 'I-37203', 'number': '37203', 'status': 'awaiting_payment', 'subject': 'SCADA',
                                       'date': '2026-11-05', 'uri': '', 'total': 0.0, 'client': ''}] if jid == 'J-14684' else []
        P._today = lambda: date(2026, 11, 24)
        try:
            found = P.scada_find_renewals(force=True)
            self.assertNotIn(cur, [sid for sid, _ in found], 'an old converted quote for a site invoiced for 2026: nothing')
            conn = P._conn()
            try:
                keys = {r[0] for r in conn.execute("SELECT key FROM pump_todos WHERE key LIKE 'scada-%' AND done_at IS NULL")}
            finally:
                conn.close()
            self.assertFalse([k for k in keys if k.startswith(f'scada-renewal:{cur}:')])
            self.assertIn(f'scada-zero:{pga}:37203', keys, 'a $0 renewal invoice')
            self.assertIn(f'scada-dup:{dup}:19732', keys, 'a duplicate across years')
            # #9242 is new and its job's invoice isn't on the row: suggested once; "Not it" is remembered.
            self.assertIn((pga, '9242'), found)
            self.c.post(f'/pumps/api/scada/{pga}', json={'action': 'dismiss_suggestion'})
            conn = P._conn()
            conn.execute("DELETE FROM pump_todos WHERE key=?", (f'scada-renewal:{pga}:9242',))   # even if the to-do went
            conn.commit()
            conn.close()
            self.assertNotIn((pga, '9242'), P.scada_find_renewals(force=True), 'Not it is remembered')
            # Once its invoice is on the row, the converted quote is covered.
            P._state_set('scada_dismissed', [])
            conn = P._conn()
            conn.execute("UPDATE pump_scada_accounts SET years=? WHERE id=?", (json.dumps({'2025': '32130', '2026': '37203'}), pga))
            conn.execute("DELETE FROM pump_todos WHERE key LIKE 'scada-renewal:%'")
            conn.commit()
            conn.close()
            self.assertNotIn((pga, '9242'), P.scada_find_renewals(force=True))
        finally:
            P.jobber_status, P.jobber_gql, P.job_invoices, P._today = saved
            conn = P._conn()
            conn.execute('DELETE FROM pump_scada_accounts WHERE id IN (?, ?, ?)', (cur, pga, dup))
            conn.execute("DELETE FROM pump_jobber_items WHERE jobber_id='I-OQ'")
            conn.execute("DELETE FROM pump_todos WHERE key LIKE 'scada-%'")
            conn.commit()
            conn.close()
            P._state_set('scada_dismissed', [])

    def test_gulfshore_billed_inside_and_month_billed_on_the_recurring_job(self):
        """Nov 24 2026 (5): Wild Blue's Gulfshore bill is billed inside a larger invoice - no "not billed out" to-do;
        once that invoice is there it's linked and OK to pay. Another account's bill finds Wettech's invoice on the
        client's recurring job for the month before any to-do."""
        conn = P._conn()
        try:
            self.assertEqual(conn.execute("SELECT billed_inside FROM pump_dive_sites WHERE name='Wild Blue'").fetchone()[0], 1)
            mk = lambda client: P.create_case(conn, {'title': 'Lake filter cleaning', 'client_name': client, 'category': 'diver',
                                                     'vendor': 'Gulfshore'}, 'test')
            wb, other = mk('Wild Blue'), mk('Barrington Cove')
            for cid, client in ((wb, 'Wild Blue'), (other, 'Barrington Cove')):
                conn.execute("INSERT INTO pump_docs (kind, status, vendor, doc_number, doc_date, client_name, total, file_name, "
                             "case_id, created_at) VALUES ('bill', 'filed', 'Gulfshore', ?, '2026-10-20', ?, 125, 'gs.pdf', ?, "
                             "'2026-10-21')", (f'GS-{cid}', client, cid))
            conn.commit()
        finally:
            conn.close()
        saved = (P.jobber_status, P.invoice_client, P.client_records, P.invoices_named, P.month_billed)
        P.jobber_status = lambda: {'connected': True}
        P.invoice_client = lambda doc, case=None: 'C-X'
        P.client_records = lambda cid, kind: []
        P.invoices_named = lambda *a, **k: []
        billed = {}
        P.month_billed = lambda client, y, m: billed.get(client)
        try:
            P.check_diver_billed(wb)
            P.check_diver_billed(other)
            conn = P._conn()
            try:
                self.assertIsNone(conn.execute("SELECT 1 FROM pump_todos WHERE key LIKE 'gulfshore-unbilled:%' AND done_at IS NULL "
                                               "AND json_extract(link, '$.case_id')=?", (wb,)).fetchone(), 'billed inside: no to-do')
                self.assertTrue(conn.execute("SELECT 1 FROM pump_todos WHERE key LIKE 'gulfshore-unbilled:%' AND done_at IS NULL "
                                             "AND json_extract(link, '$.case_id')=?", (other,)).fetchone())
            finally:
                conn.close()
            billed.update({'Wild Blue': {'job': {}, 'invoice': {'id': 'I-WB', 'number': '37300', 'status': 'awaiting_payment',
                                                               'uri': '', 'total': 2000}},
                           'Barrington Cove': {'job': {}, 'invoice': {'id': 'I-BC', 'number': '37301', 'status': 'awaiting_payment',
                                                                     'uri': '', 'total': 900}}})
            P.check_diver_billed(wb)
            P.check_diver_billed(other)
        finally:
            P.jobber_status, P.invoice_client, P.client_records, P.invoices_named, P.month_billed = saved
        self.assertEqual(self.case(wb)['jobber']['invoice']['number'], '37300')
        self.assertTrue(P._state_get(f'pay_ok:{wb}'), 'billed inside: OK to pay')
        self.assertEqual(self.case(other)['jobber']['invoice']['number'], '37301')
        conn = P._conn()
        try:
            self.assertIsNone(conn.execute("SELECT 1 FROM pump_todos WHERE key LIKE 'gulfshore-unbilled:%' AND done_at IS NULL "
                                           "AND json_extract(link, '$.case_id')=?", (other,)).fetchone())
            conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id IN (?, ?)", (wb, other))
            conn.execute("UPDATE pump_docs SET status='dismissed' WHERE file_name='gs.pdf'")
            conn.commit()
        finally:
            conn.close()

    def _gs_case(self, client, number, date='2026-10-20', vendor='Gulfshore', desc='Lake filter cleaning', total=125):
        conn = P._conn()
        try:
            cid = P.create_case(conn, {'title': f'{vendor} {number}', 'client_name': client,
                                       'category': 'diver' if vendor == 'Gulfshore' else 'maintenance', 'vendor': vendor}, 'test')
            conn.execute("INSERT INTO pump_docs (kind, status, vendor, doc_number, doc_date, client_name, total, file_name, "
                         "case_id, created_at, email_date, description) VALUES ('bill', 'filed', ?, ?, ?, ?, ?, 'gsx.pdf', ?, "
                         "'2026-10-01', '2026-10-01', ?)", (vendor, number, date, client, total, cid, desc))
            did = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
            conn.execute("UPDATE pump_cases SET vendor_bill_number=?, vendor_bill_total=? WHERE id=?", (number, total, cid))
            conn.commit()
        finally:
            conn.close()
        return cid, did

    def _gs_cleanup(self):
        conn = P._conn()
        conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id IN (SELECT case_id FROM pump_docs WHERE file_name='gsx.pdf')")
        conn.execute("UPDATE pump_docs SET status='dismissed' WHERE file_name='gsx.pdf'")
        conn.commit()
        conn.close()

    def _set_case_invoice(self, cid, status, number='37555'):
        conn = P._conn()
        conn.execute('UPDATE pump_cases SET jobber=?, sei_invoice_number=? WHERE id=?',
                     (json.dumps({'invoice': {'id': 'I-' + number, 'number': number, 'status': status}}), number, cid))
        conn.commit()
        conn.close()

    def test_gulfshore_payable_only_once_the_invoice_is_sent(self):
        """Nov 2026: a Gulfshore bill on our draft invoice stays linked but isn't payable; once the invoice is sent
        (awaiting payment) it is - the 5-day wait as for every bill."""
        cid, _ = self._gs_case('Draftwait Lakes', 'GS-DW1')
        try:
            self._set_case_invoice(cid, 'draft')
            row = lambda: {b['case_id']: b for g in self.c.get('/pumps/api/bills_to_pay').get_json()['vendors']
                           for b in g['bills']}[cid]
            r = row()
            self.assertFalse(r['payable'], r)
            self.assertIn("payable once it's sent", r['why'])
            self._set_case_invoice(cid, 'awaiting_payment')
            r = row()
            self.assertTrue(r['payable'] and r['ready'], r)
        finally:
            self._gs_cleanup()

    def test_no_invoice_drafted_from_a_gulfshore_bill(self):
        """Nov 2026: Gulfshore is billed on the pump invoice - /docs/<id>/invoice on its bill is refused (409), with
        the pump invoice when there's one."""
        cid, did = self._gs_case('Nodraft Lakes', 'GS-ND1')
        try:
            r = self.c.post(f'/pumps/api/docs/{did}/invoice', json={'client_id': 'C-ND'})
            self.assertEqual(r.status_code, 409)
            self.assertIn('wait for the WetTech bill', r.get_json()['error'])
            self._set_case_invoice(cid, 'draft', '37556')
            r = self.c.post(f'/pumps/api/docs/{did}/invoice', json={'client_id': 'C-ND'})
            self.assertEqual(r.status_code, 409)
            self.assertEqual(r.get_json()['existing_invoice']['number'], '37556')
        finally:
            self._gs_cleanup()

    def test_wettech_maintenance_draft_picks_up_the_gulfshore_bill(self):
        """Nov 2026: the WetTech maintenance bill for the site and month is drafted - the open Gulfshore bill for that
        site/month goes on the same invoice and is linked to it; one invoice, not two."""
        gcid, gdid = self._gs_case('Onebill Lakes', 'GS-OB1', date='2026-10-22')
        _, odid = self._gs_case('Onebill Lakes', 'GS-OB2', date='2026-09-10')   # another month: not this one
        wcid, wdid = self._gs_case('Onebill Lakes', 'W-OB1', date='2026-10-15', vendor='Wettech',
                                   desc='Quarterly maintenance for OCTOBER 2026', total=400)
        calls = []
        saved = (P.invoice_suggestion, P.create_draft_invoice)
        P.invoice_suggestion = lambda doc, case, client_id=None: {
            'line_items': [{'name': 'Pump maintenance', 'description': 'Quarterly', 'quantity': 1, 'unit_price': 500}],
            'subject': 'Pump service - Onebill Lakes - October 2026', 'job': None, 'client_id': client_id}

        def fake_create(doc_id, client_id, lines, subject, job_id='', actor='', **k):
            calls.append((doc_id, lines))
            return {'invoice_id': 'I-OB', 'invoice_number': '37600', 'invoice_uri': '', 'invoice_status': 'draft'}
        P.create_draft_invoice = fake_create
        try:
            r = self.c.post(f'/pumps/api/docs/{wdid}/invoice', json={'client_id': 'C-OB'}).get_json()
            self.assertTrue(r['success'], r)
            self.assertEqual(len(calls), 1, 'one invoice')
            self.assertEqual(calls[0][0], wdid)
            self.assertEqual([li['name'] for li in calls[0][1]], ['Pump maintenance', 'Lake filter cleaning'])
            self.assertEqual(r['invoice']['gulfshore'], [gdid])
            g = self.case(gcid)
            self.assertEqual(g['jobber']['invoice']['number'], '37600')
            self.assertNotIn('invoice', self.case(P._conn().execute('SELECT case_id FROM pump_docs WHERE id=?',
                                                                    (odid,)).fetchone()[0])['jobber'])
            row = {b['case_id']: b for gg in self.c.get('/pumps/api/bills_to_pay').get_json()['vendors']
                   for b in gg['bills']}[gcid]
            self.assertFalse(row['payable'], 'on a draft: not payable yet')
        finally:
            P.invoice_suggestion, P.create_draft_invoice = saved
            self._gs_cleanup()

    def test_gulfshore_not_billed_out_by_an_invoice_without_the_lake_line(self):
        """Nov 2026: the month's pump invoice was sent without the lake filter cleaning - not linked and not "Christian
        can pay it": a "already invoiced - don't bill twice" to-do. With the line, it's linked."""
        cid, did = self._gs_case('Twicecheck Lakes', 'GS-TC1')
        saved = (P.jobber_status, P.invoice_client, P.client_records, P.invoices_named, P.month_billed, P.invoice_covers_lake)
        P.jobber_status = lambda: {'connected': True}
        P.invoice_client = lambda doc, case=None: 'C-TC'
        P.client_records = lambda cid_, kind: []
        P.invoices_named = lambda *a, **k: []
        P.month_billed = lambda client, y, m: {'job': {}, 'invoice': {'id': 'I-TC', 'number': '37610',
                                                                      'status': 'awaiting_payment', 'uri': ''}}
        covers = {'v': False}
        P.invoice_covers_lake = lambda iid: covers['v']
        try:
            r = P.check_diver_billed(cid)
            self.assertFalse(r['billed'])
            self.assertNotIn('invoice', self.case(cid)['jobber'])
            conn = P._conn()
            t = conn.execute('SELECT title FROM pump_todos WHERE key=?', (f'gulfshore-twice:{did}:37610',)).fetchone()
            conn.close()
            self.assertIn("don't bill twice", t['title'])
            covers['v'] = True
            self.assertTrue(P.check_diver_billed(cid)['billed'])
            self.assertEqual(self.case(cid)['jobber']['invoice']['number'], '37610')
        finally:
            P.jobber_status, P.invoice_client, P.client_records, P.invoices_named, P.month_billed, P.invoice_covers_lake = saved
            self._gs_cleanup()

    def test_billed_inside_ok_to_pay_once_the_larger_invoice_is_issued(self):
        """Wild Blue (Nov 2026): linked to the monthly invoice while it's a draft - not OK'd yet; once it's issued
        the next check OKs it to pay. The month's invoice is found on the account's own recurring job."""
        cid, _ = self._gs_case('Wild Blue', 'GS-WB9', date='2026-10-20')
        saved = (P.jobber_status, P.invoice_client, P.client_records, P.invoices_named, P.month_billed, P.job_invoices)
        P.jobber_status = lambda: {'connected': True}
        P.invoice_client = lambda doc, case=None: None
        P.client_records = lambda cid_, kind: []
        P.invoices_named = lambda *a, **k: []
        P.month_billed = lambda client, y, m: None
        conn = P._conn()
        if not conn.execute("SELECT 1 FROM pump_maint_accounts WHERE name='Wild Blue'").fetchone():
            conn.execute("INSERT INTO pump_maint_accounts (name) VALUES ('Wild Blue')")
        before = conn.execute("SELECT jobber_job_id FROM pump_maint_accounts WHERE name='Wild Blue'").fetchone()[0]
        conn.execute("UPDATE pump_maint_accounts SET jobber_job_id='J-WB' WHERE name='Wild Blue'")
        conn.commit()
        acct = next((a for a in P.accounts(conn) if a['name'] == 'Wild Blue'), {})
        conn.close()
        self.addCleanup(lambda: (lambda c: (c.execute("UPDATE pump_maint_accounts SET jobber_job_id=? WHERE name='Wild Blue'",
                                                      (before,)), c.commit(), c.close()))(P._conn()))
        job = (acct.get('pump') or {}).get('jobber_job_id')
        self.assertTrue(job, "Wild Blue's pump account has its recurring job")
        P.job_invoices = lambda jid: [{'id': 'I-WB9', 'number': '2542', 'status': 'draft', 'date': '2026-10-03',
                                       'uri': '', 'total': 3000}]
        try:
            P.check_diver_billed(cid)
            self.assertEqual(self.case(cid)['jobber']['invoice']['number'], '2542', 'found on the recurring job')
            self.assertFalse(P._state_get(f'pay_ok:{cid}'), 'draft: not OK to pay yet')
            self._set_case_invoice(cid, 'awaiting_payment', '2542')
            P.check_diver_billed(cid)
            self.assertTrue(P._state_get(f'pay_ok:{cid}'), 'issued: OK to pay')
        finally:
            P.jobber_status, P.invoice_client, P.client_records, P.invoices_named, P.month_billed, P.job_invoices = saved
            P._state_set(f'pay_ok:{cid}', None)
            self._gs_cleanup()

    SITEONE_TEXT = """SiteOne Landscape Supply, LLC
INVOICE
Invoice Number: 172852774-001
Invoice Date: 11/18/2026
Bill To:
Stahlman England Irrigation
Ship To:
Naples Memorial Gardens
PO Number: S-6270 Naples Memorial
Description
GT Service - pump station PM (tri-annual)
Subtotal: 675.00
Total: $675.00
Please remit payment to:
SiteOne Landscape Supply, LLC
PO Box 123
"""

    NAPLES_ELECTRIC_28724 = """Naples Electric Motor Works, Inc. Invoice
2088 J&C Blvd. Date Invoice #
Naples Fl. 34109 12/14/2026 28724
239-591-1313
Bill To
Stahlman/England Irrigation, Inc.
2063 Trade Center Way
Naples, FL 34109
P.O. No. Terms Due Date Project
Warm Springs Due upon Receipt 12/14/2026
Description Material Total Labor Total Amount
Naples Electric Motor Works installed (1) one 6" self cleaning lake 1,597.44T
intake screen at the Warm Springs irrigation pump station as per
approved proposal 232310.
Installation 750.00
Shipping 100.00
Sales Tax 6% 95.85
Phone # Total $2,543.29
(239) 591-1313
"""

    def test_naples_electric_bill_read_without_claude(self):
        """Dec 14 2026, Naples Electric #28724 (read without Claude): one amount per line, so no line items were read,
        the description was blank and a line of it became the client. Now: the work as the description (its lines
        together), Installation and Shipping as lines, Warm Springs (its P.O. box) as the site, the total."""
        x = P._regex_extract(self.NAPLES_ELECTRIC_28724, 'office@nemwinc.com', 'Invoice 28724', 'Inv_28724.pdf')
        self.assertEqual((x['vendor'], x['doc_number'], x['kind']), ('Naples Electric', '28724', 'bill'))
        self.assertEqual(x['description'], 'Naples Electric Motor Works installed (1) one 6" self cleaning lake intake '
                                           'screen at the Warm Springs irrigation pump station as per approved proposal 232310.')
        self.assertEqual([(li['description'][:12], li['amount'], li['taxable']) for li in x['line_items']],
                         [('Naples Elect', 1597.44, True), ('Installation', 750.0, False), ('Shipping', 100.0, False)])
        self.assertEqual((x['client_name'], x['po_number'], x['tax'], x['total']), ('Warm Springs', '', 95.85, 2543.29))

    def test_siteone_bill_read_without_claude(self):
        """Nov 2026, SiteOne #172852774-001 ($675) was filed with vendor "" and no total when Claude was down: the
        simple reader gets SiteOne, the total, its invoice #, the PO and the site; an unknown vendor comes from
        "Please remit payment to:" and "Amount Due:" is the total."""
        x = P._regex_extract(self.SITEONE_TEXT, 'billing@siteone.com', 'SiteOne Confirmation Invoice', 'inv.pdf')
        self.assertEqual(x['vendor'], 'SiteOne')
        self.assertEqual(x['total'], 675.0)
        self.assertEqual(x['doc_number'], '172852774-001')
        self.assertEqual(x['po_number'], 'S-6270')
        self.assertEqual(x['client_name'], 'Naples Memorial')
        self.assertEqual(x['doc_date'], '2026-11-18')
        y = P._regex_extract("INVOICE 5521\nPump repair\nAmount Due: $1,234.50\nPlease remit payment to:\nAcme Pump Co\n")
        self.assertEqual((y['vendor'], y['total']), ('Acme Pump Co', 1234.5))
        a = P.match_site_alias({'client_name': 'Naples Memorial', 'po_number': 'S-6270', 'site': 'Naples Memorial Gardens'})
        self.assertTrue(a and a['client_name'].startswith('Hodges Funeral Home'))
        self.assertEqual(a['job_label'], '#1865 Tri-Annual Pump 1125')

    def test_unread_amount_not_ready_and_edit_bill_fields(self):
        """Nov 2026: a bill read with no vendor and no amount shows as an unknown vendor with "Couldn't read the amount"
        - never "Wettech" - and isn't ready to pay even once invoiced. Edit (office or agent "bill_fields") sets the
        vendor, total and date, logged with Undo; nothing is marked paid."""
        conn = P._conn()
        cid = P.create_case(conn, {'title': 'Unread bill', 'client_name': 'Unread Gardens'}, 'test')
        conn.execute("INSERT INTO pump_docs (kind, status, vendor, doc_number, client_name, file_name, case_id, created_at, "
                     "email_date) VALUES ('bill', 'filed', '', '172852774-001', 'Unread Gardens', 'ur.pdf', ?, "
                     "'2026-10-01', '2026-10-01')", (cid,))
        did = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
        conn.execute("UPDATE pump_cases SET vendor='', sei_invoice_number='37144' WHERE id=?", (cid,))
        P._set_step(conn, cid, 'vendor_bill', at='2026-10-01', by='test')
        conn.commit()
        conn.close()
        try:
            row = next(x for x in self.c.get('/pumps/api/vendor_invoices').get_json()['invoices'] if x['id'] == did)
            self.assertEqual(row['vendor'], '')
            self.assertTrue(row['no_amount'])
            b = lambda: next(x for g in self.c.get('/pumps/api/bills_to_pay').get_json()['vendors'] for x in g['bills']
                             if x['case_id'] == cid)
            self.assertFalse(b()['payable'])
            self.assertIn("couldn't read the amount", b()['why'])
            r = self.c.post(f'/pumps/api/docs/{did}/bill_fields', json={'vendor': 'SiteOne Landscape Supply',
                                                                       'total': '675', 'bill_date': '2026-11-18'}).get_json()
            self.assertTrue(r['success'], r)
            self.assertEqual((r['doc']['vendor'], r['doc']['total'], r['doc']['doc_date']), ('SiteOne', 675.0, '2026-11-18'))
            self.assertTrue(b()['payable'])
            self.assertFalse(self.case(cid).get('vendor_paid_on'), 'never marked paid')
            conn = P._conn()
            try:
                act = P.agent_action(conn, {'type': 'bill_fields', 'doc_id': did, 'total': '680'})
            finally:
                conn.close()
            self.assertEqual(act['path'], f'/docs/{did}/bill_fields')
            self.assertFalse(P._AGENT_NEVER.search(act['path']))
            with self.assertRaises(ValueError):
                conn = P._conn()
                try:
                    P.agent_action(conn, {'type': 'bill_fields', 'doc_id': did})
                finally:
                    conn.close()
        finally:
            conn = P._conn()
            conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (cid,))
            conn.execute("UPDATE pump_docs SET status='dismissed' WHERE id=?", (did,))
            conn.commit()
            conn.close()

    def test_siteone_flat_contract_links_the_period_invoice(self):
        """Nov 2026, SiteOne's pump station PM at Hodges (tri-annual, job #1865 at $1,125): the bill is linked to that
        period's invoice on the job (#37144) - no draft of its own, no 30% markup; without one, a to-do to bill it."""
        conn = P._conn()
        cid = P.create_case(conn, {'title': 'Hodges PM', 'client_name': 'Naples Memorial', 'vendor': 'SiteOne',
                                   'category': 'maintenance'}, 'test')
        conn.execute("INSERT INTO pump_docs (kind, status, vendor, doc_number, doc_date, client_name, po_number, total, "
                     "file_name, case_id, created_at, description) VALUES ('bill', 'filed', 'SiteOne', '172852774-001', "
                     "'2026-11-18', 'Naples Memorial', 'S-6270', 675, 'so.pdf', ?, '2026-11-18', 'GT Service - pump station PM')",
                     (cid,))
        did = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
        conn.commit()
        conn.close()
        saved = (P.jobber_status, P.job_invoices, P.link_jobber_invoice, P.create_draft_invoice, P.AUTO_DRAFT_INVOICES)
        linked, drafted, invs = [], [], {'v': []}
        P.jobber_status = lambda: {'connected': True}
        P.job_invoices = lambda jid: invs['v'] if jid == 'Z2lkOi8vSm9iYmVyL0pvYi80MzQ4MTI4OA==' else []
        P.link_jobber_invoice = lambda c, n, a='x': linked.append((c, n))
        P.create_draft_invoice = lambda *a, **k: drafted.append(a)
        P.AUTO_DRAFT_INVOICES = True
        try:
            r = P.auto_draft_invoice(did)
            self.assertFalse(r['billed'])
            conn = P._conn()
            t = conn.execute('SELECT title, detail FROM pump_todos WHERE key=?', (f'flat-unbilled:{did}',)).fetchone()
            conn.close()
            self.assertIn('period not billed yet', t['title'])
            self.assertIn('#1865 Tri-Annual Pump 1125', t['detail'])
            invs['v'] = [{'id': 'I-OLD', 'number': '36000', 'status': 'paid', 'date': '2026-03-10'},
                         {'id': 'I-37144', 'number': '37144', 'status': 'awaiting_payment', 'date': '2026-11-05'}]
            r = P.check_all_flat_bills()
            self.assertEqual(linked, [(cid, '37144')])
            self.assertEqual(drafted, [], 'never a draft of its own')
            doc = P._doc_dict(P._conn().execute('SELECT * FROM pump_docs WHERE id=?', (did,)).fetchone())
            P.jobber_status = lambda: {'connected': False}
            sugg = P.invoice_suggestion(doc, {})
            self.assertEqual((sugg['markup_pct'], sugg['line_items'][0]['unit_price']), (0, 675))
        finally:
            P.jobber_status, P.job_invoices, P.link_jobber_invoice, P.create_draft_invoice, P.AUTO_DRAFT_INVOICES = saved
            conn = P._conn()
            conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (cid,))
            conn.execute("UPDATE pump_docs SET status='dismissed' WHERE id=?", (did,))
            conn.commit()
            conn.close()

    def test_tracking_scope_not_a_wettech_job(self):
        """Nov 24 2026 (6): our own crew's pump quote isn't tracked on its own; an account set "Not a Wettech job -
        don't track" isn't offered; a job can be taken off Pumps (soft) with its Jobber records not offered again."""
        conn = P._conn()
        try:
            ins = ("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, client_id, client_name, created_at, "
                   "updated_at, category, ignored, client_company, work_by) VALUES (?, 'quote', ?, ?, 'approved', 'C-NT', ?, ?, ?, "
                   "'pump', 0, 1, ?)")
            today = P._today().isoformat()
            conn.execute(ins, ('Q-OURS', '9500', 'Pump suction line repair', 'Ownwork Lakes', today, today, 'ours'))
            conn.execute(ins, ('Q-NT', '9501', 'Pump repair', 'Notrack Plaza', today, today, 'vendor'))
            conn.commit()
            P.auto_track_approved(conn)
            conn.commit()
            self.assertIsNone(conn.execute("SELECT case_id FROM pump_jobber_items WHERE jobber_id='Q-OURS'").fetchone()[0])
        finally:
            conn.close()
        self.c.post('/pumps/api/accounts/no_track', json={'name': 'Notrack Plaza', 'on': True})
        conn = P._conn()
        try:
            self.assertNotIn('Q-NT', [r['jobber_id'] for r in P.untracked_jobber_items(conn)])
        finally:
            conn.close()
        self.c.post('/pumps/api/accounts/no_track', json={'name': 'Notrack Plaza', 'on': False})
        # An account's page says it.
        self.c.post('/pumps/api/accounts/no_track', json={'name': 'Allura', 'on': True})
        self.assertTrue(self.c.get('/pumps/api/accounts/history?name=Allura').get_json()['no_track'])
        self.c.post('/pumps/api/accounts/no_track', json={'name': 'Allura', 'on': False})
        self.assertFalse(self.c.get('/pumps/api/accounts/history?name=Allura').get_json()['no_track'])
        j = self.c.post('/pumps/api/cases', json={'title': 'Irrigation thing', 'client_name': 'Ownwork Lakes'}).get_json()
        cid = j.get('case_id') or j['case']['id']
        conn = P._conn()
        conn.execute("UPDATE pump_jobber_items SET case_id=? WHERE jobber_id='Q-NT'", (cid,))
        conn.commit()
        conn.close()
        self.assertTrue(self.c.post(f'/pumps/api/cases/{cid}/untrack', json={'reason': 'irrigation'}).get_json()['success'])
        c = self.case(cid)
        self.assertEqual(c['status'], 'cancelled')
        self.assertTrue(any(e['action'] == 'not tracked' for e in c['events']))
        conn = P._conn()
        try:
            self.assertEqual(conn.execute("SELECT ignored FROM pump_jobber_items WHERE jobber_id='Q-NT'").fetchone()[0], 1)
            conn.execute("DELETE FROM pump_jobber_items WHERE jobber_id IN ('Q-OURS', 'Q-NT')")
            conn.commit()
        finally:
            conn.close()

    def test_schedule_todo_tomorrow(self):
        """Nov 30 2026, Huntington Lakes Pump 8: the Schedule to-do has a Tomorrow button - postponed, it's off the list
        (waiting) until the next working day."""
        conn = P._conn()
        cid = P.create_case(conn, {'title': 'Pump 8 is not working', 'client_name': 'Tomorrowtest Lakes'}, 'test')
        for k in ('assessment', 'vendor_quote', 'client_quote'):
            P._set_step(conn, cid, k, by='test', na=True)     # a service call: no parts to wait on
        P._set_step(conn, cid, 'client_approved', at='2026-11-20', by='test')
        P.log_vendor_follow(conn, cid, 'test', who='Tom', said='no date given', check_on=P._today().isoformat())
        conn.commit()
        conn.close()
        try:
            q = lambda: self.c.get('/pumps/api/summary').get_json()['queue']
            self.assertEqual(self.case(cid)['stage'], 'scheduled')
            self.assertIn(cid, [c['id'] for c in q()['needs_scheduling']])
            r = self.c.post(f'/pumps/api/cases/{cid}/follow_up_tomorrow').get_json()
            self.assertTrue(r['success'], r)
            self.assertNotIn(cid, [c['id'] for c in q()['needs_scheduling']])
            self.assertIn(cid, [c['id'] for c in q()['scheduling_asked']])
            self.assertIn('followUpTomorrow(${c.id})">⏭ Tomorrow</button>` + stepBtn(c, \'scheduled\')',
                          open(os.path.join(os.path.dirname(P.__file__), 'pumps_page.py')).read())
        finally:
            conn = P._conn()
            conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (cid,))
            conn.commit()
            conn.close()

    def test_send_invoice_closes_when_already_sent(self):
        """Nov 2026, Rosewood New 7.5 HP: on "Send invoice" though #37310 went out Nov 16 - it was sent before the item's
        last step, so no status change closed it. Closed by the sync, by the linked invoice or the # typed on the item;
        a draft stays."""
        conn = P._conn()
        ids = []
        for n, (num, link, st) in enumerate((('37310', True, 'awaiting_payment'), ('37311', False, 'awaiting_payment'),
                                             ('37312', True, 'draft'))):
            cid = P.create_case(conn, {'title': f'Sentcheck {n}', 'client_name': 'Sentcheck HOA'}, 'test')
            for k in P.STEP_KEYS:
                if k != 'closed':
                    P._set_step(conn, cid, k, at='2026-11-10', by='test')
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, status, client_name, total) "
                         "VALUES (?, 'invoice', ?, ?, 'Sentcheck HOA', 1563)", (f'I-SC{num}', num, st))
            if link:
                conn.execute('UPDATE pump_cases SET jobber=? WHERE id=?',
                             (json.dumps({'invoice': {'id': f'I-SC{num}', 'number': num, 'status': st}}), cid))
            conn.execute('UPDATE pump_cases SET sei_invoice_number=? WHERE id=?', (num, cid))
            ids.append(cid)
        conn.commit()
        try:
            self.assertEqual(P._stage(self.case(ids[0])['steps']), 'closed')
            P._follow_invoices(conn)
            conn.commit()
            self.assertTrue(self.case(ids[0])['steps']['closed'].get('at'), 'linked, sent: closed')
            self.assertTrue(self.case(ids[1])['steps']['closed'].get('at'), 'typed #, sent: closed')
            self.assertEqual(self.case(ids[1])['jobber']['invoice']['number'], '37311')
            self.assertFalse(self.case(ids[2])['steps'].get('closed', {}).get('at'), 'a draft still needs sending')
        finally:
            conn.execute(f"UPDATE pump_cases SET status='cancelled' WHERE id IN ({','.join('?' * len(ids))})", ids)
            conn.execute("DELETE FROM pump_jobber_items WHERE jobber_id LIKE 'I-SC%'")
            conn.commit()
            conn.close()

    def test_agent_attach_doc_request_format_link_and_new_item(self):
        """Nov 2026, Pump Manager: attach_doc files a report/bill on an item like an upload (a maintenance report ticks
        Report logged; jobber_note puts a bill on the Jobber job, never a report that isn't ours); GET /actions says
        the request format and {"action", "params"} is accepted; linking a quote that's already on the item is a
        success with no history; new_item sets the Jobber client and the property the site names, and a Wettech
        site job expects its report."""
        import base64 as _b64
        saved = (P.PUMP_MANAGER_WEBHOOK_KEY, P.note_vendor_file, P.jobber_status, P.search_clients, P.client_jobs)
        P.PUMP_MANAGER_WEBHOOK_KEY = 'pm-key'
        H = {'Authorization': 'Bearer pm-key'}
        act = lambda body: self.c.post('/pumps/api/agent/actions', json=body, headers=H).get_json()
        noted = []
        P.note_vendor_file = lambda doc, target, tid, text, version='original', file_name=None, content_type=None: \
            noted.append((target, tid, version, doc['kind'])) or {'note_id': 'N1', 'attached': True}
        conn = P._conn()
        cid = P.create_case(conn, {'title': 'Attach Lakes maintenance', 'client_name': 'Attach Lakes', 'category': 'maintenance',
                                   'vendor': 'Wettech', 'jobber': {'job': {'id': 'J-AT', 'number': '1999'},
                                                                   'quote': {'id': 'Q-AT', 'number': '9203'}}}, 'test')
        conn.commit()
        conn.close()
        try:
            fmt = self.c.get('/pumps/api/agent/actions', headers=H).get_json()
            self.assertIn('"type": "<action>"', fmt['request_format']['body'])
            self.assertIn('attach_doc', fmt['actions'])
            self.extracts['r-att1.pdf'] = {**extraction('report', 'R1', client='Attach Lakes'), 'category': 'maintenance'}
            r = act({'action': 'attach_doc', 'params': {'case_id': cid, 'filename': 'r-att1.pdf', 'kind': 'report',
                                                        'content_base64': _b64.b64encode(b'%PDF-1.4 r-att1').decode(),
                                                        'jobber_note': True}})
            self.assertTrue(r['success'], r)
            self.assertTrue(r['doc_id'] and r['undo_id'])
            self.assertTrue(r.get('report_logged'))
            self.assertIn('not added', r['jobber_note'])
            self.assertTrue(self.case(cid)['steps']['report_logged'].get('at'))
            self.extracts['b-att1.pdf'] = extraction('bill', 'B-AT1', client='Attach Lakes')
            r = act({'type': 'attach_doc', 'case_id': cid, 'filename': 'b-att1.pdf', 'kind': 'bill', 'jobber_note': 'true',
                     'content_base64': _b64.b64encode(b'%PDF-1.4 b-att1').decode()})
            self.assertTrue(r['success'], r)
            self.assertEqual(noted, [('job', 'J-AT', 'original', 'bill')])
            self.assertFalse(act({'type': 'attach_doc', 'case_id': cid, 'filename': 'x.exe', 'kind': 'bill',
                                  'content_base64': 'AAAA'})['success'])
            # already linked: success, no new history
            n = len(self.case(cid)['events'])
            r = act({'type': 'link_quote', 'case_id': cid, 'number': '9203'})
            self.assertTrue(r['success'] and r['already'], r)
            r = act({'type': 'link', 'case_id': cid, 'kind': 'quote', 'number': '#9203'})
            self.assertTrue(r['success'] and r['already'], r)
            self.assertEqual(len(self.case(cid)['events']), n)
            # new_item: the client and the property the site names
            P.jobber_status = lambda: {'connected': True}
            P.search_clients = lambda name, limit=8: [{'id': 'C-NI', 'name': 'Newitem Lakes HOA', 'score': 0.95}]
            P.client_jobs = lambda client_id: {'properties': [{'id': 'P-1', 'label': '100 Main St, Naples - North Pump Station'},
                                                              {'id': 'P-2', 'label': '200 Lake Dr, Naples - Clubhouse'}],
                                               'jobs': []}
            r = act({'type': 'new_item', 'title': 'Pump won\'t start', 'client_name': 'Newitem Lakes HOA',
                     'site': 'Clubhouse', 'vendor': 'WetTech'})
            self.assertTrue(r['success'], r)
            c = self.case(r['case_id'])
            self.assertEqual((c['jobber_client_id'], c['jobber_property_id']), ('C-NI', 'P-2'))
            self.assertEqual(c['jobber']['property']['label'], '200 Lake Dr, Naples - Clubhouse')
            self.assertEqual(c['vendor'], 'Wettech')
            self.assertFalse(c['steps'].get('report_logged', {}).get('na'), 'a Wettech site job expects its report')
            conn = P._conn()
            conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (r['case_id'],))
            conn.commit()
            conn.close()
        finally:
            P.PUMP_MANAGER_WEBHOOK_KEY, P.note_vendor_file, P.jobber_status, P.search_clients, P.client_jobs = saved
            conn = P._conn()
            conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (cid,))
            conn.execute("UPDATE pump_docs SET status='dismissed' WHERE case_id=?", (cid,))
            conn.commit()
            conn.close()

    def test_agent_api_runs_billing_and_upkeep(self):
        """Nov 24 2026 (7): the agent API answers PUMP_MANAGER_WEBHOOK_KEY however it's sent (and the reply token);
        Pump Manager marks visits done, sets our invoice # and told, records SCADA renewals, OKs bills to pay, ticks and
        adds to-dos and takes a job off tracking - each in the history as Pump Manager, with an undo. Never: delete,
        mark paid, email."""
        saved = (P.PUMP_MANAGER_WEBHOOK_KEY, P.PUMP_APP_REPLY_TOKEN)
        P.PUMP_MANAGER_WEBHOOK_KEY, P.PUMP_APP_REPLY_TOKEN = 'pm-key', 'reply-token'
        try:
            for h in ({'Authorization': 'Bearer pm-key'}, {'Authorization': 'pm-key '}, {'X-Api-Key': 'pm-key'},
                      {'Authorization': 'Bearer reply-token'}):
                self.assertEqual(self.c.get('/pumps/api/agent/maintenance', headers=h).status_code, 200, h)
            self.assertEqual(self.c.get('/pumps/api/agent/bills', headers={'Authorization': 'Bearer nope'}).status_code, 401)
            H = {'Authorization': 'Bearer pm-key'}
            idx = self.c.get('/pumps/api/agent', headers=H).get_json()
            self.assertIn('visit_done', idx['actions'])
            self.assertEqual(self.c.get('/pumps/api/agent/scada', headers=H).status_code, 200)
            act = lambda body: self.c.post('/pumps/api/agent/actions', json=body, headers=H).get_json()
            acct = next(r['account'] for r in self.c.get('/pumps/api/agent/maintenance?month=2026-10', headers=H).get_json()['rows']
                        if r['vendor'] == 'Wettech')
            for body in ({'type': 'visit_done', 'account': acct, 'month': '2026-10'},
                         {'type': 'our_invoice', 'account': acct, 'month': '2026-10', 'number': '37999'},
                         {'type': 'told', 'account': acct, 'month': '2026-10', 'vendor': 'Wettech'},
                         {'type': 'create_todo', 'title': 'Agent test to-do'}):
                r = act(body)
                self.assertTrue(r['success'], (body, r))
                self.assertTrue(r['undo_id'], body)
            row = {(x['account'], x['vendor']): x for x in
                   self.c.get('/pumps/api/agent/maintenance?month=2026-10', headers=H).get_json()['rows']}[(acct, 'Wettech')]
            self.assertEqual(row['our_invoice']['number'], '37999')
            conn = P._conn()
            tid = conn.execute("SELECT id FROM pump_todos WHERE title='Agent test to-do'").fetchone()[0]
            sid = conn.execute("INSERT INTO pump_scada_accounts (client, renewal_date, years, jobber_names, updated_at) VALUES "
                               "('Agent Scada Site', '2026-12-01', '{}', 'Agent Scada Site', '2026-01-01')").lastrowid
            conn.commit()
            conn.close()
            self.assertTrue(act({'type': 'dismiss_todo', 'todo_id': tid})['success'])
            r = act({'type': 'scada_renewal', 'scada_id': sid, 'year': '2026', 'quote': '9400', 'invoice': '38100'})
            self.assertTrue(r['success'], r)
            j = self.c.post('/pumps/api/cases', json={'title': 'Agent pay test', 'client_name': 'Agent Lakes'}).get_json()
            cid = j.get('case_id') or j['case']['id']
            r = act({'type': 'ok_to_pay', 'case_id': cid})
            self.assertTrue(r['success'], r)
            self.assertTrue(P._state_get(f'pay_ok:{cid}'))
            self.assertTrue(any(e['actor'] == 'Pump Manager' for e in self.case(cid)['events']))
            r = act({'type': 'untrack', 'case_id': cid, 'reason': 'test'})
            self.assertTrue(r['success'], r)
            self.assertEqual(self.case(cid)['status'], 'cancelled', 'soft: cancelled, kept')
            for bad in ({'type': 'delete', 'case_id': cid}, {'type': 'mark_paid', 'case_id': cid}, {'type': 'send_email'}):
                self.assertFalse(act(bad)['success'], bad)
            conn = P._conn()
            conn.execute('DELETE FROM pump_scada_accounts WHERE id=?', (sid,))
            conn.execute('DELETE FROM pump_maint_invoices')
            conn.execute('DELETE FROM pump_maint_done')
            conn.execute("DELETE FROM pump_maint_notices WHERE month='2026-10' AND account=?", (acct,))
            conn.commit()
            conn.close()
        finally:
            P.PUMP_MANAGER_WEBHOOK_KEY, P.PUMP_APP_REPLY_TOKEN = saved

    def test_scada_scan_counts_every_outcome_and_never_stops_the_sync(self):
        """Nov 24 2026: after #774 record_scada_invoice() also returns 'status' / 'moved', and the scan's
        done[what] += 1 raised KeyError 'status' - every Jobber sync failed. An invoice already on the tab with an empty
        year_status is counted as 'status' (its status saved); one bad record is logged and skipped."""
        conn = P._conn()
        try:
            sid = conn.execute("INSERT INTO pump_scada_accounts (client, renewal_date, years, jobber_names, updated_at, "
                               "year_status) VALUES ('Scanstatus Lakes', '2026-03-01', ?, 'Scanstatus Lakes', '2026-01-01', '')",
                               (json.dumps({'2026': '33555'}),)).lastrowid
            conn.commit()
            nodes = [{'invoiceNumber': '33555', 'invoiceStatus': 'awaiting_payment', 'issuedDate': '2026-02-20',
                      'createdAt': '2026-02-20', 'client': {'name': 'Scanstatus Lakes'}, 'amounts': {'total': 600},
                      'lineItems': {'nodes': [{'name': 'SCADA', 'description': 'Annual SCADA subscription renewal'}]}},
                     {'invoiceNumber': '99999', 'invoiceStatus': 'awaiting_payment', 'issuedDate': '2026-02-20',
                      'client': {'name': 'Broken'}, 'lineItems': {'nodes': [{'name': 'SCADA', 'description': 'SCADA renewal'}]}}]
            saved = (P.jobber_gql, P.record_scada_invoice)
            real = P.record_scada_invoice
            P.jobber_gql = lambda q, v=None: {'invoices': {'nodes': nodes, 'pageInfo': {'hasNextPage': False}}}

            def rec(c, inv):
                if inv['invoiceNumber'] == '99999':
                    raise RuntimeError('a broken record')
                return real(c, inv)
            P.record_scada_invoice = rec
            try:
                done = P.scan_scada_invoices(conn)
            finally:
                P.jobber_gql, P.record_scada_invoice = saved
            conn.commit()
            self.assertEqual(done['status'], 1)
            self.assertEqual(done['errors'], 1)
            self.assertEqual(json.loads(conn.execute('SELECT year_status FROM pump_scada_accounts WHERE id=?', (sid,)).fetchone()[0]),
                             {'2026': 'awaiting_payment'})
            self.assertTrue(any('#99999' in e['message'] or '#99999' in e['record'] for e in P._state_get('jobber_sync_log') or []))
        finally:
            conn.execute("DELETE FROM pump_scada_accounts WHERE client='Scanstatus Lakes'")
            conn.commit()
            conn.close()
            P._state_set('jobber_sync_log', [])

    def test_failed_syncs_counted_in_a_row_for_the_banner(self):
        """Nov 24 2026: the page said "Everything is working" while every sync failed. Failed syncs in a row are
        counted (the Jobber row shows it; the banner warns from 2), and a good sync resets it."""
        saved = (P._sync_jobber, P._state_get('jobber_sync'))
        try:
            P._state_set('jobber_sync', {'state': 'failed', 'errors': ['x'], 'fail_streak': 1})

            def boom(full=False, actor='system'):
                P._state_set('jobber_sync', {**(P._state_get('jobber_sync') or {}), 'state': 'running'})
                raise KeyError('status')
            P._sync_jobber = boom
            with self.assertRaises(KeyError):
                P.sync_jobber()
            st = P._state_get('jobber_sync')
            self.assertEqual((st['state'], st['fail_streak']), ('failed', 2))
            page = self.c.get('/pumps').get_data(as_text=True)
            self.assertIn('syncHealth', page)
            self.assertIn('Last sync failed', page)
        finally:
            P._sync_jobber = saved[0]
            P._state_set('jobber_sync', saved[1] or {})

    def test_missed_approvals_get_their_todo_once(self):
        """Nov 24 2026: quotes the sync marked approved while every sync failed never got on_quote_approved(). Their
        "Sign the approved quote" to-do is added once - nothing sent, Jobber not changed."""
        conn = P._conn()
        try:
            P._state_set('approvals_caught_up_nov24', None)
            cid = P.create_case(conn, {'title': 'Pump repair', 'client_name': 'Missed Approval Lakes', 'vendor': 'Wettech'}, 'test')
            P._set_step(conn, cid, 'client_approved', at='2026-11-24', by='jobber sync')
            conn.execute("UPDATE pump_cases SET updated_at='2026-11-24 15:00:00' WHERE id=?", (cid,))
            conn.commit()
        finally:
            conn.close()
        sent = []
        saved = P.graph_send
        P.graph_send = lambda *a, **k: sent.append(a)
        try:
            self.assertIn(cid, P.catch_up_missed_approvals())
            self.assertEqual(P.catch_up_missed_approvals(), [], 'once only')
        finally:
            P.graph_send = saved
        self.assertEqual(sent, [], 'nothing is sent')
        conn = P._conn()
        try:
            self.assertTrue(conn.execute('SELECT 1 FROM pump_todos WHERE key=? AND done_at IS NULL', (f'sign-quote:{cid}',)).fetchone())
            conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (cid,))
            conn.commit()
        finally:
            conn.close()

    def test_po_claude_failure_on_the_banner(self):
        """Nov 24 2026: the PO@ vendor-invoice checker's Claude failures ("credit balance is too low") fell back to
        regex silently - now on the Pumps page until Claude works again."""
        A.note_po_claude_problem('Your credit balance is too low to access the Anthropic API', 'reading vendor invoices')
        page = self.c.get('/pumps').get_data(as_text=True)
        self.assertIn('PO@ vendor-invoice checker', page)
        self.assertIn('credit balance is too low', page)          # the raw error, in the tooltip
        self.assertIn('out of credits', page)
        self.assertIn('Check again', page)
        # Check again: still failing keeps it; working clears it.
        import anthropic as _an
        saved, key = _an.Anthropic, P.ANTHROPIC_API_KEY
        P.ANTHROPIC_API_KEY = 'k'

        class Fail:
            def __init__(self, **k):
                self.messages = self

            def create(self, **k):
                raise RuntimeError('Your credit balance is too low to access the Anthropic API')

        class Ok(Fail):
            def create(self, **k):
                return {}
        try:
            _an.Anthropic = Fail
            r = self.c.post('/pumps/api/po_claude/check', json={}).get_json()
            self.assertFalse(r['ok'])
            self.assertIn('out of credits', r['error'])
            _an.Anthropic = Ok
            self.assertTrue(self.c.post('/pumps/api/po_claude/check', json={}).get_json()['ok'])
            self.assertNotIn('PO@ vendor-invoice checker', self.c.get('/pumps').get_data(as_text=True))
        finally:
            _an.Anthropic, P.ANTHROPIC_API_KEY = saved, key
        A.note_po_claude_problem('')
        self.assertNotIn('PO@ vendor-invoice checker', self.c.get('/pumps').get_data(as_text=True))

    def test_close_job_answers_what_to_do_with_unfinished_visits(self):
        """Oct 29 2026 (Ana's Place #14622): Close job in Jobber failed - jobClose needs a choice for unfinished visits
        that nothing gave. It picks completing past visits / removing future ones; else it says what Jobber needs."""
        self.as_if_clicked()
        P._SCHEMA_CACHE = {}
        self.addCleanup(setattr, P, '_SCHEMA_CACHE', {})
        nn = lambda kind, name: {'kind': 'NON_NULL', 'ofType': {'kind': kind, 'name': name}}
        enum = ['COMPLETE_PAST_DESTROY_FUTURE', 'DESTROY_ALL', 'COMPLETE_ALL']
        sent, deleted = [], []

        def fake(q, v=None):
            P.check_mutation_allowed(q)
            if 'mutationType' in q:
                return {'__schema': {'mutationType': {'fields': [{'name': 'jobClose', 'type': {'kind': 'OBJECT', 'name': 'JobClosePayload'},
                        'args': [{'name': 'jobId', 'type': nn('SCALAR', 'EncodedId')}, {'name': 'input', 'type': nn('INPUT_OBJECT', 'JobCloseInput')}]},
                        {'name': 'billingReminderDelete', 'type': {'kind': 'OBJECT', 'name': 'ReminderPayload'},
                         'args': [{'name': 'id', 'type': nn('SCALAR', 'EncodedId')}]}]}}}
            if 'enumValues' in q:
                return {'__type': {'kind': 'ENUM', 'enumValues': [{'name': x} for x in enum]}}
            if '__type' in q:
                return {'__type': {'JobCloseInput': {'name': 'JobCloseInput', 'inputFields': [
                            {'name': 'modifyIncompleteVisitsBy', 'type': nn('ENUM', 'JobCloseModifyIncompleteVisitsByEnum')}]},
                        'JobClosePayload': {'name': 'JobClosePayload', 'fields': [{'name': 'job', 'type': {}}, {'name': 'userErrors', 'type': {}}]},
                        'JobCloseModifyIncompleteVisitsByEnum': {'name': 'JobCloseModifyIncompleteVisitsByEnum'},
                        'Job': {'name': 'Job', 'fields': [{'name': 'jobNumber', 'type': {}}, {'name': 'billingReminders', 'type': {}}]},
                        'ReminderPayload': {'name': 'ReminderPayload', 'fields': [{'name': 'userErrors', 'type': {}}]}}.get(v['n'], {})}
            if 'billingReminders' in q:
                return {'job': {'billingReminders': {'nodes': [{'id': 'R1'}]}}}
            if 'billingReminderDelete' in q:
                deleted.append(v)
                return {'billingReminderDelete': {'userErrors': []}}
            sent.append(v)
            return {'jobClose': {'job': {'id': 'JANA', 'jobNumber': 14622, 'jobStatus': 'archived'}, 'userErrors': []}}
        saved = P.jobber_gql
        P.jobber_gql = fake
        try:
            job = P.close_jobber_job('JANA', 'Simon')
            self.assertEqual(job['jobNumber'], 14622)
            self.assertEqual(sent[-1], {'jobId': 'JANA', 'input': {'modifyIncompleteVisitsBy': 'COMPLETE_PAST_DESTROY_FUTURE'}})
            # Its "completed but not invoiced" billing reminder is deleted too.
            self.assertEqual((job['reminders_cleared'], deleted), (1, [{'id': 'R1'}]))
            # A choice it can't answer: the message says what Jobber needs.
            enum[:] = ['SOMETHING_ELSE']
            P._SCHEMA_CACHE = {}
            with self.assertRaises(ValueError) as e:
                P.close_jobber_job('JANA', 'Simon')
            self.assertIn('modifyIncompleteVisitsBy', str(e.exception))
        finally:
            P.jobber_gql = saved

    def test_repair_bill_is_not_billed_by_the_months_maintenance_invoice(self):
        """Oct 29 2026: Banyan Bay's fiberglass tank (Wettech #29271, quoted repair work) was taken as billed by
        October's quarterly invoice #36873, so it never got a Draft invoice. Only maintenance bills ride the month's
        invoice; a repair linked that way is unlinked once."""
        self.extracts['b-bb-tank.pdf'] = extraction('bill', '29271', client='Banyan Repairtest', subtotal=1495)
        b = self.upload('b-bb-tank.pdf')
        conn = P._conn()
        try:
            conn.execute("UPDATE pump_docs SET description='Furnish and install new fiberglass 20 gallon bladder tank' "
                         "WHERE case_id=?", (b['case_id'],))
            conn.execute("UPDATE pump_cases SET vendor_quote_number='Q-9194', jobber=?, sei_invoice_number='36873' WHERE id=?",
                         (json.dumps({'invoice': {'id': 'I36873', 'number': '36873', 'status': 'paid'}}), b['case_id']))
            P.add_todo(conn, f"month-billed:{b['case_id']}:36873", 'Banyan Repairtest: billed', '', {'case_id': b['case_id']})
            P._state_set('undo_repair_month_links', None, conn=conn)
            conn.commit()
            saved = P.month_billed
            P.month_billed = lambda name, y, m: {'job': {'number': '11210', 'title': 'Quarterly 780'},
                                                 'invoice': {'number': '36873', 'status': 'paid'}}
            try:
                self.assertEqual(P.undo_repair_month_links(conn), [b['case_id']])
                c = conn.execute('SELECT jobber, sei_invoice_number FROM pump_cases WHERE id=?', (b['case_id'],)).fetchone()
                self.assertFalse(json.loads(c['jobber']).get('invoice'))
                self.assertFalse(c['sei_invoice_number'])
                row = [x for g in P.bills_to_pay(conn) for x in g['bills'] if x['case_id'] == b['case_id']][0]
                self.assertEqual(row['month_invoice'], '', 'a repair is never billed by the month')
                self.assertFalse(row['payable'])
            finally:
                P.month_billed = saved
        finally:
            conn.close()

    def test_invoice_drafted_means_the_bill_was_checked(self):
        """Oct 29 2026 (Banyan Bay #14650): its invoice was made but it sat on "Check the bill against the quote".
        Drafting our invoice ticks Bill checked (and the steps before) as implied, so the job moves on."""
        conn = P._conn()
        try:
            cid = P.create_case(conn, {'title': 'Fiberglass tank', 'client_name': 'Implied Lakes', 'vendor': 'Wettech'}, 'test')
            P._set_step(conn, cid, 'vendor_bill', at='2026-10-28', by='test')
            P._set_step(conn, cid, 'invoice_drafted', at='2026-10-29', by='test')
            steps = json.loads(conn.execute('SELECT steps FROM pump_cases WHERE id=?', (cid,)).fetchone()[0])
            self.assertEqual(steps['bill_checked']['at'], '2026-10-29')
            self.assertNotEqual(conn.execute('SELECT stage FROM pump_cases WHERE id=?', (cid,)).fetchone()[0], 'bill_checked')
            conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (cid,))
            conn.commit()
        finally:
            conn.close()

    def test_sent_invoice_seen_within_minutes_brings_close_job(self):
        """Oct 29 2026 (Banyan Bay #37117): an invoice we drafted was sent from Jobber, and no Close job option came
        until the full sync. The few-minute check reads our draft invoices; once sent, the close-out to-do comes."""
        conn = P._conn()
        try:
            cid = P.create_case(conn, {'title': 'DC bus', 'client_name': 'Quickclose Bay'}, 'test')
            conn.execute('UPDATE pump_cases SET jobber=? WHERE id=?', (json.dumps(
                {'job': {'id': 'JQC', 'number': '14637'}, 'invoice': {'id': 'IQC', 'number': '37117', 'status': 'draft', 'total': 390}}), cid))
            conn.commit()
        finally:
            conn.close()
        def fake(q, v=None):
            if 'invoice(id' in q:
                return {'invoice': {'id': 'IQC', 'invoiceStatus': 'awaiting_payment', 'amounts': {'total': 390}}}
            if 'job(id' in q:
                return {'job': {'jobNumber': 14637, 'jobStatus': 'requires_invoicing' if v['id'] == 'JQC' else 'archived',
                                'jobType': 'one_off', 'jobberWebUri': 'u', 'total': 0}}
            return {}
        saved = (P.jobber_gql, P.jobber_status)
        P.jobber_gql, P.jobber_status = fake, (lambda: {'connected': True})
        try:
            self.assertIn(cid, P.check_sent_invoices())
        finally:
            P.jobber_gql, P.jobber_status = saved
        self.assertEqual(self.case(cid)['jobber']['invoice']['status'], 'awaiting_payment')
        keys = [t['key'] for t in self.c.get('/pumps/api/summary').get_json()['queue']['todos']]
        self.assertIn('close-job:JQC', keys)
        conn = P._conn()
        conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (cid,))
        conn.execute("DELETE FROM pump_jobber_items WHERE jobber_id='IQC'")
        conn.commit()
        conn.close()

    def test_service_call_moved_back_to_needing_a_quote(self):
        """Oct 30 2026: a service call where Wettech has to go back out - it needs a quote. Move to "Quote from
        Wettech" switches the quote steps back on; approval and scheduling wait for the new quote."""
        conn = P._conn()
        try:
            cid = P.create_case(conn, {'title': 'Pump not running', 'client_name': 'Requote Lakes', 'vendor': 'Wettech'}, 'test')
            P.service_call_steps(conn, cid, {'number': '14700', 'title': 'Service call', 'created_at': '2026-10-30'}, 'test')
            P._set_step(conn, cid, 'scheduled', at='2026-10-30', by='test')
            self.assertTrue(P.move_case_to(conn, cid, 'vendor_quote', 'Simon'))
            conn.commit()
        finally:
            conn.close()
        c = self.case(cid)
        self.assertEqual(c['stage'], 'vendor_quote')
        for k in ('vendor_quote', 'client_quote', 'client_approved', 'scheduled'):
            self.assertFalse((c['steps'].get(k) or {}).get('na') or (c['steps'].get(k) or {}).get('at'), k)
        self.assertFalse(c['chase']['parts_wait'])
        conn = P._conn()
        conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (cid,))
        conn.commit()
        conn.close()

    def test_service_call_14657_set_to_waiting_on_wettech_quote(self):
        """Nov 2026, Florida SouthWestern State College #14657: the service call is done and Wettech has to quote
        follow-up work. "Waiting on Wettech quote" switches the steps to Service call done -> Quote from Wettech ->
        ... -> Return visit scheduled, keeps what was ticked, and sets a follow-up date. Wettech's quote filed on the
        job then moves it to "Quote received - send to client"; the client's OK to wait on gets its own status."""
        conn = P._conn()
        try:
            cid = P.create_case(conn, {'title': 'Pump service call', 'client_name': 'Florida SouthWestern State College',
                                       'vendor': 'Wettech'}, 'test')
            P.service_call_steps(conn, cid, {'number': '14657', 'title': 'Pump service call', 'created_at': '2026-10-28'}, 'test')
            P._set_step(conn, cid, 'scheduled', at='2026-10-28', by='test')
            P._set_step(conn, cid, 'work_done', at='2026-10-30', by='test')
            conn.commit()
        finally:
            conn.close()
        r = self.c.post(f'/pumps/api/cases/{cid}/status', json={'kind': 'waiting_quote', 'text': 'Asked Tom for the quote',
                                                                 'on': '2026-11-05'})
        self.assertTrue(r.get_json()['success'], r.get_data(as_text=True))
        c = self.case(cid)
        self.assertEqual(c['stage'], 'vendor_quote')
        self.assertEqual(c['flow'], 'service_followup')
        self.assertEqual(c['job_status']['kind'], 'waiting_quote')
        self.assertEqual(c['chase']['check_on'], '2026-11-05')
        self.assertEqual(c['steps']['assessment']['at'], '2026-10-30', 'the visit made is "Service call done"')
        for k in ('vendor_quote', 'client_quote', 'client_approved', 'scheduled', 'work_done'):
            self.assertFalse((c['steps'].get(k) or {}).get('na') or (c['steps'].get(k) or {}).get('at'), k)
        labels = [s['label'] for s in c['step_list']]
        self.assertEqual(labels[0], 'Service call done')
        self.assertIn('Return visit scheduled with Wettech', labels)
        self.assertLess(labels.index('Quote from Wettech') if 'Quote from Wettech' in labels else 1,
                        labels.index('Return visit scheduled with Wettech'))
        # Wettech's quote filed on the job: "Quote received - send to client".
        self.extracts['q-fsw-14657.pdf'] = extraction('quote', 'Q-14657', client='Florida SouthWestern State College', subtotal=2400)
        self.upload('q-fsw-14657.pdf', case_id=cid)
        c = self.case(cid)
        self.assertEqual(c['job_status']['kind'], 'quote_received')
        self.assertEqual(c['stage'], 'client_quote')
        # Sent: waiting on the client to approve it.
        r = self.c.post(f'/pumps/api/cases/{cid}/status', json={'kind': 'waiting_approval'})
        c = self.case(cid)
        self.assertEqual((c['stage'], c['job_status']['kind']), ('client_approved', 'waiting_approval'))
        conn = P._conn()
        conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (cid,))
        conn.commit()
        conn.close()

    def test_rosewood_quote_auto_links_and_wrong_client_quote_comes_off(self):
        """Nov 2 2026, Rosewood: our draft #9244 (furnish and install new 7.5HP control box, $1,563) went to ROSEWOOD
        OF FALLING WATER - the wrong client. #9245, the same quote, went to Rosewood HOA c/o Guardian at 1655 Windy
        Pines Dr - the client and property of the open service call, Jobber job #14647. #9245 auto-links to that job;
        #9244 comes off the control box item, which moves to the right client. Then: an archived quote comes off with
        "pick replacement"; a quote matching several jobs is only suggested, linked with one click."""
        RH, RHP, FW, FWP = 'C-RHOA', 'P-1655WP', 'C-RFW', 'P-RFW'
        conn = P._conn()
        try:
            ins = ("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, job_type, client_id, client_name, "
                   "property_id, property_label, total, created_at, updated_at, web_uri, category, ignored, client_company, "
                   "work_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,'pump',0,1,'vendor')")
            conn.execute(ins, ('J-RW14647', 'job', '14647', 'Lake Level is low Rosewood HOA', 'archived', 'one_off', RH,
                               'Rosewood HOA c/o Guardian Management Property', RHP, '1655 Windy Pines Drive, Naples',
                               0, '2026-10-28T14:33:12Z', '2026-11-02T16:48:09Z', 'https://j/work_orders/161453862'))
            conn.execute(ins, ('Q-RW9244', 'quote', '9244', 'Proposal to furnish and install new 7', 'awaiting_response', '',
                               FW, 'ROSEWOOD OF FALLING WATER', FWP, 'Falling Waters', 1563, '2026-11-02T16:41:33Z',
                               '2026-11-02T16:43:54Z', 'https://j/quotes/68259549'))
            a = P.create_case(conn, {'title': 'Lake Level is low Rosewood HOA', 'client_name': 'Rosewood HOA',
                                     'vendor': 'Wettech', 'opened_on': '2026-10-28'}, 'test')
            P.service_call_steps(conn, a, {'number': '14647', 'title': 'Lake Level is low', 'created_at': '2026-10-28'}, 'test')
            P._link_item(conn, 'J-RW14647', a, 'test')
            P._set_step(conn, a, 'work_done', at='2026-10-28', by='test')
            b = P.create_case(conn, {'title': 'Furnish and install new 7.5HP control box', 'client_name': 'ROSEWOOD OF FALLING WATER',
                                     'vendor': 'Wettech', 'opened_on': '2026-11-02'}, 'test')
            conn.execute("UPDATE pump_cases SET jobber_client_id=?, jobber_property_id=? WHERE id=?", (FW, FWP, b))
            P._link_item(conn, 'Q-RW9244', b, 'test')
            conn.execute("INSERT INTO pump_docs (kind, status, vendor, client_name, doc_number, subtotal, total, file_name, "
                         "case_id, jobber, created_at) VALUES ('quote', 'filed', 'Wettech', 'Rosewood', 'WQ-77', 1202.79, "
                         "1202.79, 'Rosewood _ Falling Waters .docx', ?, ?, '2026-11-02 16:40:00')",
                         (b, json.dumps({'quote_id': 'Q-RW9244', 'quote_number': '9244'})))
            wq = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
            P._set_step(conn, b, 'vendor_quote', at='2026-11-02', by='test')
            P._set_step(conn, b, 'client_quote', at='2026-11-02', by='test')
            # The sync brings in #9245.
            conn.execute(ins, ('Q-RW9245', 'quote', '9245', 'Proposal to furnish and install new 7.5HP control box',
                               'awaiting_response', '', RH, 'Rosewood HOA c/o Guardian Management Property', RHP,
                               '1655 Windy Pines Drive, Naples', 1563, '2026-11-02T16:49:06Z', '2026-11-02T16:49:43Z',
                               'https://j/quotes/68260321'))
            self.assertIn((a, '9245'), P.auto_link_quotes(conn))
            self.assertEqual(P.fix_wrong_client_quotes(conn), [(b, '9244', '9245')])
            conn.commit()
            # Run again: nothing more to do.
            self.assertEqual([x for x in P.auto_link_quotes(conn) + P.fix_wrong_client_quotes(conn) if x[0] in (a, b)], [])
            conn.commit()
        finally:
            conn.close()
        ca, cb = self.case(a), self.case(b)
        self.assertEqual(ca['jobber']['quote']['number'], '9245')
        self.assertEqual(ca['jobber']['job']['number'], '14647')
        self.assertTrue(ca['steps']['client_quote']['at'], 'sent to the client: "Quote sent to client" ticked')
        self.assertEqual(ca['flow'], 'service_followup', 'the service call now waits on the quote')
        self.assertEqual(ca['job_status']['kind'], 'waiting_approval')
        self.assertTrue(any('auto-linked: matched client + property (Rosewood HOA c/o Guardian Management Property + '
                            '1655 Windy Pines Drive, Naples)' in e['detail'] for e in ca['events']))
        # Wettech's quote went with #9245 to job #14647.
        self.assertEqual([d['id'] for d in ca['docs']], [wq])
        self.assertEqual(ca['docs'][0]['jobber']['quote_number'], '9245')
        self.assertEqual(ca['vendor_quote_number'], 'WQ-77')
        self.assertEqual(cb['docs'], [])
        self.assertNotIn('quote', cb['jobber'])
        self.assertEqual(cb['jobber']['quote_gone'], {'number': '9244', 'why': 'wrong client', 'at': P._today().isoformat(),
                                                      'replaced_by': '9245', 'on_case': a})
        self.assertIn('Rosewood HOA', cb['client_name'])
        self.assertEqual(cb['jobber']['client']['id'], RH)
        self.assertTrue(any('went to ROSEWOOD OF FALLING WATER - the wrong client' in e['detail'] for e in cb['events']))
        conn = P._conn()
        try:
            self.assertEqual(tuple(conn.execute("SELECT case_id, ignored, status FROM pump_jobber_items WHERE jobber_id='Q-RW9244'")
                                   .fetchone()), (None, 1, 'awaiting_response'), 'nothing changed in Jobber')
            self.assertTrue(conn.execute("SELECT 1 FROM pump_todos WHERE key='archive-quote:Q-RW9244' AND done_at IS NULL").fetchone())
            # #9245 archived in Jobber: off job A - "Quote archived - pick replacement".
            conn.execute("UPDATE pump_jobber_items SET status='archived' WHERE jobber_id='Q-RW9245'")
            P._follow_quotes(conn)
            conn.commit()
        finally:
            conn.close()
        ca = self.case(a)
        self.assertNotIn('quote', ca['jobber'])
        self.assertEqual(ca['jobber']['quote_gone']['why'], 'archived')
        self.assertTrue(any('was archived in Jobber' in e['detail'] for e in ca['events']))
        # A new quote at Rosewood HOA now matches both jobs: suggested on each, not linked.
        conn = P._conn()
        try:
            conn.execute(ins, ('Q-RW9250', 'quote', '9250', 'Proposal to furnish and install new 7.5HP control box (rev)',
                               'awaiting_response', '', RH, 'Rosewood HOA c/o Guardian Management Property', RHP,
                               '1655 Windy Pines Drive, Naples', 1600, '2026-11-03T10:00:00Z', '2026-11-03T10:00:00Z', ''))
            self.assertNotIn('9250', [n for _, n in P.auto_link_quotes(conn)])
            conn.commit()
        finally:
            conn.close()
        for me, other in ((a, b), (b, a)):
            sug = self.case(me)['quote_suggestions']
            self.assertEqual([(s['number'], s['others']) for s in sug], [('9250', [other])])
        r = self.c.post(f'/pumps/api/cases/{a}/link_quote_item', json={'jobber_id': 'Q-RW9250'})
        self.assertTrue(r.get_json()['success'], r.get_data(as_text=True))
        ca = self.case(a)
        self.assertEqual(ca['jobber']['quote']['number'], '9250')
        self.assertNotIn('quote_gone', ca['jobber'])
        self.assertEqual(self.case(b)['quote_suggestions'], [])
        conn = P._conn()
        conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id IN (?, ?)", (a, b))
        conn.execute("DELETE FROM pump_jobber_items WHERE jobber_id LIKE 'Q-RW%' OR jobber_id='J-RW14647'")
        conn.execute("UPDATE pump_docs SET status='dismissed' WHERE file_name='Rosewood _ Falling Waters .docx'")
        conn.commit()
        conn.close()

    def test_pump_manager_agent_api(self):
        """Nov 2026: Pump Manager acts directly with PUMP_MANAGER_WEBHOOK_KEY as a Bearer token. Every action is in
        the job's history as "Pump Manager" and can be undone; delete, paying bills and email are refused."""
        saved = P.PUMP_MANAGER_WEBHOOK_KEY
        P.PUMP_MANAGER_WEBHOOK_KEY = 'pm-key'
        H = {'Authorization': 'Bearer pm-key'}
        try:
            self.assertEqual(self.c.get('/pumps/api/agent/jobs').status_code, 401)
            self.assertEqual(self.c.get('/pumps/api/agent/jobs', headers={'Authorization': 'Bearer nope'}).status_code, 401)
            conn = P._conn()
            try:
                cid = P.create_case(conn, {'title': 'Agent test pump', 'client_name': 'Agentville HOA', 'vendor': 'Wettech'}, 'test')
                conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, client_id, client_name, "
                             "property_id, property_label, total, created_at, category, ignored) VALUES ('Q-AG1', 'quote', "
                             "'9901', 'Replace pump', 'awaiting_response', 'C-AG', 'Agentville HOA', 'P-AG', '1 Agent Way', "
                             "500, '2026-11-02T10:00:00Z', 'pump', 1)")
                conn.commit()
            finally:
                conn.close()
            jobs = self.c.get('/pumps/api/agent/jobs?status=open&q=Agentville', headers=H).get_json()['jobs']
            self.assertEqual([j['id'] for j in jobs], [cid])
            self.assertIn('vendor_quote', [s['key'] for s in jobs[0]['steps']])
            self.assertTrue(self.c.get(f'/pumps/api/agent/jobs/{cid}', headers=H).get_json()['job']['history'] is not None)
            for path in ('/bills', '/maintenance', '/todos', '/actions'):
                r = self.c.get('/pumps/api/agent' + path, headers=H)
                self.assertEqual(r.status_code, 200, path + r.get_data(as_text=True))
            act = lambda body: self.c.post('/pumps/api/agent/actions', json=body, headers=H)
            # A note, logged as Pump Manager and undoable.
            r = act({'type': 'add_note', 'case_id': cid, 'text': 'Called Wettech, quote Friday'})
            body = r.get_json()
            self.assertTrue(body['success'], body)
            self.assertTrue(body['undo_id'])
            case = self.case(cid)
            self.assertTrue(any(e['actor'] == 'Pump Manager' and e['action'] == 'Pump Manager action' and 'Called Wettech'
                                in e['detail'] for e in case['events']))
            # A step ticked, then undone.
            body = act({'type': 'set_step', 'case_id': cid, 'step': 'vendor_quote', 'value': '2026-11-02'}).get_json()
            self.assertTrue(body['success'], body)
            self.assertEqual(self.case(cid)['steps']['vendor_quote']['at'], '2026-11-02')
            u = self.c.post('/pumps/api/agent/undo', json={'undo_id': body['undo_id']}, headers=H).get_json()
            self.assertTrue(u['success'], u)
            self.assertFalse((self.case(cid)['steps'].get('vendor_quote') or {}).get('at'))
            # A status, and linking a synced quote by its Jobber #.
            self.assertTrue(act({'type': 'status', 'case_id': cid, 'kind': 'waiting_vendor', 'text': 'asked'}).get_json()['success'])
            body = act({'type': 'link_quote', 'case_id': cid, 'number': '9901'}).get_json()
            self.assertTrue(body['success'], body)
            self.assertEqual(self.case(cid)['jobber']['quote']['number'], '9901')
            # Never: unknown/forbidden actions, bad input.
            for bad in ({'type': 'delete', 'case_id': cid}, {'type': 'mark_paid', 'case_id': cid},
                        {'type': 'send_email', 'case_id': cid}, {'type': 'set_step', 'case_id': cid, 'step': 'vendor_paid'},
                        {'type': 'add_note', 'case_id': 999999, 'text': 'x'}):
                r = act(bad)
                self.assertEqual(r.status_code, 400, bad)
                self.assertFalse(r.get_json()['success'])
            # Someone else's click can't be undone through the agent API.
            self.c.patch(f'/pumps/api/cases/{cid}', json={'note': 'office note'})
            conn = P._conn()
            office = conn.execute("SELECT MAX(id) FROM pump_undo_actions WHERE actor != 'Pump Manager'").fetchone()[0]
            conn.close()
            self.assertTrue(office)
            self.assertEqual(self.c.post('/pumps/api/agent/undo', json={'undo_id': office}, headers=H).status_code, 404)
            self.assertEqual(self.case(cid)['status'], 'open')
        finally:
            P.PUMP_MANAGER_WEBHOOK_KEY = saved
        conn = P._conn()
        conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (cid,))
        conn.execute("DELETE FROM pump_jobber_items WHERE jobber_id='Q-AG1'")
        conn.commit()
        conn.close()

    def test_irrigation_quote_on_a_pump_account_is_not_pump_work(self):
        """Oct 30 2026: Huntington Lakes Master's approved "Controller Replacement - Rain Bird" (#9195) came up to act
        on because it's a pump account. A pump account's quote must itself read as pump work to be followed."""
        conn = P._conn()
        try:
            now = P._now_text()
            for jid, num, title in (('QRB', '9195', 'Controller Replacement - Rain Bird'),
                                    ('QBT', '9154', 'Proposal - Furnish and install new bladder tank')):
                conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, client_id, client_name, "
                             "created_at, updated_at, category, ignored) VALUES (?, 'quote', ?, ?, 'approved', 'CHL', "
                             "'Huntington Irrtest', ?, ?, '', 0)", (jid, num, title, now, now))
            conn.commit()
            saved = (P._tracked_account, P.jobber_status, P.on_account_sheets)
            P._tracked_account = lambda conn, it: True
            P.jobber_status = lambda: {'connected': False}
            P.on_account_sheets = lambda conn, r, names: True
            try:
                listed = [r['jobber_id'] for r in P.untracked_jobber_items(conn)]
                self.assertNotIn('QRB', listed)
                self.assertIn('QBT', listed)
                P.auto_track_approved(conn)
                got = dict(conn.execute("SELECT jobber_id, case_id FROM pump_jobber_items WHERE jobber_id IN ('QRB','QBT')").fetchall())
                self.assertIsNone(got['QRB'], 'irrigation work is not followed')
                self.assertTrue(got['QBT'], 'a bladder tank on the pump account is')
            finally:
                P._tracked_account, P.jobber_status, P.on_account_sheets = saved
            conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id IN (SELECT case_id FROM pump_jobber_items "
                         "WHERE jobber_id IN ('QRB','QBT'))")
            conn.execute("DELETE FROM pump_jobber_items WHERE jobber_id IN ('QRB','QBT')")
            conn.commit()
        finally:
            conn.close()

    def test_new_vendor_quote_on_a_job_past_quoting_gets_draft_quote(self):
        """Oct 30 2026 (Lee Memorial well 6, filed on the Hodges job): a new vendor quote on a job past "send our
        quote" - its own Jobber quote already made - still gets a Draft quote to-do."""
        self.extracts['q-hodges1.pdf'] = extraction('quote', 'Q-501', client='Hodges Quotetest', subtotal=900)
        a = self.upload('q-hodges1.pdf')
        cid = a['case_id']
        conn = P._conn()
        try:
            conn.execute("UPDATE pump_docs SET jobber=? WHERE id=?", (json.dumps({'quote_id': 'QH1', 'quote_number': '9300'}), a['doc_id']))
            conn.execute("UPDATE pump_cases SET jobber=? WHERE id=?", (json.dumps({'quote': {'id': 'QH1', 'number': '9300'}}), cid))
            P._set_step(conn, cid, 'client_approved', at='2026-10-29', by='test')
            conn.commit()
        finally:
            conn.close()
        ids = lambda: [d['id'] for d in self.c.get('/pumps/api/summary').get_json()['queue']['quotes_to_draft']]
        self.assertNotIn(a['doc_id'], ids())
        self.extracts['q-hodges2.pdf'] = extraction('quote', '', client='Hodges Quotetest', subtotal=6183.05)
        b = self.upload('q-hodges2.pdf', case_id=cid) if 'case_id' in self.upload.__code__.co_varnames else None
        if not b:
            conn = P._conn()
            try:
                conn.execute("INSERT INTO pump_docs (kind, status, case_id, client_name, total, doc_number, created_at) "
                             "VALUES ('quote', 'filed', ?, 'Lee Memorial well 6', 6183.05, '', ?)", (cid, P._now_text()))
                did = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
                conn.commit()
            finally:
                conn.close()
        else:
            did = b['doc_id']
        self.assertIn(did, ids())
        conn = P._conn()
        conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (cid,))
        conn.commit()
        conn.close()

    def test_delivery_over_three_days_goes_on_our_quote(self):
        """Oct 30 2026 (Lee Memorial well 6): "Delivery: 7-10 Days after receipt of order" wasn't on our quote - only
        weeks or months counted. Over 3 days counts; Net 10 days and "good for 30 days" are not delivery."""
        text = ('Price includes Sales tax\nTerms: Net 10 days\nDelivery: 7-10 Days after receipt of order\n'
                'Prices are good for 30 days.\n')
        self.assertEqual(P._delivery_in(text), 'It will take 7-10 days to deliver after approval.')
        self.assertEqual(P.parts_lead_in(text), '7-10 days')
        self.assertEqual(P._delivery_in('Delivery: 2-3 days'), '', 'a few days is not worth saying')
        self.assertEqual(P._delivery_in('Delivery: 2-3 weeks after receipt of order'), 'It will take 2-3 weeks to deliver after approval.')

    def test_every_accounts_maintenance_is_checked_done(self):
        """Nov 2026 (the office: "make sure that it all gets done"; then: it flagged sites that were serviced). A
        visit is made when its report is in OR a Wettech bill for the site is dated in the month, names matched
        loosely (Pebblebrooke, Honda of Ft Myers, Lely, Sunshine Lake Park - Port Charlotte). Lists are split into
        "No visit found" and "Visit billed, report missing"; only Wettech's sites; quarterly and monthly apart."""
        conn = P._conn()
        try:
            conn.execute("DELETE FROM pump_todos WHERE key LIKE 'maint-check:%'")
            october = [r for r in P.maint_schedule(conn, date(2026, 10, 1)) if r['vendor'] == 'Wettech']
            accounts = {r['account'] for r in october}
            self.assertFalse({'Warm Springs Comm. Assoc.', 'Hodges Funeral Home'} & accounts,
                             'Naples Electric and SiteOne do those - not Wettech visits')
            quarterly = sorted(r['account'] for r in october if r['frequency'] == 'quarterly')
            monthly = sorted(r['account'] for r in october if r['frequency'] == 'monthly')
            self.assertIn('Charlotte County - Sunshine Lake Park', monthly)
            self.assertIn('Quail Run', monthly)
            self.assertNotIn('Quail Run', quarterly)
            # October as it was: Wettech billed every site but FGCU PGA, Miromar Outlets and University Village CDD,
            # some under other names.
            variants = {'Pebblebrook HOA': 'Pebblebrooke', 'Honda Fort Myers': 'Honda of Ft Myers',
                        'Lely CDD - Lely Pump Station': 'Lely',
                        'Charlotte County - Sunshine Lake Park': 'Sunshine Lake Park - Port Charlotte'}
            unbilled = {'FGCU - PGA Program', 'Miromar Outlets', 'University Village CDD'}
            for a in sorted(accounts - unbilled):
                conn.execute("INSERT INTO pump_docs (kind, status, vendor, client_name, site, doc_date, file_name, created_at) "
                             "VALUES ('bill', 'filed', 'Wettech', ?, '', '2026-10-14', 'bill.pdf', '2026-10-15 09:00:00')",
                             (variants.get(a, a),))
            # Pebblebrook also has its report in.
            conn.execute("INSERT INTO pump_docs (kind, status, vendor, client_name, site, file_name, created_at) "
                         "VALUES ('report', 'filed', 'Wettech', 'Pebblebrooke', '', 'report.pdf', '2026-10-16 09:00:00')")
            conn.commit()
            P.check_maintenance_done(date(2026, 11, 2))
            q = conn.execute("SELECT title, detail FROM pump_todos WHERE key='maint-check:2026-10:Wettech:quarterly'").fetchone()
            missing = q['detail'].split('No invoice yet: ')[1].split('.')[0].split(', ')
            self.assertEqual(sorted(missing), sorted(unbilled & set(quarterly)))
            self.assertIn('pump invoices: 3 not in from Wettech', q['title'])
            self.assertIn("No invoice can mean the visit wasn't made or there was an issue", q['detail'])
            self.assertIn('Invoice in, report missing:', q['detail'])
            self.assertNotIn('Pebblebrook HOA', q['detail'].split('Invoice in, report missing:')[1], 'its report is in')
            self.assertIn('mailto:', json.loads(conn.execute("SELECT link FROM pump_todos WHERE "
                                                             "key='maint-check:2026-10:Wettech:quarterly'").fetchone()[0])['mailto'])
            mo = conn.execute("SELECT title, done_at FROM pump_todos WHERE key='maint-check:2026-10:Wettech:monthly'").fetchone()
            self.assertIn('report', mo['title'], 'the monthly sites were billed - only their reports are missing')
            # A site drops off when its bill comes in; with none left, only "report missing" stays.
            for a in unbilled:
                conn.execute("INSERT INTO pump_docs (kind, status, vendor, client_name, site, doc_date, file_name, created_at) "
                             "VALUES ('bill', 'filed', 'Wettech', ?, '', '2026-10-20', 'bill.pdf', '2026-10-21 09:00:00')", (a,))
            conn.commit()
            P.check_maintenance_done(date(2026, 11, 2))
            q = conn.execute("SELECT title, detail FROM pump_todos WHERE key='maint-check:2026-10:Wettech:quarterly'").fetchone()
            self.assertNotIn('No invoice yet', q['detail'])
            self.assertIn('reports missing', q['title'])
            # This month only from the 20th.
            self.assertIsNone(conn.execute("SELECT 1 FROM pump_todos WHERE key LIKE 'maint-check:2026-11:%'").fetchone())
            conn.execute("DELETE FROM pump_todos WHERE key LIKE 'maint-check:%'")
            conn.execute("DELETE FROM pump_docs WHERE file_name IN ('bill.pdf', 'report.pdf')")
            conn.commit()
        finally:
            conn.close()

    def test_quarterly_visit_done_this_quarter(self):
        """Nov 3 2026 (the office, on "October quarterly pump maintenance: 2 no visit found" - FGCU PGA and University
        Square CDD): "both of these are done for this quarter". A quarterly visit billed a month early or late counts,
        and a site can be marked done by hand - from the to-do or the Maintenance page - and taken back."""
        today = P._today
        P._today = lambda: date(2026, 11, 3)
        conn = P._conn()
        try:
            conn.execute("DELETE FROM pump_todos WHERE key LIKE 'maint-check:%'")
            october = [r for r in P.maint_schedule(conn, date(2026, 10, 1)) if r['vendor'] == 'Wettech']
            unbilled = {'FGCU - PGA Program', 'Miromar Outlets', 'University Village CDD'}
            for r in october:
                if r['account'] not in unbilled:
                    conn.execute("INSERT INTO pump_docs (kind, status, vendor, client_name, site, doc_date, file_name, "
                                 "created_at) VALUES ('bill', 'filed', 'Wettech', ?, '', '2026-10-14', 'qbill.pdf', "
                                 "'2026-10-15 09:00:00')", (r['account'],))
            # Miromar Outlets' quarterly visit was billed on Nov 2: still October's quarter.
            conn.execute("INSERT INTO pump_docs (kind, status, vendor, client_name, site, doc_date, file_name, created_at) "
                         "VALUES ('bill', 'filed', 'Wettech', 'Miromar Outlets', '', '2026-11-02', 'qbill.pdf', "
                         "'2026-11-02 09:00:00')")
            conn.commit()
            P.check_maintenance_done()
            t = conn.execute("SELECT title, detail, link FROM pump_todos WHERE key='maint-check:2026-10:Wettech:quarterly'").fetchone()
            missing = t['detail'].split('No invoice yet: ')[1].split('.')[0].split(', ')
            self.assertEqual(sorted(missing), ['FGCU - PGA Program', 'University Village CDD'])
            # Why each wasn't matched (Dec 2026): nothing came in, or one came in read as another name.
            self.assertIn('Why not matched: ', t['detail'])
            self.assertRegex(t['detail'], r'Why not matched: .*(no invoice email received from Wettech|no matching invoice)'
                                          r'.*University Village CDD|Why not matched: .*University Village CDD - no ')
            conn.execute("INSERT INTO pump_docs (kind, status, vendor, client_name, site, doc_number, doc_date, file_name, "
                         "created_at) VALUES ('bill', 'filed', 'Wettech', 'University Plaza Shops', '', 'W-7701', '2026-10-20', "
                         "'qbill.pdf', '2026-10-21 09:00:00')")
            conn.commit()
            row = next(r for r in P.maint_schedule(conn, date(2026, 10, 1))
                       if r['account'] == 'University Village CDD' and r['vendor'] == 'Wettech')
            self.assertFalse(row['billed'], 'read as another name: not matched')
            self.assertIn('Wettech invoice #W-7701 came in read as "University Plaza Shops"', row['billed_why']['why'])
            self.assertTrue(row['billed_why']['doc_id'])
            conn.execute("DELETE FROM pump_docs WHERE doc_number='W-7701'")
            conn.commit()
            self.assertIn('FGCU - PGA Program', json.loads(t['link'])['accounts'])
            # A monthly site isn't covered by next month's bill.
            self.assertFalse([r for r in P.maint_schedule(conn, date(2026, 10, 1))
                              if r['frequency'] == 'monthly' and r['billed'][:7] == '2026-11'])
        finally:
            conn.close()
        try:
            for a in ('FGCU - PGA Program', 'University Village CDD'):
                r = self.c.post('/pumps/api/maint/done', json={'month': '2026-10', 'vendor': 'Wettech', 'account': a})
                self.assertTrue(r.get_json()['success'], r.get_data(as_text=True))
            rows = {x['account']: x for x in r.get_json()['rows'] if x['vendor'] == 'Wettech'}
            self.assertTrue(rows['FGCU - PGA Program']['done'])
            conn = P._conn()
            t = conn.execute("SELECT title, detail FROM pump_todos WHERE key='maint-check:2026-10:Wettech:quarterly'").fetchone()
            conn.close()
            self.assertNotIn('No invoice yet', t['detail'])
            self.assertNotIn('FGCU', t['detail'])
            # Skipped this month (Quail Run, Nov 2026): off the list, but not a visit made.
            self.c.post('/pumps/api/maint/done', json={'month': '2026-10', 'vendor': 'Wettech',
                                                       'account': 'University Village CDD', 'done': False})
            r = self.c.post('/pumps/api/maint/done', json={'month': '2026-10', 'vendor': 'Wettech',
                                                           'account': 'University Village CDD', 'skipped': True}).get_json()
            uv = next(x for x in r['rows'] if x['vendor'] == 'Wettech' and x['account'] == 'University Village CDD')
            self.assertTrue(uv['skipped'])
            self.assertFalse(uv['visit_done'], 'skipped is not a visit made')
            self.assertEqual(uv['done']['note'], 'Skipped - no visit this month')
            conn = P._conn()
            t = conn.execute("SELECT detail FROM pump_todos WHERE key='maint-check:2026-10:Wettech:quarterly'").fetchone()
            conn.close()
            self.assertNotIn('University Village', t['detail'])
            self.assertNotIn('No invoice yet', t['detail'])
            # Taken back: on the list again.
            self.c.post('/pumps/api/maint/done', json={'month': '2026-10', 'vendor': 'Wettech',
                                                       'account': 'University Village CDD', 'done': False})
            conn = P._conn()
            t = conn.execute("SELECT detail FROM pump_todos WHERE key='maint-check:2026-10:Wettech:quarterly'").fetchone()
            self.assertIn('No invoice yet: University Village CDD.', t['detail'])
            conn.execute("DELETE FROM pump_todos WHERE key LIKE 'maint-check:%'")
            conn.execute("DELETE FROM pump_docs WHERE file_name='qbill.pdf'")
            conn.execute("DELETE FROM pump_maint_done")
            conn.commit()
            conn.close()
        finally:
            P._today = today

    def test_maintenance_check_is_about_invoices(self):
        """Nov 3 2026, the office: the reminder is "mainly to make sure I get the invoices sent to me" - "the
        maintenance is always getting done but if the invoice was never sent" the visit may not have been made or
        there was an issue. A report with no invoice stays on the list; the diver's to-do asks Jordan for his."""
        today = P._today
        P._today = lambda: date(2026, 11, 3)
        conn = P._conn()
        try:
            conn.execute("DELETE FROM pump_todos WHERE key LIKE 'maint-check:%'")
            rows = P.maint_schedule(conn, date(2026, 10, 1))
            wq = [r['account'] for r in rows if r['vendor'] == 'Wettech' and r['frequency'] == 'quarterly' and not r['billed']]
            site = 'Miromar Outlets'
            self.assertIn(site, wq)
            conn.execute("INSERT INTO pump_docs (kind, status, vendor, client_name, site, file_name, created_at) "
                         "VALUES ('report', 'filed', 'Wettech', ?, '', 'inv-report.pdf', '2026-10-16 09:00:00')", (site,))
            conn.commit()
            P.check_maintenance_done()
            t = conn.execute("SELECT title, detail FROM pump_todos WHERE key='maint-check:2026-10:Wettech:quarterly'").fetchone()
            self.assertIn(f'{site} (report in)', t['detail'], 'a report is not the invoice')
            d = conn.execute("SELECT title, detail, link FROM pump_todos WHERE key='maint-check:2026-10:Gulfshore:quarterly'").fetchone()
            self.assertRegex(d['title'], r'October quarterly diver invoices: \d+ not in from Jordan')
            link = json.loads(d['link'])
            self.assertEqual(link['ask'], 'Ask Jordan for the invoices')
            self.assertIn('October%202026%20maintenance%20invoices', link['mailto'])
            conn.execute("DELETE FROM pump_todos WHERE key LIKE 'maint-check:%'")
            conn.execute("DELETE FROM pump_docs WHERE file_name='inv-report.pdf'")
            conn.commit()
        finally:
            conn.close()
            P._today = today

    def test_university_square_is_university_village(self):
        """Nov 3 2026, the office: "University Square is supposed to be University Village". Its own name in every
        list; University Village Shops (a different account) never stands in for it."""
        conn = P._conn()
        try:
            for t, col in (('pump_maint_accounts', 'name'), ('pump_dive_sites', 'name')):
                names = [r[0] for r in conn.execute(f"SELECT {col} FROM {t} WHERE {col} LIKE 'University%'")]
                self.assertIn('University Village CDD', names, t)
                self.assertNotIn('University Square CDD', names, t)
            # Renamed once on deploy, wherever the old name was kept.
            conn.execute("UPDATE pump_maint_accounts SET name='University Square CDD' WHERE name='University Village CDD'")
            conn.execute("INSERT INTO pump_maint_notices (month, account, vendor, notified_at) VALUES "
                         "('2026-10', 'University Square CDD', 'Wettech', '2026-10-01')")
            conn.execute("DELETE FROM pump_state WHERE key='renames_nov26'")
            P._apply_renames_nov26(conn.cursor(), P._now_text())
            self.assertTrue(conn.execute("SELECT 1 FROM pump_maint_accounts WHERE name='University Village CDD'").fetchone())
            self.assertTrue(conn.execute("SELECT 1 FROM pump_maint_notices WHERE account='University Village CDD'").fetchone())
            conn.execute("DELETE FROM pump_maint_notices WHERE month='2026-10' AND account='University Village CDD'")
            conn.commit()
        finally:
            conn.close()
        self.assertFalse(P._same_account('University Village CDD', 'University Village Shops, LLC'))
        self.assertTrue(P._same_account('University Village CDD', 'UNIVERSITY VILLAGE CDD'))
        self.assertFalse(P.site_name_matches('University Village CDD', 'University Village Shops'))
        self.assertTrue(P.site_name_matches('University Village CDD', 'University Village'))

    def test_riviera_golf_estates_2_not_tracked(self):
        """Nov 3 2026, the office: "We are not tracking RIVIERA GOLF ESTATES #2 anymore" - a former account, off the
        diver list and maintenance check and not auto-tracked from Jobber."""
        conn = P._conn()
        try:
            rows = {r['name']: r['active'] for r in conn.execute(
                "SELECT name, active FROM pump_dive_sites WHERE name LIKE 'Riviera Golf Estates%'")}
            self.assertEqual(rows, {'Riviera Golf Estates 1': 0, 'Riviera Golf Estates 2': 0}, '#1 was already former')
            for m in (date(2026, 10, 1), date(2027, 4, 1)):
                self.assertNotIn('Riviera Golf Estates 2', [s['name'] for s in P.sites_for_month(conn, m)])
                self.assertNotIn('Riviera Golf Estates 2', [r['account'] for r in P.maint_schedule(conn, m)])
            self.assertTrue(P.sites_for_month(conn, date(2026, 10, 1)), 'other lakes still listed')
            self.assertNotIn('Riviera Golf Estates 2', P._account_names(conn))
        finally:
            conn.close()

    def test_site_names_match_close_variants(self):
        for a, b in (('Pebblebrooke', 'Pebblebrook HOA'), ('Honda of Ft Myers', 'Honda Fort Myers'),
                     ('Lely', 'Lely CDD - Lely Pump Station'),
                     ('Sunshine Lake Park - Port Charlotte', 'Charlotte County - Sunshine Lake Park')):
            self.assertTrue(P.site_name_matches(a, b), (a, b))
        for a, b in (('Miromar Outlets', 'University Village CDD'), ('University Village CDD', 'University Village Shops, LLC'), ('FGCU - PGA Program', 'FGCU Library'),
                     ('Huntington Lakes Phase 3', 'Huntington Lakes Phase 5')):
            self.assertFalse(P.site_name_matches(a, b), (a, b))

    def test_follow_up_postponed_to_tomorrow(self):
        """Oct 2026: a follow-up can be put off to the next working day - off the list until then."""
        j = self.c.post('/pumps/api/cases', json={'title': 'Fan', 'client_name': 'Snooze Lakes'}).get_json()
        cid = j.get('case_id') or j['case']['id']
        self.c.patch(f'/pumps/api/cases/{cid}', json={'steps': {'vendor_quote': '2026-09-01', 'client_quote': '2026-09-02',
                                                                'client_approved': '2026-09-03'}})
        self.c.post(f'/pumps/api/cases/{cid}/vendor_follow', json={'who': 'Tom', 'how': 'call', 'said': 'shipped',
                                                                    'expect_by': '2026-09-10'})
        ids = lambda: [c['id'] for c in self.c.get('/pumps/api/summary').get_json()['queue']['vendor_follow_ups']]
        self.assertIn(cid, ids())
        r = self.c.post(f'/pumps/api/cases/{cid}/follow_up_tomorrow').get_json()
        self.assertTrue(r['success'], r)
        self.assertNotIn(cid, ids())
        saved = P._today
        P._today = lambda: date.fromisoformat(r['check_on'])
        try:
            self.assertIn(cid, ids(), 'back the next working day')
        finally:
            P._today = saved

    def test_status_picked_as_the_wrong_kind(self):
        """Oct 2026: "Followed up on friday with the client left a message" was saved as "Parts ordered" (the picker
        started there). Relabelled as a Note, its words kept."""
        j = self.c.post('/pumps/api/cases', json={'title': 'Motor', 'client_name': 'Relabel Run'}).get_json()
        cid = j.get('case_id') or j['case']['id']
        self.c.post(f'/pumps/api/cases/{cid}/status', json={'kind': 'parts_ordered', 'text': 'Followed up with the client'})
        r = self.c.post(f'/pumps/api/cases/{cid}/status/kind', json={'kind': 'note'}).get_json()
        self.assertTrue(r['success'], r)
        st = self.case(cid)['job_status']
        self.assertEqual((st['kind'], st['label'], st['text']), ('note', 'Note', 'Followed up with the client'))

    def test_status_updates_on_an_approved_job(self):
        j = self.c.post('/pumps/api/cases', json={'title': 'Motor', 'client_name': 'Quail Run'}).get_json()
        cid = j.get('case_id') or j['case']['id']
        r = self.c.post(f'/pumps/api/cases/{cid}/status', json={'kind': 'parts_ordered', 'text': '2 weeks out',
                                                                 'on': '2026-10-27'}).get_json()
        self.assertTrue(r['success'], r)
        self.assertEqual((r['case']['job_status']['label'], r['case']['job_status']['on']), ('Parts ordered', '2026-10-27'))
        self.c.post(f'/pumps/api/cases/{cid}/status', json={'kind': 'client_notified', 'text': 'emailed Lauren'})
        r = self.c.post(f'/pumps/api/cases/{cid}/status', json={'kind': 'scheduled', 'on': '2026-10-29'}).get_json()
        c = r['case']
        self.assertEqual(c['scheduled_for'], '2026-10-29')
        self.assertTrue(c['steps']['scheduled']['at'])
        hist = [e['detail'] for e in c['events'] if e['action'] == 'status']
        self.assertEqual(hist, ['Scheduled · for 2026-10-29', 'Client notified · emailed Lauren',
                                'Parts ordered · 2 weeks out · parts due 2026-10-27'])
        self.assertEqual(self.c.post(f'/pumps/api/cases/{cid}/status', json={'kind': 'scheduled'}).status_code, 400)
        self.assertEqual(self.c.get('/pumps/api/undo').get_json()['actions'][0]['label'], f'Status update on job #{cid}')

    def test_sign_docx_types_the_name_and_date_under_thank_you(self):
        body = ('<w:p><w:r><w:t>Your Cost ---- $ 1158.99</w:t></w:r></w:p>'
                '<w:p><w:pPr><w:pStyle w:val="NoSpacing"/></w:pPr><w:r><w:t xml:space="preserve">      Thank You </w:t></w:r></w:p>'
                '<w:p><w:pPr><w:pStyle w:val="NoSpacing"/></w:pPr><w:r><w:rPr><w:bCs/></w:rPr><w:tab/></w:r>'
                '<w:r><w:drawing/></w:r></w:p>'
                '<w:p><w:r><w:t>H. H. (Tom) Morgan III</w:t></w:r></w:p>')
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            z.writestr('[Content_Types].xml', '<Types/>')
            z.writestr('word/document.xml', f'<w:document xmlns:w="w"><w:body>{body}</w:body></w:document>')
        out = P.sign_docx(buf.getvalue(), 'Simon Weardon 10/12/2026')
        xml = zipfile.ZipFile(io.BytesIO(out)).read('word/document.xml').decode()
        paras = re.findall(r'<w:p>.*?</w:p>', xml)
        self.assertIn('<w:rPr><w:bCs/></w:rPr><w:t xml:space="preserve">Simon Weardon 10/12/2026</w:t>', paras[2])
        self.assertLess(paras[2].index('Simon Weardon'), paras[2].index('<w:drawing/>'))
        self.assertIn('Thank You', paras[1])
        self.assertEqual(P.expected_date('Should be done by 10/20', date(2026, 10, 12)), '2026-10-20')
        self.assertEqual(P.expected_date('We will be out January 5th', date(2026, 12, 20)), '2027-01-05')
        self.assertEqual(P.expected_date('Will check and let you know', date(2026, 10, 12)), '')
        # This Jobber's note attachments take a url only (no fileName / contentType): send just that.
        saved = dict(P._SCHEMA_CACHE)
        try:
            P._SCHEMA_CACHE['type:NoteAttachmentAttributes'] = {'inputFields': [{'name': 'url'}]}
            self.assertEqual(P._note_attachment('https://x/f', 'a.pdf', 'application/pdf'), {'url': 'https://x/f'})
        finally:
            P._SCHEMA_CACHE.clear(); P._SCHEMA_CACHE.update(saved)

    def test_job_from_quote_and_service_visit_when_jobber_has_them(self):
        T = lambda name, kind='INPUT_OBJECT': {'kind': kind, 'name': name, 'ofType': None}
        NN = lambda t: {'kind': 'NON_NULL', 'name': None, 'ofType': t}

        class Fake(FakeJobber):
            def __call__(self, query, variables=None):
                if '__schema' in query:
                    return {'__schema': {'mutationType': {'fields': [
                        {'name': 'jobCreate', 'type': T('JobCreatePayload', 'OBJECT'),
                         'args': [{'name': 'input', 'type': NN(T('JobCreateAttributes'))}]},
                        {'name': 'visitCreate', 'type': T('VisitCreatePayload', 'OBJECT'),
                         'args': [{'name': 'jobId', 'type': NN(T('EncodedId', 'SCALAR'))},
                                  {'name': 'input', 'type': NN(T('VisitCreateAttributes'))}]}]}}}
                if '__type' in query:
                    n = variables['n']
                    return {'__type': {
                        'JobCreateAttributes': {'inputFields': [{'name': 'quoteId', 'type': NN(T('EncodedId', 'SCALAR'))},
                                                                {'name': 'title', 'type': T('String', 'SCALAR')}]},
                        'VisitCreateAttributes': {'inputFields': [{'name': 'title', 'type': NN(T('String', 'SCALAR'))},
                                                                  {'name': 'instructions', 'type': T('String', 'SCALAR')}]},
                        'JobCreatePayload': {'fields': [{'name': 'job'}, {'name': 'userErrors'}]},
                        'VisitCreatePayload': {'fields': [{'name': 'visit'}, {'name': 'userErrors'}]},
                        'EncodedId': {}}.get(n, {})}
                if 'jobCreate(' in query:
                    self.calls.append((query, variables))
                    return {'jobCreate': {'job': {'id': 'J9', 'jobNumber': 14500, 'jobberWebUri': 'https://secure.getjobber.com/work_orders/9'},
                                          'userErrors': []}}
                if 'visitCreate(' in query:
                    self.calls.append((query, variables))
                    return {'visitCreate': {'visit': {'id': 'V1'}, 'userErrors': []}}
                if 'client(id' in query:
                    return {'client': {'id': variables['id'], 'name': 'Banyan Bay', 'properties': self.properties,
                                       'jobs(first: 40)': {'nodes': [
                                           {'id': 'JM', 'jobNumber': 13196, 'title': 'Quarterly Pump Maintenance',
                                            'jobStatus': 'active', 'jobType': 'RECURRING', 'property': {'id': 'P1'}}]}}}
                return super().__call__(query, variables)
        P._SCHEMA_CACHE.clear()
        fake = Fake()
        P.jobber_gql = fake
        P.JOBBER_STATIC_TOKEN, saved = 'test-token', P.JOBBER_STATIC_TOKEN
        try:
            self.extracts['q-0910.pdf'] = extraction('quote', 'Q-910', po='PO910', client='Lakeside Pines', subtotal=500)
            q = self.upload('q-0910.pdf', data=self._pdf())
            self.draft(q['doc_id'])
            self.c.post(f"/pumps/api/cases/{q['case_id']}/approved", json={})
            self.assertEqual(self.case(q['case_id'])['jobber']['job']['number'], '14500')
            made = [v for qq, v in fake.calls if 'jobCreate(' in qq][0]
            self.assertEqual(made['input']['quoteId'], 'Q1')
            # A plain email about a pump at one of our accounts: an item and a visit on its maintenance job.
            fake.clients = [{'id': 'CB', 'name': 'Banyan Bay C/O SAK & Associated Mgmt, Inc', 'isLead': False,
                             'isArchived': False}]
            res = P.handle_service_call_email('m-1', 'manager@banyanbay.org', 'RE: Pump not running at Banyan Bay',
                                              'The pump by the clubhouse tripped again this morning.')
            self.assertEqual(res['account'], 'Banyan Bay')
            self.assertTrue(res['visit'])
            v = [v for qq, v in fake.calls if 'visitCreate(' in qq][0]
            self.assertEqual((v['jobId'], v['input']['title']), ('JM', 'Service call - Pump not running at Banyan Bay'))
            self.assertEqual(self.case(res['case_id'])['title'], 'Service call - Pump not running at Banyan Bay')
            self.assertIsNone(P.handle_service_call_email('m-1', 'manager@banyanbay.org', 'RE: Pump not running at Banyan Bay', ''))
        finally:
            P.JOBBER_STATIC_TOKEN = saved
            P._SCHEMA_CACHE.clear()

    def test_service_call_emails(self):
        # Not connected to Jobber: the visit becomes a to-do.
        res = P.handle_service_call_email('m-2', 'board@caymas.com', 'Caymas lake fountain is off', 'Please send someone.')
        self.assertEqual((res['account'], res['visit']), ('Caymas', False))
        todos = self.c.get('/pumps/api/summary').get_json()['queue']['todos']
        self.assertIn("Add a \"Service call - Caymas lake fountain is off\" visit to Caymas's maintenance job",
                      [t['title'] for t in todos])
        self.assertEqual(self.case(res['case_id'])['vendor'], 'Gulfshore')
        # Not ours to act on: a vendor, nothing about pumps, or no account named.
        self.assertIsNone(P.handle_service_call_email('m-3', 'tomm@wettec.biz', 'Pump at Caymas', ''))
        self.assertIsNone(P.handle_service_call_email('m-4', 'a@b.com', 'Caymas invoice question', 'When is it due?'))
        self.assertIsNone(P.handle_service_call_email('m-5', 'a@b.com', 'Pump order for the shop', 'PO 5512'))

    def test_scada_coming_due_is_quoted_at_their_price(self):
        """A SCADA renewal coming due: a to-do with Draft quote - never drafted by itself (the office, Oct 21 2026:
        two copies of #9203 were drafted for Stock Development). Clicked, it's drafted at their price, once."""
        today = P._today
        P._today = lambda: P.datetime(2026, 12, 20).date()
        fake = FakeJobber(clients=[{'id': 'CL', 'name': 'LELY CDD', 'isLead': False, 'isArchived': False}])
        P.jobber_gql = fake
        P.JOBBER_STATIC_TOKEN, saved = 'test-token', P.JOBBER_STATIC_TOKEN
        try:
            done = P.scada_due_actions()
            self.assertIn('LELY', done)
            self.assertFalse([1 for qq, _ in fake.calls if 'quoteCreate(' in qq], 'nothing drafted by itself')
            todos = self.c.get('/pumps/api/summary').get_json()['queue']['todos']
            t = next(t for t in todos if t['title'] == 'Quote the SCADA renewal - LELY')
            sid = t['link']['scada_id']
            self.assertTrue(t['link'].get('draft_scada'))
            r = self.c.post(f'/pumps/api/scada/{sid}/draft_quote').get_json()
            self.assertTrue(r['success'], r)
            q = [v for qq, v in fake.calls if 'quoteCreate(' in qq and v['attributes']['clientId'] == 'CL'][0]['attributes']
            line = q['lineItems'][0]
            self.assertEqual((line['name'], line['unitPrice'], line['taxable']), ('Service Proposal Amount', 600.0, False))
            self.assertIn('for 2027-2028', line['description'])
            n = len([1 for qq, _ in fake.calls if 'quoteCreate(' in qq])
            r2 = self.c.post(f'/pumps/api/scada/{sid}/draft_quote').get_json()
            self.assertTrue(r2['quote'].get('already'))
            P.scada_due_actions()
            self.assertEqual(len([1 for qq, _ in fake.calls if 'quoteCreate(' in qq]), n, 'once per renewal')
            todos = [t['title'] for t in self.c.get('/pumps/api/summary').get_json()['queue']['todos']]
            self.assertIn('Send the SCADA renewal quote #812 - LELY', todos)
            self.assertNotIn('Quote the SCADA renewal - LELY', todos)
            self.assertIn('SCADA renewal due - AUTUMN WOODS (complimentary)', todos)
            self.assertFalse(any('Quote the SCADA renewal - AUTUMN' in t for t in todos))
        finally:
            P.JOBBER_STATIC_TOKEN = saved
            P._today = today

    def test_scada_tab_shows_the_renewal_quote(self):
        """The SCADA tab (Oct 2026): each renewal's quote - number, status, link - and the sync keeps the status."""
        conn = P._conn()
        try:
            r = next(x for x in P.scada_rows(conn) if x['next_due_on'])
            q = {'year': r['next_due_on'][:4], 'id': 'QSC9', 'number': '9150', 'uri': 'https://x/q', 'status': 'draft'}
            conn.execute('UPDATE pump_scada_accounts SET quote=? WHERE id=?', (json.dumps(q), r['id']))
            conn.commit()
        finally:
            conn.close()
        row = lambda: next(x for x in self.c.get('/pumps/api/scada').get_json()['scada'] if x['id'] == r['id'])
        self.assertEqual((row()['renewal_quote']['number'], row()['renewal_quote']['status']), ('9150', 'draft'))
        saved = P.jobber_gql
        P.jobber_gql = lambda qq, v=None: {'quote': {'quoteNumber': 9150, 'quoteStatus': 'AWAITING_RESPONSE', 'jobberWebUri': 'u'}}
        try:
            P.refresh_scada_quotes()
        finally:
            P.jobber_gql = saved
        self.assertEqual(row()['renewal_quote']['status'], 'awaiting_response')

    def test_scada_already_quoted_in_jobber(self):
        """Coras (Oct 2026): a SCADA renewal quote already in Jobber from the last few months is the renewal's - no
        "Quote the SCADA renewal" to-do."""
        conn = P._conn()
        try:
            rows = [r for r in P.scada_rows(conn) if r['active'] and not r.get('complimentary')]
            r = rows[0]
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, client_name, created_at) "
                         "VALUES ('QSC1', 'quote', '9150', 'Proposal to renew the SCADA annual cellular subscription', "
                         "'awaiting_response', ?, ?)", (r['client'], P._today().isoformat()))
            conn.commit()
        finally:
            conn.close()
        got = P.existing_scada_quote(r)
        self.assertEqual((got or {}).get('number'), '9150')
        self.assertIsNone(P.existing_scada_quote({**r, 'client': 'Nobody Lakes Zz', 'jobber_names': ''}))

    def test_scada_vendor_quote_is_not_marked_up(self):
        doc = {'description': 'Renewal of Annual Cellular and cloud subscription for SCADA system', 'client_name': 'Banyan Bay',
               'line_items': [{'name': 'SCADA', 'description': 'Annual subscription - SCADA', 'unit_price': 428.0,
                               'quantity': 1}]}
        s = P.suggest_quote(doc)
        self.assertEqual((s['line_items'][0]['unit_price'], s['markup_pct']), (600.0, 0))
        doc['description'] = 'Replace pressure switch'
        doc['line_items'][0].update(name='Pressure switch', description='Replace pressure switch')
        self.assertEqual(P.suggest_quote(doc)['line_items'][0]['unit_price'], 556.0)

    def test_daily_email(self):
        sent = []

        class Resp:
            status_code, content = 202, b''
        real_post = P.http_requests.post
        P.http_requests.post = lambda url, **kw: (sent.append((url, kw['json'])), Resp())[1]
        P.CFG['graph_token'], P.CFG['mail_from'] = (lambda: 'tok'), 'PO@stahlman-england.com'
        try:
            self.c.post('/pumps/api/todos', json={'title': 'Call the Caymas board'})
            r = self.c.post('/pumps/api/digest/send', json={}).get_json()
            self.assertTrue(r['sent'], r)
            m = sent[-1][1]['message']
            self.assertEqual(m['toRecipients'][0]['emailAddress']['address'], 'office@stahlman-england.com')
            self.assertIn('Call the Caymas board', m['body']['content'])
            self.assertTrue(m['subject'].startswith('Pumps today'))
            # The 8am send happens once a weekday.
            P._now, real_now = (lambda: P.datetime(2026, 10, 6, 8, 2, tzinfo=P.TZ)), P._now
            P._today, real_today = (lambda: P.datetime(2026, 10, 6).date()), P._today
            try:
                n = len(sent)
                P._scheduled_hourly()
                P._scheduled_hourly()
                self.assertEqual(len([u for u, _ in sent[n:] if 'sendMail' in u and 'Pumps today' in str(_)]), 1)
            finally:
                P._now, P._today = real_now, real_today
        finally:
            P.http_requests.post = real_post
            P.CFG['graph_token'] = None

    def test_accounts_in_one_list(self):
        rows = {a['name']: a for a in self.c.get('/pumps/api/accounts').get_json()['accounts']}
        bb = rows['Banyan Bay']
        self.assertTrue(bb['pump'] and bb['lake'] and bb['scada'])
        self.assertEqual(bb['scada']['client'], 'BANYAN BAY')
        car = rows['Carlisle (The Carlisle)']
        self.assertTrue(car['pump'] and car['lake'])
        self.assertFalse(any(r['pump'] is None and r['name'] == 'Carlisle (The Carlisle)' for r in rows.values()))

    def test_quotes_and_invoices_are_one_service_proposal_line(self):
        doc = {'subtotal': 600.0, 'total': 639.0, 'description': 'Pump repair', 'line_items': [
            {'name': 'After making repairs to get pump running', 'description': 'After making repairs to get pump running, replace the contactor.',
             'quantity': 1, 'unit_price': 450.0, 'amount': 450.0, 'taxable': True},
            {'name': 'Labor', 'description': 'Labor 2 hours', 'quantity': 2, 'unit_price': 75.0, 'amount': 150.0, 'taxable': True},
            {'name': 'Sales Tax', 'description': 'Sales Tax 6.5%', 'amount': 39.0, 'is_tax': True}]}
        for sugg in (P.suggest_quote(doc), P.suggest_invoice(doc)):
            self.assertEqual(len(sugg['line_items']), 1)
            line = sugg['line_items'][0]
            self.assertEqual((line['name'], line['quantity'], line['unit_price']), ('Service Proposal Amount', 1, 780.0))
            self.assertIn('replace the contactor', line['description'])
            self.assertIn('Labor 2 hours', line['description'])
            self.assertNotIn('Sales Tax', line['description'])

    def test_bill_without_quote_can_be_billed_plus_30(self):
        self.extracts['b-noq2.pdf'] = extraction('bill', '30990', client='Coral Isles', subtotal=500)
        b = self.upload('b-noq2.pdf')
        issue = [i for i in self.case(b['case_id'])['issues'] if i['kind'] == 'no_quote' and not i['resolved_at']][0]
        r = self.c.post(f"/pumps/api/issues/{issue['id']}/bill-anyway", json={}).get_json()
        self.assertEqual(r['doc_id'], b['doc_id'])
        case = self.case(b['case_id'])
        self.assertEqual([i for i in case['issues'] if not i['resolved_at']], [])
        self.assertTrue({s['key']: s for s in case['step_list']}['bill_checked'].get('at'))
        doc = self.c.get(f"/pumps/api/docs/{b['doc_id']}").get_json()['doc']
        self.assertEqual(doc['invoice_suggestion']['line_items'][0]['unit_price'], 650.0)

    def test_maintenance_bill_needs_no_quote_and_bills_the_recurring_job(self):
        """Wettech's bill for Allura's quarterly maintenance (Oct 2026): no quote is waited on, and our invoice
        is the recurring job's price - not the bill plus 30%."""
        items = [{'name': 'Maintenance', 'description': 'Service to perform quarterly maintenance on irrigation system '
                  'for OCTOBER 2026. Maintenance Report Attached!', 'quantity': 1, 'unit_price': 125.0,
                  'amount': 125.0, 'taxable': False, 'is_tax': False}]
        ex = extraction('bill', '29139', client='Allura', subtotal=125, tax=0, items=items)
        ex['description'] = items[0]['description']
        self.extracts['b-allura.pdf'] = ex
        b = self.upload('b-allura.pdf')
        case = self.case(b['case_id'])
        self.assertEqual(case['category'], 'maintenance')
        self.assertNotIn(case['stage'], ('vendor_quote', 'client_quote', 'client_approved'))
        self.assertEqual([i for i in case['issues'] if not i['resolved_at']], [])
        job = {'id': 'JR', 'number': '13196', 'title': 'Quarterly Pump Maintenance', 'uri': '', 'total': 320.0,
               'status': 'active', 'type': 'recurring', 'instructions': '', 'property_label': '',
               'line_items': [{'name': 'Quarterly Pump Maintenance', 'description': '', 'quantity': 1,
                               'unit_price': 320.0, 'taxable': False}]}
        saved = (P.jobber_status, P.invoice_client, P.recurring_jobs, P.job_detail)
        P.jobber_status = lambda: {'connected': True}
        P.invoice_client = lambda doc, case=None: 'CA'
        P.recurring_jobs = lambda cid: [{'id': 'JR', 'number': '13196', 'title': job['title'], 'status': 'active'}]
        P.job_detail = lambda jid: job
        try:
            doc = P._doc_dict(P._conn().execute('SELECT * FROM pump_docs WHERE id=?', (b['doc_id'],)).fetchone())
            sugg = P.invoice_suggestion(doc, dict(P._conn().execute('SELECT * FROM pump_cases WHERE id=?',
                                                                    (b['case_id'],)).fetchone()))
        finally:
            P.jobber_status, P.invoice_client, P.recurring_jobs, P.job_detail = saved
        self.assertEqual([li['unit_price'] for li in sugg['line_items']], [320.0])
        self.assertEqual(sugg['job']['id'], 'JR')
        # Wettech's payment terms next to the P.O. box aren't a PO number.
        self.extracts['b-enclave.pdf'] = {**ex, 'doc_number': '29140', 'client_name': 'Enclave @ Palmira',
                                          'po_number': '1.5% Finance Chrg ov'}
        e = self.upload('b-enclave.pdf')
        self.assertEqual(self.case(e['case_id'])['po_number'], '')
        self.assertEqual(P.clean_po('PO322'), 'PO322')
        conn = P._conn()
        conn.execute("UPDATE pump_cases SET po_number='1.5% Finance Chrg ov' WHERE id=?", (e['case_id'],))
        conn.commit()
        conn.close()
        self.c.get('/pumps/api/summary')
        self.assertEqual(self.case(e['case_id'])['po_number'], '')
        # A bill that names a quote still waits on it.
        self.assertFalse(P.maintenance_bill({'kind': 'bill', 'description': 'Pump maintenance repairs as per quote'}))

    def test_report_is_saved_in_jobber_under_the_vendors_name(self):
        """Jobber names a note's file after the link's last part (Oct 2026: a hash), so the link ends with the
        name the vendor gave the report."""
        b = self.upload('b-0950.pdf')
        saved = P.CFG.get('website_url')
        P.CFG['website_url'] = 'https://example.com'
        try:
            url = P._signed_file_url(b['doc_id'], 'original', name='10-26 Evergreen Pump Report.pdf')
        finally:
            P.CFG['website_url'] = saved
        self.assertTrue(url.endswith('/10-26%20Evergreen%20Pump%20Report.pdf'), url)
        r = self.c.get(url.replace('https://example.com', ''))
        self.assertEqual(r.status_code, 200)

    def test_report_only_accounts_get_no_maintenance_invoice(self):
        """The office (Oct 15 2026): Autumn Woods, The Reserve @ Estero and Wild Blue only get their pump report
        logged - Wettech's maintenance bill there is never invoiced."""
        items = [{'name': 'Maintenance', 'description': 'Service to perform monthly maintenance on pump station '
                  'for OCTOBER 2026.', 'quantity': 1, 'unit_price': 250.0, 'amount': 250.0, 'taxable': False,
                  'is_tax': False}]
        ex = extraction('bill', '29201', client='Wild Blue', subtotal=250, tax=0, items=items)
        ex['description'] = items[0]['description']
        self.extracts['b-wildblue.pdf'] = ex
        saved = P.jobber_status
        P.jobber_status = lambda: {'connected': True}
        try:
            b = self.upload('b-wildblue.pdf')
        finally:
            P.jobber_status = saved
        self.assertFalse(b.get('auto_invoice'), b)
        case = self.case(b['case_id'])
        self.assertEqual(case['category'], 'maintenance')
        self.assertTrue(case['steps']['invoice_drafted'].get('na'), case['steps'])
        self.assertTrue(case['steps']['closed'].get('na'), case['steps'])
        self.assertEqual(case['stage'], 'report_logged')
        drafts = self.c.get('/pumps/api/summary').get_json()['queue']['bills_to_draft']
        self.assertNotIn(b['case_id'], [d['case_id'] for d in drafts])
        # Wettech is paid once the next monthly job is completed (the office, Oct 19 2026): the account's recurring
        # Jobber job's first visit on or after the bill.
        pay = case['vendor_pay']
        self.assertTrue(pay['report_only'], pay)
        came = case['steps']['vendor_bill']['at']
        conn = P._conn()
        conn.execute("UPDATE pump_maint_accounts SET jobber_job_id='JWB' WHERE name='Wild Blue'")
        conn.commit()
        conn.close()
        visits = [{'id': 'V0', 'title': '', 'date': '2000-01-01', 'completed': True},
                  {'id': 'V1', 'title': '', 'date': came, 'completed': False}]
        saved = P.job_visits
        P.job_visits = lambda job_id, pages=6: visits if job_id == 'JWB' else []
        try:
            P.check_report_only_bills()
            self.assertEqual(self.case(b['case_id'])['vendor_pay']['state'], 'unpaid', 'the next visit is not done')
            row = {x['case_id']: x for g in self.c.get('/pumps/api/bills_to_pay').get_json()['vendors'] for x in g['bills']}
            self.assertIn('once the next monthly job is completed', row[b['case_id']]['why'])
            visits[1]['completed'] = True
            P.check_report_only_bills()
        finally:
            P.job_visits = saved
        q = self.c.get('/pumps/api/summary').get_json()['queue']
        self.assertIn(b['case_id'], [c['id'] for c in q['vendor_bills_to_pay']])
        row = {x['case_id']: x for g in self.c.get('/pumps/api/bills_to_pay').get_json()['vendors'] for x in g['bills']}
        self.assertTrue(row[b['case_id']]['payable'])
        conn = P._conn()
        self.assertIn('monthly job', P.vendor_pay_email(conn, b['case_id'])['body'])
        conn.close()
        # Anyone else's maintenance bill still gets invoiced.
        self.extracts['b-allura2.pdf'] = {**ex, 'doc_number': '29202', 'client_name': 'Allura'}
        a = self.upload('b-allura2.pdf')
        self.assertFalse((self.case(a['case_id'])['steps'].get('invoice_drafted') or {}).get('na'))

    def test_report_client_choices_are_clients_with_pump_work(self):
        """Rosewood (Oct 2026): logging a report offered everyone with "Rosewood" in an address or note. Only
        clients we do pump work for are offered, the rest behind "show all"."""
        cands = [{'id': 'C1', 'name': 'Rosewood HOA c/o Guardian', 'score': 1.0, 'is_lead': False, 'address': '',
                  'uri': '', 'matching_properties': []},
                 {'id': 'C2', 'name': 'Ken Kessler', 'score': 0.95, 'is_lead': False, 'address': '301 Rosewood Court',
                  'uri': '', 'matching_properties': []}]
        conn = P._conn()
        conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, status, client_id, category) "
                     "VALUES ('J1', 'job', '77', 'active', 'C1', 'pump')")
        conn.commit()
        conn.close()
        saved = P.search_clients
        P.search_clients = lambda name, limit=8: [dict(c) for c in cands]
        try:
            j = self.c.get('/pumps/api/jobber/clients?pump=1&q=Rosewood').get_json()
            self.assertEqual(([c['id'] for c in j['candidates']], j['hidden']), (['C1'], 1))
            j = self.c.get('/pumps/api/jobber/clients?pump=1&all=1&q=Rosewood').get_json()
            self.assertEqual([c['id'] for c in j['candidates']], ['C1', 'C2'])
            # Other searches (bills, quotes) are unchanged.
            j = self.c.get('/pumps/api/jobber/clients?q=Rosewood').get_json()
            self.assertEqual(len(j['candidates']), 2)
        finally:
            P.search_clients = saved

    def test_reports_go_on_the_accounts_pump_job_and_log_all(self):
        """Dec 2026: December's reports waited on "Log in Jobber". A report for an account with its pump job set on
        the Accounts tab goes on that job by itself; "Log all pending reports" logs every one whose job is clear and
        leaves the rest with why."""
        conn = P._conn()
        conn.execute("INSERT INTO pump_maint_accounts (name, jobber_job_id, jobber_job_label, active) "
                     "VALUES ('Decemberlog Lakes', 'J-DEC', '#2001 Monthly Pump 400', 1)")
        for name, f in (('Decemberlog Lakes', '12-26 Decemberlog Lakes.docx'), ('Nowhere Unknown Place', '12-26 Nowhere.docx')):
            conn.execute("INSERT INTO pump_docs (kind, vendor, client_name, site, file_name, status, branded_path) "
                         "VALUES ('report', 'Wettech', ?, '', ?, 'filed', '/tmp/x.docx')", (name, f))
        conn.commit()
        ids = [r[0] for r in conn.execute("SELECT id FROM pump_docs WHERE file_name LIKE '12-26 %' ORDER BY id")]
        conn.close()
        self.assertEqual(P.report_account_job({'client_name': 'Decemberlog Lakes'})['id'], 'J-DEC')
        logged = []
        saved = (P.log_report_to_jobber, P.search_clients, P.jobber_status, P.section_targets)
        P.log_report_to_jobber = lambda doc_id, t, tid, actor, msg=None, section=None: logged.append((doc_id, tid)) or \
            {'note_id': 'N-DEC'}
        P.search_clients = lambda name, limit=8: []
        P.jobber_status = lambda: {'connected': True}
        P.section_targets = lambda doc, case: []
        try:
            r = self.c.post('/pumps/api/reports/log_all', json={}).get_json()
            self.assertTrue(r['success'], r)
            self.assertIn((ids[0], 'J-DEC'), logged)
            self.assertIn(ids[1], [x['doc_id'] for x in r['left']])
            self.assertNotIn(ids[1], [d for d, _ in logged])
        finally:
            P.log_report_to_jobber, P.search_clients, P.jobber_status, P.section_targets = saved
            conn = P._conn()
            conn.execute(f"UPDATE pump_docs SET status='dismissed' WHERE id IN ({ids[0]}, {ids[1]})")
            conn.execute("DELETE FROM pump_maint_accounts WHERE name='Decemberlog Lakes'")
            conn.commit()
            conn.close()

    def test_log_report_remembers_the_client_and_job(self):
        """The client and pump job a report was logged on are remembered for the vendor's name: the next
        Log report window starts on them, and the next report goes there by itself."""
        conn = P._conn()
        conn.execute("INSERT INTO pump_docs (kind, client_name, site, file_name, status) "
                     "VALUES ('report', 'Brookside Lakes', 'Brookside Lakes', 'r.docx', 'filed')")
        did = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
        conn.commit()
        conn.close()
        saved = (P.log_report_to_jobber, P.search_clients)
        P.log_report_to_jobber = lambda doc_id, t, tid, actor, msg=None: {'note_id': 'N1', 'note_attached_file': True}
        P.search_clients = lambda name, limit=8: []
        try:
            r = self.c.post(f'/pumps/api/docs/{did}/report_note', json={
                'target_type': 'job', 'target_id': 'J1609', 'client_id': 'C1', 'client_name': 'Brookside Lakes HOA',
                'job_label': '#1609 Monthly Pump'})
            self.assertEqual(r.status_code, 200, r.get_json())
            j = self.c.get('/pumps/api/jobber/clients?pump=1&q=Brookside%20Lakes').get_json()
        finally:
            P.log_report_to_jobber, P.search_clients = saved
        self.assertEqual((j['pick']['id'], j['pick']['job_id']), ('C1', 'J1609'))
        t = P.resolve_report_target({'client_name': 'Brookside Lakes', 'site': 'Brookside Lakes'})
        self.assertEqual((t['type'], t['id']), ('job', 'J1609'))

    def test_maintenance_bill_as_per_quotation_takes_the_picked_clients_job_price(self):
        """Rosewood (Oct 2026): "Service to perform irrigation maintenance ... OCTOBER 2026. As per quotation."
        is the month's visit under the contract, not quoted work - and once the office picks the client, the
        invoice is that client's recurring job price, not $150 + 30%."""
        desc = ('Service to perform irrigation maintenance to ensure equipment is operating properly. '
                'OCTOBER 2026. As per quotation.')
        bill = {'kind': 'bill', 'client_name': 'Rosewood Irrigation Maintenance', 'subtotal': 150.0,
                'description': desc, 'line_items': [{'name': 'Rosewood Irrigation Maintenance', 'description': desc}]}
        self.assertTrue(P.maintenance_bill(bill))
        self.assertFalse(P.maintenance_bill({'kind': 'bill', 'description': 'Pump maintenance repairs as per quote'}))
        self.assertFalse(P.maintenance_bill({'kind': 'bill', 'description': 'Maintenance OCTOBER 2026 per quote #812'}))
        job = {'id': 'JRW', 'number': '1700', 'title': 'Quarterly Pump', 'uri': '', 'total': 195.0,
               'status': 'active', 'type': 'recurring', 'instructions': '', 'property_label': '',
               'line_items': [{'name': 'QUARTERLY PUMP PROGRAM', 'description': '', 'quantity': 1,
                               'unit_price': 195.0, 'taxable': False}]}
        saved = (P.jobber_status, P.invoice_client, P.recurring_jobs, P.job_detail)
        P.jobber_status = lambda: {'connected': True}
        P.invoice_client = lambda doc, case=None: None   # the app can't tell which Rosewood
        P.recurring_jobs = lambda cid: [{'id': 'JRW', 'number': '1700', 'title': job['title'], 'status': 'active'}] \
            if cid == 'CRW' else []
        P.job_detail = lambda jid: job
        try:
            self.assertFalse(P.invoice_suggestion(bill, {}).get('job'))
            sugg = P.invoice_suggestion(bill, {}, 'CRW')
        finally:
            P.jobber_status, P.invoice_client, P.recurring_jobs, P.job_detail = saved
        self.assertEqual(([li['unit_price'] for li in sugg['line_items']], sugg['job']['id']), ([195.0], 'JRW'))
        self.assertEqual(sugg['subject'], 'October Pump Maintenance', 'as the office titles them')
        # And the line says the month first (Caymas #36867, Oct 2026).
        self.assertIn('october', sugg['line_items'][0]['description'].lower(), sugg['line_items'][0])
        self.assertEqual(P._with_month_line([{'name': 'PUMP SERVICE', 'description': 'Quarterly pump service', 'unit_price': 5}],
                                            2026, 10)[0]['description'], 'October Pump Maintenance\nQuarterly pump service')
        self.assertEqual(P._with_month_line([{'name': 'PUMP SERVICE', 'description': 'October visit', 'unit_price': 5}],
                                            2026, 10)[0]['description'], 'October visit', 'names the month already')
        # A fountain-only account's says Fountain (Miromar Lakes, Oct 2026); a pump account's still says Pump.
        self.assertEqual(P.maint_word({'client_name': 'Miromar Lakes'}), 'Fountain')
        self.assertEqual(P.maint_word({'client_name': 'Banyan Bay'}), 'Pump')
        self.assertEqual(P._with_month_line([{'name': 'FOUNTAIN', 'description': 'Quarterly service', 'unit_price': 5}],
                                            2026, 10, 'Fountain')[0]['description'], 'October Fountain Maintenance\nQuarterly service')
        # The bill's notes for the visit go on the line, without "As per quotation" or the report note.
        self.assertEqual(sugg['line_items'][0]['description'],
                         'Service to perform irrigation maintenance to ensure equipment is operating properly. '
                         'OCTOBER 2026.')
        self.assertEqual(P._with_bill_notes([{'name': 'MONTHLY PUMP PROGRAM', 'description': 'SITE LOCATION: Evergreen'}],
                                            [{'description': 'Service to perform maintenance on irrigation system and '
                                                             'VFD for OCTOBER 2026. Maintenance Report Attached!'}])[0]['description'],
                         'SITE LOCATION: Evergreen\nService to perform maintenance on irrigation system and VFD for OCTOBER 2026.')

    def test_move_a_job_up_to_where_it_really_is(self):
        """Carlisle (Oct 2026): Wettech emailed that the work is done while the job still read "send the quote
        to Tom" - the office moves it up to waiting on the bill in one go, and can move it back."""
        j = self.c.post('/pumps/api/cases', json={'title': 'Inspect suction line', 'client_name': 'Carlisle'}).get_json()
        cid = j.get('case_id') or j['case']['id']
        r = self.c.post(f'/pumps/api/cases/{cid}/move', json={'stage': 'vendor_bill'}).get_json()
        self.assertTrue(r['success'], r)
        c = r['case']
        self.assertEqual(c['stage'], 'vendor_bill')
        for k in ('vendor_quote', 'client_quote', 'client_approved', 'scheduled', 'work_done'):
            self.assertTrue((c['steps'].get(k) or {}).get('at'), k)
        self.assertFalse((c['steps'].get('vendor_bill') or {}).get('at'))
        self.assertFalse((c['steps'].get('assessment') or {}).get('at'), 'an optional step left off stays off')
        # Back a step: work_done is open again.
        c = self.c.post(f'/pumps/api/cases/{cid}/move', json={'stage': 'work_done'}).get_json()['case']
        self.assertEqual(c['stage'], 'work_done')
        self.assertFalse((c['steps'].get('work_done') or {}).get('at'))
        self.assertEqual(self.c.post(f'/pumps/api/cases/{cid}/move', json={'stage': 'nope'}).status_code, 400)

    def test_send_invoice_todo_links_the_jobber_invoice(self):
        """Caymas (Oct 2026): "Send invoice" opens the drafted invoice in Jobber to look over and send - found by
        its number when the app didn't draft it."""
        conn = P._conn()
        conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, status, web_uri) "
                     "VALUES ('I36832', 'invoice', '36832', 'draft', 'https://secure.getjobber.com/invoices/36832')")
        conn.commit()
        c = P._with_invoice_link(conn, {'id': 1, 'jobber': {}, 'sei_invoice_number': '36832'})
        self.assertEqual(c['jobber']['invoice']['uri'], 'https://secure.getjobber.com/invoices/36832')
        c = P._with_invoice_link(conn, {'id': 2, 'jobber': {'invoice': {'id': 'X', 'uri': 'https://j/inv'}}})
        self.assertEqual(c['jobber']['invoice']['uri'], 'https://j/inv')
        self.assertEqual(P._with_invoice_link(conn, {'id': 3, 'jobber': {}, 'sei_invoice_number': ''}),
                         {'id': 3, 'jobber': {}, 'sei_invoice_number': ''})
        conn.close()

    def test_maintenance_bill_does_not_land_on_a_repair_waiting_on_its_quote(self):
        """Lely (Oct 2026): Wettech's quarterly maintenance bill went on the open "New 10 in valve" repair (quote
        #9152 approved). A maintenance bill only goes on a maintenance item by name; one filed wrong can be moved."""
        rq = extraction('quote', '9152', client='Lely', subtotal=2000)
        rq['description'] = 'Furnish and install new 10 in valve'
        self.extracts['q-lely.pdf'] = rq
        q = self.upload('q-lely.pdf')
        repair = q['case_id']
        desc = 'Service to perform quarterly maintenance on pump station for OCTOBER 2026. As per quotation.'
        items = [{'name': 'Lely Maintenance', 'description': desc, 'quantity': 1, 'unit_price': 300.0, 'amount': 300.0}]
        ex = extraction('bill', '29129', client='Lely', subtotal=300, tax=0, items=items)
        ex['description'] = desc
        self.extracts['b-lely.pdf'] = ex
        b = self.upload('b-lely.pdf')
        self.assertNotEqual(b['case_id'], repair)
        self.assertEqual(self.case(b['case_id'])['category'], 'maintenance')
        self.assertFalse((self.case(repair)['steps'].get('vendor_bill') or {}).get('at'))
        # Filed on the repair before this fix: "Wrong job" takes it off, undoes what it ticked, and files it again.
        conn = P._conn()
        conn.execute('UPDATE pump_docs SET case_id=? WHERE id=?', (repair, b['doc_id']))
        P._file_on_case(conn, dict(conn.execute('SELECT * FROM pump_docs WHERE id=?', (b['doc_id'],)).fetchone()),
                        repair, 'test', 'test')
        conn.commit()
        conn.close()
        self.assertTrue(self.case(repair)['steps']['vendor_bill'].get('at'))
        r = self.c.post(f"/pumps/api/docs/{b['doc_id']}/refile").get_json()
        self.assertTrue(r['success'], r)
        self.assertNotEqual(r['case_id'], repair)
        c = self.case(repair)
        self.assertFalse((c['steps'].get('vendor_bill') or {}).get('at'))
        self.assertEqual(c['vendor_bill_number'], '')
        # The same email forwarded again does it too.
        conn = P._conn()
        conn.execute('UPDATE pump_docs SET case_id=? WHERE id=?', (repair, b['doc_id']))
        P._file_on_case(conn, dict(conn.execute('SELECT * FROM pump_docs WHERE id=?', (b['doc_id'],)).fetchone()),
                        repair, 'test', 'test')
        conn.commit()
        conn.close()
        again = self.upload('b-lely.pdf')
        self.assertEqual(again['doc_id'], b['doc_id'], again)
        self.assertNotEqual(again['case_id'], repair, again)
        self.assertFalse((self.case(repair)['steps'].get('vendor_bill') or {}).get('at'))

    def test_report_comment_saying_a_quote_is_coming_goes_on_the_watchlist(self):
        """Lely's October report (Oct 2026): "Pump #4 check valve has a hole in the body ... - quote to follow" in
        the comments. That work goes on the watchlist as its own job, waiting on Wettech's quote."""
        from docx import Document
        d = Document()
        for t in ('Water Equipment Technologies of Southwest Florida LLC', 'IRRIGATION PUMP SYSTEM REPORT'):
            d.add_paragraph(t)
        t = d.add_table(rows=2, cols=4)
        t.rows[0].cells[2].text, t.rows[0].cells[3].text = 'DATE', '10-7-2026'
        for cell, text in zip(t.rows[1].cells, ('CUSTOMER', 'Lely', 'LOCATION', 'Pump station')):
            cell.text = text
        t = d.add_table(rows=1, cols=2)
        t.rows[0].cells[0].text, t.rows[0].cells[1].text = '√', 'VERIFY PUMPS GO TO SLEEP/SHUT DOWN PROPERLY'
        d.add_paragraph('COMMENTS:')
        box = d.add_table(rows=1, cols=1)
        box.rows[0].cells[0].text = ('Pump #4 check valve has a hole in the body of the check valve and a cooling fan '
                                     'is bad in the first control panel – quote to follow')
        buf = io.BytesIO()
        d.save(buf)
        res = P.ingest_document('10-26 Lely.docx', buf.getvalue(), source='email', actor='email scan',
                                email={'uid': 'lely-1', 'from': 'office@wettec.biz', 'subject': 'Inv 29129'})
        self.assertEqual(res['kind'], 'report', res)
        cases = self.c.get('/pumps/api/cases?status=open').get_json()['cases']
        quoted = [c for c in cases if 'check valve has a hole' in c['title']]
        self.assertEqual(len(quoted), 1, [c['title'] for c in cases])
        self.assertEqual((quoted[0]['category'], quoted[0]['stage']), ('repair', 'vendor_quote'))
        self.assertEqual(quoted[0]['client_name'], 'Lely')
        # Waiting since the report came in, not since the date on it (Anna's Place: "8 days" for a day-old item).
        self.assertEqual(quoted[0]['opened_on'], P._today().isoformat())
        conn = P._conn()
        conn.execute("UPDATE pump_cases SET opened_on='2026-10-07' WHERE id=?", (quoted[0]['id'],))
        conn.execute("DELETE FROM pump_state WHERE key='quote_needed_dates_oct26'")
        P._fix_quote_needed_dates(conn.cursor(), P._now_text())
        conn.commit()
        fixed = conn.execute('SELECT opened_on, created_at FROM pump_cases WHERE id=?', (quoted[0]['id'],)).fetchone()
        conn.close()
        self.assertEqual(fixed['opened_on'], fixed['created_at'][:10])
        # A report that says nothing of a quote adds nothing.
        self.assertEqual(P.quote_needed_note({'kind': 'report', 'report_fields': {}, 'text_excerpt': 'All good.'}), '')

    def test_report_comment_naming_a_problem_goes_on_the_watchlist(self):
        """Pebblebrook (Oct 2026): "Both LED lights are bad" in the comments, no word of a quote - Wettech's quote
        to fix it is still coming, so it goes on the watchlist. The checklist's own words never count."""
        from docx import Document
        d = Document()
        for t in ('Water Equipment Technologies of Southwest Florida LLC', 'IRRIGATION PUMP SYSTEM REPORT'):
            d.add_paragraph(t)
        t = d.add_table(rows=2, cols=4)
        t.rows[0].cells[2].text, t.rows[0].cells[3].text = 'DATE', '10-19-2026'
        for cell, text in zip(t.rows[1].cells, ('CUSTOMER', 'Brightwater HOA', 'LOCATION', 'Ftn #3')):
            cell.text = text
        t = d.add_table(rows=1, cols=2)
        t.rows[0].cells[0].text, t.rows[0].cells[1].text = '√', 'CHECK PIPE AND FITTINGS FOR LEAKS'
        d.add_paragraph('COMMENTS:')
        d.add_table(rows=1, cols=1).rows[0].cells[0].text = 'Both LED lights are bad'
        t = d.add_table(rows=1, cols=2)
        t.rows[0].cells[0].text, t.rows[0].cells[1].text = 'Service Technician Signature', 'Justin Burnett'
        buf = io.BytesIO()
        d.save(buf)
        P.ingest_document('10-26 Brightwater.docx', buf.getvalue(), source='email', actor='email scan',
                          email={'uid': 'bw-1', 'from': 'office@wettec.biz', 'subject': 'Inv 29300'})
        cases = self.c.get('/pumps/api/cases?status=open').get_json()['cases']
        quoted = [c for c in cases if 'LED lights are bad' in c['title']]
        self.assertEqual(len(quoted), 1, [c['title'] for c in cases])
        self.assertEqual(quoted[0]['stage'], 'vendor_quote')
        self.assertEqual(P.report_comment_problem(['√ · CHECK PIPE AND FITTINGS FOR LEAKS', 'COMMENTS:',
                                                   'All good, no leaks found']), '')

    def test_link_invoice_searches_jobber(self):
        """Link invoice searches Jobber's invoices (Oct 2026: the office looked the number up in Jobber first)."""
        seen = []

        def fake(query, variables=None):
            seen.append(variables)
            return {'invoices': {'nodes': [
                {'id': 'I1', 'invoiceNumber': 36800, 'invoiceStatus': 'PAID', 'subject': 'July Pump Maintenance',
                 'issuedDate': '2026-07-31', 'amounts': {'total': 320}, 'client': {'name': 'Banyan Bay'}},
                {'id': 'I2', 'invoiceNumber': 36990, 'invoiceStatus': 'AWAITING_PAYMENT', 'subject': 'October Pump Maintenance',
                 'issuedDate': '2026-10-21', 'amounts': {'total': 320}, 'client': {'name': 'Banyan Bay'}},
                {'id': 'I3', 'invoiceNumber': 36500, 'invoiceStatus': 'PAID', 'subject': 'Quarterly',
                 'issuedDate': '2026-07-01', 'amounts': {'total': 320}, 'client': {'name': 'Banyan Bay'},
                 'jobs': {'nodes': [{'jobNumber': 9654, 'title': 'Quarterly Pump Maintenance', 'jobType': 'RECURRING'}]}}]}}
        P.jobber_gql = fake
        saved = (P.live_recurring_jobs, P.job_invoices)
        # Banyan Bay's one live recurring job; an old job's invoices (#9654) aren't listed.
        P.live_recurring_jobs = lambda name, case=None: [{'id': 'J9700', 'number': 9700, 'title': 'Quarterly 320',
                                                          'status': 'active', 'property_label': '8125 Banyan Breeze Way'}]
        P.job_invoices = lambda jid: [{'number': '36990', 'subject': 'October Pump Maintenance', 'date': '2026-10-21',
                                       'status': 'awaiting_payment', 'uri': '', 'total': 320, 'client': ''}]
        self.addCleanup(lambda: setattr(P, 'live_recurring_jobs', saved[0]) or setattr(P, 'job_invoices', saved[1]))
        saved_today = P._today
        P._today = lambda: date(2026, 10, 29)   # "this month" is October, as when it was written
        self.addCleanup(setattr, P, '_today', saved_today)
        j = self.c.get('/pumps/api/jobber/invoices?q=Banyan').get_json()
        self.assertTrue(j['success'], j)
        # The live recurring job once, with whether this month is billed on it.
        self.assertEqual([(g['number'], (g['billed'] or {}).get('number'), g['property']) for g in j['recurring']],
                         [('9700', '36990', '8125 Banyan Breeze Way')])
        # Every invoice found is listed too - one on a recurring job included (#36995 Pebblebrooke was hidden, Oct 2026).
        self.assertEqual([x['number'] for x in j['invoices']], ['36500', '36990', '36800'])
        self.assertEqual(j['invoices'][1]['status'], 'awaiting_payment')
        july = P.link_invoice_choices('Banyan')
        self.assertTrue(july['month'])
        self.assertEqual(seen[-1], {'q': 'Banyan'})
        self.assertEqual(self.c.get('/pumps/api/jobber/invoices?q=B').get_json()['invoices'], [])

    def test_monthly_account_bill_paid_once_the_month_is_billed(self):
        """University Village (Oct 2026): a bill for a monthly account waits until that month is billed on the
        client's recurring job in Jobber, then says we can pay it."""
        self.extracts['b-uv1.pdf'] = extraction('bill', '2506', client='Univers Shops LLC', subtotal=125)
        b = self.upload('b-uv1.pdf')
        conn = P._conn()
        conn.execute("UPDATE pump_docs SET doc_date='2026-10-21', description='Service to perform quarterly maintenance', "
                     "line_items=? WHERE case_id=?",   # a maintenance bill (only those ride the month's invoice)
                     (json.dumps([{'name': 'Quarterly maintenance', 'description': 'Service to perform quarterly maintenance',
                                   'quantity': 1, 'unit_price': 125, 'amount': 125}]), b['case_id']))
        conn.commit()
        conn.close()
        found = [{'number': '36379', 'subject': 'Invoice- September', 'date': '2026-09-16', 'status': 'paid', 'uri': '',
                  'total': 900, 'client': ''}]
        saved = (P.jobber_status, P.live_recurring_jobs, P.job_invoices)
        P.jobber_status = lambda: {'connected': True}
        # Two contracts: the irrigation monthly and the pump quarterly - the pump one counts.
        P.live_recurring_jobs = lambda name, case=None: [
            {'id': 'J10700', 'number': 10700, 'title': 'Monthly 315', 'status': 'active', 'property_label': '19800 Village Center Drive'},
            {'id': 'J10136', 'number': 10136, 'title': 'Quarterly 900', 'status': 'active',
             'property_label': '10801 Corkscrew Road PUMP - University Village Shops LLC'}]
        P.job_invoices = lambda jid: list(found) if jid == 'J10136' else []
        P._MONTH_BILLED.clear()
        row = lambda: {x['case_id']: x for g in self.c.get('/pumps/api/bills_to_pay').get_json()['vendors']
                       for x in g['bills']}[b['case_id']]
        try:
            self.assertFalse(row()['payable'])
            self.assertIn('wait until October is billed on job #10136 Quarterly 900', row()['why'])
            found.insert(0, {**found[0], 'number': '37010', 'subject': 'Invoice- October', 'date': '2026-10-22',
                             'status': 'draft'})
            P._MONTH_BILLED.clear()
            self.assertTrue(row()['payable'])
            self.assertIn('October is billed on job #10136 Quarterly 900 - invoice #37010', row()['why'])
            self.assertIn('we can pay it', row()['why'])
            # The scan links that invoice to the item and says so on the to-do list.
            linked = []
            saved_link = P.link_jobber_invoice
            P.link_jobber_invoice = lambda cid, num, actor='system': linked.append((cid, num))
            try:
                self.assertIn(b['case_id'], P.link_billed_months())
            finally:
                P.link_jobber_invoice = saved_link
            self.assertIn((b['case_id'], '37010'), linked)
            todos = self.c.get('/pumps/api/summary').get_json()['queue']['todos']
            self.assertTrue(any(t['key'] == f"month-billed:{b['case_id']}:37010" and 'can be paid' in t['title']
                                for t in todos), [t['title'] for t in todos])
        finally:
            P.jobber_status, P.live_recurring_jobs, P.job_invoices = saved
            P._MONTH_BILLED.clear()

    def test_recurring_jobs_include_one_at_the_clients_property(self):
        """University Village Shops (Oct 2026): its pump job #10136 is filed under University Village CDD, at
        "10801 Corkscrew Road, PUMP - University Village Shops LLC" - found by its property, and it's the pump one."""
        seen = []

        def fake(query, variables=None):
            seen.append(variables)
            return {'jobs': {'nodes': [
                {'id': 'J10136', 'jobNumber': 10136, 'title': 'Quarterly 900', 'jobStatus': 'upcoming', 'jobType': 'RECURRING',
                 'property': {'address': {'street1': '10801 Corkscrew Road', 'street2': 'PUMP - University Village Shops LLC'}}},
                {'id': 'J10700', 'jobNumber': 10700, 'title': 'Monthly 315', 'jobStatus': 'upcoming', 'jobType': 'RECURRING',
                 'property': {'address': {'street1': '19800 Village Center Drive'}}},
                {'id': 'J30', 'jobNumber': 30, 'title': 'Monthly324', 'jobStatus': 'archived', 'jobType': 'RECURRING',
                 'property': {'address': {'street2': 'University Village Shops'}}}]}}
        saved = (P.jobber_gql, P.recurring_jobs)
        P.jobber_gql = fake
        P.recurring_jobs = lambda cid: [{'id': 'J10504', 'number': 10504, 'title': 'Monthly 334', 'status': 'requires_invoicing',
                                         'type': 'recurring', 'property_label': '19800 Village Center Drive, Fort Myers'}]
        try:
            jobs = P.live_recurring_jobs('University Village Shops, LLC', {'jobber_client_id': 'CSHOPS'})
        finally:
            P.jobber_gql, P.recurring_jobs = saved
        self.assertEqual([j['number'] for j in jobs], [10504, 10136])
        self.assertEqual(seen[-1], {'q': 'University Village Shops'})
        P.jobber_gql = fake
        P.recurring_jobs = lambda cid: []
        try:
            P.live_recurring_jobs('Westminster Community Association, Inc. c/o Hawk-Eye Management, LLC.', {})
        finally:
            P.jobber_gql, P.recurring_jobs = saved
        self.assertEqual(seen[-1], {'q': 'Westminster Community Association'}, 'a short name for Jobber')
        # Jobber gives nothing back: the jobs synced from it are used.
        conn = P._conn()
        conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, job_type, client_name, "
                     "property_label) VALUES ('J11442', 'job', '11442', 'Quarter 450', 'upcoming', 'recurring', "
                     "'Westminster Community Association, Inc. c/o Hawk-Eye Management, LLC.', '2199 Berkley Way')")
        conn.commit()
        conn.close()
        P.jobber_gql = lambda q, v=None: {}
        P.recurring_jobs = lambda cid: []
        try:
            west = P.live_recurring_jobs('Westminster Community Association, Inc. c/o Hawk-Eye Management, LLC.', {})
        finally:
            P.jobber_gql, P.recurring_jobs = saved
        self.assertEqual([j['number'] for j in west], ['11442'])
        pump = [j for j in jobs if P.TITLE_PATTERNS['pump'].search(f"{j['title']} {j['property_label']}")]
        self.assertEqual([j['number'] for j in pump], [10136])

    def test_linked_invoices_job_is_remembered_for_the_clients_next_bills(self):
        """Once the office links a bill to an invoice on a recurring job (University Village, Oct 2026), the
        client's later bills look at that job for their month's invoice."""
        self.extracts['b-rem1.pdf'] = extraction('bill', '2601', client='Rembrandt Shops LLC', subtotal=125)
        b = self.upload('b-rem1.pdf')
        saved = (P.find_invoice_by_number, P.invoice_job, P.jobber_status, P.job_invoices, P.live_recurring_jobs)
        P.find_invoice_by_number = lambda n: {'id': 'I36985', 'invoiceNumber': 36985, 'invoiceStatus': 'awaiting_payment',
                                              'client': {'id': 'CCDD', 'name': 'Rembrandt CDD'}}
        P.invoice_job = lambda iid: {'id': 'J10136', 'number': 10136, 'title': 'Quarterly 900',
                                     'property_label': '10801 Corkscrew Road', 'recurring': True}
        try:
            P.link_jobber_invoice(b['case_id'], '36985', 'Simon')
            self.assertEqual(P._state_get(P._bill_job_key('Rembrandt Shops, LLC'))['number'], 10136)
            # Next month's bill: only that job is looked at.
            P.jobber_status = lambda: {'connected': True}
            P.live_recurring_jobs = lambda name, case=None: self.fail('the remembered job is used')
            P.job_invoices = lambda jid: [{'number': '37400', 'subject': 'November Pump Maintenance', 'date': '2026-11-20',
                                           'status': 'draft', 'uri': '', 'total': 900, 'client': ''}] if jid == 'J10136' else []
            P._MONTH_BILLED.clear()
            mb = P.month_billed('Rembrandt Shops LLC', 2026, 11)
            self.assertEqual((mb['job']['number'], mb['invoice']['number']), ('10136', '37400'))
            P._MONTH_BILLED.clear()
            self.assertIsNone(P.month_billed('Rembrandt Shops LLC', 2026, 12)['invoice'], 'December not billed yet')
            # Or chosen straight from Link invoice ("This is the pump job"), without linking an invoice.
            r = self.c.post(f"/pumps/api/cases/{b['case_id']}/pump_job",
                            json={'id': 'J2125', 'number': 2125, 'title': 'Quarterly 300', 'property': '10801 Corkscrew'}).get_json()
            self.assertTrue(r['success'], r)
            self.assertEqual(P._state_get(P._bill_job_key('Rembrandt Shops LLC'))['id'], 'J2125')
            # Or by its job number when it isn't listed.
            saved_find = P.find_job_by_number
            P.find_job_by_number = lambda n: {'jobber_id': 'J11442', 'number': '11442', 'title': 'Quarter 450',
                                              'property_label': '2199 Berkley Way'} if n == '11442' else None
            try:
                r = self.c.post(f"/pumps/api/cases/{b['case_id']}/pump_job", json={'number': '11442'}).get_json()
                self.assertTrue(r['success'], r)
                self.assertEqual(P._state_get(P._bill_job_key('Rembrandt Shops LLC'))['id'], 'J11442')
                self.assertFalse(self.c.post(f"/pumps/api/cases/{b['case_id']}/pump_job", json={'number': '9'}).get_json()['success'])
            finally:
                P.find_job_by_number = saved_find
        finally:
            (P.find_invoice_by_number, P.invoice_job, P.jobber_status, P.job_invoices, P.live_recurring_jobs) = saved
            P._MONTH_BILLED.clear()

    def test_pump_manager_panel_asks_and_gets_its_answer(self):
        """The "Ask Pump Manager" panel: the question goes to the webhook from the server (URL and key never reach
        the browser), the answer comes back to /assistant/reply with the reply token, and anything else is a 401."""
        sent = []

        class Resp:
            status_code = 202

        saved = (P.PUMP_MANAGER_WEBHOOK_URL, P.PUMP_MANAGER_WEBHOOK_KEY, P.PUMP_APP_REPLY_TOKEN, P.http_requests.post)
        P.PUMP_MANAGER_WEBHOOK_URL, P.PUMP_MANAGER_WEBHOOK_KEY = 'https://pm.example/hook', 'sender-key-1'
        P.PUMP_APP_REPLY_TOKEN = 'reply-token-xyz'
        P.http_requests.post = lambda url, **kw: sent.append((url, kw)) or Resp()
        try:
            page = self.c.get('/pumps').get_data(as_text=True)
            self.assertIn('Ask Pump Manager', page)
            self.assertNotIn('pm.example', page)
            self.assertNotIn('sender-key-1', page)
            r = self.c.post('/pumps/api/assistant/ask', json={
                'question': 'what do we charge Miromar Lakes per quarter?',
                'context': {'tab': 'accounts', 'account': 'Miromar Lakes'}}).get_json()
            self.assertTrue(r['success'], r)
            self.assertNotIn('sender-key-1', json.dumps(r))
            m = r['messages'][-1]
            self.assertEqual(m['state'], 'thinking')
            url, kw = sent[-1]
            self.assertEqual(url, 'https://pm.example/hook')
            self.assertEqual(kw['headers']['Authorization'], 'Bearer sender-key-1')
            body = kw['json']
            self.assertEqual((body['user'], body['question'], body['context']['account'], body['message_id']),
                             ('Office Tester', 'what do we charge Miromar Lakes per quarter?', 'Miromar Lakes', m['message_id']))
            self.assertEqual(body['conversation_id'], r['conversation_id'])
            # Unauthenticated, wrong token, or no token configured: 401.
            reply = {'conversation_id': r['conversation_id'], 'message_id': m['message_id'], 'answer': '$1,950 per quarter'}
            anon = A.app.test_client()
            self.assertEqual(anon.post('/pumps/api/assistant/reply', json=reply).status_code, 401)
            self.assertEqual(anon.post('/pumps/api/assistant/reply', json=reply,
                                       headers={'Authorization': 'Bearer nope'}).status_code, 401)
            self.assertEqual(anon.post('/pumps/api/assistant/reply', json={**reply, 'message_id': 'x'},
                                       headers={'Authorization': 'Bearer reply-token-xyz'}).status_code, 404)
            ok = anon.post('/pumps/api/assistant/reply', json=reply, headers={'Authorization': 'Bearer reply-token-xyz'})
            self.assertEqual(ok.status_code, 200, ok.get_data(as_text=True))
            m = self.c.get('/pumps/api/assistant/messages').get_json()['messages'][-1]
            self.assertEqual((m['state'], m['answer']), ('answered', '$1,950 per quarter'))
            # The next question carries the earlier ones; one with no answer after 5 minutes says so.
            self.c.post('/pumps/api/assistant/ask', json={'question': 'and per year?', 'context': {'tab': 'accounts'}})
            self.assertEqual(sent[-1][1]['json']['history'][-1]['answer'], '$1,950 per quarter')
            conn = P._conn()
            conn.execute('UPDATE pump_assistant_messages SET asked_at=asked_at-400 WHERE answer IS NULL')
            conn.commit()
            conn.close()
            self.assertEqual(self.c.get('/pumps/api/assistant/messages').get_json()['messages'][-1]['state'], 'timeout')
            P.PUMP_APP_REPLY_TOKEN = ''
            self.assertEqual(anon.post('/pumps/api/assistant/reply', json=reply,
                                       headers={'Authorization': 'Bearer '}).status_code, 401)
        finally:
            (P.PUMP_MANAGER_WEBHOOK_URL, P.PUMP_MANAGER_WEBHOOK_KEY, P.PUMP_APP_REPLY_TOKEN, P.http_requests.post) = saved
        # Office role only.
        with self.c.session_transaction() as s:
            s['role'] = 'accounting'
        self.assertNotEqual(self.c.post('/pumps/api/assistant/ask', json={'question': 'hi'}).status_code, 200)

    def test_pump_manager_offers_actions_the_office_clicks(self):
        """Oct 2026: Pump Manager can do tasks - it offers them as buttons (track a Jobber quote, post a status...)
        and nothing happens until the office clicks Do it, which runs the app's own route. It's told what it can
        do and how the app works, and its ideas to improve the app show under its answer."""
        class Resp:
            status_code = 202
        sent = []
        saved = (P.PUMP_MANAGER_WEBHOOK_URL, P.PUMP_APP_REPLY_TOKEN, P.http_requests.post)
        P.PUMP_MANAGER_WEBHOOK_URL, P.PUMP_APP_REPLY_TOKEN = 'https://pm.example/hook', 'reply-token-act'
        P.http_requests.post = lambda url, **kw: sent.append(kw['json']) or Resp()
        conn = P._conn()
        try:
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, client_id, client_name) "
                         "VALUES ('QPM9301', 'quote', '9301', 'Fiberglass tank', 'awaiting_response', 'CBB', 'Banyan Bay')")
            conn.commit()
        finally:
            conn.close()
        try:
            r = self.c.post('/pumps/api/assistant/ask', json={'question': 'add the fiberglass tank quote to the watchlist',
                                                              'context': {'tab': 'jobs'}}).get_json()
            body = sent[-1]
            self.assertIn('track', body['actions_you_can_offer'])
            self.assertIn('Job Watchlist', body['how_the_app_works'])
            m = r['messages'][-1]
            ok = A.app.test_client().post('/pumps/api/assistant/reply', headers={'Authorization': 'Bearer reply-token-act'}, json={
                'conversation_id': r['conversation_id'], 'message_id': m['message_id'], 'answer': 'Here it is:',
                'actions': [{'type': 'track', 'kind': 'quote', 'number': '9301'},
                            {'type': 'delete_everything'},
                            {'type': 'status', 'case_id': 999999, 'kind': 'note', 'text': 'x'}],
                'suggestions': ['Read fiberglass quotes from Wettech too']})
            self.assertEqual(ok.status_code, 200, ok.get_data(as_text=True))
            m = self.c.get('/pumps/api/assistant/messages').get_json()['messages'][-1]
            self.assertEqual([a['state'] for a in m['actions']], ['proposed', 'invalid', 'invalid'])
            self.assertIn('Banyan Bay', m['actions'][0]['label'])
            self.assertEqual(m['suggestions'], ['Read fiberglass quotes from Wettech too'])
            self.assertNotIn('path', m['actions'][0])
            conn = P._conn()
            self.assertIsNone(conn.execute("SELECT case_id FROM pump_jobber_items WHERE jobber_id='QPM9301'").fetchone()[0],
                              'nothing done before the click')
            conn.close()
            # Do it: the page gets the route, runs it, and reports back.
            a = self.c.get(f"/pumps/api/assistant/actions/{m['message_id']}/0").get_json()
            self.assertEqual((a['method'], a['path'], a['body']), ('POST', '/jobber/items/QPM9301', {'action': 'track'}))
            self.assertTrue(self.c.post('/pumps/api/jobber/items/QPM9301', json=a['body']).get_json()['success'])
            self.c.post(f"/pumps/api/assistant/actions/{m['message_id']}/0", json={'state': 'done'})
            m = self.c.get('/pumps/api/assistant/messages').get_json()['messages'][-1]
            self.assertEqual(m['actions'][0]['state'], 'done')
            self.assertFalse(self.c.get(f"/pumps/api/assistant/actions/{m['message_id']}/0").get_json()['success'])
            conn = P._conn()
            cid = conn.execute("SELECT case_id FROM pump_jobber_items WHERE jobber_id='QPM9301'").fetchone()[0]
            self.assertTrue(cid)
            # Tracked on an item that was cancelled since: offered as bringing that item back (Banyan Bay #9194).
            conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (cid,))
            conn.commit()
            a = P.pm_action(conn, {'type': 'track', 'kind': 'quote', 'number': '9301'})
            self.assertEqual(a['path'], f'/cases/{cid}/restore')
            self.assertIn('cancelled', a['label'])
            conn.close()
            self.assertEqual(self.c.post('/pumps/api' + a['path'], json={}).get_json()['case']['status'], 'open')
        finally:
            (P.PUMP_MANAGER_WEBHOOK_URL, P.PUMP_APP_REPLY_TOKEN, P.http_requests.post) = saved
            conn = P._conn()
            conn.execute("DELETE FROM pump_jobber_items WHERE jobber_id='QPM9301'")
            conn.commit()
            conn.close()

    def test_gate_codes_from_jobber_go_on_the_diver_schedule(self):
        """Oct 2026: each site's gate code is read from its Jobber property's "Guardhouse/Gate code" field and
        goes on Jordan's monthly schedule. One typed in the app is kept over Jobber's."""
        conn = P._conn()
        try:
            orig = dict(conn.execute("SELECT * FROM pump_dive_sites WHERE name='Tuscany Point Trail Association'").fetchone())
            conn.execute("UPDATE pump_dive_sites SET jobber_client_id='CTUS', address='Tuscany Pointe Trail, Naples', "
                         "gate_code='', gate_code_from='', needs_dive=1, active=1, months='' "
                         "WHERE name='Tuscany Point Trail Association'")
            sid = conn.execute("SELECT id FROM pump_dive_sites WHERE name='Tuscany Point Trail Association'").fetchone()[0]
            conn.commit()
        finally:
            conn.close()
        asked = []

        def fake(query, variables=None):
            asked.append(query)
            self.assertNotIn('mutation', query)
            if variables.get('id') != 'CTUS':
                return {'client': {'id': variables.get('id'), 'properties': []}}
            return {'client': {'id': 'CTUS', 'properties': [
                {'id': 'P1', 'address': {'street1': 'Tuscany Pointe Trail', 'city': 'Naples'}, 'customFields': [
                    {'label': 'Notes', 'valueText': 'Resident service call $75'},
                    {'label': 'Guardhouse/Gate code', 'valueText': '#1002 or #1001'}, {}]},
                {'id': 'P2', 'address': {'street1': '14344 Tuscany Pointe CV', 'city': 'Naples'}, 'customFields': [
                    {'label': 'Guardhouse/Gate code', 'valueText': ''}]}]}}
        saved = (P.jobber_gql, P.jobber_status, P.search_clients)
        P.jobber_gql, P.jobber_status, P.search_clients = fake, (lambda: {'connected': True}), (lambda name, limit=8: [])
        try:
            r = self.c.post('/pumps/api/dives/gate_codes', json={}).get_json()
            self.assertTrue(r['success'], r)
            self.assertIn('Tuscany Point Trail Association', r['found'])
            site = lambda: [x for x in self.c.get('/pumps/api/dives').get_json()['sites'] if x['id'] == sid][0]
            self.assertEqual((site()['gate_code'], site()['gate_code_from']), ('#1002 or #1001', 'jobber'))
            conn = P._conn()
            try:
                mail = P.build_dive_email(conn, P._today().replace(day=1))
            finally:
                conn.close()
            self.assertIn('Gate code: #1002 or #1001', mail['text'])
            # Typed by hand: kept over Jobber's, even when Jobber is read again.
            self.c.post('/pumps/api/dives/sites', json={'id': sid, 'gate_code': '*4455'})
            self.c.post('/pumps/api/dives/gate_codes', json={})
            self.assertEqual((site()['gate_code'], site()['gate_code_from']), ('*4455', 'hand'))
            # Cleared: Jobber's again.
            self.c.post('/pumps/api/dives/sites', json={'id': sid, 'gate_code': ''})
            self.c.post('/pumps/api/dives/gate_codes', json={})
            self.assertEqual(site()['gate_code'], '#1002 or #1001')
        finally:
            P.jobber_gql, P.jobber_status, P.search_clients = saved
            P._state_set('gate_codes_at', None)
            conn = P._conn()
            cols = [k for k in orig if k != 'id']
            conn.execute(f"UPDATE pump_dive_sites SET {', '.join(k + '=?' for k in cols)} WHERE id=?",
                         [orig[k] for k in cols] + [orig['id']])
            conn.commit()
            conn.close()

    def test_approved_here_but_quote_never_made_a_job_is_a_todo(self):
        """Oct 2026 (Banyan Bay #9194): approved in the app, but Jobber's quote still awaiting response and no
        job - "Convert quote ... to a job" on To do, gone once the job is linked."""
        conn = P._conn()
        try:
            cid = P.create_case(conn, {'title': 'Bladder tank', 'client_name': 'Banyan Bay', 'vendor': 'Wettech'}, 'Office')
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, status, web_uri) "
                         "VALUES ('QBB9194', 'quote', '9194', 'awaiting_response', 'https://jobber/q/9194')")
            conn.execute('UPDATE pump_cases SET jobber=? WHERE id=?',
                         (json.dumps({'quote': {'id': 'QBB9194', 'number': '9194'}}), cid))
            P.quotes_needing_jobs(conn)
            self.assertFalse(conn.execute("SELECT 1 FROM pump_todos WHERE key=?", (f'quote-to-job:{cid}',)).fetchone(),
                             'not approved yet - nothing to convert')
            P._set_step(conn, cid, 'client_approved', at='2026-10-20', by='Office')
            P.quotes_needing_jobs(conn)
            t = conn.execute("SELECT title, detail, link, done_at FROM pump_todos WHERE key=?", (f'quote-to-job:{cid}',)).fetchone()
            self.assertIn('#9194', t['title'])
            self.assertIn('awaiting response', t['detail'])
            self.assertEqual(json.loads(t['link'])['uri'], 'https://jobber/q/9194')
            conn.execute('UPDATE pump_cases SET jobber=? WHERE id=?',
                         (json.dumps({'quote': {'id': 'QBB9194', 'number': '9194'}, 'job': {'id': 'J1', 'number': '14700'}}), cid))
            P.close_stale_todos(conn)
            self.assertTrue(conn.execute("SELECT done_at FROM pump_todos WHERE key=?", (f'quote-to-job:{cid}',)).fetchone()[0])
            conn.execute("DELETE FROM pump_jobber_items WHERE jobber_id='QBB9194'")
            conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (cid,))
            conn.commit()
        finally:
            conn.close()

    def test_service_call_complete_in_jobber_is_not_the_vendors_work_done(self):
        """Oct 2026 (Rosewood #14647): a service call Wettech goes out on, marked complete in Jobber the day it
        was made, isn't Work done - that waits for Wettech's report or bill."""
        conn = P._conn()
        try:
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, client_id, client_name, "
                         "created_at, start_at, completed_at, category) VALUES ('JRW14647', 'job', '14647', "
                         "'Service call - Lake Level is low', 'requires_invoicing', 'CRW', 'Rosewood HOA', "
                         "'2026-10-28T14:33:12Z', '2026-10-28T04:00:00Z', '2026-10-28T20:53:16Z', 'pump')")
            conn.commit()
        finally:
            conn.close()
        r = self.c.post('/pumps/api/jobber/items/JRW14647', json={'action': 'track'}).get_json()
        self.assertTrue(r['success'], r)
        conn = P._conn()
        try:
            cid = conn.execute("SELECT case_id FROM pump_jobber_items WHERE jobber_id='JRW14647'").fetchone()[0]
            row = conn.execute('SELECT vendor, steps FROM pump_cases WHERE id=?', (cid,)).fetchone()
            steps = json.loads(row['steps'])
            self.assertEqual(row['vendor'], 'Wettech')
            self.assertTrue((steps.get('client_approved') or {}).get('at'))
            self.assertFalse((steps.get('work_done') or {}).get('at'), 'Wettech still has to go out')
            conn.execute("DELETE FROM pump_jobber_items WHERE jobber_id='JRW14647'")
            conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (cid,))
            conn.commit()
        finally:
            conn.close()

    def test_draft_invoice_number_taken_by_another_invoice_is_flagged(self):
        """Oct 29 2026: Jobber gave the app's FGCU draft #37093, which Stoney Enterprises' invoice made a second
        earlier already had. The app checks the number and puts it on To do (and the job) to change in Jobber."""
        conn = P._conn()
        try:
            cid = P.create_case(conn, {'title': 'September Pump Maintenance', 'client_name': 'FGCU Dupcheck'}, 'Office')
            conn.execute("INSERT INTO pump_docs (kind, status, case_id, client_name, jobber, created_at) VALUES "
                         "('bill', 'done', ?, 'FGCU Dupcheck', ?, ?)",
                         (cid, json.dumps({'invoice_id': 'IFG', 'invoice_number': '37093', 'invoice_status': 'draft',
                                           'invoice_uri': 'https://jobber/i/fg', 'drafted_at': P._now_text()}), P._now_text()))
            conn.commit()
            saved = P.jobber_gql
            P.jobber_gql = lambda q, v=None: {'invoices': {'nodes': [
                {'id': 'IFG', 'invoiceNumber': '37093', 'client': {'name': 'FGCU - PGA program'}},
                {'id': 'IST', 'invoiceNumber': '37093', 'invoiceStatus': 'awaiting_payment', 'client': {'name': 'STONEY ENTERPRISES'}},
                {'id': 'IX', 'invoiceNumber': '370930', 'client': {'name': 'Other'}}]}}
            try:
                self.assertEqual(P.invoice_number_taken('37093', 'IFG')['client'], 'STONEY ENTERPRISES')
                self.assertIsNone(P.invoice_number_taken('370930', 'IX'))
                P.recheck_draft_numbers(conn)
            finally:
                P.jobber_gql = saved
            t = conn.execute("SELECT title, detail FROM pump_todos WHERE key='dup-number:IFG'").fetchone()
            self.assertIn('#37093', t['title'])
            self.assertIn('STONEY ENTERPRISES', t['detail'])
            self.assertTrue(conn.execute("SELECT 1 FROM pump_issues WHERE case_id=? AND kind='dup_number' AND resolved_at IS NULL",
                                         (cid,)).fetchone())
            conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (cid,))
            conn.commit()
        finally:
            conn.close()

    def test_service_call_lists_the_newest_jobs_first(self):
        """Service call (Oct 2026): with nothing typed, the most recently created Jobber jobs, newest first."""
        def fake(query, variables=None):
            return {'jobs': {'nodes': [
                {'id': 'J1', 'jobNumber': 14600, 'title': 'Old one', 'jobStatus': 'upcoming', 'createdAt': '2026-10-20T10:00:00Z',
                 'client': {'name': 'A'}},
                {'id': 'J2', 'jobNumber': 14650, 'title': 'Newest', 'jobStatus': 'upcoming', 'createdAt': '2026-10-26T09:00:00Z',
                 'client': {'name': 'B'}}]}}
        saved = (P.jobber_gql, P.jobber_status)
        P.jobber_gql, P.jobber_status = fake, (lambda: {'connected': True})
        try:
            j = self.c.get('/pumps/api/jobber/jobs').get_json()
        finally:
            P.jobber_gql, P.jobber_status = saved
        self.assertTrue(j['recent'])
        self.assertEqual([x['number'] for x in j['jobs']], ['14650', '14600'])

    def test_vendor_invoice_linking_search_field_restore(self):
        """Pump Manager (Oct 2026) couldn't link vendor bills to our invoices: the search missed #36995 (Pebblebrooke)
        and #36712, there was no field to type our invoice #, and a cancelled bill (#29183 Rosewood) couldn't come
        back. Linking never marks the vendor bill paid."""
        self.addCleanup(setattr, P, '_SCHEMA_CACHE', {})   # linking asks Jobber's schema (the vendor invoice's note)
        terms = []

        def fake(query, variables=None):
            terms.append((variables or {}).get('q'))
            if 'invoices(searchTerm' in query and (variables or {}).get('q') in ('Pebblebrook', '36995'):
                return {'invoices': {'nodes': [{'id': 'I36995', 'invoiceNumber': 36995, 'invoiceStatus': 'PAID',
                                                'subject': 'October Pump Maintenance', 'issuedDate': '2026-10-02',
                                                'amounts': {'total': 3850}, 'client': {'name': 'Pebblebrook HOA'},
                                                'jobs': {'nodes': [{'jobNumber': 8515, 'title': 'Quarterly', 'jobType': 'RECURRING'}]}}]}}
            return {'invoices': {'nodes': []}, 'jobs': {'nodes': []}, 'clients': {'nodes': []}}
        saved = P.jobber_gql
        P.jobber_gql = fake
        conn = P._conn()
        conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, client_name, total, created_at) "
                     "VALUES ('I36712', 'invoice', '36712', 'Invoice', 'paid', 'MIROMAR OUTLETS', 300, '2026-10-05')")
        conn.commit()
        conn.close()
        try:
            found = P.search_jobber_invoices('Pebblebrooke Quarterly Irrigation & Fountain Maint')
            self.assertIn('36995', [x['number'] for x in found], terms)
            self.assertEqual([x['number'] for x in P.search_jobber_invoices('36712')], ['36712'], 'synced, paid, by number')
            self.assertIn('36712', [x['number'] for x in P.search_jobber_invoices('Miromar')])
        finally:
            P.jobber_gql = saved
        # Cancelled by mistake, restored, then linked by typing our invoice #.
        self.extracts['b-rose.pdf'] = extraction('bill', '29183', client='Rosewood HOA', subtotal=550)
        b = self.upload('b-rose.pdf')
        self.c.post(f"/pumps/api/cases/{b['case_id']}/delete", json={'reason': 'mistake'})
        vi = lambda: {x['number']: x for x in self.c.get('/pumps/api/vendor_invoices?q=29183').get_json()['invoices']}['29183']
        self.assertEqual(vi()['state'], 'cancelled')
        r = self.c.post(f"/pumps/api/cases/{b['case_id']}/restore", json={}).get_json()
        self.assertTrue(r['success'], r)
        self.assertEqual(r['case']['status'], 'open')
        self.assertEqual(vi()['state'], 'not_invoiced')
        saved_find = P.find_invoice_by_number
        P.find_invoice_by_number = lambda n: {'id': 'I36816', 'invoiceNumber': 36816, 'invoiceStatus': 'paid',
                                              'amounts': {'total': 715}, 'client': {'id': 'CR', 'name': 'Rosewood'}}
        try:
            r = self.c.post(f"/pumps/api/cases/{b['case_id']}/jobber_invoice", json={'number': '36816'}).get_json()
        finally:
            P.find_invoice_by_number = saved_find
        self.assertTrue(r['success'], r)
        row = vi()
        self.assertEqual((row['state'], row['ours']['number'], row['paid_on']), ('invoiced', '36816', ''),
                         'linked - and not marked paid, even with our invoice paid')

    def test_invoice_of_another_jobber_client_is_refused_and_unlinked(self):
        """Oct 2026: Huntington Lakes Phase 3's job got the Master Association's invoice #37064. An invoice
        for another Jobber client is refused; one linked by mistake can be unlinked; the panel names the account."""
        self.extracts['b-hph3.pdf'] = extraction('bill', '29261', client='Huntington', subtotal=450)
        b = self.upload('b-hph3.pdf')
        conn = P._conn()
        try:
            conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, client_id, client_name) "
                         "VALUES ('JPH3', 'job', '14631', 'CPH3', 'Huntington Lakes Phase 3 C/O Cardinal Management')")
            conn.execute("UPDATE pump_cases SET jobber=? WHERE id=?",
                         (json.dumps({'job': {'id': 'JPH3', 'number': '14631'}}), b['case_id']))
            conn.commit()
        finally:
            conn.close()
        saved_find = P.find_invoice_by_number
        try:
            P.find_invoice_by_number = lambda n: {'id': 'IHM37064', 'invoiceNumber': 37064, 'invoiceStatus': 'awaiting_payment',
                                                  'amounts': {'total': 780}, 'client': {'id': 'CMAS', 'name': 'HUNTINGTON LAKES MASTER ASSOCIATION'}}
            r = self.c.post(f"/pumps/api/cases/{b['case_id']}/jobber_invoice", json={'number': '37064'}).get_json()
            self.assertFalse(r['success'])
            self.assertIn('MASTER', r['error'])
            P.find_invoice_by_number = lambda n: {'id': 'IHP3', 'invoiceNumber': 37100, 'invoiceStatus': 'draft',
                                                  'amounts': {'total': 600}, 'client': {'id': 'CPH3', 'name': 'Huntington Lakes Phase 3'}}
            r = self.c.post(f"/pumps/api/cases/{b['case_id']}/jobber_invoice", json={'number': '37100'}).get_json()
            self.assertTrue(r['success'], r)
        finally:
            P.find_invoice_by_number = saved_find
        r = self.c.post(f"/pumps/api/cases/{b['case_id']}/unlink_invoice", json={}).get_json()
        self.assertTrue(r['success'], r)
        c = self.c.get(f"/pumps/api/cases/{b['case_id']}").get_json()['case']
        self.assertFalse(c['jobber'].get('invoice'))
        self.assertFalse(c['sei_invoice_number'])
        self.assertFalse(c['vendor_paid_on'])
        self.assertNotIn('invoice_drafted', {k for k, v in (c.get('steps') or {}).items() if (v or {}).get('at')})
        self.assertFalse([d for d in c['docs'] if d['kind'] == 'bill' and d['jobber'].get('invoice_id')])
        self.assertEqual(c['account_name'], 'Huntington Lakes Phase 3 C/O Cardinal Management')
        conn = P._conn()
        try:
            conn.execute("DELETE FROM pump_jobber_items WHERE jobber_id IN ('JPH3', 'IHP3')")
            conn.commit()
        finally:
            conn.close()

    def test_grok_matches_a_bill_to_its_open_job(self):
        """Oct 2026: a vendor bill nothing else ties to a job (no PO, quote # or same email) is matched by Grok,
        from the work described, to the open job waiting on it - when it's confident. Otherwise a new item."""
        self.extracts['q-grok.pdf'] = extraction('quote', 'Q-881', client='Bayshore Commons HOA', subtotal=1800)
        q = self.upload('q-grok.pdf')
        asked = []

        class Resp:
            status_code = 200
            text = ''

            def __init__(self, body):
                self.body = body

            def json(self):
                return self.body
        answer = {'case_id': q['case_id'], 'confidence': 0.93, 'reason': 'Same check valve job at Bayshore'}
        saved = (P.XAI_API_KEY, P.http_requests.post)
        P.XAI_API_KEY = 'xai-test'

        def post(url, **kw):
            asked.append(kw)
            return Resp({'choices': [{'message': {'content': json.dumps(answer)}}]})
        P.http_requests.post = post
        try:
            self.extracts['b-grok1.pdf'] = extraction('bill', '29901', client='Pump station 2 - lakeside entrance',
                                                       subtotal=1800)
            b = self.upload('b-grok1.pdf')
            self.assertEqual(b['case_id'], q['case_id'], 'on the open job Grok named')
            sent = json.loads(asked[-1]['json']['messages'][1]['content'])
            self.assertIn(q['case_id'], [c['id'] for c in sent['open_jobs']])
            self.assertEqual(asked[-1]['headers']['Authorization'], 'Bearer xai-test')
            self.assertTrue(any('matched by Grok' in (e.get('detail') or '') + (e.get('action') or '')
                                for e in self.case(q['case_id'])['events']))
            # Not sure enough: a new item, as before.
            answer.update(confidence=0.4)
            self.extracts['b-grok2.pdf'] = extraction('bill', '29902', client='Somewhere Else Entirely', subtotal=90)
            b2 = self.upload('b-grok2.pdf')
            self.assertNotEqual(b2['case_id'], q['case_id'])
        finally:
            P.XAI_API_KEY, P.http_requests.post = saved

    def test_pump_manager_matches_vendor_invoices(self):
        """Oct 2026: each vendor invoice goes to Pump Manager with candidate Jobber jobs, invoices and quotes; its
        answer comes back to /assistant/match-reply. High confidence links it, the rest is a suggested match to
        accept or reject - and linking never marks the vendor bill paid."""
        self.addCleanup(setattr, P, '_SCHEMA_CACHE', {})
        self.extracts['b-pm1.pdf'] = extraction('bill', '29232', client='Pebblebrooke', subtotal=1700, tax=0)
        b = self.upload('b-pm1.pdf')
        self.extracts['b-pm2.pdf'] = extraction('bill', '29231', client='Miromar Outlets', subtotal=175, tax=0)
        b2 = self.upload('b-pm2.pdf')
        sent = []

        class Resp:
            status_code = 202
        saved = (P.PUMP_MANAGER_MATCH_URL, P.PUMP_MANAGER_MATCH_KEY, P.PUMP_APP_REPLY_TOKEN, P.http_requests.post,
                 P.pm_match_candidates, P.find_invoice_by_number)
        P.PUMP_MANAGER_MATCH_URL, P.PUMP_MANAGER_MATCH_KEY, P.PUMP_APP_REPLY_TOKEN = 'https://pm.example/match', 'mk', 'tok'
        P.http_requests.post = lambda url, **kw: sent.append((url, kw)) or Resp()
        P.pm_match_candidates = lambda doc: {'jobs': [{'job_number': '8515'}], 'invoices': [{'invoice_number': '36995'}],
                                             'quotes': []}
        P.find_invoice_by_number = lambda n: {'id': 'IPM' + n, 'invoiceNumber': int(n), 'invoiceStatus': 'paid',
                                              'amounts': {'total': 3850}, 'client': {'id': 'CP', 'name': 'Pebblebrook HOA'}}
        anon = A.app.test_client()
        doc = lambda i: self.c.get(f"/pumps/api/docs/{i}").get_json()['doc']
        try:
            body = P.pm_match_request(b['doc_id'])
            url, kw = sent[-1]
            self.assertEqual((url, kw['headers']['Authorization']), ('https://pm.example/match', 'Bearer mk'))
            for k in ('vendor_invoice_id', 'vendor', 'bill_number', 'date', 'amount', 'client', 'description', 'pdf_text'):
                self.assertIn(k, kw['json'])
            self.assertEqual((body['bill_number'], body['candidates']['invoices'][0]['invoice_number']), ('29232', '36995'))
            self.assertEqual(doc(b['doc_id'])['jobber']['pm_match']['state'], 'sent')
            reply = {'vendor_invoice_id': b['doc_id'], 'match_type': 'invoice', 'invoice_number': '36995',
                     'confidence': 'high', 'reason': 'Pebblebrook October maintenance'}
            self.assertEqual(anon.post('/pumps/api/assistant/match-reply', json=reply).status_code, 401)
            self.assertEqual(anon.post('/pumps/api/assistant/match-reply', json=reply,
                                       headers={'Authorization': 'Bearer nope'}).status_code, 401)
            r = anon.post('/pumps/api/assistant/match-reply', json=reply, headers={'Authorization': 'Bearer tok'}).get_json()
            self.assertTrue(r['linked'], r)
            case = self.case(b['case_id'])
            self.assertEqual(case['sei_invoice_number'], '36995')
            self.assertFalse(case.get('vendor_paid_on'), 'linked, not paid')
            self.assertEqual(doc(b['doc_id'])['jobber']['pm_match']['state'], 'linked')
            # Medium: a suggestion, accepted by a person.
            r = anon.post('/pumps/api/assistant/match-reply', headers={'Authorization': 'Bearer tok'},
                          json={'vendor_invoice_id': b2['doc_id'], 'match_type': 'invoice', 'invoice_number': '36712',
                                'confidence': 'medium', 'reason': 'Same client, October'}).get_json()
            self.assertTrue(r['suggested'], r)
            self.assertFalse(self.case(b2['case_id'])['sei_invoice_number'])
            self.assertEqual(doc(b2['doc_id'])['jobber']['pm_match']['match']['number'], '36712')
            r = self.c.post(f"/pumps/api/docs/{b2['doc_id']}/pm_match", json={'action': 'accept'}).get_json()
            self.assertTrue(r['success'], r)
            self.assertEqual(self.case(b2['case_id'])['sei_invoice_number'], '36712')
            self.assertFalse(self.case(b2['case_id']).get('vendor_paid_on'))
            # A garbled answer is an error, logged on the document; rejecting needs a suggestion.
            r = anon.post('/pumps/api/assistant/match-reply', headers={'Authorization': 'Bearer tok'},
                          json={'vendor_invoice_id': b2['doc_id'], 'match_type': 'thing', 'confidence': 'sure'})
            self.assertEqual(r.status_code, 400)
            self.assertEqual(doc(b2['doc_id'])['jobber']['pm_match']['state'], 'error')
            self.assertFalse(self.c.post(f"/pumps/api/docs/{b2['doc_id']}/pm_match", json={'action': 'reject'}).get_json()['success'])
            # Pump Manager down: the error is kept.
            def down(url, **kw):
                raise P.http_requests.ConnectionError('down')
            P.http_requests.post = down
            P.pm_match_request(b2['doc_id'])
            self.assertIn('Could not reach Pump Manager', doc(b2['doc_id'])['jobber']['pm_match']['error'])
        finally:
            (P.PUMP_MANAGER_MATCH_URL, P.PUMP_MANAGER_MATCH_KEY, P.PUMP_APP_REPLY_TOKEN, P.http_requests.post,
             P.pm_match_candidates, P.find_invoice_by_number) = saved

    def test_watercrest_is_water_crest(self):
        """Oct 2026: Wettech's "Watercrest @ Falling Waters" scored lowest against Jobber's "WATER CREST AT FALLING
        WATERS", so its report went on Falling Waters II. Words run together still match; the wrong pick is undone."""
        wc = P.similarity('Watercrest @ Falling Waters', 'WATER CREST AT FALLING WATERS')
        fw2 = P.similarity('Watercrest @ Falling Waters', 'FALLING WATERS II AT FALLING WATERS c/o GUARDIAN PROPERTY MANAGEMENT')
        self.assertEqual(wc, 1.0)
        self.assertGreater(wc - fw2, 0.3)
        self.assertEqual(P.pick_client([{'id': 'W', 'score': wc}, {'id': 'F', 'score': fw2}])['id'], 'W')
        conn = P._conn()
        conn.execute("INSERT INTO pump_site_aliases (place, area, client_id, client_name, job_id) VALUES "
                     "('Watercrest @ Falling Waters', '', ?, 'FALLING WATERS II', ?)", (P._FW2_CLIENT, P._FW2_JOB))
        conn.execute("INSERT INTO pump_docs (kind, client_name, file_name, status, jobber) VALUES "
                     "('report', 'Watercrest @ Falling Waters', '10-26 Watercrest.docx', 'filed', ?)",
                     (json.dumps({'note_id': 'N9', 'note_target': 'job', 'note_target_id': P._FW2_JOB}),))
        did = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
        conn.execute("DELETE FROM pump_state WHERE key='watercrest_fw2_oct26'")
        P._undo_watercrest_mismatch(conn.cursor(), P._now_text())
        conn.commit()
        self.assertIsNone(conn.execute("SELECT 1 FROM pump_site_aliases WHERE client_id=?", (P._FW2_CLIENT,)).fetchone())
        self.assertNotIn('note_id', json.loads(conn.execute('SELECT jobber FROM pump_docs WHERE id=?', (did,)).fetchone()[0]))
        conn.close()
        todos = self.c.get('/pumps/api/summary').get_json()['queue']['reports_to_log']
        self.assertIn(did, [d['id'] for d in todos])

    def test_done_on_the_to_do_list_ticks_the_job(self):
        """Oct 2026: done on the to-do list is done on the job - an invoice drafted straight in Jobber ticks
        "Draft invoice in Jobber", a report logged by hand ticks "Report logged in Jobber"."""
        self.extracts['b-sync.pdf'] = extraction('bill', '31901', client='Sync Lakes HOA', subtotal=400)
        b = self.upload('b-sync.pdf')
        q = lambda: self.c.get('/pumps/api/summary').get_json()['queue']
        self.assertIn(b['doc_id'], [d['id'] for d in q()['bills_to_draft']])
        self.c.patch(f"/pumps/api/cases/{b['case_id']}", json={'steps': {'invoice_drafted': '2026-10-15'}})
        self.assertNotIn(b['doc_id'], [d['id'] for d in q()['bills_to_draft']])
        conn = P._conn()
        conn.execute("INSERT INTO pump_docs (kind, client_name, file_name, status, case_id, jobber) "
                     "VALUES ('report', 'Sync Lakes HOA', 'r.docx', 'filed', ?, '{}')", (b['case_id'],))
        rid = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
        conn.commit()
        conn.close()
        self.assertIn(rid, [d['id'] for d in q()['reports_to_log']])
        r = self.c.post(f'/pumps/api/docs/{rid}/report_done').get_json()
        self.assertTrue(r['success'], r)
        self.assertNotIn(rid, [d['id'] for d in q()['reports_to_log']])
        self.assertTrue(self.case(b['case_id'])['steps']['report_logged'].get('at'))

    def test_report_goes_on_the_live_maintenance_job_not_an_old_service_call(self):
        """Cypress Legends (Oct 2026): the report went on archived "Service Call - Wttech PO243" instead of
        "Quarterly 500". Old one-offs are out; the item's own maintenance job comes first; a tie is asked."""
        old = {'id': 'A', 'title': 'Service Call - Wttech PO243', 'type': 'one_off', 'status': 'archived', 'created': '2025-06-17'}
        q500 = {'id': 'B', 'title': 'Quarterly 500', 'type': 'recurring', 'status': 'upcoming', 'created': '2021-04-05'}
        self.assertEqual(P.best_job_for_report([old, q500], [], 'Cypress Legends', '')['id'], 'B')
        m180 = {'id': 'M', 'title': 'Monthly 180', 'type': 'recurring', 'status': 'upcoming', 'created': '2025'}
        q300 = {'id': 'Q', 'title': 'Quarterly 300', 'type': 'recurring', 'status': 'upcoming', 'created': '2020'}
        self.assertIsNone(P.best_job_for_report([m180, q300], [], 'Honda', ''))
        t = P.resolve_report_target({'client_name': 'Cypress Legends'},
                                    {'category': 'maintenance', 'jobber': {'job': {'id': 'B', 'number': '940'}}})
        self.assertEqual((t['type'], t['id']), ('job', 'B'))

    def test_bills_to_pay_tab_and_one_email_to_christian(self):
        """Oct 2026: a Bills to pay tab - every unpaid vendor bill by vendor; one invoiced to the client can be
        paid; the ticked ones go to Christian in one email with the bills attached."""
        self.extracts['b-pay1.pdf'] = extraction('bill', '40001', client='Pay Lakes HOA', subtotal=500)
        self.extracts['b-pay2.pdf'] = extraction('bill', '40002', client='Wait Pines HOA', subtotal=300)
        b1, b2 = self.upload('b-pay1.pdf'), self.upload('b-pay2.pdf')
        self.c.patch(f"/pumps/api/cases/{b1['case_id']}", json={'sei_invoice_number': '37001'})
        j = self.c.get('/pumps/api/bills_to_pay').get_json()
        bills = {b['case_id']: b for g in j['vendors'] for b in g['bills']}
        self.assertTrue(bills[b1['case_id']]['payable'], bills[b1['case_id']])
        self.assertFalse(bills[b2['case_id']]['payable'])
        self.assertIn('not invoiced', bills[b2['case_id']]['why'])
        count = lambda: self.c.get('/pumps/api/summary').get_json()['queue']['bills_to_pay_count']
        before = count()
        self.assertGreaterEqual(before, 1)
        e = self.c.post('/pumps/api/bills_to_pay/email', json={'case_ids': [b1['case_id'], b2['case_id']]}).get_json()['email']
        self.assertEqual(e['count'], 1)
        self.assertIn('#40001', e['body'])
        self.assertNotIn('#40002', e['body'])
        sent = []
        saved, env = P.graph_send, os.environ.get('CHRISTIAN_EMAIL')
        P.graph_send = lambda to, subject, html, atts=None, sender=None: sent.append((to, subject, atts))
        os.environ['CHRISTIAN_EMAIL'] = 'christian@example.com'
        try:
            r = self.c.post('/pumps/api/bills_to_pay/email', json={'case_ids': [b1['case_id']], 'send': True}).get_json()
        finally:
            P.graph_send = saved
            if env is None:
                os.environ.pop('CHRISTIAN_EMAIL', None)
            else:
                os.environ['CHRISTIAN_EMAIL'] = env
        self.assertTrue(r['success'], r)
        self.assertEqual((r['sent'], sent[0][0]), (1, 'christian@example.com'))
        self.assertEqual(count(), before - 1, 'sent to Christian: off the badge')
        # Sent to Christian = paid (Oct 19 2026): off the list, in Old vendor bills, saying it was emailed.
        j = self.c.get('/pumps/api/bills_to_pay').get_json()
        self.assertNotIn(b1['case_id'], {b['case_id'] for g in j['vendors'] for b in g['bills']})
        old = {b['case_id']: b for b in j['paid']}
        self.assertEqual(old[b1['case_id']]['paid_on'], P._today().isoformat())
        self.assertTrue(old[b1['case_id']]['emailed_at'])
        self.assertIn(b2['case_id'], {b['case_id'] for g in j['vendors'] for b in g['bills']}, 'not sent: still to pay')

    def test_bills_to_pay_auto_email_weekdays(self):
        """Nov 2026, the office: the bills in the "Pay vendors" to-do go to Christian by themselves - one email each
        weekday from 8am, marked paid like Send; not on weekends, once a day, and not when switched off."""
        from datetime import datetime as _dt
        self.extracts['b-auto1.pdf'] = extraction('bill', '40991', client='Auto Lakes HOA', subtotal=250)
        b = self.upload('b-auto1.pdf')
        self.c.patch(f"/pumps/api/cases/{b['case_id']}", json={'sei_invoice_number': '37091'})
        sent = []
        saved, env = P.graph_send, os.environ.get('CHRISTIAN_EMAIL')
        P.graph_send = lambda to, subject, html, atts=None, sender=None: sent.append((to, subject))
        os.environ['CHRISTIAN_EMAIL'] = 'christian@example.com'
        day = P._today()
        while day.weekday() > 4:
            day = day.fromordinal(day.toordinal() - 1)
        sat = day
        while sat.weekday() != 5:
            sat = sat.fromordinal(sat.toordinal() + 1)
        key = f"auto_pay_email:{day.isoformat()}"
        try:
            self.assertIsNone(P._scheduled_pay_email(_dt(sat.year, sat.month, sat.day, 9)), 'not on a Saturday')
            self.assertIsNone(P._scheduled_pay_email(_dt(day.year, day.month, day.day, 7)), 'not before 8am')
            self.assertTrue(self.c.post('/pumps/api/bills_to_pay/auto', json={'on': False}).get_json()['success'])
            self.assertIsNone(P._scheduled_pay_email(_dt(day.year, day.month, day.day, 9)), 'switched off')
            self.assertFalse(self.c.get('/pumps/api/bills_to_pay').get_json()['auto'])
            self.c.post('/pumps/api/bills_to_pay/auto', json={'on': True})
            P._state_set(key, None)
            r = P._scheduled_pay_email(_dt(day.year, day.month, day.day, 9))
            self.assertIn(b['case_id'], r['case_ids'])
            self.assertEqual(sent[0][0], 'christian@example.com')
            self.assertIsNone(P._scheduled_pay_email(_dt(day.year, day.month, day.day, 10)), 'once a day')
            self.assertEqual(len(sent), 1)
            j = self.c.get('/pumps/api/bills_to_pay').get_json()
            self.assertNotIn(b['case_id'], {x['case_id'] for g in j['vendors'] for x in g['bills']})
            self.assertTrue({x['case_id']: x for x in j['paid']}[b['case_id']]['emailed_at'])
        finally:
            P.graph_send = saved
            P._state_set(key, None)
            P._state_set('auto_pay_email', None)
            if env is None:
                os.environ.pop('CHRISTIAN_EMAIL', None)
            else:
                os.environ['CHRISTIAN_EMAIL'] = env

    def test_no_follow_up_before_the_parts_can_be_in(self):
        """Dec 2026, Lee Memorial well 6: "Delivery: 7-10 days" and a follow-up came before the parts could be in. No
        follow-up until the lead time has passed from when the approved quote went to Wettech - a date Tom gave
        inside that window doesn't bring it forward; after it, the usual follow-up."""
        self.assertEqual([P.parts_lead_days(x) for x in ('7-10 days', '2-3 weeks', '1 month', 'a few weeks', '')],
                         [10, 21, 30, 21, None])
        conn = P._conn()
        cid = P.create_case(conn, {'title': 'Stuck pump well', 'client_name': 'Leadtime Memorial'}, 'test')
        for k in ('assessment', 'vendor_quote', 'client_quote', 'client_approved', 'scheduled'):
            P._set_step(conn, cid, k, at='2026-11-18', by='test')
        conn.execute("UPDATE pump_cases SET parts_lead='7-10 days', jobber=? WHERE id=?",
                     (json.dumps({'quote_to_vendor_at': '2026-11-20 09:00:00'}), cid))
        P.log_vendor_follow(conn, cid, 'test', who='Tom', said='waiting on it to be scheduled', expect_by='2026-11-25',
                            today=date(2026, 11, 21))
        conn.commit()
        conn.close()
        try:
            c = self.case(cid)
            self.assertEqual(c['stage'], 'work_done')
            ch = P.vendor_chase(c, today=date(2026, 11, 26))
            self.assertEqual(ch['state'], 'waiting', ch)
            self.assertEqual(ch['parts_in_by'], '2026-11-30')
            self.assertEqual(ch['check_on'], '2026-12-01')
            self.assertIn('parts take 7-10 days', ch['reason'])
            self.assertEqual(P.vendor_chase(c, today=date(2026, 12, 1))['state'], 'follow_up')
            # No lead time: as before (the day after the date Tom gave).
            c2 = {**c, 'parts_lead': ''}
            self.assertEqual(P.vendor_chase(c2, today=date(2026, 11, 26))['state'], 'follow_up')
        finally:
            conn = P._conn()
            conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (cid,))
            conn.commit()
            conn.close()

    def test_bill_paid_on_vendor_invoices_sheet_is_not_sent(self):
        """Dec 8 2026: never email Christian a bill that's already paid - the Vendor Invoices sheet's row for it (Wet
        Tec #40881) has a Bill.com date: not ready to pay, says why, and the single pay email refuses it."""
        self.extracts['b-wbpaid.pdf'] = extraction('bill', '40881', client='Sheetpaid Lakes HOA', subtotal=200)
        b = self.upload('b-wbpaid.pdf')
        self.c.patch(f"/pumps/api/cases/{b['case_id']}", json={'sei_invoice_number': '37881'})
        conn = P._conn()
        tab = conn.execute("INSERT INTO vib_tabs (label, position) VALUES ('DEC 2026 TEST', 999)").lastrowid
        conn.execute("INSERT INTO vib_rows (tab_id, position, vendor, inv_no, bill_com) VALUES (?, 1, 'WET TEC', '40881', "
                     "'12/05/2026')", (tab,))
        conn.commit()
        conn.close()
        saved, env = P.graph_send, os.environ.get('CHRISTIAN_EMAIL')
        sent = []
        P.graph_send = lambda *a, **k: sent.append(a)
        os.environ['CHRISTIAN_EMAIL'] = 'christian@example.com'
        try:
            row = next(x for g in self.c.get('/pumps/api/bills_to_pay').get_json()['vendors'] for x in g['bills']
                       if x['case_id'] == b['case_id'])
            self.assertFalse(row['ready'])
            self.assertIn('already paid - in Bill.com 12/05/2026', row['why'])
            r = self.c.post(f"/pumps/api/cases/{b['case_id']}/pay_email/send", json={})
            self.assertEqual(r.status_code, 400)
            self.assertIn('already paid', r.get_json()['error'])
            self.assertEqual(sent, [])
            # Another vendor's #40881 is not this one.
            conn = P._conn()
            self.assertIsNone(P.workbook_paid(conn, 'Gulfshore', '40881'))
            conn.close()
        finally:
            P.graph_send = saved
            if env is None:
                os.environ.pop('CHRISTIAN_EMAIL', None)
            else:
                os.environ['CHRISTIAN_EMAIL'] = env
            conn = P._conn()
            conn.execute('DELETE FROM vib_rows WHERE tab_id=?', (tab,))
            conn.execute('DELETE FROM vib_tabs WHERE id=?', (tab,))
            conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (b['case_id'],))
            conn.commit()
            conn.close()

    def test_bill_emailed_to_christian_only_once(self):
        """Dec 1 2026: Christian got the same bills twice - both app workers sent the 8am email, and our own email read
        back from the PO@ mailbox put its bills on the list again. A bill emailed once is never emailed again (even
        back on an unpaid item), the day is claimed before sending, a failed send can go next time, and our pay
        emails are never read as vendor bills."""
        from datetime import datetime as _dt
        self.extracts['b-once1.pdf'] = extraction('bill', '40771', client='Once Lakes HOA', subtotal=200)
        b = self.upload('b-once1.pdf')
        self.c.patch(f"/pumps/api/cases/{b['case_id']}", json={'sei_invoice_number': '37771'})
        sent = []
        saved, env = P.graph_send, os.environ.get('CHRISTIAN_EMAIL')
        os.environ['CHRISTIAN_EMAIL'] = 'christian@example.com'
        day = P._today()
        while day.weekday() > 4:
            day = day.fromordinal(day.toordinal() - 1)
        nxt = day.fromordinal(day.toordinal() + 1)
        while nxt.weekday() > 4:
            nxt = nxt.fromordinal(nxt.toordinal() + 1)
        keys = [f"auto_pay_email:{d.isoformat()}" for d in (day, nxt)]
        try:
            # a send that fails: not recorded, goes next time
            def boom(*a, **k):
                raise RuntimeError('Graph down')
            P.graph_send = boom
            for k in keys:
                P._state_set(k, None)
            self.assertIsNone(P._scheduled_pay_email(_dt(day.year, day.month, day.day, 9)))
            self.assertFalse([k for k in P.pay_emailed() if k.endswith('#40771')])
            P.graph_send = lambda to, subject, html, atts=None, sender=None: sent.append(subject)
            r = P._scheduled_pay_email(_dt(day.year, day.month, day.day, 10))
            self.assertIn(b['case_id'], r['case_ids'])
            self.assertIsNone(P._scheduled_pay_email(_dt(day.year, day.month, day.day, 10)), 'the day is claimed')
            self.assertTrue([k for k in P.pay_emailed() if k.endswith('#40771')])
            # back on the list unpaid (read again from our own email, or Undo paid): never emailed again
            conn = P._conn()
            conn.execute('UPDATE pump_cases SET vendor_paid_on=NULL WHERE id=?', (b['case_id'],))
            conn.commit()
            conn.close()
            row = next(x for g in self.c.get('/pumps/api/bills_to_pay').get_json()['vendors'] for x in g['bills']
                       if x['case_id'] == b['case_id'])
            self.assertFalse(row['ready'])
            self.assertIn('already emailed to Christian', row['why'])
            self.assertIsNone(P._scheduled_pay_email(_dt(nxt.year, nxt.month, nxt.day, 9)))
            self.assertEqual(len(sent), 1, 'sent once')
            with self.assertRaises(ValueError):
                P.send_bills_to_pay([b['case_id']], 'test')
            self.assertEqual(len(sent), 1)
            for subj in ('Vendor bills to pay - 3 bills, $600.00', 'RE: Vendor bills to pay - 2 bills, $856.00',
                         'Please pay Wettech invoice #29386'):
                self.assertTrue(P.PAY_EMAIL_SUBJECT.search(subj), subj)
            self.assertFalse(P.PAY_EMAIL_SUBJECT.search('Invoice 29400 from Water Equipment Technologies'))
        finally:
            P.graph_send = saved
            for k in keys:
                P._state_set(k, None)
            if env is None:
                os.environ.pop('CHRISTIAN_EMAIL', None)
            else:
                os.environ['CHRISTIAN_EMAIL'] = env
            conn = P._conn()
            conn.execute("UPDATE pump_cases SET status='cancelled' WHERE id=?", (b['case_id'],))
            conn.commit()
            conn.close()

    def test_big_bill_waits_for_the_client_to_pay(self):
        """The office (Oct 2026): a vendor bill over $1,500 isn't good to pay until our Jobber invoice shows paid -
        invoiced isn't enough. Smaller ones still go once invoiced."""
        self.extracts['b-big1.pdf'] = extraction('bill', '40041', client='Big Lakes HOA', subtotal=1679.35, tax=100.76)
        self.extracts['b-small1.pdf'] = extraction('bill', '40042', client='Small Pines HOA', subtotal=500)
        big, small = self.upload('b-big1.pdf'), self.upload('b-small1.pdf')
        for b, num in ((big, '37101'), (small, '37102')):
            conn = P._conn()
            conn.execute('UPDATE pump_cases SET jobber=?, sei_invoice_number=? WHERE id=?',
                         (json.dumps({'invoice': {'id': 'I' + num, 'number': num, 'status': 'awaiting_payment'}}), num,
                          b['case_id']))
            conn.commit()
            conn.close()
        row = lambda b: {x['case_id']: x for g in self.c.get('/pumps/api/bills_to_pay').get_json()['vendors']
                         for x in g['bills']}[b['case_id']]
        self.assertFalse(row(big)['payable'])
        self.assertIn('paid once the client pays our invoice #37101', row(big)['why'])
        self.assertTrue(row(small)['payable'])
        conn = P._conn()
        conn.execute('UPDATE pump_cases SET jobber=? WHERE id=?',
                     (json.dumps({'invoice': {'id': 'I37101', 'number': '37101', 'status': 'paid'}}), big['case_id']))
        conn.commit()
        conn.close()
        self.assertTrue(row(big)['payable'], 'the client paid')

    def test_ok_a_bill_to_pay_now(self):
        """Wild Blue (Oct 2026): report-only, billed through the monthly irrigation contract - no invoice to link,
        and it shouldn't wait for the month's end. OK it by hand: payable, and in the email to Christian."""
        self.extracts['b-ok1.pdf'] = extraction('bill', '40031', client='Okay Waters HOA', subtotal=250)
        b = self.upload('b-ok1.pdf')
        row = lambda: {x['case_id']: x for g in self.c.get('/pumps/api/bills_to_pay').get_json()['vendors']
                       for x in g['bills']}[b['case_id']]
        self.assertFalse(row()['payable'])
        r = self.c.post('/pumps/api/bills_to_pay/pay_ok', json={'case_ids': [b['case_id']]}).get_json()
        self.assertTrue(r['success'], r)
        self.assertTrue(row()['payable'])
        self.assertIn("OK'd to pay now", row()['why'])
        e = self.c.post('/pumps/api/bills_to_pay/email', json={'case_ids': [b['case_id']]}).get_json()['email']
        self.assertIn('#40031', e['body'])
        self.c.post('/pumps/api/bills_to_pay/pay_ok', json={'case_ids': [b['case_id']], 'undo': True})
        self.assertFalse(row()['payable'])

    def test_bills_wait_five_business_days(self):
        """The office (Oct 2026): a vendor bill isn't ready to pay - not ticked, not in Christian's email - until
        5 business days after we got it, however soon it's invoiced or OK'd."""
        self.extracts['b-wait1.pdf'] = extraction('bill', '40095', client='Waitfield Pines HOA', subtotal=400)
        b = self.upload('b-wait1.pdf')
        conn = P._conn()
        conn.execute("UPDATE pump_docs SET created_at='2026-10-23 09:00:00', email_date='' WHERE case_id=?", (b['case_id'],))
        conn.commit()
        conn.close()
        row = lambda: {x['case_id']: x for g in self.c.get('/pumps/api/bills_to_pay').get_json()['vendors']
                       for x in g['bills']}[b['case_id']]
        saved_wait, saved_today = P.PAY_WAIT_DAYS, P._today
        P.PAY_WAIT_DAYS = 5
        try:
            P._today = lambda: date(2026, 10, 23)    # got it on a Friday, OK'd the same day
            self.c.post('/pumps/api/bills_to_pay/pay_ok', json={'case_ids': [b['case_id']]})
            r = row()
            self.assertTrue(r['payable'])
            self.assertFalse(r['ready'])
            self.assertEqual((r['received'], r['email_on']), ('2026-10-23', '2026-10-30'))
            e = self.c.post('/pumps/api/bills_to_pay/email', json={'case_ids': [b['case_id']]}).get_json()
            self.assertNotIn('#40095', (e.get('email') or {}).get('body', ''))
            P._today = lambda: date(2026, 10, 29)
            self.assertFalse(row()['ready'], 'Thursday: 4 business days')
            P._today = lambda: date(2026, 10, 30)
            self.assertTrue(row()['ready'])
            e = self.c.post('/pumps/api/bills_to_pay/email', json={'case_ids': [b['case_id']]}).get_json()
            self.assertIn('#40095', e['email']['body'])
            # Not payable (the OK undone): not ready, whatever the date.
            self.c.post('/pumps/api/bills_to_pay/pay_ok', json={'case_ids': [b['case_id']], 'undo': True})
            self.assertFalse(row()['ready'])
        finally:
            P.PAY_WAIT_DAYS, P._today = saved_wait, saved_today

    def test_hold_a_bill_not_ok_to_pay(self):
        """Homewood Suites (Oct 2026): invoiced, so payable - but the office says not OK to pay. Held: not
        payable, off the email to Christian, the note shown. Lifting the hold makes it payable again."""
        self.extracts['b-hold1.pdf'] = extraction('bill', '40091', client='Holdfast Pines HOA', subtotal=500)
        b = self.upload('b-hold1.pdf')
        conn = P._conn()
        conn.execute('UPDATE pump_cases SET jobber=?, sei_invoice_number=? WHERE id=?',
                     (json.dumps({'invoice': {'id': 'I37201', 'number': '37201', 'status': 'draft'}}), '37201',
                      b['case_id']))
        conn.commit()
        conn.close()
        row = lambda: {x['case_id']: x for g in self.c.get('/pumps/api/bills_to_pay').get_json()['vendors']
                       for x in g['bills']}[b['case_id']]
        self.assertTrue(row()['payable'])
        r = self.c.post('/pumps/api/bills_to_pay/hold',
                        json={'case_ids': [b['case_id']], 'note': 'issue with the well'}).get_json()
        self.assertTrue(r['success'], r)
        self.assertFalse(row()['payable'])
        self.assertTrue(row()['held'])
        self.assertIn('not OK to pay', row()['why'])
        self.assertIn('issue with the well', row()['why'])
        e = self.c.post('/pumps/api/bills_to_pay/email', json={'case_ids': [b['case_id']]}).get_json()
        self.assertNotIn('#40091', (e.get('email') or {}).get('body', ''))
        self.c.post('/pumps/api/bills_to_pay/hold', json={'case_ids': [b['case_id']], 'undo': True})
        self.assertTrue(row()['payable'])
        self.assertFalse(row()['held'])

    def test_irrigation_quote_items_dropped(self):
        """Oct 19 2026: The Reserve @ Estero #8443 (valve boxes, a gate valve) was made an item - irrigation work for
        Install. Cancelled once, the quote ignored, its to-do done; a pump quote's item is left."""
        conn = P._conn()
        try:
            ids = []
            for jid, title in (('Q8443X', 'Estimate to replace broken valve boxes and a gate valve'),
                               ('Q8445X', 'Proposal to replace the float switch')):
                cid = P.create_case(conn, {'title': title, 'client_name': 'Barrington Cove'}, 'test', source='jobber')
                conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, title, status, case_id) "
                             "VALUES (?, 'quote', ?, ?, 'approved', ?)", (jid, jid[1:5], title, cid))
                P.add_todo(conn, f'quote-to-job:{cid}', P.quote_to_job_title('Barrington Cove', jid[1:5]), '', {'case_id': cid})
                ids.append(cid)
            conn.execute("DELETE FROM pump_state WHERE key='drop_irrigation_quotes_oct26'")
            P._drop_irrigation_quotes(conn.cursor(), P._now_text())
            conn.commit()
            ign = conn.execute("SELECT ignored FROM pump_jobber_items WHERE jobber_id='Q8443X'").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(self.case(ids[0])['status'], 'cancelled')
        self.assertEqual(ign, 1)
        self.assertEqual(self.case(ids[1])['status'], 'open')
        titles = [t['title'] for t in self.c.get('/pumps/api/summary').get_json()['queue']['todos']]
        self.assertFalse(any('8443' in t for t in titles))

    def test_bills_emailed_before_are_paid(self):
        """Oct 19 2026: bills already emailed to Christian before sending meant paid - marked paid on the day they
        were emailed, once, into Old vendor bills. A failed send isn't."""
        self.extracts['b-sent1.pdf'] = extraction('bill', '40021', client='Sent Lakes HOA', subtotal=200)
        self.extracts['b-sent2.pdf'] = extraction('bill', '40022', client='Failed Pines HOA', subtotal=100)
        b1, b2 = self.upload('b-sent1.pdf'), self.upload('b-sent2.pdf')
        conn = P._conn()
        try:
            P._state_set(f"pay_email:{b1['case_id']}", {'at': '2026-10-17 09:00', 'by': 'Simon', 'sent': True}, conn=conn)
            P._state_set(f"pay_email:{b2['case_id']}", {'at': '2026-10-17 09:00', 'by': 'Simon', 'error': 'x'}, conn=conn)
            conn.execute("DELETE FROM pump_state WHERE key='paid_once_emailed_oct26'")
            P._paid_once_emailed(conn.cursor(), P._now_text())
            conn.commit()
        finally:
            conn.close()
        j = self.c.get('/pumps/api/bills_to_pay/paid_list?q=4002').get_json()
        paid = {b['case_id']: b for b in j['paid']}
        self.assertEqual(paid[b1['case_id']]['paid_on'], '2026-10-17')
        self.assertNotIn(b2['case_id'], paid)

    def test_mark_selected_bills_paid(self):
        """Oct 2026: tick bills on the Bills to pay tab and mark them all paid in one click."""
        self.extracts['b-paid1.pdf'] = extraction('bill', '40011', client='Paid Lakes HOA', subtotal=500)
        self.extracts['b-paid2.pdf'] = extraction('bill', '40012', client='Paid Pines HOA', subtotal=300)
        b1, b2 = self.upload('b-paid1.pdf'), self.upload('b-paid2.pdf')
        # Paid 10 days ago - inside the 60-day "recently paid" list whatever today is (was a fixed Oct 16 2026).
        recent = (P._today() - P.timedelta(days=10)).isoformat()
        r = self.c.post('/pumps/api/bills_to_pay/paid', json={'case_ids': [b1['case_id'], b2['case_id']],
                                                              'paid_on': recent}).get_json()
        self.assertEqual(r['marked'], 2, r)
        left = {b['case_id'] for g in self.c.get('/pumps/api/bills_to_pay').get_json()['vendors'] for b in g['bills']}
        self.assertFalse({b1['case_id'], b2['case_id']} & left)
        case = self.c.get(f"/pumps/api/cases/{b1['case_id']}").get_json()
        self.assertEqual((case.get('case') or case).get('vendor_paid_on'), recent)
        self.assertFalse(self.c.post('/pumps/api/bills_to_pay/paid', json={'case_ids': []}).get_json().get('success', True))
        # Marked paid by mistake: it's in the recently paid list, and Undo puts it back.
        j = self.c.get('/pumps/api/bills_to_pay').get_json()
        paid = {b['case_id']: b for b in j['paid']}
        self.assertEqual(paid[b2['case_id']]['bill_number'], '40012')
        self.assertEqual(sorted(r['case_ids']), sorted([b1['case_id'], b2['case_id']]))
        u = self.c.post('/pumps/api/bills_to_pay/unpaid', json={'case_ids': [b2['case_id']]}).get_json()
        self.assertEqual(u['unmarked'], 1, u)
        j = self.c.get('/pumps/api/bills_to_pay').get_json()
        left = {b['case_id'] for g in j['vendors'] for b in g['bills']}
        self.assertIn(b2['case_id'], left)
        self.assertNotIn(b1['case_id'], left)
        self.assertNotIn(b2['case_id'], {b['case_id'] for b in j['paid']})

    def test_our_invoices_are_in_whole_dollars(self):
        """Carlisle (Oct 2026): $1,506.69 on our invoice - rounded up to the dollar, no cents."""
        bill = {'kind': 'bill', 'client_name': 'Carlisle', 'subtotal': 1158.99, 'description': 'Field service to check '
                'out pump station', 'line_items': [{'name': 'Service', 'description': 'Field service', 'amount': 1158.99}]}
        saved = P.jobber_status
        P.jobber_status = lambda: {'connected': False}
        try:
            sugg = P.invoice_suggestion(bill, {})
        finally:
            P.jobber_status = saved
        self.assertEqual([li['unit_price'] for li in sugg['line_items']], [1507.0])
        self.assertEqual(P.whole_dollars([{'unit_price': 250.0}, {'unit_price': 99.01}])[1]['unit_price'], 100.0)
        self.assertEqual(P.whole_dollars([{'unit_price': 250.0}])[0]['unit_price'], 250.0)

    def test_send_quote_todo_links_the_jobber_quote(self):
        """Sanctuary at Blue Heron (Oct 2026): "Send quote" opens our quote in Jobber, like "Send invoice"."""
        conn = P._conn()
        conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, status, web_uri) "
                     "VALUES ('Q9196', 'quote', '9196', 'draft', 'https://secure.getjobber.com/quotes/9196')")
        conn.commit()
        c = P._with_quote_link(conn, {'id': 1, 'jobber': {'quote': {'id': 'Q9196', 'number': '9196'}}})
        self.assertEqual(c['jobber']['quote']['uri'], 'https://secure.getjobber.com/quotes/9196')
        self.assertEqual(P._with_quote_link(conn, {'id': 2, 'jobber': {}}), {'id': 2, 'jobber': {}})
        conn.close()

    def test_account_note_shows_where_the_invoice_is_drafted(self):
        """Evergreen (Oct 2026): "Attach the report in Jobber but don't send the pump report - only report the
        gallons used for the north and south pumps" shows on the Draft invoice to-do and window."""
        conn = P._conn()
        conn.execute("UPDATE pump_maint_accounts SET active=1 WHERE name='Evergreen (Bradenton)'")
        conn.commit()
        conn.close()
        self.extracts['b-ever.pdf'] = extraction('bill', '29301', client='Evergreen c/o Access Difference', subtotal=100)
        b = self.upload('b-ever.pdf')
        todo = [d for d in self.c.get('/pumps/api/summary').get_json()['queue']['bills_to_draft'] if d['id'] == b['doc_id']]
        self.assertTrue(todo, 'on the Draft invoice list')
        self.assertIn('gallons used for the north and south pumps', todo[0]['account_note'])
        doc = self.c.get(f"/pumps/api/docs/{b['doc_id']}").get_json()['doc']
        self.assertIn("don't send the pump report", doc['account_note'])

    def test_evergreen_invoice_carries_the_flow_meter_readings(self):
        """Evergreen's job #1450 says "TAKE MONTHLY READING OF PUMP FLOW METERS AND NOTE ON INVOICE": the
        invoice line reads like the office's September #36362 - the job's description, "OCTOBER PUMP
        MAINTENANCE", then each pump's reading in gallons from that month's report."""
        from docx import Document
        d = Document()
        for loc, gal in (('North Pump', '230512870'), ('South Pump', '113401552')):
            for t in ('Water Equipment Technologies of Southwest Florida LLC', 'IRRIGATION PUMP SYSTEM REPORT'):
                d.add_paragraph(t)
            t = d.add_table(rows=2, cols=4)
            t.rows[0].cells[2].text, t.rows[0].cells[3].text = 'DATE', '10-2-2026'
            for cell, text in zip(t.rows[1].cells, ('CUSTOMER', 'Stahlman England', 'LOCATION', loc)):
                cell.text = text
            t = d.add_table(rows=1, cols=3)
            for cell, text in zip(t.rows[0].cells, ('√', 'CHECK & RECORD FLOW METER READINGS', gal)):
                cell.text = text
        buf = io.BytesIO()
        d.save(buf)
        rep = P.ingest_document('10-26 Evergreen.docx', buf.getvalue(), source='email', actor='email scan',
                                email={'uid': 'ev-1', 'from': 'office@wettec.biz', 'subject': 'Inv 29301'})
        self.assertEqual(rep['kind'], 'report', rep)
        case = dict(P._conn().execute('SELECT * FROM pump_cases WHERE id=?', (rep['case_id'],)).fetchone())
        job = {'id': 'J1450', 'number': '1450', 'title': 'Monthly Pump 250', 'uri': '', 'total': 250.0,
               'status': 'active', 'type': 'recurring', 'property_label': '',
               'instructions': 'TAKE MONTHLY READING OF PUMP FLOW METERS AND NOTE ON INVOICE.',
               'line_items': [{'name': 'MONTHLY PUMP PROGRAM', 'description': 'SITE LOCATION: Evergreen of Manatee County',
                               'quantity': 1, 'unit_price': 250.0, 'taxable': False}]}
        bill = {'kind': 'bill', 'client_name': case['client_name'], 'subtotal': 100.0, 'doc_date': '2026-10-10',
                'description': 'Monthly pump maintenance for OCTOBER 2026', 'line_items': []}
        saved = (P.jobber_status, P.invoice_client, P.recurring_jobs, P.job_detail)
        P.jobber_status = lambda: {'connected': True}
        P.invoice_client = lambda doc, case=None: 'CE'
        P.recurring_jobs = lambda cid: [{'id': 'J1450', 'number': '1450', 'title': job['title'], 'status': 'active'}]
        P.job_detail = lambda jid: job
        try:
            sugg = P.invoice_suggestion(bill, {**case, 'category': 'maintenance'})
        finally:
            P.jobber_status, P.invoice_client, P.recurring_jobs, P.job_detail = saved
        self.assertEqual(sugg['line_items'][0]['description'],
                         'SITE LOCATION: Evergreen of Manatee County\n\nOCTOBER PUMP MAINTENANCE\n\n'
                         'North Pump - FLOW METER READINGS 230512870 GALLONS\n'
                         'South Pump - FLOW METER READINGS 113401552 GALLONS')
        self.assertEqual(sugg['line_items'][0]['unit_price'], 250.0)

    def test_two_station_report_two_notes_and_two_invoices(self):
        """The Carlisle (Greenscapes, Oct 2026): one Wettech report with an Entrance page and an Exit page.
        Each station has its own recurring job (#3249 Entrance, #3250 Exit): each page is its own note on its
        own job, and the bill is invoiced once on each job."""
        self.as_if_clicked()   # the Jobber mechanics, as when a person clicks its button
        from docx import Document
        d = Document()
        for loc, when, extra in (('Entrance', '10-2-2026', 'CHECK HYDRO-PNEUMATIC TANKS'),
                                 ('Exit', '10-14-2026', 'GREASE MOTOR BEARINGS')):
            for t in ('Water Equipment Technologies of Southwest Florida LLC', 'IRRIGATION PUMP SYSTEM REPORT'):
                d.add_paragraph(t)
            t = d.add_table(rows=2, cols=4)
            t.rows[0].cells[2].text, t.rows[0].cells[3].text = 'DATE', when
            for cell, text in zip(t.rows[1].cells, ('CUSTOMER', 'The Carlisle Naples', 'LOCATION', loc)):
                cell.text = text
            t = d.add_table(rows=1, cols=2)
            t.rows[0].cells[0].text, t.rows[0].cells[1].text = '√', extra
        d.add_paragraph('COMMENTS: Repaired suction pipe')
        buf = io.BytesIO()
        d.save(buf)
        rep = P.ingest_document('10-26 The Carlisle Naples.docx', buf.getvalue(), source='email', actor='email scan',
                                email={'uid': 'carl-1', 'from': 'office@wettec.biz', 'subject': 'Inv 29204'})
        self.assertEqual(rep['kind'], 'report', rep)
        doc = self.c.get(f"/pumps/api/docs/{rep['doc_id']}").get_json()['doc']
        secs = P.report_sections(doc)
        self.assertEqual([(s['location'], s['date']) for s in secs], [('Entrance', '10-2-2026'), ('Exit', '10-14-2026')])
        self.assertTrue(any('HYDRO' in l for l in secs[0]['lines']))
        self.assertFalse(any('GREASE' in l or 'suction' in l for l in secs[0]['lines']))
        self.assertTrue(any('suction' in l for l in secs[1]['lines']))
        self.assertTrue(any('10-14-2026' in l for l in secs[1]['lines']), "the Exit page's own date row")
        self.assertEqual([s['location'] for s in doc['sections']], ['Entrance', 'Exit'])
        jobs = [{'id': 'J3249', 'number': 3249, 'title': 'Quarterly Pump 300.00', 'status': 'requires_invoicing',
                 'type': 'recurring', 'property_label': '6495 Carlisle Court, The Carlisle Naples- Pump #2 Entrance'},
                {'id': 'J3250', 'number': 3250, 'title': 'Quarterly Pump 300.00', 'status': 'upcoming',
                 'type': 'recurring', 'property_label': '6945 Carlisle Court, The Carlisle Naples- Pump #1 Exit'},
                {'id': 'J9', 'number': 9, 'title': 'Quarterly Pump', 'status': 'active', 'type': 'recurring',
                 'property_label': '1 Other Way, Main Entrance Villas'}]

        class Jobber(FakeJobber):
            n = 0

            def __call__(self, query, variables=None):
                if 'invoiceCreate(' in query or 'invoiceCreate ' in query or 'mutation PumpsInvoice' in query:
                    pass
                out = super().__call__(query, variables)
                if 'invoiceCreate' in out:
                    Jobber.n += 1
                    out['invoiceCreate']['invoice'].update(id=f'INV{Jobber.n}', invoiceNumber=36900 + Jobber.n)
                if 'jobCreateNote' in out:
                    out['jobCreateNote']['jobNote']['id'] = f"NOTE-{variables['id']}"
                return out
        fake = Jobber()
        # Remembered from the last time the office logged it - with the job it picked then (the Exit's).
        P.save_site_alias('The Carlisle Naples', '', 'CG', 'Greenscapes', '', '', 'test', 'tester', job_id='J3250',
                          job_label='#3250 Quarterly Pump 300.00')
        saved = (P.jobber_gql, P.jobber_status, P.recurring_jobs, P.job_detail, P.client_records, P.complete_visit_for_bill)
        P.jobber_gql, P.jobber_status = fake, (lambda: {'connected': True})
        P.recurring_jobs = lambda cid: jobs
        P.job_detail = lambda jid: {**next(j for j in jobs if j['id'] == jid), 'uri': '', 'instructions': '',
                                    'line_items': [{'name': 'Quarterly Pump', 'description': '', 'quantity': 1,
                                                    'unit_price': 300.0, 'taxable': False}]}
        P.client_records = lambda cid, kind: []
        P.complete_visit_for_bill = lambda doc, case, job, actor='system': None
        try:
            res = P.auto_log_report(rep['doc_id'])
            self.assertEqual(len(res['sections']), 2, res)
            # (The fake refuses attachments, so each note is retried without the file.)
            notes = [v for q, v in fake.calls if 'jobCreateNote' in q and 'attachments' not in v['input']]
            self.assertEqual([v['id'] for v in notes], ['J3249', 'J3250'])
            tried = [v for q, v in fake.calls if 'jobCreateNote' in q and 'attachments' in v['input']]
            self.assertTrue(all(' - ' in t['input']['attachments'][0]['fileName'] for t in tried) or not tried)
            self.assertTrue(notes[0]['input']['message'].startswith('October Pump Report - Entrance'))
            self.assertTrue(notes[1]['input']['message'].startswith('October Pump Report - Exit'))
            self.assertIn('Repaired suction pipe', notes[1]['input']['message'])
            self.assertNotIn('suction', notes[0]['input']['message'])
            row = P._conn().execute('SELECT status, jobber FROM pump_docs WHERE id=?', (rep['doc_id'],)).fetchone()
            self.assertEqual(row['status'], 'done')
            self.assertEqual(set(json.loads(row['jobber'])['sections']), {'0', '1'})
            # The bill: an invoice on each station's job.
            self.extracts['b-carl.pdf'] = extraction('bill', '29204', client='The Carlisle Naples', subtotal=400)
            b = self.upload('b-carl.pdf')   # drafted by itself as it comes in
            again = P.draft_site_invoices(b['doc_id'], 'tester')
        finally:
            (P.jobber_gql, P.jobber_status, P.recurring_jobs, P.job_detail, P.client_records,
             P.complete_visit_for_bill) = saved
        self.assertEqual(again, {'invoices': []}, 'both made - nothing drafted twice')
        made = [v['input'] for q, v in fake.calls if 'invoiceCreate' in q and 'Note' not in q]
        self.assertEqual([m['jobId'] for m in made], ['J3249', 'J3250'])
        self.assertIn('Entrance', made[0]['subject'])
        self.assertIn('Exit', made[1]['subject'])
        bj = json.loads(P._conn().execute('SELECT jobber FROM pump_docs WHERE id=?', (b['doc_id'],)).fetchone()['jobber'])
        self.assertEqual(bj['invoice_id'], 'INV1')
        self.assertEqual([x['invoice_id'] for x in bj['site_invoices']], ['INV2'])
        # Not flagged as duplicates of each other.
        conn = P._conn()
        for i in (1, 2):
            conn.execute("INSERT OR REPLACE INTO pump_jobber_items (jobber_id, kind, number, status, total, client_id, "
                         "client_name, created_at) VALUES (?, 'invoice', ?, 'draft', 300, 'CG', 'Greenscapes', ?)",
                         (f'INV{i}', str(36900 + i), P._today().isoformat()))
        self.assertFalse([k for k in P.duplicate_jobber_invoices(conn) if 'INV1' in k and 'INV2' in k])
        conn.rollback()
        conn.close()

    def test_draft_invoice_not_sent_is_a_send_invoice_todo(self):
        """Sunshine Lake Park (Oct 2026): invoice #36869 drafted, but the job sat on "Report logged" (the report
        went in on another item), so the draft wasn't on the To do list at all."""
        self.extracts['b-sun.pdf'] = extraction('bill', '39301', client='Sunshine Lake Park Tests', subtotal=100)
        b = self.upload('b-sun.pdf')
        conn = P._conn()
        row = conn.execute('SELECT steps, jobber FROM pump_cases WHERE id=?', (b['case_id'],)).fetchone()
        steps = {**json.loads(row['steps'] or '{}'), **{k: {'at': '2026-10-16'} for k in
                 ('vendor_quote', 'client_quote', 'client_approved', 'scheduled', 'work_done', 'vendor_bill',
                  'bill_checked', 'invoice_drafted')}, 'report_logged': {}}
        j = {**json.loads(row['jobber'] or '{}'), 'invoice': {'id': 'I36869', 'number': '36869', 'status': 'draft',
                                                              'uri': 'https://secure.getjobber.com/invoices/36869'}}
        conn.execute("UPDATE pump_cases SET steps=?, jobber=?, sei_invoice_number=?, stage='report_logged' WHERE id=?",
                     (json.dumps(steps), json.dumps(j), '36869', b['case_id']))
        conn.commit()
        conn.close()
        self.assertEqual(self.case(b['case_id'])['stage'], 'report_logged')
        send = lambda: [c['id'] for c in self.c.get('/pumps/api/summary').get_json()['queue']['ready_to_close']]
        self.assertIn(b['case_id'], send())
        # Sent from Jobber: off the list.
        self.c.patch(f"/pumps/api/cases/{b['case_id']}", json={'steps': {'closed': '2026-10-16'}})
        self.assertNotIn(b['case_id'], send())

    def test_report_with_another_name_joins_its_bills_item(self):
        """Char Co McGuire Pk (Oct 2026): the report's name didn't match the bill's "Sunshine Lake Park", so it
        made an item of its own ("Waiting on bill") while the bill's item sat on "Log the report in Jobber".
        Logged on the same Jobber job, the report joins the bill's item: one item, on Send invoice."""
        self.extracts['b-sunj.pdf'] = extraction('bill', '39401', client='Sunshine Join Park', subtotal=150)
        b = self.upload('b-sunj.pdf')
        conn = P._conn()
        row = conn.execute('SELECT steps, jobber FROM pump_cases WHERE id=?', (b['case_id'],)).fetchone()
        steps = {**json.loads(row['steps'] or '{}'), **{k: {'at': '2026-10-16'} for k in
                 ('vendor_quote', 'client_quote', 'client_approved', 'scheduled', 'work_done', 'vendor_bill',
                  'bill_checked', 'invoice_drafted')}, 'report_logged': {}}
        j = {**json.loads(row['jobber'] or '{}'), 'job': {'id': 'J541', 'number': '541'},
             'invoice': {'id': 'I36870', 'number': '36870', 'status': 'draft'}}
        conn.execute("UPDATE pump_cases SET steps=?, jobber=?, stage='report_logged' WHERE id=?",
                     (json.dumps(steps), json.dumps(j), b['case_id']))
        conn.commit()
        conn.close()
        rep = self.upload('10-26 Char Co McGuire Pk.docx', make_report(customer='Char Co McGuire Pk Join'))
        self.assertNotEqual(rep['case_id'], b['case_id'], 'a different name: its own item at first')
        conn = P._conn()
        conn.execute('UPDATE pump_docs SET jobber=? WHERE id=?',
                     (json.dumps({'note_id': 'N1', 'note_target': 'job', 'note_target_id': 'J541'}), rep['doc_id']))
        conn.commit()
        conn.close()
        q = self.c.get('/pumps/api/summary').get_json()['queue']
        self.assertEqual(self.case(rep['case_id'])['status'], 'cancelled')
        c = self.case(b['case_id'])
        self.assertIn(rep['doc_id'], [d['id'] for d in c['docs']])
        self.assertTrue(c['steps']['report_logged'].get('at'))
        self.assertIn(b['case_id'], [x['id'] for x in q['ready_to_close']])
        listed = [x['id'] for k, v in q.items() if isinstance(v, list) for x in v if isinstance(x, dict) and 'stage' in x]
        self.assertNotIn(rep['case_id'], listed)

    def test_report_and_bill_in_one_email_share_an_item(self):
        """The report and its bill came in one email: the report goes on the bill's item, whatever its name."""
        self.extracts['b-mail.pdf'] = extraction('bill', '39402', client='Mailed Lake Park', subtotal=150)
        b = P.ingest_document('b-mail.pdf', b'%PDF-1.4 fake b-mail', source='email', actor='email scan',
                              email={'uid': 'one-mail-1', 'from': 'office@wettec.biz', 'subject': 'Inv 39402'})
        r = P.ingest_document('10-26 Char Co Mail Pk.docx', make_report(customer='Char Co Mail Pk'), source='email',
                              actor='email scan', email={'uid': 'one-mail-1', 'from': 'office@wettec.biz',
                                                         'subject': 'Inv 39402'})
        self.assertEqual(r['case_id'], b['case_id'], (r, b))

    def test_quote_already_made_in_jobber_is_not_waiting_on_a_quote(self):
        """Autumn Woods (Oct 2026): the report asked for a surge protector and flow meters, and the items said
        "waiting on quote" - but quotes #9181, #9161 and #9159 were already out to the client. The quote for the
        same work (and the same pump) is linked: waiting on the client, not on a quote."""
        conn = P._conn()
        for jid, num, title, status in (
                ('QAW9181', '9181', 'Estimate to install a Surge Protector- Pump #2/Club House', 'awaiting_response'),
                ('QAW9161', '9161', 'Estimate to install a Flow Meter - Pump #2/Club House', 'awaiting_response'),
                ('QAW9159', '9159', 'Estimate to install a 4" Flow Meter- Pump #1', 'awaiting_response'),
                ('QAW8677', '8677', 'Estimate to replace the 8" Orival Stainless Steel Filter', 'awaiting_response'),
                ('QAW9047', '9047', 'Irrigation - ICC2 Controller & Decoder Installation', 'converted')):
            conn.execute("INSERT OR REPLACE INTO pump_jobber_items (jobber_id, kind, number, title, status, client_id, "
                         "client_name, total, created_at, updated_at, web_uri) VALUES (?, 'quote', ?, ?, ?, 'CAWT', "
                         "'AUTUMN TESTWOODS HOA COMMUNITY', 1000, '2026-10-09', '2026-10-14', '')",
                         (jid, num, title, status))
        mk = lambda title: P.create_case(conn, {'title': title, 'category': 'repair',
                                                'client_name': 'Autumn Testwoods HOA Community',
                                                'opened_on': '2026-10-16'}, 'tester')
        surge = mk('Autumn Testwoods HOA Community - Quote needed for a surge protector at pump #2')
        meter1 = mk('Autumn Testwoods HOA Community - Recommend a flow meter on Pump #1')
        valve = mk('Autumn Testwoods HOA Community - Quote needed to replace the check valve')
        conn.commit()
        P.reconcile_quote_waits(conn)
        conn.commit()
        quote = lambda cid: (json.loads(conn.execute('SELECT jobber FROM pump_cases WHERE id=?', (cid,)).fetchone()[0]
                                        or '{}').get('quote') or {}).get('number')
        self.assertEqual(quote(surge), '9181')
        self.assertEqual(quote(meter1), '9159', 'pump #1, not the pump #2 meter')
        self.assertIsNone(quote(valve), 'nothing in Jobber for a check valve - still waiting on a quote')
        conn.close()
        self.assertEqual(self.case(surge)['stage'], 'client_approved', 'quote out: waiting on the client')
        self.assertEqual(self.case(valve)['stage'], 'vendor_quote')

    def test_quote_goes_on_the_item_waiting_for_it_not_the_report_visit(self):
        """Banyan Bay (Oct 2026): the report made a maintenance item (the visit, done) and, from its comments, an
        item waiting on a quote. Wettech's quote then went on the older report item, not the one waiting on it."""
        conn = P._conn()
        visit = P.create_case(conn, {'title': 'Irrigation Pump System Report - Banyan Testbay', 'category': 'maintenance',
                                     'client_name': 'Banyan Testbay', 'vendor': 'Wettech', 'opened_on': '2026-10-16'}, 'x')
        P._set_step(conn, visit, 'work_done', at='2026-10-16')
        waiting = P.create_case(conn, {'title': 'Banyan Testbay - COMMENTS: Input line reactor bad', 'category': 'repair',
                                       'client_name': 'Banyan Testbay', 'site': 'Banyan Testbay', 'vendor': 'Wettech',
                                       'opened_on': '2026-10-16'}, 'x')
        conn.commit()
        conn.close()
        self.extracts['q-banyan.pdf'] = extraction('quote', '', client='Banyan Testbay', subtotal=1150)
        q = self.upload('q-banyan.pdf')
        self.assertEqual(q['case_id'], waiting, (q, visit, waiting))

    def test_quote_a_service_an_account_does_not_have(self):
        """Oct 2026: on Accounts, a grey Pump / Filter / SCADA means the account doesn't have it - click to draft
        the quote in Jobber, worded like the office's past quotes (Turn Leaf #8746, Coconut Landing #9162,
        Morton Grove #8903)."""
        name = next(a['name'] for a in self.c.get('/pumps/api/accounts').get_json()['accounts']
                    if a['active'] and not (a.get('scada') or {}).get('active'))
        saved = (P.jobber_status, P.search_clients, P.pick_client, P.client_jobs, P.jobber_gql)
        P.jobber_status = lambda: {'connected': True}
        P.search_clients = lambda n, limit=8: [{'id': 'CX', 'name': name}]
        P.pick_client = lambda c: c[0] if c else None
        P.client_jobs = lambda cid: {'properties': [{'id': 'PX', 'label': '1 Lake Way'}], 'jobs': []}
        fake = FakeJobber()
        P.jobber_gql = fake
        try:
            d = self.c.get(f'/pumps/api/accounts/service_quote?name={name}&kind=scada').get_json()
            self.assertTrue(d['success'], d)
            self.assertEqual((d['client']['id'], d['property_id']), ('CX', 'PX'))
            self.assertEqual(d['line_items'][0]['unit_price'], 600.0)
            self.assertIn('SCADA', d['line_items'][0]['description'])
            p = self.c.get(f'/pumps/api/accounts/service_quote?name={name}&kind=pump').get_json()
            self.assertIn('Grease motor bearings', p['line_items'][0]['description'])
            self.assertEqual(p['title'], 'Quarterly Pump Maintenance')
            f = self.c.get(f'/pumps/api/accounts/service_quote?name={name}&kind=filter').get_json()
            self.assertIn('certified diver', f['line_items'][0]['description'])
            no_price = self.c.post('/pumps/api/accounts/service_quote', json={
                'name': name, 'kind': 'filter', 'client_id': 'CX', 'property_id': 'PX',
                'line_items': [{'name': 'X', 'description': 'Y', 'quantity': 1}]}).get_json()
            self.assertFalse(no_price['success'])
            r = self.c.post('/pumps/api/accounts/service_quote', json={
                'name': name, 'kind': 'scada', 'client_id': 'CX', 'property_id': 'PX', 'title': d['title'],
                'line_items': d['line_items']}).get_json()
            self.assertTrue(r['success'], r)
            self.assertEqual(r['quote']['number'], '812')
            made = [v for q, v in fake.calls if 'quoteCreate(' in q][-1]['attributes']
            self.assertEqual((made['clientId'], made['propertyId']), ('CX', 'PX'))
        finally:
            P.jobber_status, P.search_clients, P.pick_client, P.client_jobs, P.jobber_gql = saved
        todos = self.c.get('/pumps/api/summary').get_json()['queue']['todos']
        self.assertTrue(any(t['title'].startswith('Send the SCADA quote #812') for t in todos))

    def test_service_call_is_the_start_of_the_work(self):
        """Woodmere (Oct 2026): a service call booked in Jobber (#14592 "Pump Service call") is the start of the
        work, not a quote - followed from its job number, or linked to an item that's already here."""
        conn = P._conn()
        conn.execute("INSERT OR REPLACE INTO pump_jobber_items (jobber_id, kind, number, title, status, job_type, client_id, "
                     "client_name, property_label, created_at, start_at, web_uri, category) VALUES ('JSC1', 'job', "
                     "'14592', 'Pump Service call', 'today', 'one_off', 'CW', 'WOODMERE LAKE CLUB ASSN.', "
                     "'5650 Woodmere Lake Circle', '2026-10-19 15:02:08', '2026-10-19', '', 'pump')")
        conn.commit()
        conn.close()
        r = self.c.post('/pumps/api/service_call', json={'number': '#14592'}).get_json()
        self.assertTrue(r['success'], r)
        c = self.case(r['case_id'])
        self.assertEqual(c['stage'], 'scheduled', 'approved, waiting for Wettech to schedule it - no quote (Oct 29 2026: '
                                                  "the Jobber visit date isn't Wettech's)")
        self.assertTrue(c['steps']['client_approved'].get('at'))
        self.assertFalse(c['chase']['parts_wait'], 'no quote, no parts')
        self.assertEqual(c['chase']['last_at'], c['steps']['client_approved']['at'], 'Wettech asked when it was booked')
        self.assertTrue(c['steps']['vendor_quote'].get('na'))
        self.assertEqual(c['jobber']['job']['number'], '14592')
        again = self.c.post('/pumps/api/service_call', json={'number': '14592'}).get_json()
        self.assertEqual((again['case_id'], again.get('already')), (r['case_id'], True))
        # Linking a job to an item already here, as a service call.
        j = self.c.post('/pumps/api/cases', json={'title': 'Pump not running', 'client_name': 'Linkjob Lakes'}).get_json()
        cid = j.get('case_id') or j['case']['id']
        conn = P._conn()
        conn.execute("INSERT OR REPLACE INTO pump_jobber_items (jobber_id, kind, number, title, status, created_at, "
                     "start_at, category) VALUES ('JSC2', 'job', '14600', 'Check pump', 'upcoming', '2026-10-19', '2026-10-21', 'pump')")
        conn.commit()
        conn.close()
        r = self.c.post(f'/pumps/api/cases/{cid}/jobber_job', json={'number': '14600', 'service_call': True}).get_json()
        self.assertTrue(r['success'], r)
        self.assertEqual(self.case(cid)['stage'], 'scheduled')

    def test_gulfshore_bill_billed_with_the_pump_service(self):
        """Magnolia Falls (Oct 2026): Jordan's Gulfshore filter cleaning is billed with the pump service - no quote,
        no invoice of its own. On our Jobber invoice to the client: Christian's to pay. Not yet: a to-do says so."""
        ex = extraction('bill', '2497', client='Magnolia Falls Gulftest', subtotal=125, tax=0,
                        items=[{'name': 'Filter cleaning', 'description': 'Filter is in good physical condition',
                                'quantity': 1, 'unit_price': 125, 'amount': 125, 'taxable': False, 'is_tax': False}])
        ex.update(vendor='Gulfshore', doc_date='2026-10-16', description='Filter cleaning')
        self.extracts['Invoice_2497_from_Gulfshore_Yacht_Service_LLC.pdf'] = ex
        saved = (P.jobber_status, P.invoice_client, P.client_records, P.invoices_named)
        P.jobber_status = lambda: {'connected': True}
        P.invoice_client = lambda doc, case=None: 'CMF'
        P.client_records = lambda cid, kind: []
        P.invoices_named = lambda name, lo, hi, client_id=None, labels=(): []
        try:
            r = P.ingest_document('Invoice_2497_from_Gulfshore_Yacht_Service_LLC.pdf', b'%PDF-1.4 gulf 2497',
                                  source='email', actor='email scan',
                                  email={'uid': 'gs-2497', 'from': 'gulfshoreyachts@gmail.com',
                                         'subject': 'New payment request from Gulfshore Yacht Service LLC - invoice 2497'})
            self.assertEqual(r['kind'], 'bill', r)
            c = self.case(r['case_id'])
            self.assertEqual((c['category'], c['vendor']), ('diver', 'Gulfshore'))
            self.assertFalse(r.get('auto_invoice'), 'no invoice of its own')
            q = self.c.get('/pumps/api/summary').get_json()['queue']
            self.assertNotIn(r['doc_id'], [d['id'] for d in q['bills_to_draft']])
            self.assertTrue(any(t['title'].startswith('Gulfshore invoice #2497') and 'not billed out' in t['title'] for t in q['todos']))
            vi = {x['number']: x for x in self.c.get('/pumps/api/vendor_invoices?q=2497').get_json()['invoices']}
            self.assertEqual(vi['2497']['state'], 'not_invoiced')
            # The pump service invoice is made (#36870 wasn't in the client's own list - found by name): billed
            # out, Christian's to pay, the to-do done.
            P.invoices_named = lambda name, lo, hi, client_id=None, labels=(): [
                {'id': 'IMF', 'number': '37555', 'status': 'awaiting_payment', 'total': 450.0,
                 'created': '2026-10-17', 'uri': ''}] if 'Magnolia' in name and lo <= '2026-10-17' <= hi else []
            P.check_all_diver_bills()
        finally:
            P.jobber_status, P.invoice_client, P.client_records, P.invoices_named = saved
        q = self.c.get('/pumps/api/summary').get_json()['queue']
        self.assertFalse(any(t['title'].startswith('Gulfshore invoice #2497') for t in q['todos']))
        bills = {b['case_id']: b for g in self.c.get('/pumps/api/bills_to_pay').get_json()['vendors'] for b in g['bills']}
        self.assertTrue(bills[r['case_id']]['payable'], bills[r['case_id']])
        self.assertEqual(self.case(r['case_id'])['sei_invoice_number'], '37555')

    def test_gulfshore_bill_read_without_claude(self):
        """Rosewood #2498 (Oct 2026): read without Claude, the client came out as a line of Jordan's note
        ("condition and seems to be functioning") with no number or date, so the invoice that went out was never
        found. Number from the file name, the date, the account the bill names; one already filed is put right."""
        name = 'Invoice_2498_from_Gulfshore_Yacht_Service_LLC.pdf'
        # Jordan's QuickBooks layout: the site on the line above "Bill to" (us) or on the Bill to line itself,
        # his own label at the start of the note, the number only in the file name.
        text = ('INVOICE\nGulfshore Yacht Service LLC gulfshore@example.com\n100 Example Dr +1 (239) 555-0100\n'
                'Naples, FL 34120 example.com\nBill to Ship to\nBarrington, Somewhere Barrington, Somewhere\n'
                '1 Example Way 1 Example Way\nInvoice details\nInvoice date: 10/16/2026\n'
                '# Date Product or service Description Qty Rate Amount\n'
                '1. 10/15/2026 Filter cleaning Barrington. Filter is in good physical 2 $62.50 $125.00\n'
                'condition and seems to be functioning\nproperly\nTotal $125.00\nWays to pay\n')
        x = P._regex_extract(text, 'gulfshoreyachts@gmail.com', 'New payment request from Gulfshore Yacht Service LLC', name)
        self.assertEqual((x['doc_number'], x['doc_date'], x['total']), ('2498', '2026-10-15', 125.0))
        self.assertEqual((x['client_name'], x['site']), ('Barrington', 'Barrington, Somewhere'), 'as Jordan writes it')
        self.assertEqual([(i['quantity'], i['unit_price'], i['amount']) for i in x['line_items']], [(2.0, 62.5, 125.0)])
        self.assertTrue(x['line_items'][0]['description'].endswith('functioning properly'))
        above = text.replace('Naples, FL 34120 example.com\n', 'Naples, FL 34120 example.com\nBanyan Bay\n').replace(
            'Barrington, Somewhere Barrington, Somewhere', 'Stahlman-England Stahlman-England').replace(
            'cleaning Barrington.', 'cleaning Banyan Bay.')
        self.assertEqual(P._regex_extract(above, 'gulfshore@example.com', '', name)['client_name'], 'Banyan Bay')
        # Filed before the fix with the note as the client: read again on the next check, the to-do put right.
        self.texts[name] = text
        saved = (P.jobber_status, P.invoice_client, P.client_records, P.invoices_named, P._regex_extract)
        P._regex_extract = lambda t, sender='', subject='', filename='': {
            **saved[4](t, sender, subject, ''),
            'client_name': 'condition and seems to be functioning', 'doc_number': '', 'doc_date': ''}
        P.jobber_status = lambda: {'connected': True}
        P.invoice_client = lambda doc, case=None: 'CBC' if 'Barrington' in (case or {}).get('client_name', '') else None
        P.client_records = lambda cid, kind: [{'id': 'IBC', 'number': '36816', 'status': 'awaiting_payment',
                                               'total': 450.0, 'created': '2026-10-15', 'uri': ''}] if cid == 'CBC' else []
        P.invoices_named = lambda name, lo, hi, client_id=None, labels=(): []
        try:
            r = P.ingest_document(name, b'%PDF-1.4 gulf 2498', source='email', actor='email scan',
                                  email={'uid': 'gs-2498', 'from': 'gulfshoreyachts@gmail.com',
                                         'subject': 'New payment request from Gulfshore Yacht Service LLC'})
            self.assertEqual(self.case(r['case_id'])['client_name'], 'condition and seems to be functioning')
            P._regex_extract = saved[4]
            P.check_all_diver_bills()
        finally:
            P.jobber_status, P.invoice_client, P.client_records, P.invoices_named, P._regex_extract = saved
        c = self.case(r['case_id'])
        self.assertIn('Barrington Cove', c['client_name'], 'Jordan\'s "Barrington" is the Barrington Cove account')
        self.assertIn('#2498', c['title'])
        self.assertEqual(c['sei_invoice_number'], '36816')
        q = self.c.get('/pumps/api/summary').get_json()['queue']
        self.assertFalse(any('functioning' in t['title'] for t in q['todos']))

    def test_gulfshore_label_with_a_typo(self):
        """Sanctuary @ Blue Heron #2500 (Oct 2026): Jordan wrote "Sanctruary @ Blue Heron" with "Blue Heron
        (Sanctuary)" above Bill to - the account all the same, and on our October pump service invoice."""
        name = 'Invoice_2500_from_Gulfshore_Yacht_Service_LLC.pdf'
        self.texts[name] = ('INVOICE\nGulfshore Yacht Service LLC gulfshore@example.com\n'
                            '100 Example Dr +1 (239) 555-0100\nNaples, FL 34120 example.com\nBlue Heron (Sanctuary)\n'
                            'Bill to Ship to\nStahlman-England Stahlman-England\n706 Haven Drive 706 Haven Drive\n'
                            'Invoice details\nInvoice date: 10/16/2026\n'
                            '# Date Product or service Description Qty Rate Amount\n'
                            '1. 10/15/2026 Filter cleaning Sanctruary @ Blue Heron. Filter is in 3 $100.00 $300.00\n'
                            'good physical condition and seems to\nbe functioning properly\nTotal $300.00\n')
        saved = (P.jobber_status, P.search_clients, P.client_records, P.invoices_named, P._claude_extract)
        P._claude_extract = lambda *a, **k: None
        P.jobber_status = lambda: {'connected': True}
        P.search_clients = lambda q: [{'id': 'CSBH', 'name': 'SANCTUARY AT BLUE HERON', 'score': 1.0, 'is_lead': False}]
        P.client_records = lambda cid, kind: [{'id': 'ISBH', 'number': '36861', 'status': 'awaiting_payment',
                                               'total': 550.0, 'created': '2026-10-15', 'uri': ''}] if cid == 'CSBH' else []
        P.invoices_named = lambda *a, **k: []
        try:
            r = P.ingest_document(name, b'%PDF-1.4 gulf 2500', source='email', actor='email scan',
                                  email={'uid': 'gs-2500', 'from': 'gulfshore@example.com',
                                         'subject': 'New payment request from Gulfshore Yacht Service LLC'})
            P.check_all_diver_bills()
        finally:
            P.jobber_status, P.search_clients, P.client_records, P.invoices_named, P._claude_extract = saved
        c = self.case(r['case_id'])
        self.assertEqual(c['client_name'], 'Sanctuary @ Blue Heron')
        self.assertEqual((c['vendor_bill_number'], c['sei_invoice_number']), ('2500', '36861'))
        # #36861 was already sent (Rosewood #36816, Oct 2026): closed, not a "Send invoice" to-do.
        self.assertEqual(c['status'], 'closed')
        q = self.c.get('/pumps/api/summary').get_json()['queue']
        self.assertNotIn(r['case_id'], [x['id'] for x in q['ready_to_close']])
        bills = {b['case_id']: b for g in self.c.get('/pumps/api/bills_to_pay').get_json()['vendors'] for b in g['bills']}
        self.assertTrue(bills[r['case_id']]['payable'])

    def test_gulfshore_lake_account_and_invoice_by_label(self):
        """Falling Waters II #2495 (Oct 2026): filed on the pump account "Falling Waters II - Watercrest", looked for
        under the wrong client, and #36834 to "FALLING WATERS II AT FALLING WATERS c/o GUARDIAN" passed over. The lake
        account by Jordan's label; an invoice whose client starts with his label counts - not Magnolia Falls @
        Falling Waters'."""
        self.assertTrue(P._names_with('FALLING WATERS II AT FALLING WATERS c/o GUARDIAN PROPERTY MANAGEMENT', 'Falling Waters II'))
        self.assertFalse(P._names_with('Magnolia Falls @ Falling Waters C/O Sandcastle', 'Falling Waters II'))
        self.assertFalse(P._names_with('FALLING WATERS III', 'Falling Waters II'))
        conn = P._conn()
        try:
            self.assertEqual(P.diver_client(conn, {'client_name': 'Falling Waters II', 'site': ''})[0], 'Falling Waters II')
        finally:
            conn.close()
        nodes = [{'id': 'I36834', 'invoiceNumber': 36834, 'invoiceStatus': 'awaiting_payment', 'createdAt': '2026-10-15T15:00:00Z',
                  'jobberWebUri': '', 'amounts': {'total': 315}, 'client': {'id': 'CFW2', 'name': 'FALLING WATERS II AT FALLING '
                                                                             'WATERS c/o GUARDIAN PROPERTY MANAGEMENT'}},
                 {'id': 'I36870', 'invoiceNumber': 36870, 'invoiceStatus': 'awaiting_payment', 'createdAt': '2026-10-16T15:00:00Z',
                  'jobberWebUri': '', 'amounts': {'total': 450}, 'client': {'id': 'CMF', 'name': 'Magnolia Falls @ Falling Waters'}}]
        saved = P.jobber_gql
        P.jobber_gql = lambda q, v=None: {'invoices': {'nodes': nodes}}
        try:
            got = P.invoices_named('Falling Waters II - Watercrest', '2026-10-05', '2026-11-29', 'CWATERCREST',
                                   labels=('Falling Waters II', ''))
        finally:
            P.jobber_gql = saved
        self.assertEqual([r['number'] for r in got], ['36834'])

    def test_bill_finds_its_job_by_quote_amount_or_station(self):
        """Huntington Lakes #29218 (Oct 2026): "Huntington Lakes - Collier County", $1,679.35 + tax = $1,780.11 for a control box
        on pump station #6 - an item of its own ("came before its quote") while "Huntington #6 - Check out #6 pump station"
        held Wettech's $1,780.11 quote, with #5 open too. Its job by the quote's amount, else the station; one already
        filed on its own is moved and the empty item cancelled."""
        conn = P._conn()
        try:
            five = P.create_case(conn, {'title': 'Check out #5 pump station', 'client_name': 'Oakbrook #5'}, 'test')
            six = P.create_case(conn, {'title': 'Check out #6 pump station', 'client_name': 'Oakbrook #6'}, 'test')
            P._apply(conn, six, {'vendor_quote_amount': 1679.35, 'vendor_quote_total': 1780.11})
            P._set_step(conn, six, 'vendor_quote', at='2026-10-01', by='test')
            conn.commit()
        finally:
            conn.close()
        items = [{'name': 'Control box', 'description': 'Furnished and installed new 10 HP deluxe control box on Oakbrook '
                  'Lakes pump station #6, wired up and tested. As per quotation.', 'quantity': 1, 'unit_price': 1679.35,
                  'amount': 1679.35, 'taxable': True, 'is_tax': False}]
        ex = extraction('bill', '29218', client='Oakbrook Lakes - Collier County', subtotal=1679.35, tax=100.76, items=items)
        ex['description'] = items[0]['description']
        self.extracts['b-hl6.pdf'] = ex
        b = self.upload('b-hl6.pdf')
        self.assertEqual(b['case_id'], six, 'its quote is the bill')
        # No quote amount to go by: the pump station.
        conn = P._conn()
        try:
            rows = [dict(r) for r in conn.execute("SELECT * FROM pump_cases WHERE status='open' AND id IN (?, ?)", (five, six))]
            conn.execute("UPDATE pump_cases SET steps=json_remove(steps, '$.vendor_bill') WHERE id=?", (six,))
            rows = [dict(r) for r in conn.execute("SELECT * FROM pump_cases WHERE status='open' AND id IN (?, ?)", (five, six))]
            for r in rows:
                r['vendor_quote_total'] = r['vendor_quote_amount'] = None
            got = P._bill_by_quote_or_station({**ex, 'total': 999.0, 'subtotal': 999.0}, rows)
        finally:
            conn.close()
        self.assertEqual(got[0], six)
        self.assertIn('station #6', got[1])
        # Filed on its own before: moved to its job by itself, the empty item cancelled.
        self.extracts['b-hl5.pdf'] = {**ex, 'doc_number': '29219', 'subtotal': 500.0, 'tax': 30.0, 'total': 530.0,
                                      'line_items': [{**items[0], 'description': 'Replaced float on pump station #5',
                                                      'amount': 500.0, 'unit_price': 500.0}],
                                      'description': 'Replaced float on pump station #5'}
        conn = P._conn()
        conn.execute("UPDATE pump_cases SET status='cancelled', updated_at='2000-01-01' WHERE id=?", (five,))
        conn.commit()
        conn.close()
        b5 = self.upload('b-hl5.pdf')
        alone = b5['case_id']
        self.assertNotIn(alone, (five, six))
        conn = P._conn()
        conn.execute("UPDATE pump_cases SET status='open' WHERE id=?", (five,))
        conn.commit()
        conn.close()
        self.c.get('/pumps/api/summary')
        self.assertEqual(self.case(alone)['status'], 'cancelled')
        conn = P._conn()
        try:
            self.assertEqual(conn.execute('SELECT case_id FROM pump_docs WHERE id=?', (b5['doc_id'],)).fetchone()[0], five)
        finally:
            conn.close()

    def test_bill_reopens_its_closed_job_or_goes_where_picked(self):
        """Huntington #5 #29219 (Oct 2026): the bill for pump station #5 came after the #5 job was taken off the lists - only
        open jobs were looked at. A job closed or cancelled lately without its bill is reopened for it. And Wrong job can
        put a document on the job the office picks; the item it made by itself goes."""
        conn = P._conn()
        try:
            five = P.create_case(conn, {'title': 'Check out #5 pump station', 'client_name': 'Elmbrook #5'}, 'test', source='jobber')
            conn.execute("UPDATE pump_cases SET status='cancelled', stage='cancelled' WHERE id=?", (five,))
            other = P.create_case(conn, {'title': 'Float switch', 'client_name': 'Pinecrest Glen'}, 'test', source='jobber')
            conn.commit()
        finally:
            conn.close()
        items = [{'name': 'Control box', 'description': 'Field service to check out Elmbrook Lakes pump station #5. Furnished '
                  'and installed new 7.5 HP deluxe control box, wired up and tested. As per quotation.', 'quantity': 1,
                  'unit_price': 1344.72, 'amount': 1344.72, 'taxable': True, 'is_tax': False}]
        ex = extraction('bill', '29319', client='Elmbrook Lakes - Collier County', subtotal=1344.72, tax=80.68, items=items)
        ex['description'] = items[0]['description']
        self.extracts['b-el5.pdf'] = ex
        b = self.upload('b-el5.pdf')
        self.assertEqual(b['case_id'], five)
        self.assertEqual(self.case(five)['status'], 'open', 'reopened for its bill')
        # Picked by hand: onto that job; the job it was on keeps nothing of it.
        r = self.c.post(f"/pumps/api/docs/{b['doc_id']}/refile", json={'case_id': other}).get_json()
        self.assertTrue(r['success'], r)
        self.assertEqual(r['case_id'], other)
        self.extracts['b-el9.pdf'] = {**ex, 'doc_number': '29299', 'client_name': 'Nowhere Pines', 'description': 'Valve',
                                      'line_items': [{**items[0], 'description': 'Valve'}]}
        alone = self.upload('b-el9.pdf')
        r = self.c.post(f"/pumps/api/docs/{alone['doc_id']}/refile", json={'case_id': five}).get_json()
        self.assertEqual(r['case_id'], five)
        self.assertEqual(self.case(alone['case_id'])['status'], 'cancelled', 'the item it made by itself goes')

    def test_billed_duplicate_merges_into_its_job(self):
        """Huntington #5 (Oct 2026): bill #29219 made an item of its own and our invoice #36888 was drafted from it, while
        "Huntington #5 - Check out #5 pump station" (quote #9149, job #14584) sat on "Waiting on Wettech to do the work".
        The bill, the invoice and its steps go onto that job; the bill's item is cancelled as merged."""
        conn = P._conn()
        try:
            job = P.create_case(conn, {'title': 'Check out #5 pump station', 'client_name': 'Ashgrove #5'}, 'test',
                                source='jobber')
            conn.execute('UPDATE pump_cases SET jobber=? WHERE id=?',
                         (json.dumps({'quote': {'id': 'QAG5', 'number': '99149'}, 'job': {'id': 'JAG5', 'number': '94584'}}), job))
            conn.execute("UPDATE pump_cases SET status='cancelled', updated_at='2000-01-01' WHERE id=?", (job,))
            conn.commit()
        finally:
            conn.close()
        items = [{'name': 'Control box', 'description': 'Field service to check out Ashgrove Lakes pump station #5. Installed '
                  'new 7.5 HP deluxe control box.', 'quantity': 1, 'unit_price': 1344.72, 'amount': 1344.72,
                  'taxable': True, 'is_tax': False}]
        ex = extraction('bill', '29419', client='Ashgrove Lakes - Collier County', subtotal=1344.72, tax=80.68, items=items)
        ex['description'] = items[0]['description']
        self.extracts['b-ag5.pdf'] = ex
        b = self.upload('b-ag5.pdf')
        dup = b['case_id']
        self.assertNotEqual(dup, job)
        conn = P._conn()
        try:
            conn.execute('UPDATE pump_cases SET jobber=?, sei_invoice_number=? WHERE id=?',
                         (json.dumps({'invoice': {'id': 'I36888', 'number': '36888', 'status': 'awaiting_payment'}}), '36888', dup))
            conn.execute("UPDATE pump_docs SET jobber=? WHERE id=?", (json.dumps({'invoice_id': 'I36888'}), b['doc_id']))
            P._set_step(conn, dup, 'invoice_drafted', at='2026-10-19', by='test')
            conn.execute("UPDATE pump_cases SET status='open' WHERE id=?", (job,))
            conn.commit()
        finally:
            conn.close()
        self.c.get('/pumps/api/summary')
        self.assertEqual(self.case(dup)['status'], 'cancelled')
        c = self.case(job)
        self.assertEqual((c['sei_invoice_number'], c['vendor_bill_number']), ('36888', '29419'))
        self.assertTrue(c['steps']['vendor_bill'].get('at'))
        self.assertTrue(c['steps']['invoice_drafted'].get('at'))
        self.assertNotEqual(c['stage'], 'work_done')
        conn = P._conn()
        try:
            self.assertEqual(conn.execute('SELECT case_id FROM pump_docs WHERE id=?', (b['doc_id'],)).fetchone()[0], job)
        finally:
            conn.close()

    def test_invoice_from_quote_leaves_out_optional_work(self):
        """Huntington #6 (Oct 2026): the draft invoice repeated quote #9160 with its "Optional - if needed" $6,287.97 motor -
        $8,173 for a $1,884.14 quote. Optional work out (unless the approved total
        needs it); prices to the dollar as ever (the office's rule)."""
        lines = [{'name': 'Service Proposal Amount', 'description': 'Control box', 'quantity': 1, 'unitPrice': 2314.14,
                  'taxable': False, 'optional': False},
                 {'name': 'Optional - if needed', 'description': 'Motor', 'quantity': 1, 'unitPrice': 6287.97,
                  'taxable': False, 'optional': True},
                 {'name': 'Discount Installation', 'description': '', 'quantity': 1, 'unitPrice': -430,
                  'taxable': False, 'optional': False}]
        total = [1884.14]
        saved = P.jobber_gql
        P.jobber_gql = lambda q, v=None: {'quote': {'quoteNumber': 9160, 'lineItems': {'nodes': lines},
                                                    'amounts': {'total': total[0]}}}
        try:
            q = P.fetch_quote_lines('Q9160')
            self.assertEqual([li['name'] for li in q['line_items']], ['Service Proposal Amount', 'Discount Installation'])
            total[0] = 8172.11          # the client took the motor too: it's in the approved total
            self.assertEqual(len(P.fetch_quote_lines('Q9160')['line_items']), 3)
            total[0] = 1884.14
            st = (P.jobber_status, P._invoice_suggestion)
            P.jobber_status = lambda: {'connected': True}
            P._invoice_suggestion = lambda doc, case=None, client_id=None, job_id=None: {'line_items': P.fetch_quote_lines('Q9160')['line_items'],
                                                                            'from_quote': '9160'}
            try:
                s2 = P.invoice_suggestion({}, {})
            finally:
                P.jobber_status, P._invoice_suggestion = st
        finally:
            P.jobber_gql = saved
        self.assertEqual([li['unit_price'] for li in s2['line_items']], [2315.0, -430.0])

    def test_gulfshore_anna_s_place(self):
        """Anna's Place #2491 (Oct 2026): no label in the note, "Ana's Place" twice on the Bill to line; Jobber's client is
        "INC ANA'S PLACE HOMEOWNER'S ASSOCIATION" and our invoice "Pump service - Anna's Place". Found by the invoice's
        subject; and when one isn't found, linked by hand from the to-do - done, closed, remembered."""
        name = 'Invoice_2491_from_Gulfshore_Yacht_Service_LLC.pdf'
        text = ('INVOICE\nGulfshore Yacht Service LLC gulfshore@example.com\n100 Example Dr +1 (239) 555-0100\n'
                "Naples, FL 34120 example.com\nBill to Ship to\nAna's Place Ana's Place\nStahlman-England Stahlman-England\n"
                '5897 Ashford lane 5897 Ashford lane\nNaples, FL Naples, FL\nInvoice details\nInvoice date: 10/16/2026\n'
                '# Date Product or service Description Qty Rate Amount\n'
                '1. 10/15/2026 Filter cleaning Filter is in good physical condition and 1 $125.00 $125.00\n'
                'seems to be functioning properly\nTotal $125.00\n')
        x = P._regex_extract(text, 'gulfshore@example.com', '', name)
        self.assertEqual((x['client_name'], x['doc_number'], x['total']), ("Ana's Place", '2491', 125.0))
        conn = P._conn()
        try:
            self.assertEqual(P.diver_client(conn, {'client_name': "Ana's Place", 'site': ''})[0], "Anna's Place")
        finally:
            conn.close()
        nodes = [{'id': 'I36839', 'invoiceNumber': 36839, 'subject': "Pump service - Anna's Place", 'invoiceStatus': 'awaiting_payment',
                  'createdAt': '2026-10-15T19:10:38Z', 'jobberWebUri': '', 'amounts': {'total': 400},
                  'client': {'id': 'CANA', 'name': "INC ANA'S PLACE HOMEOWNER'S ASSOCIATION"}},
                 {'id': 'I1', 'invoiceNumber': 1, 'subject': "Pump service - Ann's Pond", 'invoiceStatus': 'awaiting_payment',
                  'createdAt': '2026-10-15T19:10:38Z', 'jobberWebUri': '', 'amounts': {'total': 1}, 'client': {'id': 'C1', 'name': 'Other'}}]
        saved = P.jobber_gql
        P.jobber_gql = lambda q, v=None: {'invoices': {'nodes': nodes}}
        try:
            got = P.invoices_named("Anna's Place", '2026-10-05', '2026-11-29', None, labels=("Ana's Place", ''))
        finally:
            P.jobber_gql = saved
        self.assertEqual([r['number'] for r in got], ['36839'])
        # Not found by itself: the to-do links it by hand.
        self.texts[name] = text
        saved = (P.jobber_status, P.invoice_client, P.client_records, P.invoices_named, P._claude_extract, P.find_invoice_by_number)
        P._claude_extract = lambda *a, **k: None
        P.jobber_status = lambda: {'connected': True}
        P.invoice_client = lambda doc, case=None: None
        P.client_records = lambda cid, kind: []
        P.invoices_named = lambda *a, **k: []
        P.find_invoice_by_number = lambda n: {'id': 'I36839', 'invoiceNumber': 36839, 'invoiceStatus': 'awaiting_payment',
                                              'amounts': {'total': 400}, 'client': {'id': 'CANA', 'name': "INC ANA'S PLACE"}}
        try:
            r = P.ingest_document(name, b'%PDF-1.4 gulf 2491', source='email', actor='email scan',
                                  email={'uid': 'gs-2491', 'from': 'gulfshore@example.com', 'subject': 'Gulfshore invoice'})
            todo = lambda: [t for t in self.c.get('/pumps/api/summary').get_json()['queue']['todos']
                            if t['key'] == f"gulfshore-unbilled:{r['doc_id']}"]
            self.assertTrue(todo())
            # Tied to the wrong client before: the invoice's own client is the one remembered.
            conn = P._conn()
            conn.execute('UPDATE pump_cases SET jobber=? WHERE id=?', (json.dumps({'client': {'id': 'CWRONG'}}), r['case_id']))
            conn.commit()
            conn.close()
            j = self.c.post(f"/pumps/api/cases/{r['case_id']}/jobber_invoice", json={'number': '36839'}).get_json()
            self.assertTrue(j['success'], j)
        finally:
            (P.jobber_status, P.invoice_client, P.client_records, P.invoices_named, P._claude_extract,
             P.find_invoice_by_number) = saved
        self.assertFalse(todo())
        self.assertEqual(self.case(r['case_id'])['status'], 'closed')
        self.assertEqual((P.match_site_alias({'client_name': "Ana's Place"}) or {}).get('client_id'), 'CANA')

    def test_gulfshore_label_matched_like_a_pump_bill(self):
        """Caymas #2501 (Oct 2026): Jordan writes "Caymas", Jobber has "Caymas c/o Icon Management" and there's
        no account by that name. Found the way a pump bill's client is (the Jobber client search); once the
        invoice confirms it, "Caymas" is a saved site name, so the next bill goes straight there."""
        name = 'Invoice_2501_from_Gulfshore_Yacht_Service_LLC.pdf'
        self.texts[name] = ('INVOICE\nGulfshore Yacht Service LLC gulfshore@example.com\n'
                            '100 Example Dr +1 (239) 555-0100\nNaples, FL 34120 example.com\nQuailmoor\n'
                            'Bill to Ship to\nStahlman-england Stahlman-england\nInvoice details\n'
                            'Invoice date: 10/16/2026\n# Date Product or service Description Qty Rate Amount\n'
                            '1. 10/15/2026 Filter cleaning Quailmoor. Filter is in good physical 2 $87.50 $175.00\n'
                            'condition and seems to be functioning\nproperly\nTotal $175.00\n')
        searched = []
        saved = (P.jobber_status, P.search_clients, P.client_records, P.invoices_named, P._claude_extract)
        P._claude_extract = lambda *a, **k: None          # read by code
        P.jobber_status = lambda: {'connected': True}
        P.search_clients = lambda q: searched.append(q) or [
            {'id': 'CQM', 'name': 'Quailmoor c/o Example Management', 'score': 1.0, 'is_lead': False}]
        P.client_records = lambda cid, kind: [{'id': 'IQM', 'number': '36900', 'status': 'awaiting_payment',
                                               'total': 650.0, 'created': '2026-10-16', 'uri': ''}] if cid == 'CQM' else []
        P.invoices_named = lambda *a, **k: []
        try:
            r = P.ingest_document(name, b'%PDF-1.4 gulf 2501', source='email', actor='email scan',
                                  email={'uid': 'gs-2501', 'from': 'gulfshore@example.com',
                                         'subject': 'New payment request from Gulfshore Yacht Service LLC'})
            P.check_all_diver_bills()
        finally:
            P.jobber_status, P.search_clients, P.client_records, P.invoices_named, P._claude_extract = saved
        c = self.case(r['case_id'])
        self.assertEqual((c['client_name'], c['vendor_bill_number']), ('Quailmoor', '2501'))
        self.assertEqual(c['sei_invoice_number'], '36900')
        self.assertIn('Quailmoor', searched)
        alias = P.match_site_alias({'client_name': 'Quailmoor'})
        self.assertEqual((alias or {}).get('client_id'), 'CQM', 'remembered for the next bill')

    def test_jobber_query_too_big_for_the_points_limit(self):
        """Oct 2026: the sync's "Jobber kept refusing" errors were queries costing more than Jobber's whole
        points bucket - never run however long it waits. Said plainly; a merely busy bucket is waited out."""
        class R:
            status_code = 200
            def __init__(self, out): self.out = out
            def json(self): return self.out
        def throttled(need, avail):
            return R({'errors': [{'message': 'Throttled', 'extensions': {'code': 'THROTTLED'}}],
                      'extensions': {'cost': {'requestedQueryCost': need, 'throttleStatus': {
                          'maximumAvailable': 10000, 'currentlyAvailable': avail, 'restoreRate': 500}}}})
        calls, waits, gql = [], [], self._orig[2]    # the real one: other tests leave a fake behind
        saved = (P.http_requests.post, P._access_token, P.time.sleep)
        P._access_token = lambda force=False: 'tok'
        P.time.sleep = waits.append
        try:
            P.http_requests.post = lambda *a, **k: calls.append(1) or throttled(26000, 10000)
            with self.assertRaisesRegex(P.JobberError, 'this big'):
                gql('query { invoices { nodes { id } } }')
            self.assertEqual(len(calls), 1, 'not retried')
            replies = [throttled(3000, 500), R({'data': {'ok': 1}})]
            P.http_requests.post = lambda *a, **k: replies.pop(0)
            self.assertEqual(gql('query { ok }'), {'ok': 1})
            self.assertEqual(waits, [6.0], 'waited for the bucket to refill')
            # Jobber's server timing out (HTTP 504): a pause and again, not an error at once.
            class Gateway: status_code = 504
            replies = [Gateway(), R({'data': {'ok': 2}})]
            P.http_requests.post = lambda *a, **k: replies.pop(0)
            self.assertEqual(gql('query { ok }'), {'ok': 2})
        finally:
            P.http_requests.post, P._access_token, P.time.sleep = saved
        self.assertIn('lineItems(first: 10)', inspect.getsource(P.scan_scada_invoices))

    def test_download_the_accounts_shown_as_a_sheet(self):
        """Oct 2026: download a sheet of the accounts shown - whatever is selected, in that order."""
        import openpyxl
        accs = self.c.get('/pumps/api/accounts').get_json()['accounts']
        names = [a['name'] for a in accs if (a.get('scada') or {}).get('active') and a['name'] != 'Autumn Woods'][:3] + ['Autumn Woods']
        r = self.c.post('/pumps/api/accounts/export.xlsx', json={'names': names, 'title': 'Has SCADA'})
        self.assertEqual(r.status_code, 200)
        self.assertIn('Has_SCADA', r.headers['Content-Disposition'])
        ws = openpyxl.load_workbook(io.BytesIO(r.data)).active
        self.assertIn('Has SCADA', ws['A1'].value)
        self.assertEqual([c.value for c in ws[2]][:5], ['Account', 'Pump', 'Filter', 'SCADA', 'Irrigation'])
        rows = {row[0].value: [c.value for c in row] for row in ws.iter_rows(min_row=3)}
        self.assertEqual(list(rows), names)
        self.assertEqual(rows['Autumn Woods'][5], 'Monthly')
        self.assertEqual(rows['Autumn Woods'][6], 3605.0)
        self.assertEqual(rows['Autumn Woods'][4], 'Yes')

    def test_billing_checklist_contracts_on_accounts(self):
        """Oct 2026: the 2026 Monthly Billing Checklist on Accounts - every name an account (joined to the one
        already there), each line's amount and status, the months billed, and months gone by unbilled."""
        accs = {a['name']: a for a in self.c.get('/pumps/api/accounts').get_json()['accounts']}
        aw = accs['Autumn Woods']
        mm = next(c for c in aw['contracts'] if c['line'] == 'Monthly maintenance')
        self.assertEqual((mm['amount'], mm['status']), (3605.0, 'active'))
        self.assertTrue(aw['pump'], 'joined to the Autumn Woods account already there')
        on = {c['account'] for a in accs.values() for c in a.get('contracts') or []}
        self.assertEqual(on, {row[0] for row in P.CONTRACT_CHECKLIST_2026}, 'every name on the checklist is on Accounts')
        self.assertTrue(any(c['line'] == 'Residential' for c in accs['VeronaWalk HOA']['contracts']))
        self.assertNotIn('Huntington Lakes #5', [c['account'] for c in accs['Huntington Lakes #3']['contracts']])
        bb = accs['Barefoot Beach']['contracts'][0]
        self.assertEqual((bb['status'], bb['unbilled']), ('cancelled', []))
        # Tick a month billed: off the "not billed" list.
        if P._today().year == 2026 and P._today().month > 5:
            self.assertIn(5, mm['unbilled'])
            r = self.c.post(f"/pumps/api/contracts/{mm['id']}", json={'month': 5, 'billed': True}).get_json()
            self.assertTrue(r['success'], r)
            self.assertIn(5, r['contract']['months'])
            self.assertNotIn(5, r['contract']['unbilled'])

    def test_irrigation_we_manage_comes_from_jobber(self):
        """Oct 2026: Accounts shows whether we manage the irrigation too - a live recurring job at the site
        that isn't a pump/lake/SCADA job ("Monthly 6920.83") - and quotes it when we don't (Jobber #6824)."""
        conn = P._conn()
        a = next(x for x in P.accounts(conn) if x['active'])
        saved = (P.recurring_jobs, P.search_clients, P.pick_client, P.jobber_status, P.client_jobs)
        P.search_clients = lambda n, limit=8: [{'id': 'CI', 'name': a['name']}]
        P.pick_client = lambda c: c[0] if c else None
        try:
            P.recurring_jobs = lambda cid: [{'id': 'J1', 'number': 13130, 'title': 'Monthly 6920.83', 'status': 'upcoming', 'property_label': ''},
                                            {'id': 'J2', 'number': 3249, 'title': 'Quarterly Pump 300.00', 'status': 'upcoming', 'property_label': ''}]
            st = P.check_irrigation(conn, a)
            self.assertTrue(st['managed'], st)
            self.assertIn('Monthly 6920.83', st['job'])
            P.recurring_jobs = lambda cid: [{'id': 'J2', 'number': 3249, 'title': 'Quarterly Pump 300.00', 'status': 'upcoming', 'property_label': ''}]
            self.assertFalse(P.check_irrigation(conn, a)['managed'], 'only the pump job')
            conn.commit()
            acc = next(x for x in self.c.get('/pumps/api/accounts').get_json()['accounts'] if x['name'] == a['name'])
            self.assertFalse(acc['irrigation']['managed'])
            # The office says we do: kept, even after Jobber is checked again.
            self.c.post('/pumps/api/accounts/irrigation', json={'name': a['name'], 'managed': True})
            self.assertTrue(P.check_irrigation(conn, a)['managed'])
            P.jobber_status = lambda: {'connected': True}
            P.client_jobs = lambda cid: {'properties': [{'id': 'PI', 'label': 'x'}], 'jobs': []}
            d = self.c.get(f"/pumps/api/accounts/service_quote?name={a['name']}&kind=irrigation").get_json()
            self.assertEqual(d['title'], 'Monthly Irrigation Maintenance Program')
            self.assertIn('Moth balls', d['line_items'][0]['description'])
            # Priced by the zone: the count from the account's notes x $15 a zone - or said to be unknown.
            if a.get('pump'):
                conn.execute("UPDATE pump_maint_accounts SET notes='' WHERE name=?", (a['pump']['name'],))
                conn.commit()
                d = self.c.get(f"/pumps/api/accounts/service_quote?name={a['name']}&kind=irrigation").get_json()
                self.assertIn('Number of zones undetermined.', d['line_items'][0]['description'])
                self.assertIsNone(d['line_items'][0]['unit_price'])
                conn.execute("UPDATE pump_maint_accounts SET notes='Clubhouse - 24 zones, 2 controllers' WHERE name=?",
                             (a['pump']['name'],))
                conn.commit()
                d = self.c.get(f"/pumps/api/accounts/service_quote?name={a['name']}&kind=irrigation").get_json()
                self.assertEqual((d['zones'], d['line_items'][0]['unit_price']), (24, 360.0))
                self.assertIn('Number of zones: 24 at $15.00 per zone per month.', d['line_items'][0]['description'])
        finally:
            P.recurring_jobs, P.search_clients, P.pick_client, P.jobber_status, P.client_jobs = saved
            conn.close()

    def test_wild_blue_and_autumn_woods_quotes_go_to_beatrice(self):
        """Oct 2026: never track a Wild Blue or Autumn Woods quote - Wettech's quote is a to-do "Send Wettech
        quote to Beatriz", with no item and no Jobber quote; Jobber quotes for them aren't offered to track."""
        self.extracts['q-wildblue.pdf'] = extraction('quote', '41201', client='Wild Blue', subtotal=2400)
        q = self.upload('q-wildblue.pdf')
        self.assertFalse(q.get('case_id'), q)
        todos = self.c.get('/pumps/api/summary').get_json()['queue']['todos']
        t = next(t for t in todos if t['title'].startswith('Send Wettech quote #41201 to Beatriz'))
        self.assertIn(f"/pumps/api/docs/{q['doc_id']}/file", t['link']['uri'])
        vq = {x['number']: x for x in self.c.get('/pumps/api/vendor_quotes').get_json()['quotes']}
        self.assertEqual(vq['41201']['state'], 'beatrice')
        conn = P._conn()
        conn.execute("INSERT OR REPLACE INTO pump_jobber_items (jobber_id, kind, number, title, status, client_id, "
                     "client_name, created_at, updated_at) VALUES ('QBEA1', 'quote', '9400', 'Estimate - flow meter', "
                     "'approved', 'CAW', 'AUTUMN WOODS HOA COMMUNITY', ?, ?)", (P._today().isoformat(), P._today().isoformat()))
        conn.commit()
        self.assertNotIn('QBEA1', [r['jobber_id'] for r in P.untracked_jobber_items(conn)])
        self.assertNotIn('QBEA1', [r['jobber_id'] for r in P.untracked_jobber_items(conn, others=True)])
        conn.close()
        self.assertEqual(P.beatrice_site('Autumn Woods Reserve at Estero'), 'Autumn Woods')
        self.assertEqual(P.beatrice_site('Huntington Lakes'), '')

    def test_search_paid_bills_to_undo(self):
        """Oct 2026: a search on the undo list - every paid bill, any date, by site, vendor or invoice #."""
        self.extracts['b-psq1.pdf'] = extraction('bill', '41101', client='Paidsearch Lakes', subtotal=200)
        self.extracts['b-psq2.pdf'] = extraction('bill', '41102', client='Paidsearch Pines', subtotal=300)
        a, b = self.upload('b-psq1.pdf'), self.upload('b-psq2.pdf')
        recent = (P._today() - P.timedelta(days=10)).isoformat()   # inside the 60 days, whatever today is
        self.c.post('/pumps/api/bills_to_pay/paid', json={'case_ids': [a['case_id']], 'paid_on': recent})
        # Paid long ago: not in the last 60 days, but found by the search.
        self.c.post('/pumps/api/bills_to_pay/paid', json={'case_ids': [b['case_id']], 'paid_on': '2025-01-10'})
        found = lambda q='': [x['case_id'] for x in self.c.get(f'/pumps/api/bills_to_pay/paid_list?q={q}').get_json()['paid']]
        self.assertIn(a['case_id'], found())
        self.assertNotIn(b['case_id'], found(), 'older than 60 days')
        self.assertEqual(found('paidsearch pines'), [b['case_id']])
        self.assertEqual(found('%2341101'), [a['case_id']])

    def test_wettech_quotes_tab(self):
        """Oct 2026: a tab with every Wettech quote and where it stands - our Jobber quote not made yet, a draft,
        with the client, approved."""
        self.extracts['q-vq1.pdf'] = extraction('quote', '41001', client='Quotetab Lakes', subtotal=900)
        self.extracts['q-vq2.pdf'] = extraction('quote', '41002', client='Quotetab Pines', subtotal=500)
        a, b = self.upload('q-vq1.pdf'), self.upload('q-vq2.pdf')
        conn = P._conn()
        row = conn.execute('SELECT jobber FROM pump_cases WHERE id=?', (b['case_id'],)).fetchone()
        j = {**json.loads(row['jobber'] or '{}'), 'quote': {'id': 'QT1', 'number': '9300', 'status': 'awaiting_response',
                                                           'uri': 'https://secure.getjobber.com/quotes/9300'}}
        conn.execute('UPDATE pump_cases SET jobber=? WHERE id=?', (json.dumps(j), b['case_id']))
        conn.commit()
        conn.close()
        got = lambda show='open', q='': {x['number']: x for x in
                                         self.c.get(f'/pumps/api/vendor_quotes?show={show}&q={q}').get_json()['quotes']}
        rows = got()
        self.assertEqual(rows['41001']['state'], 'to_quote')
        self.assertEqual((rows['41002']['state'], rows['41002']['ours']['number']), ('sent', '9300'))
        self.assertEqual(list(got('sent', 'Quotetab')), ['41002'])
        self.assertEqual(list(got('all', 'Quotetab Lakes')), ['41001'])
        page = self.c.get('/pumps').get_data(as_text=True)
        self.assertIn('data-v="vquotes"', page, 'Vendor quotes, under Paperwork (Oct 2026 redesign)')
        self.assertIn('Vendor invoices', page)
        # A-Z by site by default; search by vendor or quote number.
        names = [x['client_name'] for x in self.c.get('/pumps/api/vendor_quotes?show=all&q=quotetab').get_json()['quotes']]
        self.assertEqual(names, sorted(names, key=str.lower))
        self.assertEqual(list(got('all', '%2341002')), ['41002'])
        self.assertIn('41001', got('all', 'wettech'))

    def test_report_month_comes_from_the_file_name(self):
        """Sopra Luxury Living (Oct 2026): "10-26 Sopra Luxury Living.docx" went into Jobber as "July Pump Report"
        - the form inside still said July. Wettech names each report by its month: that wins."""
        doc = {'file_name': '10-26 Sopra Luxury Living.docx', 'report_fields': {'date': '7-14-2026', 'title': 'IRRIGATION PUMP SYSTEM REPORT'}}
        self.assertEqual(P.report_note_title(doc), 'October Pump Report')
        self.assertEqual(P._report_date(doc)[:7], '2026-10')
        self.assertEqual(P.report_month_date({**doc, 'report_fields': {'date': '10-2-2026'}}), '2026-10-02')
        self.assertEqual(P.report_note_title({'file_name': 'Pump report.docx', 'report_fields': {'date': '7-14-2026'}}),
                         'July Pump Report', 'no month in the name: the date inside')

    def test_vendor_invoices_tab(self):
        """Oct 2026: every vendor invoice in its own tab - A-Z by site, searchable by vendor or invoice #."""
        self.extracts['b-vi1.pdf'] = extraction('bill', '41301', client='Invtab Pines', subtotal=300)
        self.extracts['b-vi2.pdf'] = extraction('bill', '41302', client='Invtab Acres', subtotal=200)
        a, b = self.upload('b-vi1.pdf'), self.upload('b-vi2.pdf')
        self.c.patch(f"/pumps/api/cases/{a['case_id']}", json={'sei_invoice_number': '37101'})
        self.c.post('/pumps/api/bills_to_pay/paid', json={'case_ids': [a['case_id']], 'paid_on': '2026-10-16'})
        got = lambda show='all', q='invtab': self.c.get(f'/pumps/api/vendor_invoices?show={show}&q={q}').get_json()['invoices']
        rows = got()
        self.assertEqual([x['client_name'] for x in rows], ['Invtab Acres', 'Invtab Pines'], 'A-Z by site')
        st = {x['number']: x for x in rows}
        self.assertEqual((st['41301']['state'], st['41301']['ours']['number']), ('paid', '37101'))
        self.assertEqual(st['41302']['state'], 'not_invoiced')
        self.assertEqual([x['number'] for x in got('unpaid')], ['41302'])
        self.assertEqual([x['number'] for x in got('all', '%2341301')], ['41301'])
        self.assertEqual(len(got('all', 'wettech')) >= 2, True)
        # The job page: at a glance, with the vendor invoice one click away (or "Find it").
        page = self.c.get('/pumps').get_data(as_text=True)
        self.assertIn('function glanceHtml', page)
        self.assertIn('Find it in Vendor invoices', page)

    def test_resent_quote_moves_off_the_report_visit(self):
        """Banyan Bay (Oct 2026): the quote landed on the report's maintenance visit; forwarding it again only
        read it again, on the same wrong item. Sent again, it now moves to the item waiting on it."""
        conn = P._conn()
        visit = P.create_case(conn, {'title': 'Irrigation Pump System Report - Banyan Resend', 'category': 'maintenance',
                                     'client_name': 'Banyan Resend', 'vendor': 'Wettech', 'opened_on': '2026-10-16'}, 'x')
        P._set_step(conn, visit, 'work_done', at='2026-10-16')
        conn.commit()
        conn.close()
        self.extracts['q-banyan-resend.pdf'] = extraction('quote', '', client='Banyan Resend', subtotal=1150)
        q = self.upload('q-banyan-resend.pdf', case_id=visit)
        self.assertEqual(q['case_id'], visit)
        conn = P._conn()
        waiting = P.create_case(conn, {'title': 'Banyan Resend - COMMENTS: Input line reactor bad', 'category': 'repair',
                                       'client_name': 'Banyan Resend', 'vendor': 'Wettech', 'opened_on': '2026-10-16'}, 'x')
        conn.commit()
        conn.close()
        again = self.upload('q-banyan-resend.pdf')
        self.assertEqual(again['case_id'], waiting, again)
        self.assertEqual(P._conn().execute('SELECT case_id FROM pump_docs WHERE id=?', (q['doc_id'],)).fetchone()[0],
                         waiting)

    def test_jobber_sign_in_refused_shows_reconnect(self):
        """Oct 2026: with the disk full, Jobber's new sign-in couldn't be saved; the old one was refused (401) on
        every call while the page still said "connected", with no way to reconnect. A new sign-in that can't be
        saved is kept in memory, and a refused one shows Reconnect Jobber."""
        saved = (P._token_request, P._state_set, P._tokens(), P.JOBBER_CLIENT_ID, P.JOBBER_CLIENT_SECRET)
        P.JOBBER_CLIENT_ID, P.JOBBER_CLIENT_SECRET = 'cid', 'secret'
        try:
            P._save_tokens({'access_token': 'A1', 'refresh_token': 'R1', 'obtained_at': 0})
            # The save fails (disk full): the new tokens still win.
            P._token_request = lambda f: {'access_token': 'A2', 'refresh_token': 'R2'}

            def full(*a, **k):
                raise P.sqlite3.OperationalError('database or disk is full')
            P._state_set = full
            self.assertEqual(P._access_token(), 'A2')
            P._state_set = saved[1]
            self.assertEqual(P._tokens()['refresh_token'], 'R2')
            # Jobber refuses the sign-in: Reconnect, and no more tries.
            P._save_tokens({'access_token': 'A2', 'refresh_token': 'R2', 'obtained_at': 0})

            def refused(f):
                raise P.JobberError('Jobber refused the sign-in (HTTP 401): no detail')
            P._token_request = refused
            with self.assertRaises(P.JobberError):
                P._access_token()
            st = P.jobber_status()
            self.assertFalse(st['connected'])
            self.assertIn('401', st['broken'])
            self.assertIn('Reconnect Jobber', self.c.get('/pumps').get_data(as_text=True))
            with self.assertRaises(P.JobberError) as e:
                P._access_token()
            self.assertIn('reconnecting', str(e.exception))
        finally:
            P._token_request, P._state_set = saved[0], saved[1]
            P._save_tokens(saved[2])
            P.JOBBER_CLIENT_ID, P.JOBBER_CLIENT_SECRET = saved[3], saved[4]

    def test_one_station_report_is_one_note(self):
        """Evergreen's North and South pumps are one job: a report naming two pumps that land on the same
        job (or none) stays one note."""
        doc = {'report_fields': {'lines': ['IRRIGATION PUMP SYSTEM REPORT', 'DATE · 10-2-2026',
                                           'CUSTOMER · Evergreen · LOCATION · North Pump', '√ · CHECK',
                                           'IRRIGATION PUMP SYSTEM REPORT', 'DATE · 10-2-2026',
                                           'CUSTOMER · Evergreen · LOCATION · South Pump']}, 'client_name': 'Evergreen'}
        self.assertEqual(len(P.report_sections(doc)), 2)
        saved = (P.recurring_jobs, P.match_site_alias)
        P.recurring_jobs = lambda cid: [{'id': 'J1450', 'title': 'Monthly Pump 250', 'status': 'active',
                                         'type': 'recurring', 'property_label': 'Evergreen of Manatee County'}]
        P.match_site_alias = lambda doc, case=None, conn=None: {'client_id': 'CE'}
        try:
            self.assertIsNone(P.section_targets(doc, {}))
        finally:
            P.recurring_jobs, P.match_site_alias = saved
        self.assertEqual(P.report_sections({'report_fields': {'lines': ['CUSTOMER · X · LOCATION · Pump']}}), [])

    def test_link_an_invoice_made_straight_in_jobber(self):
        """Enclave @ Palmira (Oct 2026): invoiced straight in Jobber, the app still said "not invoiced yet".
        Linking the invoice number ties it to the job: Draft invoice done, payable on Bills to pay."""
        self.extracts['b-encl.pdf'] = extraction('bill', '39140', client='Enclave Palmira Tests', subtotal=100)
        b = self.upload('b-encl.pdf')
        conn = P._conn()
        conn.execute("INSERT INTO pump_jobber_items (jobber_id, kind, number, status, total, web_uri, client_id, client_name) "
                     "VALUES ('I36806', 'invoice', '36806', 'draft', 125, 'https://secure.getjobber.com/invoices/1', 'CE', 'Enclave')")
        conn.commit()
        conn.close()
        bills = lambda: {x['case_id']: x for g in self.c.get('/pumps/api/bills_to_pay').get_json()['vendors'] for x in g['bills']}
        self.assertFalse(bills()[b['case_id']]['payable'])
        r = self.c.post(f"/pumps/api/cases/{b['case_id']}/jobber_invoice", json={'number': '#36806'}).get_json()
        self.assertTrue(r['success'], r)
        self.assertEqual(r['invoice']['number'], '36806')
        self.assertTrue(bills()[b['case_id']]['payable'])
        c = self.case(b['case_id'])
        self.assertTrue(c['steps']['invoice_drafted'].get('at'))
        self.assertEqual(c['sei_invoice_number'], '36806')
        drafts = self.c.get('/pumps/api/summary').get_json()['queue']['bills_to_draft']
        self.assertNotIn(b['doc_id'], [d['id'] for d in drafts])

    def test_download_every_pump_report_in_one_zip(self):
        """Oct 2026: every pump report ever, in one zip - a folder per month and an index."""
        from docx import Document
        import zipfile as _zip
        for name, when in (('10-26 Zip Lakes.docx', '10-7-2026'), ('9-26 Zip Pines.docx', '9-9-2026')):
            d = Document()
            for t in ('Water Equipment Technologies of Southwest Florida LLC', 'IRRIGATION PUMP SYSTEM REPORT'):
                d.add_paragraph(t)
            t = d.add_table(rows=2, cols=4)
            t.rows[0].cells[2].text, t.rows[0].cells[3].text = 'DATE', when
            for cell, text in zip(t.rows[1].cells, ('CUSTOMER', 'Stahlman England', 'LOCATION', 'Pump')):
                cell.text = text
            buf = io.BytesIO()
            d.save(buf)
            P.ingest_document(name, buf.getvalue(), source='email', actor='email scan',
                              email={'uid': name, 'from': 'office@wettec.biz', 'subject': 'Inv'})
        r = self.c.get('/pumps/api/reports/archive.zip')
        self.assertEqual(r.status_code, 200)
        z = _zip.ZipFile(io.BytesIO(r.data))
        names = z.namelist()
        self.assertIn('index.csv', names)
        self.assertTrue(any(n.startswith('2026-10/10-26 Zip Lakes.') for n in names), names)
        self.assertTrue(any(n.startswith('2026-09/9-26 Zip Pines.') for n in names), names)
        index = z.read('index.csv').decode()
        self.assertIn('Zip Lakes', index)
        self.assertIn('Zip Pines', index)

    def test_follow_up_not_needed(self):
        """Huntington (Oct 2026): a follow-up the office knows isn't needed comes off the list - until the
        job moves on to another step."""
        j = self.c.post('/pumps/api/cases', json={'title': 'Check out pump station', 'client_name': 'Followup Lakes'}).get_json()
        cid = j.get('case_id') or j['case']['id']
        self.c.patch(f'/pumps/api/cases/{cid}', json={'steps': {'vendor_quote': '2026-09-01', 'client_quote': 'na',
                                                                'client_approved': '2026-09-01'}})
        ids = lambda: [c['id'] for c in self.c.get('/pumps/api/summary').get_json()['queue']['vendor_follow_ups']]
        self.assertIn(cid, ids(), 'approved six weeks ago, nothing heard: follow up')
        r = self.c.post(f'/pumps/api/cases/{cid}/follow_up_off').get_json()
        self.assertTrue(r['success'], r)
        self.assertNotIn(cid, ids())
        # Huntington #6: not a "Schedule" to-do either - it waits (on the Waiting list).
        q = self.c.get('/pumps/api/summary').get_json()['queue']
        self.assertNotIn(cid, [c['id'] for c in q['needs_scheduling']])
        self.assertIn(cid, [c['id'] for c in q['scheduling_asked']])
        # Moves on to waiting on the work: followed again from there.
        self.c.patch(f'/pumps/api/cases/{cid}', json={'steps': {'scheduled': '2026-09-02'}})
        self.assertEqual(self.case(cid)['stage'], 'work_done')
        self.assertIsNotNone(P.vendor_chase(self.case(cid)))

    def test_parts_ordered_without_a_date_waits(self):
        """Huntington #6 (Oct 2026): "Parts ordered - should be done today", no date given, still showed as a
        Schedule to-do. A status like that waits a few working days, then it's a follow-up again."""
        j = self.c.post('/pumps/api/cases', json={'title': 'Check out #6 pump station', 'client_name': 'Partswait Lakes'}).get_json()
        cid = j.get('case_id') or j['case']['id']
        self.c.patch(f'/pumps/api/cases/{cid}', json={'steps': {'vendor_quote': '2026-09-01', 'client_quote': 'na',
                                                                'client_approved': '2026-09-01'}})
        r = self.c.post(f'/pumps/api/cases/{cid}/status', json={'kind': 'parts_ordered', 'text': 'Should be done today'}).get_json()
        self.assertTrue(r['success'], r)
        q = self.c.get('/pumps/api/summary').get_json()['queue']
        self.assertNotIn(cid, [c['id'] for c in q['needs_scheduling']])
        self.assertNotIn(cid, [c['id'] for c in q['vendor_follow_ups']])
        self.assertIn(cid, [c['id'] for c in q['scheduling_asked']])
        later = P.vendor_chase(self.case(cid), today=P._today() + P.timedelta(days=7))
        self.assertEqual(later['state'], 'follow_up', 'a week on and not done: follow up')

    def test_maintenance_accounts_usual_bill_is_the_monthly_visit(self):
        """Evergreen (Oct 2026): Wettech's $100 bill says nothing of maintenance, but $100 is the account's
        usual vendor cost - it's the monthly visit, invoiced at the recurring job's $250, not $130."""
        conn = P._conn()
        conn.execute("UPDATE pump_maint_accounts SET active=1, vendor_cost='$100.00' WHERE name='Evergreen (Bradenton)'")
        conn.commit()
        conn.close()
        bill = {'kind': 'bill', 'client_name': 'Evergreen c/o Access Difference', 'subtotal': 100.0,
                'description': 'Pump service', 'line_items': [{'name': 'Service', 'description': 'Pump service'}]}
        self.assertTrue(P.maint_visit_bill(bill, {}))
        self.assertFalse(P.maint_visit_bill({**bill, 'subtotal': 1665.0}, {}), 'a repair, not the visit')
        self.assertFalse(P.maint_visit_bill({**bill, 'description': 'Repairs as per quote'}, {}))
        self.assertFalse(P.maint_visit_bill({**bill, 'client_name': 'Somewhere Else HOA'}, {}))
        job = {'id': 'J1450', 'number': '1450', 'title': 'Monthly Pump 250', 'uri': '', 'total': 250.0,
               'status': 'requires_invoicing', 'type': 'recurring', 'instructions': '', 'property_label': '',
               'line_items': [{'name': 'MONTHLY PUMP PROGRAM', 'description': '', 'quantity': 1,
                               'unit_price': 250.0, 'taxable': False}]}
        saved = (P.jobber_status, P.invoice_client, P.recurring_jobs, P.job_detail)
        P.jobber_status = lambda: {'connected': True}
        P.invoice_client = lambda doc, case=None: 'CE'
        P.recurring_jobs = lambda cid: [{'id': 'J1450', 'number': '1450', 'title': job['title'], 'status': 'active'}]
        P.job_detail = lambda jid: job
        try:
            sugg = P.invoice_suggestion(bill, {})
        finally:
            P.jobber_status, P.invoice_client, P.recurring_jobs, P.job_detail = saved
        self.assertEqual([li['unit_price'] for li in sugg['line_items']], [250.0])
        self.assertEqual(sugg['job']['id'], 'J1450')

    def test_service_call_after_the_month_is_billed_is_not_maintenance(self):
        """Huntington Lakes #29259 (Oct 2026): Wettech's $150 service call ("spoke with maintenance personnel") was
        taken for October's maintenance on #7239 Monthly 1850 - already billed. It's the bill + markup."""
        desc = ('Field service to check out pump station, tested everything. Technician spoke with maintenance '
                'personnel and they stated the issue was on the irrigation side not with the pump system.')
        self.assertFalse(P.maintenance_bill({'kind': 'bill', 'description': desc, 'line_items': []}))
        self.assertTrue(P.maintenance_bill({'kind': 'bill', 'description': 'Quarterly pump maintenance', 'line_items': []}))
        bill = {'kind': 'bill', 'client_name': 'Huntington Lakes', 'subtotal': 150.0, 'doc_date': '2026-10-24',
                'description': 'October pump maintenance', 'line_items': [{'name': 'Service', 'description': 'Pump service',
                                                                           'quantity': 1, 'unit_price': 150.0, 'amount': 150.0}]}
        job = {'id': 'J7239', 'number': '7239', 'title': 'Monthly 1850', 'uri': '', 'total': 1850.0,
               'status': 'upcoming', 'type': 'recurring', 'instructions': '', 'property_label': '',
               'line_items': [{'name': 'MONTHLY IRRIGATION PROGRAM', 'description': '', 'quantity': 1,
                               'unit_price': 1850.0, 'taxable': False}]}
        saved = (P.jobber_status, P.invoice_client, P.recurring_jobs, P.job_detail, P.job_invoices)
        P.jobber_status = lambda: {'connected': True}
        P.invoice_client = lambda doc, case=None: 'CH'
        P.recurring_jobs = lambda cid: [{'id': 'J7239', 'number': '7239', 'title': job['title'], 'status': 'active'}]
        P.job_detail = lambda jid: job
        P.job_invoices = lambda jid: [{'number': '36910', 'date': '2026-10-05', 'status': 'paid'}]
        try:
            sugg = P.invoice_suggestion(bill, {})
            self.assertFalse(sugg.get('job'), 'not on the monthly job')
            self.assertNotIn(1850.0, [li['unit_price'] for li in sugg['line_items']])
            self.assertIn('October is already billed on job #7239 (invoice #36910)', sugg['note'])
            # Not billed yet that month: the monthly job, as before.
            P.job_invoices = lambda jid: [{'number': '36500', 'date': '2026-09-05', 'status': 'paid'}]
            self.assertEqual(P.invoice_suggestion(bill, {})['job']['id'], 'J7239')
        finally:
            P.jobber_status, P.invoice_client, P.recurring_jobs, P.job_detail, P.job_invoices = saved

    def test_maintenance_invoice_marks_the_months_visit_complete(self):
        """Oct 2026: invoicing a maintenance bill on the recurring job also completes that job's visit for the
        month the bill is for - the one nearest the bill's date - and anything that can't be done is a to-do."""
        self.as_if_clicked()   # the Jobber mechanics, as when a person clicks its button
        P._SCHEMA_CACHE = {}   # a schema read by an earlier test's fake Jobber isn't this one's
        self.addCleanup(setattr, P, '_SCHEMA_CACHE', {})
        visits = [{'id': 'V9', 'title': 'Monthly Pump 250', 'startAt': '2026-09-25T12:00:00Z', 'completedAt': None},
                  {'id': 'V10', 'title': 'Monthly Pump 250', 'startAt': '2026-10-23T12:00:00Z', 'completedAt': None},
                  {'id': 'V11', 'title': 'Monthly Pump 250', 'startAt': '2026-11-27T12:00:00Z', 'completedAt': None}]

        class Visits(FakeJobber):
            def __call__(self, query, variables=None):
                P.check_mutation_allowed(query)
                if 'mutationType' in query:
                    self.calls.append((query, variables))
                    return {'__schema': {'mutationType': {'fields': [{'name': 'visitComplete', 'type': {}, 'args': [
                        {'name': 'visitId', 'type': {'kind': 'NON_NULL', 'ofType': {'kind': 'SCALAR', 'name': 'EncodedId'}}}]}]}}}
                if 'visits(' in query:
                    self.calls.append((query, variables))
                    return {'job': {'visits': {'nodes': visits, 'pageInfo': {'hasNextPage': False}}}}
                if 'visitComplete' in query:
                    self.calls.append((query, variables))
                    return {'visitComplete': {'__typename': 'VisitCompletePayload'}}
                return super().__call__(query, variables)
        job = {'id': 'J1450', 'number': '1450', 'title': 'Monthly Pump 250', 'type': 'recurring', 'uri': 'u'}
        doc = {'id': None, 'doc_date': '2026-10-10', 'description': 'Monthly pump readings for OCTOBER 2026',
               'line_items': []}
        self.assertEqual(P.bill_service_month(doc), (2026, 10))
        self.assertEqual(P.bill_service_month({'doc_date': '2026-09-30'}), (2026, 9))
        fake = P.jobber_gql = Visits()
        r = P.complete_visit_for_bill(doc, {}, job, 'test')
        self.assertTrue(r.get('completed'), r)
        self.assertEqual(r['visit']['id'], 'V10')
        self.assertEqual([v for q, v in fake.calls if 'visitComplete(' in q], [{'visitId': 'V10'}])
        # Already done: nothing is sent again.
        visits[1]['completedAt'] = '2026-10-23T15:00:00Z'
        fake.calls.clear()
        self.assertTrue(P.complete_visit_for_bill(doc, {}, job, 'test')['already_complete'])
        self.assertFalse([q for q, _ in fake.calls if 'visitComplete(' in q])
        # No visit that month: a to-do, not a guess at another month.
        r = P.complete_visit_for_bill({**doc, 'description': 'for DECEMBER 2026'}, {}, job, 'test')
        self.assertIn('no December 2026 visit', r['pending'])
        todos = [row[0] for row in P._conn().execute("SELECT title FROM pump_todos")]
        self.assertIn('Mark the December 2026 visit complete on Jobber job #1450', todos)
        # A one-off job's visits are left alone.
        self.assertIsNone(P.complete_visit_for_bill(doc, {}, {**job, 'type': 'one_off'}, 'test'))
        # A quarterly job (FGCU PGA, Oct 29 2026): September billed, the quarter's visit on Oct 31 - that one.
        visits[:] = [{'id': 'Q2', 'title': 'Quarterly Pump Maintenance', 'startAt': '2026-07-31T12:00:00Z', 'completedAt': '2026-07-31T15:00:00Z'},
                     {'id': 'Q3', 'title': 'Quarterly Pump Maintenance', 'startAt': '2026-10-31T12:00:00Z', 'completedAt': None},
                     {'id': 'Q4', 'title': 'Quarterly Pump Maintenance', 'startAt': '2027-01-31T12:00:00Z', 'completedAt': None}]
        fake.calls.clear()
        r = P.complete_visit_for_bill({'id': None, 'doc_date': '2026-09-30', 'description': 'September pump maintenance',
                                       'line_items': []}, {}, {**job, 'number': '14358'}, 'test')
        self.assertTrue(r.get('completed'), r)
        self.assertEqual([v for q, v in fake.calls if 'visitComplete(' in q], [{'visitId': 'Q3'}])

    def test_monthly_marks_the_visit_complete_then_invoices_it_as_a_draft(self):
        """Oct 2026: a monthly/quarterly is invoiced the Jobber way - the recurring job's visit is marked
        complete first, then the draft invoice is made for that visit, so Jobber doesn't still list it as
        completed and not invoiced."""
        self.extracts['b-mon.pdf'] = extraction('bill', '31501', client='Evergreen', subtotal=100)
        b = self.upload('b-mon.pdf')
        job = {'id': 'J1450', 'number': '1450', 'title': 'Monthly Pump 250', 'uri': '', 'total': 250.0,
               'status': 'active', 'type': 'recurring'}
        order, sent = [], {}
        saved = (P.invoice_suggestion, P.complete_visit_for_bill, P.gql_with_lines, P._invoice_visit_field,
                 P.existing_jobber_record)
        P.invoice_suggestion = lambda doc, case=None, client_id=None: {
            'subject': 'Pump service', 'client_id': 'CE', 'job': job, 'recurring': True,
            'line_items': [{'name': 'MONTHLY PUMP PROGRAM', 'description': '', 'quantity': 1, 'unit_price': 250.0}]}
        P.complete_visit_for_bill = lambda doc, case, j, actor='system': (
            order.append('visit'), {'completed': True, 'month': 'October 2026', 'visit': {'id': 'V10'}})[1]

        def create(query, variables, key):
            order.append('invoice')
            sent.update(variables['input'])
            return {'invoiceCreate': {'invoice': {'id': 'I1', 'invoiceNumber': 9001, 'invoiceStatus': 'draft'}}}
        P.gql_with_lines = create
        P._invoice_visit_field = lambda: 'visitIds'
        P.existing_jobber_record = lambda *a, **k: None
        try:
            r = self.c.post(f"/pumps/api/docs/{b['doc_id']}/invoice", json={'client_id': 'CE'}).get_json()
        finally:
            (P.invoice_suggestion, P.complete_visit_for_bill, P.gql_with_lines, P._invoice_visit_field,
             P.existing_jobber_record) = saved
        self.assertTrue(r['success'], r)
        self.assertEqual(order, ['visit', 'invoice'])
        self.assertEqual((sent['jobId'], sent['visitIds']), ('J1450', ['V10']))
        self.assertEqual(r['invoice']['invoice_status'], 'draft')

    def test_renamed_on_the_document_is_remembered_under_both_names(self):
        """Oct 2026: the office renames Wettech's "Rosewood Irrigation Maintenance" to "Rosewood HOA" and picks
        the client - Wettech's name is remembered too, so their next bill fills in by itself."""
        rose = [{'id': 'CR', 'name': 'Rosewood HOA c/o Guardian', 'isLead': False, 'isArchived': False}]
        P.jobber_gql = FakeJobber(clients=rose)
        self.extracts['b-rose1.pdf'] = extraction('bill', '31601', client='Rosewood Irrigation Maintenance', subtotal=150)
        b = self.upload('b-rose1.pdf')
        r = self.c.patch(f"/pumps/api/docs/{b['doc_id']}", json={'client_name': 'Rosewood HOA'}).get_json()
        self.assertEqual(r['doc']['orig_client_name'], 'Rosewood Irrigation Maintenance')
        r = self.c.post(f"/pumps/api/docs/{b['doc_id']}/invoice",
                        json={'client_id': 'CR', 'client_name': 'Rosewood HOA c/o Guardian'}).get_json()
        self.assertTrue(r['success'], r)
        names = {n['place']: n['client_id'] for n in self.c.get('/pumps/api/site-names').get_json()['site_names']}
        self.assertEqual(names.get('Rosewood Irrigation Maintenance'), 'CR', names)
        j = self.c.get('/pumps/api/jobber/clients?q=Rosewood%20Irrigation%20Maintenance').get_json()
        self.assertEqual(j['pick']['id'], 'CR')

    def test_picking_a_client_is_remembered_for_the_vendors_name(self):
        """Wettech still writes "Lee Memorial"; the office picks Hodges Funeral Home once."""
        hodges = [{'id': 'CH', 'name': 'Hodges Funeral Home', 'isLead': False, 'isArchived': False}]
        fake = FakeJobber(clients=hodges)
        P.jobber_gql = fake
        self.extracts['b-lee1.pdf'] = extraction('bill', '31001', client='Lee Memorial', subtotal=200)
        b = self.upload('b-lee1.pdf')
        r = self.c.post(f"/pumps/api/docs/{b['doc_id']}/invoice",
                        json={'client_id': 'CH', 'client_name': 'Hodges Funeral Home'}).get_json()
        self.assertTrue(r['success'], r)
        names = {n['place']: n for n in self.c.get('/pumps/api/site-names').get_json()['site_names']}
        self.assertEqual(names['Lee Memorial']['client_name'], 'Hodges Funeral Home')
        # Searching the name now offers Hodges first, already chosen.
        j = self.c.get('/pumps/api/jobber/clients?q=Lee%20Memorial').get_json()
        self.assertEqual((j['pick']['id'], j['candidates'][0]['remembered'] != ''), ('CH', True))
        # The next Lee Memorial bill goes to Hodges without asking.
        fake.clients = []
        self.extracts['b-lee2.pdf'] = extraction('bill', '31002', client='Lee Memorial', subtotal=300)
        b2 = self.upload('b-lee2.pdf')
        r = self.c.post(f"/pumps/api/docs/{b2['doc_id']}/invoice", json={}).get_json()
        self.assertTrue(r['success'], r)
        self.assertEqual([v for q, v in fake.calls if 'invoiceCreate' in q][-1]['input']['clientId'], 'CH')
        # A client picked under its own name teaches nothing.
        self.assertIsNone(P.remember_choice({'client_name': 'Hodges Funeral Home'}, 'CH', 'Hodges Funeral Home'))

    def test_invoice_retries_without_fields_jobber_refuses(self):
        """Jobber's invoice lines don't take saveToProductsAndServices (quote lines do)."""
        class Picky(FakeJobber):
            def __call__(self, query, variables=None):
                if 'invoiceCreate' in query and 'saveToProductsAndServices' in json.dumps(variables):
                    self.calls.append((query, variables))
                    raise P.JobberError('Variable $input of type InvoiceCreateInput! was provided invalid value for '
                                        'lineItems.0.saveToProductsAndServices (Field is not defined on '
                                        'InvoiceCreationLineItemInput)')
                return super().__call__(query, variables)
        fake = Picky()
        P.jobber_gql = fake
        self.extracts['b-picky.pdf'] = extraction('bill', '31100', client='Lakeside Pines', subtotal=600)
        b = self.upload('b-picky.pdf')
        r = self.c.post(f"/pumps/api/docs/{b['doc_id']}/invoice", json={'client_id': 'C1'}).get_json()
        self.assertTrue(r['success'], r)
        sent = [v for q, v in fake.calls if 'invoiceCreate' in q][-1]['input']['lineItems'][0]
        self.assertNotIn('saveToProductsAndServices', sent)
        self.assertEqual((sent['name'], sent['unitPrice'], sent['taxable']), ('Service Proposal Amount', 780.0, True))

    def test_bill_is_invoiced_on_the_matching_jobber_job(self):
        """Wettech bills "Lee Memorial"; Hodges' job #14511 "Replace broken drop pipe" needs invoicing."""
        self.as_if_clicked()   # the Jobber mechanics, as when a person clicks its button
        HODGES = 'Z2lkOi8vSm9iYmVyL0NsaWVudC8zODg2MDA3MQ=='

        class Fake(FakeJobber):
            def __call__(self, query, variables=None):
                if 'job(id:' in query:
                    self.calls.append((query, variables))
                    jobs = {
                        'J14511': {'id': 'J14511', 'jobNumber': 14511, 'title': 'Replace broken drop pipe',
                                   'instructions': 'Lee Memorial Well 6\n\nAfter making repairs to get pump running, '
                                                   'we found the pipe is broke below the well seal.',
                                   'jobStatus': 'requires_invoicing', 'jobType': 'ONE_OFF', 'total': 3471.43,
                                   'jobberWebUri': 'https://secure.getjobber.com/work_orders/158570173',
                                   'property': {'id': 'P9', 'address': {'street1': '12777 Florida 82', 'city': 'Lehigh Acres'}},
                                   'lineItems': {'nodes': [{'name': 'PROPOSAL AMOUNT SERVICE', 'description': 'Lee Memorial Well 6 ...',
                                                            'quantity': 1, 'unitPrice': 3471.43, 'taxable': False}]}},
                        'J200': {'id': 'J200', 'jobNumber': 14400, 'title': 'Install new zones at the mausoleum',
                                 'instructions': 'Four new zones', 'jobStatus': 'active', 'jobType': 'ONE_OFF', 'total': 16795,
                                 'lineItems': {'nodes': [{'name': 'Zones', 'description': 'Four zones', 'quantity': 1,
                                                          'unitPrice': 16795, 'taxable': True}]}}}
                    return {'job': jobs[variables['id']]}
                if 'client(id' in query:
                    return {'client': {'id': variables['id'], 'name': 'Hodges Funeral Home', 'properties': [],
                                       'jobs(first: 40)': {'nodes': [
                                           {'id': 'J14511', 'jobNumber': 14511, 'title': 'Replace broken drop pipe',
                                            'jobStatus': 'requires_invoicing', 'jobType': 'ONE_OFF'},
                                           {'id': 'J200', 'jobNumber': 14400, 'title': 'Install new zones at the mausoleum',
                                            'jobStatus': 'active', 'jobType': 'ONE_OFF'},
                                           {'id': 'JR', 'jobNumber': 2069, 'title': 'Quarterly 2500', 'jobStatus': 'upcoming',
                                            'jobType': 'RECURRING'}]}}}
                return super().__call__(query, variables)
        fake = Fake(clients=[])
        P.jobber_gql = fake
        P.JOBBER_STATIC_TOKEN, saved = 'test-token', P.JOBBER_STATIC_TOKEN
        try:
            items = [{'name': 'After making repairs to get pump running', 'description': 'Lee Memorial Well 6. After making '
                      'repairs to get pump running, found pump stuck in well, customer will need to call well driller.',
                      'quantity': 1, 'unit_price': 600, 'amount': 600, 'taxable': True, 'is_tax': False}]
            self.extracts['b-leemem.pdf'] = extraction('bill', '31500', client='Lee Memorial', subtotal=600, items=items)
            b = self.upload('b-leemem.pdf')
            inv = b['auto_invoice']
            self.assertEqual(inv['job']['number'], '14511', inv)
            sent = [v for q, v in fake.calls if 'invoiceCreate' in q][-1]['input']
            self.assertEqual((sent['clientId'], sent['jobId']), (HODGES, 'J14511'))
            self.assertEqual([(l['name'], l['unitPrice']) for l in sent['lineItems']], [('PROPOSAL AMOUNT SERVICE', 3472.0)])
            case = self.case(b['case_id'])
            self.assertEqual(case['jobber']['job']['number'], '14511')
            self.assertEqual([i for i in case['issues'] if not i['resolved_at']], [])
            todos = [t['title'] for t in self.c.get('/pumps/api/summary').get_json()['queue']['todos']]
            self.assertIn("Check with Tom - Wettech bill doesn't line up with job #14511", todos)
        finally:
            P.JOBBER_STATIC_TOKEN = saved

    def test_mark_done_remove_and_reopen(self):
        self.extracts['b-done.pdf'] = extraction('bill', '31700', client='Coral Isles', subtotal=500)
        b = self.upload('b-done.pdf')
        cid = b['case_id']
        self.assertTrue([i for i in self.case(cid)['issues'] if not i['resolved_at']])
        self.assertTrue(self.c.post(f'/pumps/api/cases/{cid}/done', json={'note': 'Handled by phone'}).get_json()['success'])
        case = self.case(cid)
        self.assertEqual((case['status'], [i for i in case['issues'] if not i['resolved_at']]), ('closed', []))
        # Step changes later don't reopen a job marked done by hand.
        self.c.patch(f'/pumps/api/cases/{cid}', json={'notes': 'x'})
        self.assertEqual(self.case(cid)['status'], 'closed')
        self.assertNotIn(cid, [c['id'] for c in self.c.get('/pumps/api/cases?status=open').get_json()['cases']])
        self.c.post(f'/pumps/api/cases/{cid}/done', json={'reopen': True})
        self.assertEqual(self.case(cid)['status'], 'open')
        self.c.post(f'/pumps/api/cases/{cid}/delete', json={'reason': 'Removed'})
        self.assertEqual(self.case(cid)['status'], 'cancelled')

    def test_maintenance_accounts(self):
        today = P._today
        P._today = lambda: P.datetime(2026, 10, 5).date()
        try:
            j = self.c.get('/pumps/api/maint').get_json()
        finally:
            P._today = today
        acc = {a['name']: a for a in j['accounts']}
        self.assertEqual(sum(1 for a in j['accounts'] if a['active']), 39)
        self.assertEqual(sum(1 for a in j['accounts'] if not a['active']), 13)
        lc = acc['Lake Club (Spanish Wells)']
        self.assertEqual((lc['months'], lc['vendor_cost'], lc['due_this_month']), ('1,4,7,10', '$200.00', True))
        self.assertTrue(acc['Quail Run']['monthly'])
        self.assertFalse(acc['Forum c/o LandQwest Commercial Property']['due_this_month'], 'January/July only')
        self.assertEqual(acc['Warm Springs Comm. Assoc.']['naples_electric'], '$250.00')
        self.assertFalse(acc['Sapphire Lakes']['active'])
        r = self.c.post('/pumps/api/maint', json={'id': acc['Wilshire']['id'], 'active': True, 'months': 'jan apr'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.c.post('/api/pumps/maint', json={'name': 'X'},
                                     headers={'Authorization': 'Bearer test-openclaw-key'}).status_code, 403)

    def test_account_history_lists_every_todo_and_job(self):
        name = 'Lake Club (Spanish Wells)'
        r = self.c.post('/pumps/api/accounts/todo', json={'name': name, 'title': 'Ask about the fountain light',
                                                          'due_on': '2026-10-20'}).get_json()
        self.assertTrue(r['success'], r)
        self.assertEqual(r['todos'][0]['title'], 'Ask about the fountain light')
        # A to-do written on Today that names the client counts too, done or not.
        self.c.post('/pumps/api/todos', json={'title': 'Call Spanish Wells Lake Club about the gate code'})
        tid = [t for t in self.c.get('/pumps/api/todos').get_json()['todos'] if 'gate code' in t['title']][0]['id']
        self.c.post(f'/pumps/api/todos/{tid}/done', json={'done': True})
        self.c.post('/pumps/api/todos', json={'title': 'Order printer paper'})
        h = self.c.get('/pumps/api/accounts/history?name=' + name).get_json()
        titles = {t['title']: t for t in h['todos']}
        self.assertIn('Ask about the fountain light', titles)
        self.assertTrue(titles['Call Spanish Wells Lake Club about the gate code']['done_at'])
        self.assertNotIn('Order printer paper', titles)
        # The account page carries its setup too: the pump schedule, the lake, its Jobber links.
        self.assertEqual(h['account']['pump']['months'], '1,4,7,10')
        self.assertIn('docs', h)
        self.assertEqual(set(h['jobber']), {'client', 'recurring', 'client_ids'})
        self.assertEqual(P._jobber_client_uri('Z2lkOi8vSm9iYmVyL0NsaWVudC80OTAwNzI1OA=='),
                         'https://secure.getjobber.com/clients/49007258')
        self.assertEqual(self.c.get('/pumps/api/accounts/history?name=Nobody').status_code, 400)

    def test_month_maintenance_and_subcontractor_notified(self):
        today = P._today
        P._today = lambda: P.datetime(2026, 10, 5).date()
        try:
            j = self.c.get('/pumps/api/maint/schedule?month=2026-10').get_json()
            rows = {(r['account'], r['vendor']): r for r in j['rows']}
            lc = rows[('Lake Club (Spanish Wells)', 'Wettech')]
            self.assertIsNone(lc['notified'])
            self.assertIn('Lake%20Club', j['wettech_mailto'])
            self.assertFalse(any(a == 'Forum c/o LandQwest Commercial Property' for a, _ in rows), 'January/July only')
            # Only the subcontractor the account has, per the master list: Allura and
            # Wild Blue are Wettech (Justin) only, Clubside's lake is Gulfshore (Jordan) only.
            for acct in ('Allura', 'Wild Blue'):
                self.assertEqual({v for a, v in rows if a == acct}, {'Wettech'}, acct)
            self.assertNotIn(('Clubside', 'Wettech'), rows)
            r = self.c.post('/pumps/api/maint/notified', json={'month': '2026-10', 'vendor': 'Wettech',
                                                               'accounts': ['Lake Club (Spanish Wells)'], 'how': 'phone'})
            j = r.get_json()
            lc = {(x['account'], x['vendor']): x for x in j['rows']}[('Lake Club (Spanish Wells)', 'Wettech')]
            self.assertEqual(lc['notified']['how'], 'phone')
            # (Visits already done or billed count as told on their own since Nov 2026 - only the hand-marked here.)
            self.assertEqual(sum(1 for x in j['rows'] if x['vendor'] == 'Wettech' and x['notified']
                                 and not x['notified'].get('auto')), 1)
            hist = self.c.get('/pumps/api/accounts/history?name=Lake Club (Spanish Wells)').get_json()
            self.assertEqual([(n['month'], n['vendor']) for n in hist['notices']], [('2026-10', 'Wettech')])
            # Next month is its own list; un-marking takes it back off.
            self.assertNotIn(('Lake Club (Spanish Wells)', 'Wettech'),
                             {(x['account'], x['vendor']) for x in
                              self.c.get('/pumps/api/maint/schedule?month=2026-11').get_json()['rows']})
            j = self.c.post('/pumps/api/maint/notified', json={'month': '2026-10', 'vendor': 'Wettech', 'notified': False,
                                                               'account': 'Lake Club (Spanish Wells)'}).get_json()
            self.assertIsNone({(x['account'], x['vendor']): x for x in j['rows']}[('Lake Club (Spanish Wells)', 'Wettech')]['notified'])
            self.assertEqual(self.c.post('/pumps/api/maint/notified', json={'vendor': 'Acme', 'account': 'X'}).status_code, 400)
        finally:
            P._today = today

    def test_matching_helpers(self):
        self.assertGreater(P.similarity('Reserve at Estero - Lee County',
                                        'THE RESERVE AT ESTERO c/o ALLIANT PROPERTY MANAGEMENT, LLC.'), 0.95)
        self.assertGreater(P.similarity('Moritz HOA', 'St. Moritz C/O Suitor Middleton Cox & Associates'), 0.8)
        self.assertLess(P.similarity('Moritz HOA', 'Pebblebrook HOA'), 0.3)
        self.assertEqual(P.po_key('PO#0153'), '153')
        self.assertEqual(P.po_from_title('Service Call - WET***SC PUMP PO#0153'), '153')
        self.assertEqual(P.po_from_title('Pump Service call - PO322 Wttech'), '322')
        self.assertEqual(P._scada_site('Estimate to Renew the SCADA system-Dec 2023-Dec 2024'), '')
        self.assertEqual(P._scada_site('Scada Annual Renewal -Athletic Field'), 'Athletic Field')
        self.assertEqual(P._category('Pump Service call - PO322 Wttech'), 'pump')
        self.assertEqual(P._category('Service call - Diver to clean filter'), 'diver')
        self.assertEqual(P._category('SC- IRRIGATION'), '')

    def test_wettech_invoice_layout_without_claude(self):
        text = '''Invoice
Date Invoice #
of Southwest Florida LLC 9/30/2026 29067
451 Interstate Court
Phone # 941-232-4629 Fax # 941-371-5151
License #CFC1429137 office@wettec.biz
Bill To
Stahlman-England Irrigation
P.O. No. Terms
Andrea
Quantity Description Rate Amount
Sample Lakes - Lee County
Field service to furnish and install new 6" victaulic butterfly 1,803.81 1,803.81T
valve and couplings, pressurized and tested system. As per
quotation.
Sales Tax 6.5% 6.50% 117.25
Total $1,921.06
W/O No. 41105'''
        x = P._clean_extraction(P._regex_extract(text, 'office@wettec.biz'))
        self.assertEqual((x['kind'], x['doc_number'], x['doc_date'], x['vendor']), ('bill', '29067', '2026-09-30', 'Wettech'))
        self.assertEqual((x['po_number'], x['ordered_by'], x['wo_number']), ('', 'Andrea', '41105'))
        self.assertEqual((x['subtotal'], x['tax'], x['total']), (1803.81, 117.25, 1921.06))
        self.assertEqual(x['client_name'], 'Sample Lakes')
        self.assertEqual(len(x['line_items']), 1)
        self.assertTrue(x['line_items'][0]['taxable'])
        self.assertIn('pressurized and tested system', x['line_items'][0]['description'])

    def test_mailbox_scan(self):
        report = make_report(customer='Stahlman-Osprey Point HOA')
        self.extracts['Inv_31000.pdf'] = extraction('bill', '31000', po='PO777', client='Osprey Point', subtotal=250)
        self.texts['Inv_31000.pdf'] = 'Invoice ... office@wettec.biz'
        self.texts['menu.pdf'] = 'Lunch menu for Friday'
        mail = [('m1', {'from': {'emailAddress': {'address': 'office@wettec.biz'}}, 'subject': 'Report and invoice',
                        'receivedDateTime': '2026-10-01T12:00:00Z'}),
                ('m2', {'from': {'emailAddress': {'address': 'someone@example.com'}}, 'subject': 'Lunch',
                        'receivedDateTime': '2026-10-01T12:00:00Z'})]
        atts = {'m1': [('9-30 Osprey Point.docx', report), ('Inv_31000.pdf', b'%PDF fake 31000')],
                'm2': [('menu.pdf', b'%PDF menu')]}
        seen = {}

        def fetch(log_table, extensions, since):
            seen.update(log_table=log_table, extensions=extensions, since=since)
            return {'emails': mail, 'source': 'graph_api', 'diagnostics': {}}
        P.CFG.update(fetch_emails=fetch, graph_attachments=lambda uid: atts[uid], email_enabled=True)
        out = P.scan_mailbox()
        self.assertEqual(out['documents_added'], 2, out)
        self.assertEqual(out['skipped'], 1)
        self.assertIn('.docx', seen['extensions'])
        self.assertEqual(seen['log_table'], 'pump_email_scan_log')
        conn = P._conn()
        logged = {r[0] for r in conn.execute('SELECT email_uid FROM pump_email_scan_log')}
        conn.close()
        self.assertTrue({'m1', 'm2'} <= logged, 'every email is only looked at once')
        # What happened to each file is kept for "Recent files", even after an automatic scan.
        recent = self.c.get('/pumps/api/scan').get_json()['recent_files']
        what = {f['file']: f['what'] for f in recent}
        self.assertIn('Added as a bill', what['Inv_31000.pdf'])
        self.assertIn('not pump related', what['menu.pdf'])


    def test_mailbox_scan_tries_a_failed_file_again(self):
        self.extracts['Inv_31010.pdf'] = extraction('bill', '31010', po='PO778', client='Osprey Point', subtotal=250)
        self.texts['Inv_31010.pdf'] = self.texts['Inv_31011.pdf'] = 'Invoice ... office@wettec.biz'
        self.extracts['Inv_31011.pdf'] = extraction('bill', '31011', po='PO779', client='Osprey Point', subtotal=260)
        mail = [('rt1', {'from': {'emailAddress': {'address': 'office@wettec.biz'}}, 'subject': 'Two invoices',
                         'receivedDateTime': '2026-10-01T12:00:00Z'})]
        files = [('Inv_31010.pdf', b'%PDF fake 31010'), ('Inv_31011.pdf', b'%PDF fake 31011')]
        P.CFG.update(fetch_emails=lambda log_table, extensions, since: {'emails': mail, 'source': 'graph_api', 'diagnostics': {}},
                     graph_attachments=lambda uid: files, email_enabled=True)
        ingest, read, bad = P.ingest_document, [], ['Inv_31011.pdf']

        def flaky(filename, data, **k):
            read.append(filename)
            if filename in bad:
                raise OSError('disk')
            return ingest(filename, data, **k)
        P.ingest_document = flaky
        self.addCleanup(setattr, P, 'ingest_document', ingest)
        conn = P._conn()
        self.addCleanup(conn.close)
        logged = lambda: conn.execute("SELECT COUNT(*) FROM pump_email_scan_log WHERE email_uid='rt1'").fetchone()[0]
        self.assertEqual(P.scan_mailbox()['documents_added'], 1)
        self.assertEqual(logged(), 0, 'not marked as read')
        bad.clear()
        self.assertEqual(P.scan_mailbox()['documents_added'], 1)
        self.assertEqual(read, ['Inv_31010.pdf', 'Inv_31011.pdf', 'Inv_31011.pdf'], 'the good one is not read twice')
        self.assertEqual((logged(), P._state_get('scan_retry:rt1')), (1, None))
        # Still failing after a day: a to-do, and it stops trying.
        mail[0] = ('rt2', mail[0][1])

        def broken(uid):
            raise OSError('mailbox timed out')
        P.CFG['graph_attachments'] = broken
        P._state_set('scan_retry:rt2', {'since': (datetime.now() - timedelta(hours=25)).strftime('%Y-%m-%d %H:%M:%S')})
        P.scan_mailbox()
        todo = conn.execute("SELECT title, detail FROM pump_todos WHERE key='scan-failed:rt2'").fetchone()
        self.assertIn('Two invoices', todo['title'])
        self.assertIn('mailbox timed out', todo['detail'])
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM pump_email_scan_log WHERE email_uid='rt2'").fetchone()[0], 1)
        conn.execute("DELETE FROM pump_todos WHERE key='scan-failed:rt2'")
        conn.commit()


    # ── chasing the vendor ──────────────────────────────────────────────────
    def _chase_case(self, **fields):
        conn = P._conn()
        try:
            cid = P.create_case(conn, {'vendor': 'Wettech', 'opened_on': '2026-10-05', **fields}, 'test')
            conn.commit()
        finally:
            conn.close()
        return cid

    def _chase(self, cid, today):
        conn = P._conn()
        try:
            return P.vendor_chase(P._case_dict(conn.execute('SELECT * FROM pump_cases WHERE id=?', (cid,)).fetchone()),
                                  today=today)
        finally:
            conn.close()

    def test_follow_up_with_the_vendor_on_a_job(self):
        """Approved job: it waits on Wettech's parts, and comes up to follow up
        14 days after the approval (Oct 2026). Tom says "later next week" on Fri Oct 9 -> scheduled for Fri Oct 16, nothing to do until Mon Oct 19,
        then a follow-up if the work isn't in."""
        from datetime import date
        cid = self._chase_case(title='Chase Suites lift pump', client_name='Chase Suites')
        self.c.patch(f'/pumps/api/cases/{cid}', json={'steps': {k: '2026-10-08' for k in
                                                                 ('vendor_quote', 'client_quote', 'client_approved')}})
        self.assertEqual(self.case(cid)['stage'], 'scheduled')
        ch = self._chase(cid, date(2026, 10, 9))
        self.assertEqual((ch['phase'], ch['state'], ch['check_on']), ('job', 'waiting', '2026-10-22'))
        self.assertIn('waiting on parts', ch['reason'])
        self.assertEqual(self._chase(cid, date(2026, 10, 22))['state'], 'follow_up')
        conn = P._conn()
        try:
            P.log_vendor_follow(conn, cid, 'Simon', 'Tom', 'call', "He'll be out later next week", '2026-10-16',
                                today=date(2026, 10, 9))
            conn.commit()
        finally:
            conn.close()
        case = self.case(cid)
        self.assertEqual(case['stage'], 'work_done', 'a date from the vendor schedules it')
        self.assertEqual(case['scheduled_for'], '2026-10-16')
        ch = self._chase(cid, date(2026, 10, 12))
        self.assertEqual((ch['state'], ch['check_on'], ch['said']), ('waiting', '2026-10-19', "He'll be out later next week"))
        self.assertIn('Tom said by 2026-10-16', ch['reason'])
        ch = self._chase(cid, date(2026, 10, 19))
        self.assertEqual(ch['state'], 'follow_up')
        self.assertIn("isn't in yet", ch['reason'])
        # Once the work is in, there is nothing to chase.
        self.c.patch(f'/pumps/api/cases/{cid}', json={'steps': {'work_done': '2026-10-15'}})
        self.assertNotIn(self.case(cid)['stage'], P.CHASE_PHASES)
        self.assertIsNone(self._chase(cid, date(2026, 10, 19)))
        self.assertIn('followed up with the vendor', [e['action'] for e in self.case(cid)['events']])

    def test_follow_up_with_the_vendor_on_a_quote(self):
        """Waiting on Wettech's quote: follow up after 3 workdays with no word;
        a call with no date waits another 3; the To do list shows it when due."""
        from datetime import date
        cid = self._chase_case(title='Chase Pointe pump quote', client_name='Chase Pointe', opened_on='2026-10-08')
        self.assertEqual(self.case(cid)['stage'], 'vendor_quote')
        self.assertEqual(self._chase(cid, date(2026, 10, 9))['state'], 'waiting')
        ch = self._chase(cid, date(2026, 10, 13))
        self.assertEqual((ch['phase'], ch['state'], ch['check_on']), ('quote', 'follow_up', '2026-10-13'))
        real = P._today, P._now_text
        P._today, P._now_text = (lambda: date(2026, 10, 13)), (lambda: '2026-10-13 10:00:00')
        try:
            q = self.c.get('/pumps/api/summary').get_json()['queue']
            self.assertIn(cid, [c['id'] for c in q['vendor_follow_ups']])
            self.assertNotIn(cid, [c['id'] for c in q['waiting_vendor_quote']])
            r = self.c.post(f'/pumps/api/cases/{cid}/vendor_follow', json={'who': 'Tom', 'how': 'text',
                                                                          'said': 'Working on it'})
            self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
            ch = r.get_json()['case']['chase']
            self.assertEqual((ch['state'], ch['check_on'], ch['how']), ('waiting', '2026-10-16', 'text'))
            q = self.c.get('/pumps/api/summary').get_json()['queue']
            self.assertNotIn(cid, [c['id'] for c in q['vendor_follow_ups']])
            self.assertIn(cid, [c['id'] for c in q['waiting_vendor_quote']])
            self.assertIn('Chase Pointe', P.build_digest()['html'])
            bad = self.c.post(f'/pumps/api/cases/{cid}/vendor_follow', json={'expect_by': 'soon'})
            self.assertEqual(bad.status_code, 400)
        finally:
            P._today, P._now_text = real

    def test_homewood_follow_up_is_kept(self):
        """Oct 9: Tom (Wettech) will be out to Homewood Suites later next week."""
        from datetime import date
        conn = P._conn()
        try:
            todo = conn.execute("SELECT title, due_on FROM pump_todos WHERE key='homewood_follow_oct26'").fetchone()
            self.assertIsNotNone(todo, 'no Homewood job in a fresh database: a to-do instead')
            self.assertEqual(todo['due_on'], '2026-10-19')
            cid = P.create_case(conn, {'title': 'Homewood Suites pump repair', 'vendor': 'Wettech'}, 'test')
            for k in ('vendor_quote', 'client_quote', 'client_approved'):
                P._set_step(conn, cid, k, at='2026-10-07')
            conn.execute("DELETE FROM pump_state WHERE key='homewood_follow_oct26'")
            conn.commit()
            P._seed_homewood_follow_up(conn)
        finally:
            conn.close()
        case = self.case(cid)
        self.assertEqual((case['stage'], case['scheduled_for']), ('work_done', '2026-10-16'))
        ch = self._chase(cid, date(2026, 10, 12))
        self.assertEqual((ch['state'], ch['who'], ch['check_on']), ('waiting', 'Tom', '2026-10-19'))


    def test_write_a_to_do_from_an_explanation(self):
        """Someone explains what they need to do; the app (no AI) shortens it to a to-do to check first."""
        from datetime import date
        fri = date(2026, 10, 9)
        r = self.c.post('/pumps/api/todos/reword', json={'text': 'I need to call Tom at Wettech about Homewood '
                                                                 'Suites. He said later next week.'})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        t = r.get_json()['todo']
        self.assertEqual((t['title'], t['detail']), ('Call Tom at Wettech about Homewood Suites',
                                                     'He said later next week.'))
        self.assertEqual(self.c.post('/pumps/api/todos/reword', json={'text': ' '}).status_code, 400)
        t = P.reword_todo('so remind me to send Allura the pump quote by Friday', today=fri)
        self.assertEqual((t['title'], t['detail'], t['due_on']), ('Send Allura the pump quote by Friday', '', '2026-10-16'))
        due = lambda text, today=fri: P.due_from_text(text, today)
        self.assertEqual(due('tomorrow'), '2026-10-10')
        self.assertEqual(due('get it done this week'), '2026-10-09')
        self.assertEqual(due('next week'), '2026-10-16')
        self.assertEqual(due('before the end of the month'), '2026-10-31')
        self.assertEqual(due('due 10/20'), '2026-10-20')
        self.assertEqual(due('by 1/5'), '2027-01-05')
        self.assertEqual(due('order a 1/2 HP motor'), '', 'a fraction is not a date')
        self.assertEqual(due('next friday', date(2026, 10, 12)), '2026-10-23')
        self.assertEqual(due('call Quail Run'), '')
        long = P.reword_todo('we need to get the SCADA quote out to Cross Creek before the end of the month, they renew '
                             'in November and Medallion pays it', today=fri)
        self.assertTrue(long['title'].startswith('Get the SCADA quote out to Cross Creek') and len(long['title']) <= 81)
        self.assertIn('Medallion pays it', long['detail'])
        self.assertEqual(long['due_on'], '2026-10-31')
        r = self.c.post('/pumps/api/todos', json={'title': t['title'], 'detail': 'They asked on the phone.',
                                                  'due_on': t['due_on']})
        row = next(x for x in r.get_json()['todos'] if x['title'] == 'Send Allura the pump quote by Friday')
        self.assertEqual((row['detail'], row['due_on'], row['kind']), ('They asked on the phone.', '2026-10-16', 'manual'))


class PhotoApiTest(unittest.TestCase):
    """Agent API for field stills, flags, the tech thread, and pump locations."""

    def setUp(self):
        self.c = A.app.test_client()
        A.app.config['WTF_CSRF_ENABLED'] = False
        with self.c.session_transaction() as s:
            s['username'], s['role'], s['full_name'] = 'office1', 'office', 'Office Tester'
        self._key = P.PUMP_MANAGER_WEBHOOK_KEY
        P.PUMP_MANAGER_WEBHOOK_KEY = 'pm-photo-key'
        self.H = {'Authorization': 'Bearer pm-photo-key'}
        self._geo = os.environ.get('PUMP_GEOCODE')
        os.environ['PUMP_GEOCODE'] = '0'
        self._hook = os.environ.pop('PUMP_MANAGER_REVIEW_WEBHOOK_URL', None)

    def tearDown(self):
        P.PUMP_MANAGER_WEBHOOK_KEY = self._key
        if self._geo is None:
            os.environ.pop('PUMP_GEOCODE', None)
        else:
            os.environ['PUMP_GEOCODE'] = self._geo
        if self._hook is None:
            os.environ.pop('PUMP_MANAGER_REVIEW_WEBHOOK_URL', None)
        else:
            os.environ['PUMP_MANAGER_REVIEW_WEBHOOK_URL'] = self._hook

    def _jpeg(self, color=(20, 40, 180), size=(2400, 1800)):
        import base64
        from PIL import Image
        buf = io.BytesIO()
        Image.new('RGB', size, color).save(buf, format='JPEG', quality=85)
        return base64.b64encode(buf.getvalue()).decode('ascii')

    def _case(self, title='Field pump'):
        conn = P._conn()
        try:
            cid = P.create_case(conn, {'title': title, 'client_name': 'Photo Oaks', 'site': '9 Palm St, Naples',
                                       'vendor': 'Wettech'}, 'test')
            conn.commit()
            return cid
        finally:
            conn.close()

    def test_local_ai_answer_skips_the_webhook_and_is_tagged(self):
        """The Pump Assistant's own fast model answers: no Pump Manager webhook, and its reply is tagged (Dec 2026)."""
        cid = self._case()
        act = lambda body: self.c.post('/pumps/api/agent/actions', json=body, headers=self.H)
        calls = []

        class _Resp:
            status_code = 204

        os.environ['PUMP_MANAGER_REVIEW_WEBHOOK_URL'] = 'https://hooks.example.test/review'
        saved_post = P.http_requests.post
        P.http_requests.post = lambda url, json=None, headers=None, timeout=None: calls.append(json) or _Resp()
        try:
            ask = act({'type': 'request_review', 'case_id': cid, 'request_type': 'ask', 'question': 'Why the trip?',
                       'device_name': 'Tech iPhone', 'notify': False}).get_json()
            normal = act({'type': 'request_review', 'case_id': cid, 'request_type': 'ask', 'question': 'Again?'}).get_json()
        finally:
            P.http_requests.post = saved_post
            os.environ.pop('PUMP_MANAGER_REVIEW_WEBHOOK_URL', None)
        self.assertEqual((ask['webhook'], normal['webhook']), ('skipped', 'sent'))
        self.assertEqual(len(calls), 1)
        bad = act({'type': 'reply_to_tech', 'case_id': cid, 'request_id': ask['review']['id'], 'text': 'x',
                   'source': 'somebody'})
        self.assertEqual(bad.status_code, 400)
        reply = act({'type': 'reply_to_tech', 'case_id': cid, 'request_id': ask['review']['id'],
                     'text': 'Low suction. 1. Check the intake screen', 'source': 'local_ollama'}).get_json()
        self.assertEqual(reply['message']['source'], 'local_ollama')
        thread = self.c.get(f'/pumps/api/agent/jobs/{cid}/thread', headers=self.H).get_json()['thread']
        managers = [m for m in thread['messages'] if m['role'] == 'manager']
        self.assertEqual([m['source'] for m in managers], ['local_ollama'])
        answered = [r for r in thread['reviews'] if r['id'] == ask['review']['id']][0]
        self.assertEqual(answered['status'], 'answered')
        self.assertTrue(any(e['actor'] == P.LOCAL_AI_AGENT for e in self.case_events(cid)))

    def test_local_ai_holding_reply_leaves_the_question_for_pump_manager(self):
        """Qwen hands a hard question to Pump Manager: its holding line goes on the thread, the question stays
        open, and Pump Manager's own answer then closes it (Dec 2026)."""
        cid = self._case()
        act = lambda body: self.c.post('/pumps/api/agent/actions', json=body, headers=self.H)
        ask = act({'type': 'request_review', 'case_id': cid, 'request_type': 'ask', 'question': 'Part number?',
                   'device_name': 'Tech iPhone'}).get_json()
        rid = ask['review']['id']
        # Only the fast local model may send a holding reply.
        self.assertEqual(act({'type': 'reply_to_tech', 'case_id': cid, 'request_id': rid, 'text': 'Checking.',
                              'interim': True}).status_code, 400)
        hold = act({'type': 'reply_to_tech', 'case_id': cid, 'request_id': rid, 'source': 'local_ollama',
                    'interim': True, 'text': 'Let me check that with Pump Manager.'}).get_json()
        self.assertEqual(hold['message']['request_type'], 'interim')
        thread = self.c.get(f'/pumps/api/agent/jobs/{cid}/thread', headers=self.H).get_json()['thread']
        self.assertTrue(thread['waiting'])
        self.assertEqual([r['status'] for r in thread['reviews'] if r['id'] == rid], ['pending'])
        # Pump Manager answers later, without naming the review: it closes the open question.
        act({'type': 'reply_to_tech', 'case_id': cid, 'text': 'Seal kit 12-345, see manual p. 40.'})
        thread = self.c.get(f'/pumps/api/agent/jobs/{cid}/thread', headers=self.H).get_json()['thread']
        self.assertFalse(thread['waiting'])
        answered = [r for r in thread['reviews'] if r['id'] == rid][0]
        self.assertEqual((answered['status'], answered['reply_text']), ('answered', 'Seal kit 12-345, see manual p. 40.'))
        self.assertEqual([m['source'] for m in thread['messages'] if m['role'] == 'manager'], ['local_ollama', ''])

    def test_pre_arrival_briefing_is_asked_once_and_answered_into_the_thread(self):
        """Picking a job asks Pump Manager for a briefing: one per job per 12 h, no "looking" spinner, and Pump
        Manager's reply becomes the thread's briefing (Dec 2026)."""
        cid = self._case()
        act = lambda body: self.c.post('/pumps/api/agent/actions', json=body, headers=self.H)
        hooks = []
        import os
        os.environ['PUMP_MANAGER_REVIEW_WEBHOOK_URL'] = 'https://pm.example/review'
        self.addCleanup(os.environ.pop, 'PUMP_MANAGER_REVIEW_WEBHOOK_URL', None)
        real_post = P.http_requests.post

        class Ok:
            status_code = 200

        def fake_post(url, json=None, **kw):
            hooks.append(json)
            return Ok()
        P.http_requests.post = fake_post
        self.addCleanup(setattr, P.http_requests, 'post', real_post)
        brief = {'type': 'request_review', 'case_id': cid, 'request_type': 'brief', 'device_name': 'Tech iPhone'}
        first = act(brief).get_json()
        self.assertEqual(first['webhook'], 'sent')
        self.assertEqual(hooks[0]['request_type'], 'brief')
        self.assertIn('Pre-arrival briefing', hooks[0]['question'])
        rid = first['review']['id']
        again = act(brief).get_json()  # a reload, or a second tech on the same job
        self.assertEqual((again['webhook'], again['review']['id']), ('already', rid))
        self.assertEqual(len(hooks), 1)
        thread = self.c.get(f'/pumps/api/agent/jobs/{cid}/thread', headers=self.H).get_json()['thread']
        self.assertFalse(thread['waiting'])
        self.assertEqual((thread['briefing']['review_id'], thread['briefing']['status']), (rid, 'pending'))
        # A question asked meanwhile is answered first by a reply without request_id; the briefing stays open.
        ask = act({'type': 'request_review', 'case_id': cid, 'request_type': 'ask', 'question': 'Breaker?',
                   'notify': False}).get_json()
        act({'type': 'reply_to_tech', 'case_id': cid, 'text': 'Check the main breaker.'})
        thread = self.c.get(f'/pumps/api/agent/jobs/{cid}/thread', headers=self.H).get_json()['thread']
        statuses = {r['id']: r['status'] for r in thread['reviews']}
        self.assertEqual((statuses[ask['review']['id']], statuses[rid]), ('answered', 'pending'))
        reply = act({'type': 'reply_to_tech', 'case_id': cid, 'request_id': rid,
                     'text': 'Two 15 hp Goulds, VFD tripped twice last summer. Bring a spare contactor.'}).get_json()
        self.assertEqual(reply['message']['request_type'], 'briefing')
        thread = self.c.get(f'/pumps/api/agent/jobs/{cid}/thread', headers=self.H).get_json()['thread']
        self.assertEqual(thread['briefing']['status'], 'answered')
        self.assertIn('spare contactor', thread['briefing']['text'])
        self.assertEqual(thread['briefing']['message_id'], reply['message']['id'])
        self.assertEqual(act(brief).get_json()['webhook'], 'already')

    def test_an_unanswered_briefing_is_sent_again_after_a_while(self):
        import pump_photos as PP
        cid = self._case()
        conn = P._conn()
        try:
            first = PP.create_review(conn, case_id=cid, request_type='brief', question='', photo_ids=[])
            self.assertFalse(first['existing'])
            self.assertFalse(PP.create_review(conn, case_id=cid, request_type='brief', question='', photo_ids=[])['resend'])
            old = (PP.datetime.now(PP.TZ) - PP.timedelta(minutes=30)).strftime('%Y-%m-%d %H:%M:%S')
            conn.execute('UPDATE pump_photo_reviews SET created_at=? WHERE id=?', (old, first['id']))
            again = PP.create_review(conn, case_id=cid, request_type='brief', question='', photo_ids=[])
            self.assertEqual((again['id'], again['existing'], again['resend']), (first['id'], True, True))
            stale = (PP.datetime.now(PP.TZ) - PP.timedelta(hours=13)).strftime('%Y-%m-%d %H:%M:%S')
            conn.execute('UPDATE pump_photo_reviews SET created_at=? WHERE id=?', (stale, first['id']))
            fresh = PP.create_review(conn, case_id=cid, request_type='brief', question='', photo_ids=[])
            self.assertNotEqual(fresh['id'], first['id'])
        finally:
            conn.close()

    def test_job_notes_show_near_the_top(self):
        import pumps_page
        page = pumps_page.PUMPS_PAGE
        body = page[page.index('function renderCase('):]
        self.assertLess(body.index('${notesHtml(c)}'), body.index('${statusSec(c)}'), 'notes sit above the folded sections')
        self.assertIn("e.action === 'note'", page)

    def test_agent_photos_flags_thread_and_location(self):
        import base64
        import pumps_page
        page = pumps_page.PUMPS_PAGE
        self.assertIn('Field photos', page)
        self.assertIn('for invoice', page.lower())
        self.assertNotIn('deletePhoto', page)
        self.assertNotIn('Delete photo', page)
        self.assertEqual(self.c.get('/pumps/api/agent/photos/unreviewed').status_code, 401)
        cid = self._case()
        act = lambda body: self.c.post('/pumps/api/agent/actions', json=body, headers=self.H)
        bad = act({'type': 'upload_photo', 'case_id': cid, 'content_base64': base64.b64encode(b'\x00\x00\x00\x18ftypisom' + b'\x00' * 40).decode(),
                   'source': 'tap'})
        self.assertEqual(bad.status_code, 400)
        big = act({'type': 'upload_photo', 'case_id': cid, 'content_base64': self._jpeg(), 'source': 'interval',
                   'device_name': 'Tech iPhone', 'caption': 'VFD', 'lat': 26.31, 'lng': -81.72})
        self.assertTrue(big.get_json()['success'], big.get_json())
        photo = big.get_json()['photo']
        self.assertLessEqual(max(photo['width'], photo['height']), 1920)
        self.assertGreaterEqual(min(photo['width'], photo['height']), 1000)
        self.assertEqual((photo['lat'], photo['lng'], photo['device_name'], photo['caption']), (26.31, -81.72, 'Tech iPhone', 'VFD'))
        dup = act({'type': 'upload_photo', 'case_id': cid, 'content_base64': self._jpeg(), 'source': 'interval'})
        self.assertTrue(dup.get_json()['skipped'])
        tap = act({'type': 'upload_photo', 'case_id': cid, 'content_base64': self._jpeg((200, 10, 10)), 'source': 'tap',
                   'caption': 'nameplate'})
        self.assertFalse(tap.get_json()['skipped'])
        listed = self.c.get(f'/pumps/api/agent/jobs/{cid}/photos?all=1', headers=self.H).get_json()
        self.assertEqual(len(listed['photos']), 2)  # ?all=1: shown and hidden (only the top 5 are shown)
        self.assertTrue(listed['photos'][0]['url'].startswith('/pumps/api/agent/photos/'))
        img = self.c.get(photo['url'], headers=self.H)
        self.assertEqual(img.status_code, 200)
        self.assertTrue(img.data.startswith(b'\xff\xd8'))
        packed = self.c.get(photo['url'] + '?format=json', headers=self.H).get_json()
        self.assertTrue(packed['content_base64'])
        flags = act({'type': 'set_photo_flags', 'photo_id': photo['id'], 'relevant': True, 'for_invoice': True, 'note': 'keep'})
        self.assertTrue(flags.get_json()['photo']['reviewed'])
        self.assertTrue(flags.get_json()['photo']['for_invoice'])
        invoice = self.c.get(f'/pumps/api/agent/jobs/{cid}/photos?for_invoice=1', headers=self.H).get_json()['photos']
        self.assertEqual([p['id'] for p in invoice], [photo['id']])
        hidden = act({'type': 'set_photo_flags', 'photo_id': tap.get_json()['photo_id'], 'hidden': True, 'reviewed': True})
        self.assertTrue(hidden.get_json()['photo']['hidden'])
        still = self.c.get(f'/pumps/api/agent/jobs/{cid}/photos?all=1', headers=self.H).get_json()['photos']
        self.assertEqual(len(still), 2)  # hidden is never deleted
        shown = self.c.get(f'/pumps/api/agent/jobs/{cid}/photos', headers=self.H).get_json()['photos']
        self.assertNotIn(tap.get_json()['photo_id'], [p['id'] for p in shown])
        self.assertEqual(self.c.delete(f'/pumps/api/agent/photos/{photo["id"]}', headers=self.H).status_code, 405)
        self.assertEqual(act({'type': 'delete_photo', 'photo_id': photo['id']}).status_code, 400)
        office = self.c.get(f'/pumps/api/cases/{cid}').get_json()['case']
        self.assertEqual(len(office['photos']), 2)
        self.assertIn('messages', office['thread'])
        ask = act({'type': 'request_review', 'case_id': cid, 'request_type': 'ask', 'question': 'No pressure',
                   'photo_ids': [p['id'] for p in still], 'device_name': 'Tech iPhone'})
        body = ask.get_json()
        self.assertTrue(body['success'], body)
        self.assertEqual(body['webhook'], 'unset')
        self.assertEqual(body['review']['photo_ids'], [p['id'] for p in still])
        pending = self.c.get('/pumps/api/agent/reviews?status=pending', headers=self.H).get_json()['reviews']
        self.assertTrue(any(r['id'] == body['review']['id'] for r in pending))
        calls = []

        class _Resp:
            status_code = 204

        def fake_post(url, json=None, headers=None, timeout=None):
            calls.append(json)
            return _Resp()

        os.environ['PUMP_MANAGER_REVIEW_WEBHOOK_URL'] = 'https://hooks.example.test/review'
        saved_post = P.http_requests.post
        P.http_requests.post = fake_post
        try:
            done = act({'type': 'request_review', 'case_id': cid, 'request_type': 'visit_done', 'question': '',
                        'device_name': 'Tech iPhone'})
        finally:
            P.http_requests.post = saved_post
        self.assertEqual(done.get_json()['webhook'], 'sent')
        self.assertEqual(calls[0]['job_id'], cid)
        self.assertEqual(calls[0]['request_type'], 'visit_done')
        self.assertEqual(set(calls[0]), {'job_id', 'request_type', 'question', 'photo_ids', 'review_id'})
        reply = act({'type': 'reply_to_tech', 'case_id': cid, 'request_id': body['review']['id'],
                     'text': '1. Open the disconnect\n2. Read suction pressure',
                     'steps': ['Open the disconnect', 'Read suction pressure']})
        self.assertTrue(reply.get_json()['success'], reply.get_json())
        thread = self.c.get(f'/pumps/api/agent/jobs/{cid}/thread', headers=self.H).get_json()['thread']
        managers = [m for m in thread['messages'] if m['role'] == 'manager']
        self.assertTrue(managers)
        self.assertEqual(managers[0]['steps'][0]['text'], 'Open the disconnect')
        tick = act({'type': 'tick_steps', 'case_id': cid, 'message_id': reply.get_json()['message']['id'], 'done': [1]})
        self.assertTrue(tick.get_json()['message']['steps'][0]['done'])
        case = self.case_events(cid)
        self.assertTrue(any(e['action'] == 'note' and 'disconnect' in (e['detail'] or '').lower() for e in case))
        pin = act({'type': 'confirm_pump_location', 'case_id': cid, 'lat': 26.31, 'lng': -81.72, 'device_name': 'Tech iPhone'})
        act({'type': 'confirm_pump_location', 'case_id': cid, 'lat': 26.311, 'lng': -81.721})
        conn = P._conn()
        try:
            pins = conn.execute('SELECT * FROM pump_sites WHERE case_id=?', (cid,)).fetchall()
        finally:
            conn.close()
        self.assertEqual(len(pins), 1)
        self.assertEqual(pins[0]['source'], 'tech')
        loc = self.c.get('/pumps/api/agent/locate?lat=26.311&lng=-81.721', headers=self.H).get_json()
        self.assertTrue(loc['matched'])
        self.assertEqual(loc['job']['case_id'], cid)
        sites = self.c.get('/pumps/api/agent/sites', headers=self.H).get_json()['sites']
        self.assertTrue(any(s['case_id'] == cid for s in sites))
        self.assertTrue(pin.get_json()['success'])
        flagged = self.c.post(f"/pumps/api/photos/{photo['id']}/flags", json={'hidden': False, 'relevant': True})
        self.assertTrue(flagged.get_json()['success'], flagged.get_json())
        thumb = self.c.get(f"/pumps/api/photos/{photo['id']}/file?thumb=1")
        self.assertEqual(thumb.status_code, 200)
        self.assertTrue(thumb.data.startswith(b'\xff\xd8'))

    def case_events(self, cid):
        return self.c.get(f'/pumps/api/cases/{cid}').get_json()['case']['events']


if __name__ == '__main__':
    unittest.main(verbosity=2)


class LearningApiTest(unittest.TestCase):
    """Lessons, weak spots and suggested fixes through the agent API, and the office page that approves them."""

    setUp = PhotoApiTest.setUp
    tearDown = PhotoApiTest.tearDown
    _case = PhotoApiTest._case

    def act(self, body):
        return self.c.post('/pumps/api/agent/actions', json=body, headers=self.H)

    def hooks(self):
        sent = []

        class Ok:
            status_code = 200
        saved = P.http_requests.post
        P.http_requests.post = lambda url, json=None, **kw: sent.append(json) or Ok()
        self.addCleanup(setattr, P.http_requests, 'post', saved)
        os.environ['PUMP_MANAGER_REVIEW_WEBHOOK_URL'] = 'https://pm.example/review'
        return sent

    def test_a_visit_done_asks_for_a_lesson_and_later_jobs_get_it(self):
        sent = self.hooks()
        cid = self._case('3 hp submersible well 6')
        done = self.act({'type': 'request_review', 'case_id': cid, 'request_type': 'visit_done',
                         'question': 'Replaced the start capacitor, pressure back'}).get_json()
        # The webhook body stays exactly as Pump Manager knows it; it reads lessons itself.
        self.assertEqual(set(sent[0]), {'job_id', 'request_type', 'question', 'photo_ids', 'review_id'})
        lesson = {'type': 'save_lesson', 'case_id': cid, 'review_id': done['review']['id'],
                  'symptom': 'No pressure, motor hums', 'cause': 'Failed start capacitor', 'fix': 'New capacitor',
                  'first_check': 'Suspected broken drop pipe', 'faster': 'Test the capacitor first',
                  'equipment': '3 hp submersible', 'tags': ['capacitor']}
        saved = self.act(lesson).get_json()
        self.assertTrue(saved['success'], saved)
        self.assertEqual(self.act({**lesson, 'cause': 'Failed start capacitor (run side)'}).get_json()['lesson']['id'],
                         saved['lesson']['id'])
        self.assertEqual(self.act({'type': 'save_lesson', 'case_id': cid, 'symptom': 'x'}).status_code, 400)
        # A later job for the same client: the briefing request says to read the lessons first, and they match.
        other = self._case('Well 9 submersible')
        self.act({'type': 'request_review', 'case_id': other, 'request_type': 'brief'})
        self.assertIn('/pumps/api/agent/lessons?case_id=', sent[-1]['question'])
        found = self.c.get(f'/pumps/api/agent/lessons?case_id={other}&q=no pressure', headers=self.H).get_json()
        self.assertIn('same client', found['lessons'][0]['why'])
        self.assertEqual(self.c.get('/pumps/api/agent/lessons').status_code, 401)

    def test_flags_and_the_weak_spot_report(self):
        cid = self._case()
        r = self.act({'type': 'flag_moment', 'kind': 'repeat', 'case_id': cid, 'question': 'I just said it was locked out',
                      'answer': 'Confirm the box is locked out.', 'device_name': 'Tech iPhone'}).get_json()
        self.assertTrue(r['success'] and not r['flag']['already'])
        self.assertTrue(self.act({'type': 'flag_moment', 'kind': 'repeat', 'case_id': cid,
                                  'question': 'I just said it was locked out'}).get_json()['flag']['already'])
        self.assertEqual(self.act({'type': 'flag_moment', 'kind': 'start_pump'}).status_code, 400)
        report = self.c.get('/pumps/api/agent/weak-spots', headers=self.H).get_json()['report']
        self.assertGreaterEqual(report['counts']['repeat'], 1)

    def test_only_a_person_on_the_office_page_approves_a_fix(self):
        fix = self.act({'type': 'suggest_fix', 'kind': 'qwen_rule', 'title': 'No repeated lockout reminder',
                        'problem': 'Repeats checks', 'change': 'Once the tech confirms lockout, never remind them again.'}
                       ).get_json()['fix']
        self.assertEqual(fix['status'], 'new')
        self.assertEqual([r for r in self.c.get('/pumps/api/agent/assistant-rules', headers=self.H).get_json()['rules']
                          if r['id'] > 0], [], 'only the house rules until a person approves one')
        # The agent key can't reach the approval route, and an agent action can't approve either.
        agent = A.app.test_client()
        self.assertEqual(agent.post(f'/pumps/api/learning/fixes/{fix["id"]}', json={'status': 'approved'},
                                    headers=self.H).status_code, 401)
        self.assertEqual(self.act({'type': 'decide_fix', 'id': fix['id'], 'status': 'approved'}).status_code, 400)
        ok = self.c.post(f'/pumps/api/learning/fixes/{fix["id"]}', json={'status': 'approved'}).get_json()
        self.assertEqual((ok['fix']['status'], ok['fix']['decided_by']), ('approved', 'Office Tester'))
        rules = self.c.get('/pumps/api/agent/assistant-rules', headers=self.H).get_json()['rules']
        self.assertIn('No repeated lockout reminder', [r['title'] for r in rules])
        code = self.act({'type': 'suggest_fix', 'kind': 'code', 'title': 'Faster mic restart',
                         'change': 'Restart the recognizer after 300 ms.'}).get_json()['fix']
        self.assertIn('SCADA stays strictly read only', code['prompt'])
        page = self.c.get('/pumps/improvements')
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'Suggested fixes', page.data)
        overview = self.c.get('/pumps/api/learning/overview').get_json()
        self.assertTrue(any(f['title'] == 'Faster mic restart' for f in overview['fixes']))
        self.assertIn('report', overview)

    def test_the_weekly_review_goes_to_pump_manager(self):
        sent = self.hooks()
        self.assertEqual(self.c.post('/pumps/api/learning/weekly', json={}).get_json()['webhook'], 'sent')
        weekly = sent[-1]
        self.assertEqual(weekly['request_type'], 'weekly_review')
        self.assertIn('suggest_fix', weekly['instructions'])
        self.assertIn('counts', weekly['report'])
        self.assertIn('local_ai.py', weekly['code_map'])
        # The automatic check: the clock starts the first time, then a week later it sends.
        P._state_set('learning_weekly_sent_at', None)
        P._weekly_checked[0] = 0
        P._maybe_weekly_review()
        self.assertEqual(len(sent), 1)
        self.assertTrue(P._state_get('learning_weekly_sent_at'))
        long_ago = (P._now() - P.timedelta(days=8)).strftime('%Y-%m-%d %H:%M:%S')
        P._state_set('learning_weekly_sent_at', long_ago)
        P._weekly_checked[0] = 0
        started = []
        saved = P.threading.Thread
        P.threading.Thread = lambda target=None, daemon=None: type('T', (), {'start': lambda self: started.append(target)})()
        self.addCleanup(setattr, P.threading, 'Thread', saved)
        P._maybe_weekly_review()
        self.assertEqual(started, [P.send_weekly_review])
        P._maybe_weekly_review()  # checked again within 15 minutes: nothing
        self.assertEqual(len(started), 1)


class ArgosVmScriptTest(unittest.TestCase):
    """argos_vm/argos_snapshots.py: Grok Bot's VM reads Argos (GET only) and posts snapshots (Dec 2026)."""

    @classmethod
    def setUpClass(cls):
        import importlib.util
        spec = importlib.util.spec_from_file_location('argos_snapshots', os.path.join(ROOT, 'argos_vm', 'argos_snapshots.py'))
        cls.S = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.S)

    def test_argos_is_only_ever_read(self):
        argos = self.S.Argos('k')
        for method, path in (('POST', '/system'), ('PUT', '/system/1/live'), ('GET', '/system/1/write'),
                             ('GET', '/system/1/alarm/ack'), ('GET', '/system/1/../user'), ('DELETE', '/system/1/alarm')):
            with self.assertRaises(self.S.Refused, msg=f'{method} {path}'):
                argos.get(path, method=method)
        with self.assertRaises(self.S.Refused):
            self.S.Argos('').get('/system')

    def test_readings_become_a_snapshot_the_office_app_accepts(self):
        system = {'id': 7, 'name': 'Snapshot Ridge PS', 'status': 'Online'}
        live = {'items': [
            {'name': 'Discharge Pressure', 'value': '62.4', 'unit': 'psi', 'timestamp': 1796126400000},
            {'name': 'Pressure Setpoint', 'value': 65},
            {'name': 'Flow', 'value': 118.2, 'unit': 'gpm'},
            {'name': 'Motor Amps', 'value': 31},
            {'name': 'VFD Frequency', 'value': 54.5, 'unit': 'Hz'},
            {'name': 'Pump 1 Running', 'value': '1'},
            {'name': 'Wet well level', 'value': 4.2, 'unit': 'ft'}]}
        alarms = [{'name': 'Low suction', 'active': True}, {'name': 'VFD fault', 'state': 'Active'},
                  {'name': 'High pressure', 'state': 'Cleared'}]
        snap = self.S.to_snapshot(system, live, alarms, {'snapshot ridge ps': 'Snapshot Ridge'})
        self.assertEqual(snap['station'], 'Snapshot Ridge')
        self.assertEqual(snap['source'], 'argos-vm')
        self.assertEqual(snap['captured_at'], '2026-12-01T12:00:00Z')
        lv = snap['live']
        self.assertEqual((lv['online'], lv['running'], lv['pressure_psi'], lv['setpoint_psi'], lv['flow_gpm'],
                          lv['amps'], lv['hz']), (True, True, 62.4, 65, 118.2, 31, 54.5))
        self.assertEqual((lv['alarms'], lv['faults']), (['Low suction'], ['VFD fault']))
        self.assertIn('Wet well level: 4.2 ft', lv['notes'])
        row, ignored = P.scada_snapshot_clean(snap)
        self.assertEqual(ignored, [])
        offline = self.S.to_snapshot({'id': 8, 'name': 'X', 'status': 'Offline'}, None, None, {})
        self.assertIs(offline['live']['online'], False)


class ScadaSnapshotTest(unittest.TestCase):
    """Read-only Argos snapshots that Pump Manager posts until there is a direct Argos key (Dec 2026)."""

    def setUp(self):
        self.c = A.app.test_client()
        self._key = P.PUMP_MANAGER_WEBHOOK_KEY
        P.PUMP_MANAGER_WEBHOOK_KEY = 'pm-scada-key'
        self.H = {'Authorization': 'Bearer pm-scada-key'}
        conn = P._conn()
        try:
            conn.execute('DELETE FROM pump_scada_snapshots')
            for client in ('Snapshot Ridge', 'CORSA (formerly Estero Crossing)'):
                if not conn.execute('SELECT 1 FROM pump_scada_accounts WHERE client=?', (client,)).fetchone():
                    conn.execute("INSERT INTO pump_scada_accounts (client, renewal_date) VALUES (?, '2027-03-01')",
                                 (client,))
            conn.commit()
        finally:
            conn.close()

    def tearDown(self):
        P.PUMP_MANAGER_WEBHOOK_KEY = self._key

    def post(self, body, headers=None):
        return self.c.post('/pumps/api/agent/scada/snapshots', json=body, headers=self.H if headers is None else headers)

    def scada(self):
        return {r['client']: r for r in self.c.get('/pumps/api/agent/scada', headers=self.H).get_json()['scada']}

    def test_needs_the_agent_key(self):
        snap = {'station': 'Snapshot Ridge', 'live': {'online': True}}
        self.assertEqual(self.post(snap, headers={}).status_code, 401)
        self.assertEqual(self.post(snap, headers={'Authorization': 'Bearer nope'}).status_code, 401)
        self.assertEqual(self.c.get('/pumps/api/agent/scada').status_code, 401)
        self.assertEqual(self.post(snap).status_code, 200)

    def test_grok_bots_snapshot_key_posts_snapshots_and_opens_nothing_else(self):
        old = P.SCADA_SNAPSHOT_KEY
        P.SCADA_SNAPSHOT_KEY = 'vm-snap-key'
        try:
            for h in ({'Authorization': 'Bearer vm-snap-key'}, {'X-Api-Key': 'vm-snap-key'}):
                r = self.post({'station': 'Snapshot Ridge', 'source': 'argos-vm', 'live': {'online': True}}, headers=h)
                self.assertEqual(r.status_code, 200, r.get_json())
            bot = {'Authorization': 'Bearer vm-snap-key'}
            for path in ('/pumps/api/agent/scada', '/pumps/api/agent/jobs', '/pumps/api/agent/todos'):
                self.assertEqual(self.c.get(path, headers=bot).status_code, 401, path)
            # Still read only: the key can't smuggle a command in.
            r = self.post({'station': 'Snapshot Ridge', 'live': {'online': True, 'stop': True}}, headers=bot)
            self.assertEqual(r.status_code, 400)
            self.assertIn('Read-only', r.get_json()['error'])
            P.SCADA_SNAPSHOT_KEY = ''
            self.assertEqual(self.post({'station': 'Snapshot Ridge', 'live': {}}, headers={'Authorization': 'Bearer '}).status_code, 401)
        finally:
            P.SCADA_SNAPSHOT_KEY = old

    def test_upsert_single_and_batch_and_merge_into_the_renewal_list(self):
        r = self.post({'station': 'Snapshot Ridge', 'captured_at': '2026-12-01T13:00:00-05:00',
                       'live': {'online': True, 'running': True, 'pressure_psi': '61.5', 'flow_gpm': 118,
                                'alarms': ['Low suction'], 'notes': 'from the Argos dashboard', 'color': 'red'}})
        self.assertEqual(r.status_code, 200, r.get_json())
        body = r.get_json()
        self.assertEqual(body['saved'], ['Snapshot Ridge'])
        self.assertEqual(body['ignored_fields'], {'Snapshot Ridge': ['live.color']})
        r = self.post({'snapshots': [
            {'station': 'snapshot-ridge', 'captured_at': '2026-12-01T19:00:00Z', 'live': {'pressure_psi': 58, 'hz': 52.4}},
            {'station': 'Corsa', 'captured_at': '2026-12-01T18:30:00Z', 'source': 'argos-export', 'live': {'online': False}},
            {'station': 'Lakewood North PS', 'captured_at': '2026-12-01T18:45:00Z', 'live': {'amps': 31, 'faults': []}},
        ]})
        self.assertEqual(r.get_json()['saved'], ['snapshot-ridge', 'Corsa', 'Lakewood North PS'])
        rows = self.scada()
        ridge = rows['Snapshot Ridge']
        self.assertEqual(ridge['live'], {'pressure_psi': 58, 'hz': 52.4})  # the newer snapshot replaced the old one
        self.assertEqual(ridge['captured_at'], '2026-12-01T19:00:00Z')
        self.assertEqual(ridge['source'], 'argos-snapshot')
        self.assertIn('next_due_on', ridge)  # still the renewal row
        corsa = rows['CORSA (formerly Estero Crossing)']  # matched by its Jobber name
        self.assertEqual((corsa['live'], corsa['source']), ({'online': False}, 'argos-export'))
        extra = rows['Lakewood North PS']  # monitored but not on the renewal list
        self.assertEqual(extra['state'], 'snapshot_only')
        self.assertEqual(extra['live'], {'amps': 31, 'faults': []})
        self.assertNotIn('Corsa', rows)
        conn = P._conn()
        try:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM pump_scada_snapshots').fetchone()[0], 3)
        finally:
            conn.close()
        self.assertTrue(all(r['live'] is None for name, r in rows.items()
                            if name not in ('Snapshot Ridge', 'CORSA (formerly Estero Crossing)', 'Lakewood North PS')))

    ARGOS_30 = ['Allure', 'Autumn Woods - Irrigation System', 'Autumn Woods - Irrigation System 2',
                'Banyan Breeze - Pump System', 'Camas - Willows 1', 'Camas - Willows 2', 'Club Care',
                'Coconut Landing - Pump System', 'Collier Reserve - Clubhouse Pump - Pump System',
                'Community School of Naples', 'Corsa/Estero Crossing - Pump System', 'Cross Creek - Pump System',
                'FGCU - Athletics - Pump System', 'FGCU - Driving Range - Pump System', 'Forum Peninsula - Pump System',
                'Fruitville Commons', 'Henley - Pump System', 'Heritage - Pump System', 'Lely - Pump System',
                'Rosewood - Pump System', 'The Reserve - RSV Pump System', 'The Retreat - Pump System 1',
                'The Retreat - Pump System 2', 'Turn Leaf - Pump System 1', 'Turn Leaf - Pump System 2',
                'Tuscany Isles - Pump System #1', 'Tuscany Isles - Pump System #2', 'Verandas - Pump System',
                'Wild Blue - Lakewood Ranch - Pump System', 'Wild Blue II - Pump System']

    def test_argos_names_map_to_the_renewal_rows(self):
        """Dec 14 2026: the Mac mini watcher's 30 Argos names. Each lands on its SCADA renewal row (Corsa, Community
        School of Naples, The Reserve by name; the rest by site, '- Pump System' left off); a site with two systems
        keeps both; ones not on the renewal list show once per site; Banyan Breeze isn't Banyan Bay, Tuscany Isles
        isn't Tuscany Point, neither Wild Blue is the WildBlue row."""
        r = self.post({'snapshots': [{'station': n, 'captured_at': '2026-12-14T15:00:00Z', 'live': {'online': True}}
                                     for n in self.ARGOS_30]})
        self.assertEqual(len(r.get_json()['saved']), 30)
        rows = self.scada()
        systems = lambda name: sorted(x['station'] for x in rows[name]['systems'])
        self.assertEqual(systems('CORSA (formerly Estero Crossing)'), ['Corsa/Estero Crossing - Pump System'])
        self.assertEqual(systems('COMMUNITY SCHOOL'), ['Community School of Naples'])
        self.assertEqual(systems('RESERVE AT ESTERO'), ['The Reserve - RSV Pump System'])
        self.assertEqual(systems('AUTUMN WOODS'), ['Autumn Woods - Irrigation System', 'Autumn Woods - Irrigation System 2'])
        for row, argos in (('ALLURE', 'Allure'), ('Camas Willows 1', 'Camas - Willows 1'), ('CLUBCARE', 'Club Care'),
                           ('COCONUT LANDING', 'Coconut Landing - Pump System'), ('CROSS CREEK', 'Cross Creek - Pump System'),
                           ('FGCU-Athletics', 'FGCU - Athletics - Pump System'), ('FRUITVILLE COMMONS', 'Fruitville Commons'),
                           ('LELY', 'Lely - Pump System')):
            self.assertEqual(systems(row), [argos], row)
        for row in ('BANYAN BAY', 'Tuscany Point', 'WildBlue', 'OLD COLLIER'):
            self.assertEqual(rows[row]['systems'], [], row)
        self.assertEqual(sorted(x['station'] for x in rows['Turn Leaf']['systems']),
                         ['Turn Leaf - Pump System 1', 'Turn Leaf - Pump System 2'])
        self.assertEqual(rows['Turn Leaf']['state'], 'snapshot_only')
        self.assertIn('Banyan Breeze - Pump System', rows)
        self.assertIn('Wild Blue II - Pump System', rows)
        placed = [x['station'] for r in rows.values() for x in r.get('systems') or []]
        self.assertEqual(sorted(placed), sorted(self.ARGOS_30), 'every station shown once')

    def test_an_older_snapshot_never_rolls_a_station_back(self):
        self.post({'station': 'Snapshot Ridge', 'captured_at': '2026-12-01T19:00:00Z', 'live': {'pressure_psi': 60}})
        r = self.post({'station': 'Snapshot Ridge', 'captured_at': '2026-12-01T18:00:00Z', 'live': {'pressure_psi': 10}})
        self.assertEqual(r.get_json()['skipped_older'], ['Snapshot Ridge'])
        self.assertEqual(self.scada()['Snapshot Ridge']['live'], {'pressure_psi': 60})

    def test_commands_and_bad_values_are_refused_and_nothing_is_saved(self):
        good = {'station': 'Snapshot Ridge', 'live': {'online': True}}
        for bad in (
            {'station': 'Snapshot Ridge', 'live': {'online': True, 'start': True}},
            {'station': 'Snapshot Ridge', 'stop': 1, 'live': {}},
            {'station': 'Snapshot Ridge', 'live': {'pressure_psi': 50, 'override': {'hz': 60}}},
            {'station': 'Snapshot Ridge', 'live': {'alarms': [{'name': 'Low', 'ack': True}]}},
            {'station': 'Snapshot Ridge', 'live': {'Write': 'x'}},
            {'station': 'Snapshot Ridge', 'command': 'reset', 'live': {}},
            {'station': 'Snapshot Ridge', 'live': {'pressure_psi': 'high'}},
            {'station': 'Snapshot Ridge', 'live': {'online': 'yes'}},
            {'station': 'Snapshot Ridge', 'live': 'online'},
            {'station': '', 'live': {'online': True}},
            {'station': 'Snapshot Ridge', 'captured_at': 'yesterday', 'live': {}},
            {'station': 'Snapshot Ridge', 'captured_at': '2099-01-01T00:00:00Z', 'live': {}},
        ):
            r = self.post({'snapshots': [good, bad]})
            self.assertEqual(r.status_code, 400, bad)
            self.assertFalse(r.get_json()['success'])
        self.assertIn('Read-only', self.post({'station': 'X', 'live': {'start': True}}).get_json()['error'])
        self.assertIsNone(self.scada()['Snapshot Ridge']['live'])
        for bad_body in ([], {'snapshots': []}, {'snapshots': 'x'}, {'snapshots': [good] * 201}):
            self.assertEqual(self.post(bad_body).status_code, 400, str(bad_body)[:40])
        # No other method on the snapshot route, and the list stays GET-only for agents.
        self.assertEqual(self.c.get('/pumps/api/agent/scada/snapshots', headers=self.H).status_code, 405)
        self.assertEqual(self.c.delete('/pumps/api/agent/scada/snapshots', headers=self.H).status_code, 405)
        self.assertEqual(self.c.post('/pumps/api/agent/scada', json=good, headers=self.H).status_code, 405)
        self.assertEqual(self.c.post('/pumps/api/agent/actions', json={'type': 'scada_start'},
                                     headers=self.H).status_code, 400)

    def test_time_without_zone_is_utc_and_missing_time_is_now(self):
        self.post({'station': 'Snapshot Ridge', 'captured_at': '2026-12-01T12:00:00', 'live': {}})
        self.assertEqual(self.scada()['Snapshot Ridge']['captured_at'], '2026-12-01T12:00:00Z')
        self.post({'station': 'Snapshot Ridge', 'live': {'online': True}})
        got = self.scada()['Snapshot Ridge']['captured_at']
        self.assertRegex(got, r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$')
        self.assertGreater(got, '2026-12-01T12:00:00Z')


class ReviewWebhookAuthTest(unittest.TestCase):
    """Dec 11 2026: Pump Manager answered the review hook with 401 because it was sent PUMP_MANAGER_WEBHOOK_KEY (the key
    Pump Manager uses to call us). The hook now sends its own PUMP_MANAGER_REVIEW_WEBHOOK_SECRET."""

    def setUp(self):
        self._env = {k: os.environ.get(k) for k in ('PUMP_MANAGER_REVIEW_WEBHOOK_URL', 'PUMP_MANAGER_REVIEW_WEBHOOK_SECRET')}
        self._post, self._key = P.http_requests.post, P.PUMP_MANAGER_WEBHOOK_KEY
        P.PUMP_MANAGER_WEBHOOK_KEY = 'inbound-key'
        os.environ['PUMP_MANAGER_REVIEW_WEBHOOK_URL'] = 'https://hooks.example.test/review'
        self.calls = []

    def tearDown(self):
        P.http_requests.post, P.PUMP_MANAGER_WEBHOOK_KEY = self._post, self._key
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def answer(self, status):
        class _Resp:
            status_code = status

        def fake_post(url, json=None, headers=None, timeout=None):
            self.calls.append(headers)
            return _Resp()
        P.http_requests.post = fake_post

    def review(self):
        return {'id': 1, 'case_id': 7, 'request_type': 'ask', 'question': 'q', 'photo_ids': []}

    def test_sends_the_review_secret_not_the_inbound_key(self):
        os.environ['PUMP_MANAGER_REVIEW_WEBHOOK_SECRET'] = 'review-secret'
        self.answer(200)
        self.assertEqual(P._notify_review(self.review()), 'sent')
        self.assertEqual(self.calls[0]['Authorization'], 'Bearer review-secret')
        self.assertEqual(self.calls[0]['X-Webhook-Secret'], 'review-secret')
        self.assertNotIn('inbound-key', json.dumps(self.calls[0]))

    def test_a_refusal_is_reported_back_as_error(self):
        os.environ['PUMP_MANAGER_REVIEW_WEBHOOK_SECRET'] = 'review-secret'
        self.answer(401)
        self.assertEqual(P._notify_review(self.review()), 'error')

    def test_without_a_review_secret_the_old_headers_stand(self):
        os.environ.pop('PUMP_MANAGER_REVIEW_WEBHOOK_SECRET', None)
        self.answer(200)
        P._notify_review(self.review())
        self.assertEqual(self.calls[0], P._webhook_headers())
