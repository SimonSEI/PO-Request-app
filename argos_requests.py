"""Tech-requested Argos actions: an approve-each-one queue (Dec 2026).

A tech, through the Pump Assistant, may ask for ONE of acknowledge_alarm, reset, start or stop at a station. The
request is only stored here. Pump Manager acts on Argos itself, and only after Simon approves that one request;
nothing in this module (or this repo) talks to Argos, logs in anywhere, or sends a control. Setpoint, PID,
override and every other write are refused before a row is made.

Every change of status is kept in pump_argos_request_log (append-only, creation included). Nothing is deleted.
"""

import re
from datetime import datetime, timedelta

import pump_photos

ARGOS_ACTIONS = ('acknowledge_alarm', 'reset', 'start', 'stop')
STATUSES = ('pending', 'approved', 'denied', 'done', 'failed', 'expired')
FINAL = ('denied', 'done', 'failed', 'expired')
SETTABLE = ('approved', 'denied', 'done', 'failed')  # what Pump Manager may set; expired is the system's
NOTE_REQUIRED = ('denied', 'failed')
PENDING_EXPIRY = timedelta(hours=2)
REJECTED = 'Only acknowledge_alarm, reset, start or stop can be requested. Setpoint changes are not allowed.'
# from -> the statuses it may move to (expired only by the system).
TRANSITIONS = {
    'pending': ('approved', 'denied', 'expired'),
    'approved': ('done', 'failed', 'denied'),
}
_ALIASES = {'acknowledge': 'acknowledge_alarm', 'ack': 'acknowledge_alarm', 'acknowledge_alarm': 'acknowledge_alarm',
            'ack_alarm': 'acknowledge_alarm', 'acknowledgealarm': 'acknowledge_alarm',
            'reset': 'reset', 'start': 'start', 'stop': 'stop'}
LABELS = {'acknowledge_alarm': 'alarm acknowledge', 'reset': 'reset', 'start': 'start', 'stop': 'stop'}


def _norm_name(text):
    return re.sub(r'[^a-z0-9]', '', str(text or '').lower())


def normalize_action(value):
    """'Acknowledge', ' ack ', 'RESET' -> the action; anything else (setpoint, pid, '') raises ValueError."""
    key = re.sub(r'[\s\-]+', '_', str(value or '').strip().lower())
    action = _ALIASES.get(key)
    if not action:
        raise ValueError(REJECTED)
    return action


