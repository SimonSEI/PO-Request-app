"""Tech-requested Argos actions (argos_requests.py and its routes). Nothing here talks to Argos.

    python -m pytest tests/test_argos_requests.py
"""
import os
import sqlite3
import sys
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_pumps as T  # noqa: E402  (sets up the throwaway app and database)

import argos_requests as R  # noqa: E402
import pump_photos as F  # noqa: E402

A, P = T.A, T.P
NOW = datetime(2026, 12, 14, 10, 0, 0)


def memory_db():
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.execute('CREATE TABLE pump_cases (id INTEGER PRIMARY KEY, title TEXT, client_name TEXT, site TEXT, '
                 'jobber_property_id TEXT, status TEXT)')
    conn.execute("INSERT INTO pump_cases (id, title, client_name) VALUES (1, 'Pump 2', 'Corsa HOA')")
    F.ensure_tables(conn)
    R.ensure_tables(conn)
    return conn


class ModuleTest(unittest.TestCase):
    def setUp(self):
        self.conn = memory_db()

    def make(self, action='reset', at=NOW, **kw):
        return R.create_request(self.conn, station='Corsa/Estero Crossing - Pump System',
                                station_key='corsaesterocrossingpumpsystem', action=action, case_id=kw.pop('case_id', 1),
                                tech_name='Tech iPhone', now=at, **kw)

    def test_module_never_talks_to_argos(self):
        with open(R.__file__, encoding='utf-8') as fh:
            src = fh.read().lower()
        for banned in ('import requests', 'urllib', 'http_requests', 'netbiter', 'socket', 'delete from'):
            self.assertNotIn(banned, src)

    def test_only_the_four_actions_are_accepted(self):
        for bad in ('setpoint', 'set_setpoint', 'pid', 'override', 'clear_all', 'write', '', None, 'reboot'):
            with self.assertRaises(ValueError, msg=bad) as cm:
                R.normalize_action(bad)
            self.assertIn('Setpoint changes are not allowed', str(cm.exception))
        self.assertEqual(R.normalize_action(' Acknowledge '), 'acknowledge_alarm')
        self.assertEqual(R.normalize_action('ACK'), 'acknowledge_alarm')
        self.assertEqual(R.normalize_action('acknowledge alarm'), 'acknowledge_alarm')
        self.assertEqual(R.normalize_action('Reset'), 'reset')
        with self.assertRaises(ValueError):
            self.make('setpoint')
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM pump_argos_requests').fetchone()[0], 0)

    def test_dedupe_returns_the_open_request(self):
        first = self.make()
        again = self.make(at=NOW + timedelta(minutes=30))
        self.assertFalse(first['existing'])
        self.assertTrue(again['existing'])
        self.assertEqual(first['id'], again['id'])
        other = self.make('stop')
        self.assertNotEqual(other['id'], first['id'])
        R.set_status(self.conn, first['id'], 'approved', now=NOW)
        self.assertTrue(self.make(at=NOW + timedelta(hours=5))['existing'])  # approved is still open
        R.set_status(self.conn, first['id'], 'done', 'Reset in Argos', now=NOW)
        self.assertFalse(self.make(at=NOW + timedelta(hours=5))['existing'])

    def test_pending_expires_at_two_hours_not_before(self):
        req = self.make()
        self.assertEqual(R.expire_pending(self.conn, NOW + timedelta(hours=1, minutes=59)), [])
        self.assertEqual(R.get_request(self.conn, req['id'])['status'], 'pending')
        self.assertEqual(R.expire_pending(self.conn, NOW + timedelta(hours=2)), [req['id']])
        self.assertEqual(R.get_request(self.conn, req['id'])['status'], 'expired')
        log = R.get_log(self.conn, req['id'])
        self.assertEqual([(x['from_status'], x['to_status'], x['actor']) for x in log],
                         [('', 'pending', 'Tech iPhone'), ('pending', 'expired', 'system')])
        msgs = [dict(r) for r in self.conn.execute('SELECT * FROM pump_tech_messages ORDER BY id')]
        self.assertEqual(msgs[0]['pending'], 0)
        self.assertIn('expired after 2 hours without approval', msgs[-1]['text'])
        with self.assertRaises(PermissionError):
            R.set_status(self.conn, req['id'], 'approved', now=NOW + timedelta(hours=3))

    def test_approved_never_expires_but_says_not_finished(self):
        req = self.make()
        R.set_status(self.conn, req['id'], 'approved', now=NOW + timedelta(minutes=5))
        later = NOW + timedelta(hours=3)
        R.expire_pending(self.conn, later)
        got = R.get_request(self.conn, req['id'], now=later)
        self.assertEqual(got['status'], 'approved')
        self.assertEqual(got['status_label'], 'approved, not finished')

    def test_transitions(self):
        req = self.make()
        with self.assertRaises(PermissionError):
            R.set_status(self.conn, req['id'], 'done', 'x', now=NOW)  # pending -> done skips approval
        with self.assertRaises(ValueError):
            R.set_status(self.conn, req['id'], 'expired', now=NOW)  # only the system expires
        with self.assertRaises(ValueError):
            R.set_status(self.conn, req['id'], 'denied', '', now=NOW)  # note required
        with self.assertRaises(ValueError):
            R.set_status(self.conn, req['id'], 'pending', now=NOW)
        with self.assertRaises(LookupError):
            R.set_status(self.conn, 999, 'approved', now=NOW)
        _, changed = R.set_status(self.conn, req['id'], 'approved', now=NOW)
        self.assertTrue(changed)
        _, changed = R.set_status(self.conn, req['id'], 'approved', now=NOW)
        self.assertFalse(changed)  # the same status again is a no-op
        with self.assertRaises(ValueError):
            R.set_status(self.conn, req['id'], 'failed', '', now=NOW)
        R.set_status(self.conn, req['id'], 'failed', 'Argos timed out', now=NOW)
        for to in ('approved', 'done', 'denied'):
            with self.assertRaises(PermissionError):
                R.set_status(self.conn, req['id'], to, 'n', now=NOW)

    def test_without_a_job_nothing_goes_to_a_thread(self):
        req = self.make(case_id=None)
        self.assertIsNone(req['message_id'])
        R.set_status(self.conn, req['id'], 'denied', 'Not now', now=NOW)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM pump_tech_messages').fetchone()[0], 0)

    def test_reason_limit_and_unknown_job(self):
        with self.assertRaises(ValueError):
            self.make(reason='x' * 501)
        with self.assertRaises(ValueError):
            self.make(case_id=42)


