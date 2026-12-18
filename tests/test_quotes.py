"""
Tests for the Quotes module (quotes.py).

    python -m pytest tests/test_quotes.py -q

Runs on a small Flask app with a throwaway database. Quote Processor, Jobber, the speech service and email are
fakes that record what they were asked. Names and addresses are made up.
"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from datetime import timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ['QUOTES_AUTO_RUN'] = 'false'

from flask import Flask  # noqa: E402
from flask_wtf.csrf import CSRFProtect  # noqa: E402

import quotes as Q  # noqa: E402

SECRET = 'shared-secret-for-tests'


class FakeQP:
    def __init__(self):
        self.calls, self.fail_next = [], 0

    def post(self, body, delivery_id, request_id):
        self.calls.append({'body': json.loads(body), 'raw': body,
                           'headers': Q.signed_headers(SECRET, body, delivery_id, request_id)})

        class R:
            pass
        r = R()
        r.headers, r.content = {}, b'{}'
        if self.fail_next:
            self.fail_next -= 1
            r.status_code, r.text = 500, 'boom'
        else:
            r.status_code, r.text = 202, '{}'
        r.json = lambda: {}
        return r


QUOTE = {'id': 'Q1', 'quoteNumber': 812, 'title': 'Valve and spray head repair', 'quoteStatus': 'draft',
         'jobberWebUri': 'https://secure.getjobber.com/quotes/1', 'updatedAt': '2099-01-01T00:00:00Z',
         'client': {'id': 'C1', 'name': 'Maria Peralta', 'emails': [{'address': 'm@example.com'}], 'phones': []},
         'property': {'id': 'P1', 'address': {'street1': '154 Torrey Pines Point', 'city': 'Naples'}},
         'amounts': {'subtotal': 610.0, 'taxAmount': 0, 'total': 610.0},
         'lineItems': {'nodes': [
             {'name': '1" valve replacement', 'description': '', 'quantity': 2, 'unitPrice': 145.0, 'totalPrice': 290.0},
             {'name': 'Pop-up spray head', 'description': '', 'quantity': 6, 'unitPrice': 20.0, 'totalPrice': 120.0},
             {'name': 'Labor (estimated)', 'description': '2 men 4 hours', 'quantity': 8, 'unitPrice': 25.0,
              'totalPrice': 200.0}]}}


class FakeJobber:
    def __init__(self):
        self.queries, self.quote = [], json.loads(json.dumps(QUOTE))

    def gql(self, query, variables=None, budget=60):
        self.queries.append((query, variables))
        if 'mutationType' in query:
            return {'__schema': {'mutationType': {'fields': []}}}   # Jobber's API can't send/approve: Quote Processor does
        if 'clients(' in query:
            q = Q.fold((variables or {}).get('q'))
            nodes = [{'id': 'C1', 'name': 'Maria Peralta', 'emails': [{'address': 'm@example.com'}], 'phones': [],
                      'properties': [{'id': 'P1', 'address': {'street1': '154 Torrey Pines Point', 'city': 'Naples'}},
                                     {'id': 'P2', 'address': {'street1': '9 Gulf Shore Blvd', 'city': 'Naples'}}]},
                     {'id': 'C2', 'name': 'Mario Peralto', 'properties': [{'id': 'P3', 'address': {'street1': '77 Pine Ridge Rd'}}]},
                     {'id': 'C3', 'name': 'Old Client', 'isArchived': True, 'properties': []}]
            return {'clients': {'nodes': nodes if ('peralta' in q or 'torrey' in q or '154' in q) else []}}
        if 'properties(' in query:
            return {'properties': {'nodes': []}}
        if 'quote(id' in query:
            return {'quote': self.quote}
        raise Q.JobberError('unexpected query')


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='quotes_test_')
        self.db = os.path.join(self.tmp, 'app.db')
        conn = sqlite3.connect(self.db)
        conn.execute('CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, full_name TEXT, email TEXT, role TEXT, '
                     'tech_type TEXT)')
        conn.executemany('INSERT INTO users (username, full_name, email, role, tech_type) VALUES (?,?,?,?,?)',
                         [('jose', 'José Ramírez', 'jose@example.com', 'technician', 'service'),
                          ('luis', 'Luis Gómez', '', 'technician', 'service'),
                          ('beatriz', 'Beatriz', 'b@example.com', 'office', '')])
        conn.commit()
        conn.close()
        self.app = Flask(__name__)
        self.app.secret_key = 'k' * 32
        self.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
        csrf = CSRFProtect(self.app)

        @self.app.route('/login')
        def login():
            return 'login'

        @self.app.route('/dashboard')
        def dashboard():
            return 'dash'

        self.mail = []
        self.qp, self.jobber = FakeQP(), FakeJobber()
        Q.bp._got_registered_once = False
        Q.QUOTE_PROCESSOR_WEBHOOK_URL = 'https://qp.example.com/hook'
        Q.QUOTE_PROCESSOR_WEBHOOK_SECRET = SECRET
        Q.CALLBACK_URL = 'https://office.example.com/quotes/api/callback'
        Q.STT_API_KEY = ''
        Q._SCHEMA_CACHE.clear()
        Q.init_quotes(self.app, csrf, self.db, data_dir=self.tmp, secret_key='photo-key', website_url='https://office.example.com',
                      jobber_token=lambda force=False: 'tok', jobber_connected=lambda: True, jobber_version='2025-04-16',
                      notify=lambda to, subj, html: (self.mail.append((to, subj, html)) or (True, '')),
                      scheduler_cls=None)
        Q._cfg['sync'] = True
        self._orig = (Q._post_webhook, Q.jobber_gql)
        Q._post_webhook = self.qp.post
        Q.jobber_gql = self.jobber.gql
        Q.set_setting('office_email', 'office@example.com')
        self.c = self.app.test_client()

    def tearDown(self):
        Q._post_webhook, Q.jobber_gql = self._orig
        shutil.rmtree(self.tmp, ignore_errors=True)

    def login(self, username='jose', role='technician', name='José Ramírez', client=None):
        client = client or self.c
        with client.session_transaction() as s:
            s.update(username=username, role=role, full_name=name, user_lang='es')
        return client

    def q(self, sql, *args):
        conn = sqlite3.connect(self.db)
        conn.row_factory = sqlite3.Row
        try:
            return conn.execute(sql, args).fetchall()
        finally:
            conn.close()

    def new_request(self, **kw):
        body = {'transcript': 'Cotización para Maria Peralta, 154 Torrey Pines Point, cambiar dos válvulas de una '
                              'pulgada, 6 pop-ups, 50 pies de cable, dos hombres cuatro horas',
                'transcript_en': 'Quote for Maria Peralta, 154 Torrey Pines Point: replace two 1-inch valves, 6 pop-ups, '
                                 '50 ft of wire, two men four hours',
                'language': 'es', 'client_id': 'C1', 'client_name': 'Maria Peralta', 'property_id': 'P1',
                'property_address': '154 Torrey Pines Point, Naples'}
        body.update(kw)
        r = self.c.post('/quotes/api/requests', json=body)
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        return r.get_json()['id']

    def callback(self, data, secret=SECRET, ts=None, sig=None):
        raw = json.dumps(data).encode()
        ts = str(int(time.time())) if ts is None else ts
        sig = sig or 'sha256=' + Q.sign(secret, raw, ts)
        return self.c.post('/quotes/api/callback', data=raw, content_type='application/json',
                           headers={'X-Quotes-Signature': sig, 'X-Quotes-Timestamp': ts})

    def drafted(self, rid, **kw):
        r = self.callback(dict({'request_id': rid, 'status': 'drafted', 'jobber_quote_id': 'Q1', 'quote_number': '812',
                                'notes': 'Mapped to catalog'}, **kw))
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))


class SigningTest(Base):
    def test_signature_roundtrip_and_rejections(self):
        body = b'{"a":1}'
        ts = str(int(time.time()))
        good = 'sha256=' + Q.sign(SECRET, body, ts)
        self.assertTrue(Q.verify_signature(SECRET, body, good, ts))
        self.assertFalse(Q.verify_signature(SECRET, b'{"a":2}', good, ts))
        self.assertFalse(Q.verify_signature('other', body, good, ts))
        old = str(int(time.time()) - 3600)
        self.assertFalse(Q.verify_signature(SECRET, body, 'sha256=' + Q.sign(SECRET, body, old), old))
        self.assertTrue(Q.verify_signature(SECRET, body, Q.sign(SECRET, body)))   # body-only form

    def test_callback_refuses_bad_signature(self):
        self.login()
        rid = self.new_request()
        r = self.callback({'request_id': rid, 'status': 'drafted', 'jobber_quote_id': 'Q1'}, secret='wrong')
        self.assertEqual(r.status_code, 401)
        self.assertEqual(self.q('SELECT status FROM quote_requests WHERE id=?', rid)[0]['status'], 'drafting')


    def test_callback_accepts_the_secret_as_a_bearer_token(self):
        self.login()
        rid = self.new_request()
        body = json.dumps({'request_id': rid, 'status': 'needs_info', 'notes': 'Which zone?'})
        anon = self.app.test_client()
        bad = anon.post('/quotes/api/callback', data=body, content_type='application/json',
                        headers={'Authorization': 'Bearer wrong'})
        self.assertEqual(bad.status_code, 401)
        ok = anon.post('/quotes/api/callback', data=body, content_type='application/json',
                       headers={'Authorization': f'Bearer {SECRET}'})
        self.assertEqual(ok.status_code, 200, ok.get_data(as_text=True))
        self.assertEqual(self.q('SELECT status FROM quote_requests WHERE id=?', rid)[0]['status'], 'needs_info')

    def test_webhook_sends_bearer_key_when_set(self):
        sent = {}

        def post(url, data=None, headers=None, timeout=None):
            sent.update(url=url, headers=headers)
        saved = (Q.QUOTE_PROCESSOR_WEBHOOK_KEY, Q.http_requests.post)
        try:
            Q.http_requests.post = post
            Q.QUOTE_PROCESSOR_WEBHOOK_KEY = ''
            self._orig[0](b'{}', 'dlv_1', 'r1')
            self.assertNotIn('Authorization', sent['headers'])
            Q.QUOTE_PROCESSOR_WEBHOOK_KEY = 'grok-routine-key'
            self._orig[0](b'{}', 'dlv_1', 'r1')
            self.assertEqual(sent['headers']['Authorization'], 'Bearer grok-routine-key')
            self.assertTrue(sent['headers']['X-Quotes-Signature'].startswith('sha256='))
        finally:
            Q.QUOTE_PROCESSOR_WEBHOOK_KEY, Q.http_requests.post = saved

class FlowTest(Base):
    def test_request_is_signed_and_has_every_field(self):
        self.login()
        rid = self.new_request()
        self.assertEqual(len(self.qp.calls), 1)
        call = self.qp.calls[0]
        b = call['body']
        self.assertEqual(b['type'], 'quote.request')
        for k in ('request_id', 'tech', 'language', 'client_id', 'property_id', 'transcript', 'transcript_en',
                  'photo_urls', 'timestamp', 'callback_url'):
            self.assertIn(k, b)
        self.assertEqual(b['request_id'], rid)
        self.assertEqual(b['tech']['name'], 'José Ramírez')
        self.assertEqual(b['client_id'], 'C1')
        self.assertEqual(b['property_id'], 'P1')
        self.assertTrue(Q.verify_signature(SECRET, call['raw'], call['headers']['X-Quotes-Signature'],
                                           call['headers']['X-Quotes-Timestamp']))
        self.assertEqual(self.q('SELECT status FROM quote_requests WHERE id=?', rid)[0]['status'], 'drafting')
        actions = [a['action'] for a in self.q('SELECT action FROM quote_audit WHERE request_id=? ORDER BY id', rid)]
        self.assertEqual(actions[:2], ['requested', 'webhook delivered'])

    def test_tech_phone_from_settings_goes_in_the_request(self):
        self.login('beatriz', 'office', 'Beatriz', client=self.c)
        self.c.post('/quotes/api/admin/tech', json={'username': 'jose', 'phone': '239-555-0101'})
        self.login()
        self.new_request()
        self.assertEqual(self.qp.calls[-1]['body']['tech']['phone'], '239-555-0101')

    def test_callback_makes_it_ready_with_jobbers_numbers(self):
        self.login()
        rid = self.new_request()
        self.drafted(rid)
        d = self.c.get(f'/quotes/api/requests/{rid}').get_json()['request']
        self.assertEqual(d['status'], 'ready')
        self.assertEqual(d['quote_number'], '812')
        snap = d['snapshot']
        self.assertEqual(snap['source'], 'jobber')
        self.assertEqual(snap['total'], 610.0)
        self.assertEqual([l['total'] for l in snap['lines']], [290.0, 120.0, 200.0])
        self.assertEqual(snap['lines'][2]['flag'], 'estimate')
        self.assertEqual(snap['needs_pricing'], 0)

    def test_drafted_without_quote_id_is_refused(self):
        self.login()
        rid = self.new_request()
        r = self.callback({'request_id': rid, 'status': 'drafted'})
        self.assertEqual(r.status_code, 400)

    def test_resend_with_same_client_ref_makes_one_request(self):
        self.login()
        a = self.new_request(client_ref='phone-123')
        b = self.new_request(client_ref='phone-123')
        self.assertEqual(a, b)
        self.assertEqual(len(self.q('SELECT id FROM quote_requests')), 1)
        self.assertEqual(len(self.qp.calls), 1)

    def test_offline_recording_waits_for_client_then_sends(self):
        self.login()
        rid = self.new_request(client_id='', client_name='', property_id='', property_address='', offline=True)
        self.assertEqual(self.q('SELECT status FROM quote_requests WHERE id=?', rid)[0]['status'], 'needs_client')
        self.assertEqual(self.qp.calls, [])
        r = self.c.post(f'/quotes/api/requests/{rid}/submit', json={'client_id': 'C1', 'client_name': 'Maria Peralta',
                                                                    'property_id': 'P1'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.qp.calls[0]['body']['client_id'], 'C1')

    def test_a_tech_cannot_see_another_techs_request(self):
        self.login()
        rid = self.new_request()
        self.login('luis', name='Luis Gómez')
        self.assertEqual(self.c.get(f'/quotes/api/requests/{rid}').status_code, 404)
        self.assertEqual(self.c.get('/quotes/api/requests').get_json()['requests'], [])
        self.login('beatriz', 'office', 'Beatriz')
        self.assertEqual(self.c.get(f'/quotes/api/requests/{rid}').status_code, 200)

    def test_property_managers_are_kept_out(self):
        self.login('pm', 'property_manager', 'PM')
        self.assertEqual(self.c.get('/quotes/api/requests').status_code, 403)
        self.assertEqual(self.c.get('/quotes/').status_code, 302)

    def test_signed_out_api_says_so(self):
        r = self.app.test_client().get('/quotes/api/requests')
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.get_json()['error'], 'signed_out')


class ChangeTest(Base):
    def test_voice_change_goes_out_and_screen_refreshes(self):
        self.login()
        rid = self.new_request()
        self.drafted(rid)
        r = self.c.post(f'/quotes/api/requests/{rid}/changes', json={'text': 'make it 8 pop-ups, not 6'})
        self.assertEqual(r.status_code, 200)
        b = self.qp.calls[-1]['body']
        self.assertEqual(b['type'], 'quote.change_request')
        self.assertEqual(b['change_request'], 'make it 8 pop-ups, not 6')
        self.assertEqual(b['jobber_quote_id'], 'Q1')
        self.assertEqual(b['revision'], 1)
        self.assertEqual(self.q('SELECT status FROM quote_requests WHERE id=?', rid)[0]['status'], 'revising')
        # A late callback for the first draft doesn't end the revision.
        self.assertEqual(self.callback({'request_id': rid, 'status': 'drafted', 'jobber_quote_id': 'Q1',
                                        'revision': 0}).get_json().get('ignored'), 'older revision')
        self.assertEqual(self.q('SELECT status FROM quote_requests WHERE id=?', rid)[0]['status'], 'revising')
        self.jobber.quote['lineItems']['nodes'][1].update(quantity=8, totalPrice=160.0)
        self.jobber.quote['amounts']['total'] = 650.0
        self.callback({'request_id': rid, 'status': 'revised', 'jobber_quote_id': 'Q1', 'revision': 1})
        d = self.c.get(f'/quotes/api/requests/{rid}').get_json()['request']
        self.assertEqual(d['status'], 'ready')
        self.assertEqual(d['snapshot']['lines'][1]['qty'], 8)
        self.assertEqual(d['snapshot']['total'], 650.0)
        self.assertTrue(d['changes'][0]['completed_at'])

    def test_no_change_while_drafting(self):
        self.login()
        rid = self.new_request()
        r = self.c.post(f'/quotes/api/requests/{rid}/changes', json={'text': 'add a valve'})
        self.assertEqual(r.status_code, 409)


class ActionTest(Base):
    def ready(self):
        self.login()
        rid = self.new_request()
        self.drafted(rid)
        return rid

    def test_new_tech_can_only_save_drafts(self):
        rid = self.ready()
        self.assertEqual(self.c.post(f'/quotes/api/requests/{rid}/actions', json={'action': 'send_to_client'}).status_code, 403)
        self.assertEqual(self.c.post(f'/quotes/api/requests/{rid}/actions',
                                     json={'action': 'approve', 'schedule': {'mode': 'office'}}).status_code, 403)
        r = self.c.post(f'/quotes/api/requests/{rid}/actions', json={'action': 'save_draft'})
        self.assertEqual(r.get_json()['status'], 'draft_saved')
        self.assertTrue(any('draft to review' in m[1] for m in self.mail))

    def enable(self, send=True, approve=True):
        self.login('beatriz', 'office', 'Beatriz')
        self.assertEqual(self.c.post('/quotes/api/admin/tech', json={'username': 'jose', 'can_send': send,
                                                                       'can_approve': approve}).status_code, 200)
        self.login()

    def test_send_to_client_goes_through_quote_processor_when_jobber_cant(self):
        rid = self.ready()
        self.enable()
        r = self.c.post(f'/quotes/api/requests/{rid}/actions', json={'action': 'send_to_client', 'channels': ['email']})
        self.assertEqual(r.get_json()['status'], 'acting')
        b = self.qp.calls[-1]['body']
        self.assertEqual((b['type'], b['action'], b['params']['channels']), ('quote.action', 'send_to_client', ['email']))
        self.callback({'request_id': rid, 'status': 'action_done', 'action': 'send_to_client', 'jobber_quote_id': 'Q1'})
        self.assertEqual(self.q('SELECT status FROM quote_requests WHERE id=?', rid)[0]['status'], 'sent')
        actors = {(a['actor'], a['action']) for a in self.q('SELECT actor, action FROM quote_audit WHERE request_id=?', rid)}
        self.assertIn(('jose', 'send to client requested'), actors)
        self.assertIn(('Quote Processor', 'send_to_client done'), actors)

    def test_approve_with_date_and_with_office_queue(self):
        rid = self.ready()
        self.enable()
        self.assertEqual(self.c.post(f'/quotes/api/requests/{rid}/actions',
                                     json={'action': 'approve', 'schedule': {'mode': 'date'}}).status_code, 400)
        self.c.post(f'/quotes/api/requests/{rid}/actions', json={'action': 'approve', 'schedule': {'mode': 'date', 'date': '2027-01-05'}})
        self.assertEqual(self.qp.calls[-1]['body']['params']['visit_date'], '2027-01-05')
        self.callback({'request_id': rid, 'status': 'action_done', 'action': 'approve', 'job_number': '4410',
                       'visit_date': '2027-01-05'})
        row = self.q('SELECT status, job_number, visit_date FROM quote_requests WHERE id=?', rid)[0]
        self.assertEqual(tuple(row), ('approved', '4410', '2027-01-05'))

        rid2 = self.new_request()
        self.drafted(rid2)
        self.c.post(f'/quotes/api/requests/{rid2}/actions', json={'action': 'approve', 'schedule': {'mode': 'office', 'note': 'mornings'}})
        q = self.q('SELECT * FROM quote_schedule_queue WHERE request_id=?', rid2)
        self.assertEqual(len(q), 1)
        self.assertEqual(q[0]['note'], 'mornings')

    def test_needs_pricing_blocks_send_and_approve(self):
        self.jobber.quote['lineItems']['nodes'].append({'name': 'Parts – needs pricing', 'description': 'Hunter PGV',
                                                        'quantity': 1, 'unitPrice': 0, 'totalPrice': 0})
        rid = self.ready()
        self.enable()
        snap = self.c.get(f'/quotes/api/requests/{rid}').get_json()['request']['snapshot']
        self.assertEqual(snap['needs_pricing'], 1)
        r = self.c.post(f'/quotes/api/requests/{rid}/actions', json={'action': 'send_to_client'})
        self.assertEqual((r.status_code, r.get_json()['error']), (409, 'needs_pricing'))
        self.assertEqual(self.c.post(f'/quotes/api/requests/{rid}/actions', json={'action': 'save_draft'}).status_code, 200)

    def test_waiting_with_reminder(self):
        rid = self.ready()
        self.c.post(f'/quotes/api/requests/{rid}/actions', json={'action': 'waiting', 'follow_up_on': '2027-01-02'})
        row = self.q('SELECT status, follow_up_on FROM quote_requests WHERE id=?', rid)[0]
        self.assertEqual(tuple(row), ('waiting', '2027-01-02'))
        self.assertEqual(Q.due_reminders(Q._now().date().replace(year=2027, month=1, day=1)), [])
        self.assertEqual(Q.due_reminders(Q._now().date().replace(year=2027, month=1, day=2)), [rid])
        self.assertTrue(any(m[0] == 'jose@example.com' for m in self.mail))
        self.assertEqual(Q.due_reminders(Q._now().date().replace(year=2027, month=1, day=3)), [])   # once


class ReliabilityTest(Base):
    def test_webhook_retries_with_backoff(self):
        self.qp.fail_next = 2
        self.login()
        rid = self.new_request()
        o = self.q('SELECT * FROM quote_outbox WHERE request_id=?', rid)[0]
        self.assertEqual((o['attempts'], o['delivered_at']), (1, None))
        self.assertGreater(o['next_attempt_at'], time.time() + 10)
        self.assertEqual(self.q('SELECT status FROM quote_requests WHERE id=?', rid)[0]['status'], 'sending')
        for _ in range(2):
            conn = sqlite3.connect(self.db)
            conn.execute('UPDATE quote_outbox SET next_attempt_at=0')
            conn.commit()
            conn.close()
            Q.deliver_due()
        o = self.q('SELECT * FROM quote_outbox WHERE request_id=?', rid)[0]
        self.assertEqual(o['attempts'], 3)
        self.assertTrue(o['delivered_at'])
        self.assertEqual(self.q('SELECT status FROM quote_requests WHERE id=?', rid)[0]['status'], 'drafting')

    def test_gives_up_and_tells_the_office(self):
        self.qp.fail_next = 100
        self.login()
        rid = self.new_request()
        for _ in range(Q.WEBHOOK_MAX_ATTEMPTS):
            conn = sqlite3.connect(self.db)
            conn.execute('UPDATE quote_outbox SET next_attempt_at=0')
            conn.commit()
            conn.close()
            Q.deliver_due()
        time.sleep(0.2)
        self.assertEqual(self.q('SELECT status FROM quote_requests WHERE id=?', rid)[0]['status'], 'failed')
        self.assertTrue(self.q('SELECT gave_up_at FROM quote_outbox WHERE request_id=?', rid)[0]['gave_up_at'])

    def test_delayed_after_ten_minutes_office_told_once(self):
        self.login()
        rid = self.new_request()
        self.assertEqual(Q.check_delays(Q._now() + timedelta(minutes=9)), [])
        self.assertEqual(Q.check_delays(Q._now() + timedelta(minutes=11)), [rid])
        self.assertEqual(Q.check_delays(Q._now() + timedelta(minutes=20)), [])
        self.assertEqual(len([m for m in self.mail if 'delayed' in m[1]]), 1)
        d = self.c.get(f'/quotes/api/requests/{rid}').get_json()['request']
        self.assertTrue(d['delayed'])
        self.drafted(rid)
        self.assertFalse(self.c.get(f'/quotes/api/requests/{rid}').get_json()['request']['delayed'])

    def test_polling_jobber_finds_a_finished_draft_without_callback(self):
        self.login()
        rid = self.new_request()
        conn = sqlite3.connect(self.db)
        conn.execute("UPDATE quote_requests SET jobber_quote_id='Q1' WHERE id=?", (rid,))
        conn.commit()
        conn.close()
        Q.poll_jobber()   # first look: remembered, not trusted yet
        self.assertEqual(self.q('SELECT status FROM quote_requests WHERE id=?', rid)[0]['status'], 'drafting')
        Q.poll_jobber()   # unchanged a minute later: Quote Processor is done writing
        self.assertEqual(self.q('SELECT status FROM quote_requests WHERE id=?', rid)[0]['status'], 'ready')


class SearchTest(Base):
    def test_fuzzy_top_three_with_addresses(self):
        res = Q.search_clients('Maria Peralta', '154 Torrey Pines Point')
        self.assertLessEqual(len(res), 3)
        self.assertEqual((res[0]['client_id'], res[0]['property_id']), ('C1', 'P1'))
        self.assertIn('Torrey', res[0]['address'])
        self.assertNotIn('C3', [r['client_id'] for r in res])

    def test_accents_and_slips_are_forgiven(self):
        self.assertGreater(Q.similarity('maría peralta', 'Maria Peralta'), 0.95)
        self.assertGreater(Q.similarity('154 Tory Pine Pt', '154 Torrey Pines Point', address=True), 0.8)
        self.assertLess(Q.similarity('155 Torrey Pines Point', '154 Torrey Pines Point', address=True), 0.7)

    def test_guess_client_without_ai(self):
        name, addr = Q.guess_client('Quote for Maria Peralta, 154 Torrey Pines Point, replace two 1-inch valves')
        self.assertEqual(name, 'Maria Peralta')
        self.assertEqual(addr, '154 Torrey Pines Point')
        name, addr = Q.guess_client('Cotización para la señora Ana Ruiz, 22 Palm Drive, seis rotores')
        self.assertEqual((name, addr), ('Ana Ruiz', '22 Palm Drive'))


class NumbersTest(unittest.TestCase):
    def test_totals_are_jobbers_never_made_up(self):
        s = Q.normalize_quote({'lineItems': {'nodes': [{'name': 'Valve', 'quantity': 1, 'unitPrice': 10, 'totalPrice': 10}]},
                               'amounts': {'total': 12.5}})
        self.assertEqual(s['total'], 12.5)
        s = Q.normalize_quote({'lineItems': [{'name': 'Valve', 'quantity': 1, 'unitPrice': None, 'totalPrice': None}]})
        self.assertIsNone(s['total'])
        self.assertEqual(s['lines'][0]['flag'], 'needs_pricing')
        s = Q.normalize_quote({'lineItems': [{'name': 'Haul away (no charge)', 'quantity': 1, 'unitPrice': 0, 'totalPrice': 0}]})
        self.assertIsNone(s['lines'][0]['flag'])

    def test_module_has_no_pricing_logic(self):
        with open(Q.__file__, encoding='utf-8') as fh:
            src = fh.read()
        for banned in ('markup', 'price_list', 'unit_price *', 'unitPrice *', '* qty'):
            self.assertNotIn(banned, src)


class PagesTest(Base):
    def test_pages_render(self):
        self.login()
        r = self.c.get('/quotes/')
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        self.assertIn('Necesito una cotización', html)
        self.assertIn('"can_send": false', html)
        self.assertEqual(self.c.get('/quotes/admin').status_code, 302)
        self.assertEqual(self.c.get('/quotes/api/admin/state').status_code, 403)
        self.assertIn('Service-Worker-Allowed', self.c.get('/quotes/sw.js').headers)
        self.login('beatriz', 'office', 'Beatriz')
        self.assertEqual(self.c.get('/quotes/admin').status_code, 200)
        st = self.c.get('/quotes/api/admin/state').get_json()
        self.assertEqual([t['username'] for t in st['techs']], ['jose', 'luis'])
        self.assertFalse(st['techs'][0]['can_send'])

    def test_photo_links_are_signed(self):
        self.login()
        import io
        from PIL import Image
        buf = io.BytesIO()
        Image.new('RGB', (40, 30), 'green').save(buf, 'JPEG')
        r = self.c.post('/quotes/api/photos', data={'photo': (io.BytesIO(buf.getvalue()), 'p.jpg')},
                        content_type='multipart/form-data')
        pid = r.get_json()['id']
        rid = self.new_request(photo_ids=[pid])
        url = self.qp.calls[-1]['body']['photo_urls'][0]
        path = url.split('office.example.com', 1)[1]
        anon = self.app.test_client()
        self.assertEqual(anon.get(path).status_code, 200)
        self.assertEqual(anon.get(path[:-3] + 'abc').status_code, 404)
        self.assertEqual(anon.get(f'/quotes/photo/{pid}').status_code, 404)
        self.assertEqual(self.q('SELECT request_id FROM quote_photos WHERE id=?', pid)[0]['request_id'], rid)


class VoiceTest(unittest.TestCase):
    def _pick(self, **env):
        import subprocess
        e = {k: v for k, v in os.environ.items()
             if k not in ('QUOTES_STT_API_KEY', 'QUOTES_STT_URL', 'QUOTES_STT_MODEL', 'GROQ_API_KEY',
                          'XAI_API_KEY', 'OPENAI_API_KEY')}
        e.update(env)
        code = 'import quotes as Q; print(Q.STT_PROVIDER, Q.STT_URL, Q.STT_MODEL, Q.stt_configured())'
        out = subprocess.run([sys.executable, '-c', code], env=e, capture_output=True, text=True,
                             cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        return out.stdout.strip().splitlines()[-1].split()

    def test_provider_is_picked_from_the_keys_that_are_set(self):
        self.assertEqual(self._pick(), ['https://api.groq.com/openai/v1/audio/transcriptions', 'whisper-large-v3', 'False'])
        self.assertEqual(self._pick(XAI_API_KEY='x'), ['xai', 'https://api.x.ai/v1/stt', 'grok-voice-transcribe-2.0', 'True'])
        self.assertEqual(self._pick(XAI_API_KEY='x', GROQ_API_KEY='g')[:3],
                         ['groq', 'https://api.groq.com/openai/v1/audio/transcriptions', 'whisper-large-v3'])
        self.assertEqual(self._pick(OPENAI_API_KEY='o')[:3],
                         ['openai', 'https://api.openai.com/v1/audio/transcriptions', 'gpt-4o-transcribe'])
        self.assertEqual(self._pick(XAI_API_KEY='x', OPENAI_API_KEY='o')[0], 'xai')

    def test_xai_request_shape_and_regional_language(self):
        sent = {}

        class Resp:
            status_code = 200
            headers = {}
            text = ''

            def json(self):
                return {'text': ' Cambiar dos válvulas ', 'language': 'es-mx'}

        def post(url, headers=None, data=None, files=None, timeout=None):
            sent.update(url=url, headers=headers, data=data, files=files)
            return Resp()

        saved = (Q.STT_PROVIDER, Q.STT_API_KEY, Q.STT_URL, Q.STT_MODEL, Q.STT_LANGUAGE, Q.http_requests.post)
        try:
            Q.STT_PROVIDER, Q.STT_API_KEY, Q.STT_URL = 'xai', 'k', 'https://api.x.ai/v1/stt'
            Q.STT_MODEL, Q.STT_LANGUAGE, Q.http_requests.post = 'grok-voice-transcribe-2.0', '', post
            out = Q.transcribe(b'abc', 'speech.webm', 'audio/webm')
        finally:
            (Q.STT_PROVIDER, Q.STT_API_KEY, Q.STT_URL, Q.STT_MODEL, Q.STT_LANGUAGE, Q.http_requests.post) = saved
        self.assertEqual(out, {'text': 'Cambiar dos válvulas', 'language': 'es'})
        self.assertEqual(sent['url'], 'https://api.x.ai/v1/stt')
        self.assertEqual(sent['headers']['Authorization'], 'Bearer k')
        names = [k for k, _ in sent['data']]
        self.assertEqual(names[0], 'model')
        self.assertIn('keyterm', names)
        self.assertNotIn('prompt', names)
        self.assertTrue(all(len(v) <= 50 for k, v in sent['data'] if k == 'keyterm'))
        self.assertIn('file', sent['files'])


if __name__ == '__main__':
    unittest.main()