def ensure_tables(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS pump_argos_requests (
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      case_id INTEGER,
                      station TEXT NOT NULL,
                      station_key TEXT NOT NULL,
                      argos_pid TEXT DEFAULT '',
                      argos_did TEXT DEFAULT '',
                      action TEXT NOT NULL,
                      tech_name TEXT DEFAULT '',
                      reason TEXT DEFAULT '',
                      status TEXT NOT NULL DEFAULT 'pending',
                      status_note TEXT DEFAULT '',
                      message_id INTEGER,
                      created_at TEXT NOT NULL,
                      updated_at TEXT NOT NULL,
                      completed_at TEXT DEFAULT '')''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_pump_argos_requests_status ON pump_argos_requests(status, id)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_pump_argos_requests_case ON pump_argos_requests(case_id, id)')
    conn.execute('''CREATE TABLE IF NOT EXISTS pump_argos_request_log (
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      request_id INTEGER NOT NULL,
                      at TEXT NOT NULL,
                      actor TEXT DEFAULT '',
                      from_status TEXT DEFAULT '',
                      to_status TEXT NOT NULL,
                      note TEXT DEFAULT '')''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_pump_argos_request_log_req ON pump_argos_request_log(request_id, id)')


def _parse(text):
    try:
        return datetime.strptime(str(text or ''), '%Y-%m-%d %H:%M:%S')
    except ValueError:
        return None


def _now(now=None):
    """Local (America/New_York) wall time without a zone, the same as the stored times."""
    if now is None:
        return _parse(pump_photos.now_text())
    if now.tzinfo is not None:
        now = now.astimezone(pump_photos.TZ).replace(tzinfo=None)
    return now.replace(microsecond=0)


def _fmt(dt):
    return dt.strftime('%Y-%m-%d %H:%M:%S')


def _public(row, now=None):
    d = dict(row)
    created = _parse(d.get('created_at'))
    old = bool(created and _now(now) - created >= PENDING_EXPIRY)
    label = d.get('status') or ''
    if old and label == 'approved':
        label = 'approved, not finished'
    elif old and label == 'pending':
        label = 'expired'  # shown so before the next list call marks it
    return {
        'id': d['id'],
        'case_id': d.get('case_id'),
        'job_id': d.get('case_id'),
        'station': d.get('station') or '',
        'station_key': d.get('station_key') or '',
        'argos_pid': d.get('argos_pid') or '',
        'argos_did': d.get('argos_did') or '',
        'action': d.get('action') or '',
        'tech_name': d.get('tech_name') or '',
        'reason': d.get('reason') or '',
        'status': d.get('status') or '',
        'status_label': label,
        'status_note': d.get('status_note') or '',
        'message_id': d.get('message_id'),
        'created_at': d.get('created_at') or '',
        'updated_at': d.get('updated_at') or '',
        'completed_at': d.get('completed_at') or '',
    }


def _log(conn, request_id, at, actor, from_status, to_status, note=''):
    conn.execute('INSERT INTO pump_argos_request_log (request_id, at, actor, from_status, to_status, note) '
                 'VALUES (?,?,?,?,?,?)', (request_id, at, str(actor or '')[:80], from_status, to_status,
                                         str(note or '')[:500]))


def get_log(conn, request_id):
    return [dict(r) for r in conn.execute(
        'SELECT id, request_id, at, actor, from_status, to_status, note FROM pump_argos_request_log '
        'WHERE request_id=? ORDER BY id', (int(request_id),))]


def get_request(conn, request_id, now=None):
    row = conn.execute('SELECT * FROM pump_argos_requests WHERE id=?', (int(request_id),)).fetchone()
    return _public(row, now) if row else None


def create_request(conn, *, station, station_key, action, case_id=None, tech_name='', reason='',
                   argos_pid='', argos_did='', now=None):
    """A pending request (or the open one already there for this station and action: existing=True).
    The station must already be resolved by the caller; PID/DID are stored only when given, never guessed."""
    action = normalize_action(action)
    station = ' '.join(str(station or '').split())[:120]
    station_key = str(station_key or '').strip() or _norm_name(station)
    if not station or not station_key:
        raise ValueError('Give the station')
    reason = ' '.join(str(reason or '').split())
    if len(reason) > 500:
        raise ValueError('reason is at most 500 characters')
    tech_name = ' '.join(str(tech_name or '').split())[:80]
    cid = None
    if case_id not in (None, ''):
        if not str(case_id).strip().isdigit():
            raise ValueError('case_id is a job number')
        cid = int(case_id)
        if not conn.execute('SELECT 1 FROM pump_cases WHERE id=?', (cid,)).fetchone():
            raise ValueError(f'No job {cid}')
    expire_pending(conn, now)
    open_row = conn.execute(
        "SELECT * FROM pump_argos_requests WHERE station_key=? AND action=? AND status IN ('pending','approved') "
        'ORDER BY id DESC LIMIT 1', (station_key, action)).fetchone()
    if open_row:
        return {**_public(open_row, now), 'existing': True}
    at = _fmt(_now(now))
    message_id = None
    if cid is not None:
        cur = conn.execute(
            '''INSERT INTO pump_tech_messages (case_id, role, text, request_type, photo_ids, device_name, pending, created_at)
               VALUES (?, 'tech', ?, 'argos_request', '[]', ?, 1, ?)''',
            (cid, f'Requested Argos {LABELS[action]} at {station}' + (f': {reason}' if reason else ''), tech_name, at))
        message_id = cur.lastrowid
    cur = conn.execute(
        '''INSERT INTO pump_argos_requests (case_id, station, station_key, argos_pid, argos_did, action, tech_name,
               reason, status, status_note, message_id, created_at, updated_at, completed_at)
           VALUES (?,?,?,?,?,?,?,?, 'pending', '', ?, ?, ?, '')''',
        (cid, station, station_key, str(argos_pid or '')[:60], str(argos_did or '')[:60], action, tech_name, reason,
         message_id, at, at))
    request_id = cur.lastrowid
    _log(conn, request_id, at, tech_name or 'Field tech', '', 'pending', reason)
    return {**get_request(conn, request_id, now), 'existing': False}


def list_requests(conn, status=None, case_id=None, limit=100, now=None, expire=True):
    """expire=False only for a read that won't commit (the job card): status_label still says expired."""
    if expire:
        expire_pending(conn, now)
    where, args = [], []
    if status and status != 'all':
        if status not in STATUSES:
            raise ValueError('status is one of: ' + ', '.join(STATUSES + ('all',)))
        where.append('status=?')
        args.append(status)
    if case_id not in (None, ''):
        if not str(case_id).strip().isdigit():
            raise ValueError('case_id is a job number')
        where.append('case_id=?')
        args.append(int(case_id))
    limit = max(1, min(int(limit or 100), 500))
    rows = conn.execute(
        'SELECT * FROM pump_argos_requests' + (' WHERE ' + ' AND '.join(where) if where else '') +
        " ORDER BY CASE status WHEN 'pending' THEN 0 WHEN 'approved' THEN 1 ELSE 2 END, id DESC LIMIT ?",
        args + [limit]).fetchall()
    return [_public(r, now) for r in rows]


def _tech_text(req, status, note):
    label, station = LABELS.get(req['action'], req['action']), req['station']
    note = (note or '').strip().rstrip('.')
    if status == 'done':
        return f'Your {label} at {station} was approved and done.' + (f' {note}.' if note else '')
    if status == 'failed':
        return f"The {label} at {station} was approved but didn't go through: {note}. Call the office."
    if status == 'denied':
        return f"The office didn't approve the {label} at {station}: {note}."
    if status == 'expired':
        return (f'Your {label} request at {station} expired after 2 hours without approval. '
                'Ask again if you still need it.')
    if status == 'approved':
        return f'The office approved the {label} at {station}. It is not done yet.'
    return ''


def _tell_tech(conn, req, status, note, at):
    """A manager message on the job's thread; clears the tech's waiting message when the request closes."""
    if req.get('case_id') is None:
        return None
    if status in FINAL and req.get('message_id'):
        conn.execute('UPDATE pump_tech_messages SET pending=0 WHERE id=?', (req['message_id'],))
    text = _tech_text(req, status, note)
    if not text:
        return None
    cur = conn.execute(
        '''INSERT INTO pump_tech_messages (case_id, role, text, request_type, steps_json, pending, source, created_at)
           VALUES (?, 'manager', ?, 'argos_request', '[]', 0, '', ?)''', (req['case_id'], text[:2000], at))
    return cur.lastrowid


def set_status(conn, request_id, status, note='', actor='Pump Manager', now=None, tell_on_approve=False):
    """Move one request on. Returns (request, changed). Raises ValueError (400) for a bad status or a missing note,
    LookupError when there is no such request, and PermissionError (409) for a transition that isn't allowed."""
    status = str(status or '').strip().lower()
    note = ' '.join(str(note or '').split())[:500]
    system = actor == 'system'
    if status not in SETTABLE and not (system and status == 'expired'):
        raise ValueError('status is one of: ' + ', '.join(SETTABLE))
    if status in NOTE_REQUIRED and not note:
        raise ValueError(f'A note is required when the request is {status}')
    if not system:
        expire_pending(conn, now)
    row = conn.execute('SELECT * FROM pump_argos_requests WHERE id=?', (int(request_id),)).fetchone()
    if not row:
        raise LookupError(f'No Argos request {request_id}')
    req = _public(row, now)
    current = req['status']
    if current == status:
        return req, False
    if status not in TRANSITIONS.get(current, ()):
        raise PermissionError(f'An Argos request that is {current} cannot become {status}')
    at = _fmt(_now(now))
    completed = at if status in FINAL else ''
    conn.execute('UPDATE pump_argos_requests SET status=?, status_note=?, updated_at=?, completed_at=? WHERE id=?',
                 (status, note, at, completed, req['id']))
    _log(conn, req['id'], at, actor, current, status, note)
    if status in FINAL or (status == 'approved' and tell_on_approve):
        _tell_tech(conn, req, status, note, at)
    return get_request(conn, req['id'], now), True


def expire_pending(conn, now=None):
    """Pending for 2 hours or more -> expired (actor system), the tech told. Approved requests never expire."""
    current = _now(now)
    cutoff = _fmt(current - PENDING_EXPIRY)
    ids = [r['id'] for r in conn.execute(
        "SELECT id FROM pump_argos_requests WHERE status='pending' AND created_at <= ? ORDER BY id", (cutoff,))]
    for rid in ids:
        set_status(conn, rid, 'expired', '', actor='system', now=current)
    return ids