class ArgosApiTest(unittest.TestCase):
    STATIONS = ('Corsa/Estero Crossing - Pump System', 'Turn Leaf - Pump System 1', 'Turn Leaf - Pump System 2',
                'Argos Meadows')

    def setUp(self):
        self.c = A.app.test_client()
        A.app.config['WTF_CSRF_ENABLED'] = False
        with self.c.session_transaction() as s:
            s['username'], s['role'], s['full_name'] = 'office1', 'office', 'Office Tester'
        self._saved = (P.PUMP_MANAGER_WEBHOOK_KEY, P.PUMP_APP_REPLY_TOKEN, P.SCADA_SNAPSHOT_KEY)
        P.PUMP_MANAGER_WEBHOOK_KEY, P.PUMP_APP_REPLY_TOKEN, P.SCADA_SNAPSHOT_KEY = 'pm-argos-key', '', 'snap-only-key'
        self.H = {'Authorization': 'Bearer pm-argos-key'}
        self._hook = os.environ.pop('PUMP_MANAGER_REVIEW_WEBHOOK_URL', None)
        conn = P._conn()
        try:
            conn.execute('DELETE FROM pump_argos_request_log')
            conn.execute('DELETE FROM pump_argos_requests')
            for st in self.STATIONS:
                conn.execute('INSERT OR REPLACE INTO pump_scada_snapshots (station_key, station, captured_at, source, '
                             "live, received_at) VALUES (?, ?, '2026-12-14T14:00:00Z', 'test', '{}', '')",
                             (P._norm_name(st), st))
            self.cid = P.create_case(conn, {'title': 'Booster trip', 'client_name': 'Corsa HOA',
                                            'site': '1 Corsa Way, Estero', 'vendor': 'Wettech'}, 'test')
            conn.commit()
        finally:
            conn.close()

    def tearDown(self):
        P.PUMP_MANAGER_WEBHOOK_KEY, P.PUMP_APP_REPLY_TOKEN, P.SCADA_SNAPSHOT_KEY = self._saved
        if self._hook is not None:
            os.environ['PUMP_MANAGER_REVIEW_WEBHOOK_URL'] = self._hook

    def ask(self, **kw):
        body = {'type': 'request_argos_action', 'case_id': self.cid, 'station': 'Corsa', 'action': 'reset',
                'device_name': 'Tech iPhone', 'reason': 'Pump tripped on overload'}
        body.update(kw)
        return self.c.post('/pumps/api/agent/actions', json=body, headers=self.H)

    def status(self, rid, status, note='', headers=None):
        return self.c.post(f'/pumps/api/agent/argos-requests/{rid}/status', json={'status': status, 'note': note},
                           headers=self.H if headers is None else headers)

    def rows(self):
        conn = P._conn()
        try:
            return [dict(r) for r in conn.execute('SELECT * FROM pump_argos_requests ORDER BY id')]
        finally:
            conn.close()

    def thread(self):
        return self.c.get(f'/pumps/api/agent/jobs/{self.cid}/thread', headers=self.H).get_json()['thread']['messages']

    def test_rejected_actions_make_no_row(self):
        for bad in ('setpoint', 'set_setpoint', 'pid', 'override', 'clear_all', 'write', '', 'unknown'):
            r = self.ask(action=bad)
            self.assertEqual(r.status_code, 400, bad)
            self.assertEqual(r.get_json()['error'],
                             'Only acknowledge_alarm, reset, start or stop can be requested. '
                             'Setpoint changes are not allowed.')
        self.assertEqual(self.rows(), [])

    def test_the_four_actions_are_filed_and_pending(self):
        for said, action in (('acknowledge', 'acknowledge_alarm'), ('Reset', 'reset'), ('start', 'start'),
                             ('STOP', 'stop')):
            r = self.ask(action=said)
            self.assertEqual(r.status_code, 200, r.get_json())
            body = r.get_json()
            self.assertEqual(body['request']['action'], action)
            self.assertEqual(body['request']['status'], 'pending')
            self.assertEqual(body['request']['station'], 'Corsa/Estero Crossing - Pump System')
            self.assertEqual(body['request']['argos_pid'], '')  # never guessed
            self.assertEqual(body['webhook'], 'unset')
        self.assertEqual(len(self.rows()), 4)
        msgs = [m for m in self.thread() if m['request_type'] == 'argos_request']
        self.assertEqual(len(msgs), 4)
        self.assertTrue(msgs[1]['text'].startswith('Requested Argos reset at Corsa/Estero Crossing - Pump System'))
        self.assertTrue(all(m['role'] == 'tech' and m['pending'] for m in msgs))

    def test_dedupe_and_webhook(self):
        sent = []

        class Ok:
            status_code = 200
        saved = P.http_requests.post
        P.http_requests.post = lambda url, **kw: sent.append((url, kw)) or Ok()
        os.environ['PUMP_MANAGER_REVIEW_WEBHOOK_URL'] = 'https://pm.example/review'
        try:
            first = self.ask().get_json()
            again = self.ask().get_json()
        finally:
            P.http_requests.post = saved
            os.environ.pop('PUMP_MANAGER_REVIEW_WEBHOOK_URL', None)
        self.assertEqual((first['webhook'], first['existing']), ('sent', False))
        self.assertEqual((again['webhook'], again['existing']), ('already', True))
        self.assertEqual(first['request']['id'], again['request']['id'])
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][1]['json'], {'request_type': 'argos_action', 'argos_request_id': first['request']['id'],
                                              'job_id': self.cid, 'station': 'Corsa/Estero Crossing - Pump System',
                                              'action': 'reset', 'tech': 'Tech iPhone'})

    def test_station_unknown_or_ambiguous(self):
        r = self.ask(station='Nowhere Acres')
        self.assertEqual(r.status_code, 400)
        self.assertIn('No Argos station matches', r.get_json()['error'])
        r = self.ask(station='Turn Leaf')
        self.assertEqual(r.status_code, 400)
        err = r.get_json()['error']
        self.assertIn('Turn Leaf - Pump System 1', err)
        self.assertIn('Turn Leaf - Pump System 2', err)
        ok = self.ask(station='Turn Leaf Pump System 2', case_id=None)
        self.assertEqual(ok.status_code, 200, ok.get_json())
        self.assertEqual(ok.get_json()['request']['station'], 'Turn Leaf - Pump System 2')
        self.assertEqual(self.ask(case_id=999999).status_code, 400)
        self.assertEqual(len(self.rows()), 1)

    def test_agent_routes_need_the_agent_key(self):
        rid = self.ask().get_json()['request']['id']
        for h in ({}, {'Authorization': 'Bearer nope'}, {'Authorization': 'Bearer snap-only-key'},
                  {'X-Api-Key': 'snap-only-key'}):
            self.assertEqual(self.c.get('/pumps/api/agent/argos-requests', headers=h).status_code, 401, h)
            self.assertEqual(self.status(rid, 'approved', headers=h).status_code, 401, h)
            self.assertEqual(self.c.post('/pumps/api/agent/actions', headers=h,
                                         json={'type': 'request_argos_action', 'station': 'Corsa',
                                               'action': 'reset'}).status_code, 401, h)
        listed = self.c.get('/pumps/api/agent/argos-requests?status=pending', headers=self.H).get_json()
        self.assertEqual([x['id'] for x in listed['requests']], [rid])
        self.assertEqual(self.rows()[0]['status'], 'pending')

    def test_approve_then_done_reaches_the_thread_and_the_log(self):
        rid = self.ask().get_json()['request']['id']
        self.assertEqual(self.status(rid, 'done', 'skipped').status_code, 409)
        self.assertEqual(self.status(rid, 'denied').status_code, 400)  # note required
        self.assertEqual(self.status(rid, 'bogus').status_code, 400)
        self.assertEqual(self.status(rid, 'expired').status_code, 400)
        self.assertEqual(self.c.post('/pumps/api/agent/argos-requests/999999/status', headers=self.H,
                                     json={'status': 'approved'}).status_code, 404)
        r = self.status(rid, 'approved')
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()['changed'])
        self.assertFalse(self.status(rid, 'approved').get_json()['changed'])
        self.assertEqual(self.thread()[-1]['role'], 'tech')  # no approval message by default
        done = self.status(rid, 'done', 'Reset at 10:05, running').get_json()
        self.assertEqual(done['request']['status'], 'done')
        self.assertEqual([(x['from_status'], x['to_status']) for x in done['log']],
                         [('', 'pending'), ('pending', 'approved'), ('approved', 'done')])
        msgs = self.thread()
        self.assertEqual(msgs[-1]['role'], 'manager')
        self.assertEqual(msgs[-1]['text'], 'Your reset at Corsa/Estero Crossing - Pump System was approved and done. '
                                           'Reset at 10:05, running.')
        self.assertFalse(next(m for m in msgs if m['request_type'] == 'argos_request' and m['role'] == 'tech')['pending'])
        self.assertEqual(self.status(rid, 'failed', 'late').status_code, 409)
        listed = self.c.get('/pumps/api/agent/argos-requests?status=all&log=1', headers=self.H).get_json()['requests']
        self.assertEqual(len(listed[0]['log']), 3)

    def test_failed_and_denied_messages(self):
        rid = self.ask().get_json()['request']['id']
        self.status(rid, 'approved')
        self.status(rid, 'failed', 'Argos did not answer')
        self.assertEqual(self.thread()[-1]['text'], "The reset at Corsa/Estero Crossing - Pump System was approved but "
                                                    "didn't go through: Argos did not answer. Call the office.")
        rid = self.ask(action='stop').get_json()['request']['id']
        self.status(rid, 'denied', 'Wettech is on site')
        self.assertEqual(self.thread()[-1]['text'], "The office didn't approve the stop at Corsa/Estero Crossing - Pump "
                                                    "System: Wettech is on site.")

    def test_expiry_through_the_list(self):
        rid = self.ask().get_json()['request']['id']
        conn = P._conn()
        try:
            old = (datetime.now(F.TZ) - timedelta(hours=2, minutes=1)).strftime('%Y-%m-%d %H:%M:%S')
            conn.execute('UPDATE pump_argos_requests SET created_at=? WHERE id=?', (old, rid))
            conn.commit()
        finally:
            conn.close()
        pending = self.c.get('/pumps/api/agent/argos-requests', headers=self.H).get_json()['requests']
        self.assertEqual(pending, [])
        self.assertEqual(self.rows()[0]['status'], 'expired')
        self.assertIn('expired after 2 hours', self.thread()[-1]['text'])
        self.assertEqual(self.status(rid, 'approved').status_code, 409)
        # A new ask after expiry is a new request, not the expired one.
        self.assertFalse(self.ask().get_json()['existing'])

    def test_job_card_and_office_list_show_requests_without_buttons(self):
        self.ask()
        case = self.c.get(f'/pumps/api/cases/{self.cid}').get_json()['case']
        self.assertEqual([(x['action'], x['status']) for x in case['argos_requests']], [('reset', 'pending')])
        office = self.c.get('/pumps/api/argos-requests').get_json()
        self.assertEqual(office['requests'][0]['log'][0]['to_status'], 'pending')
        import pumps_page
        src = pumps_page.__dict__.get('PAGE') or open(pumps_page.__file__, encoding='utf-8').read()
        block = src[src.index('function argosHtml'):src.index('function renderCase')]
        self.assertNotIn('<button', block)
        self.assertNotIn('onclick', block)

    def test_no_argos_contact_and_read_only_guards_untouched(self):
        with open(P.__file__, encoding='utf-8') as fh:
            src = fh.read()
        block = src[src.index('# ── Tech-requested Argos actions'):src.index('def run_photo_action')]
        for banned in ('netbiter', 'argos.com', 'login', 'password', '/system', '/live', 'http_requests.get', 'urlopen'):
            self.assertNotIn(banned, block.lower())
        for word in ('start', 'stop', 'reset', 'setpoint', 'ack'):
            self.assertIn(word, P.SCADA_SNAPSHOT_COMMANDS)


if __name__ == '__main__':
    unittest.main()
