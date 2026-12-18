"""
Quotes (Cotizaciones): field technicians ask for a quote from their phone.

The app never prices or builds a quote. A tech holds the big button and talks
(or types, and adds photos); the recording is transcribed with an
accent-robust speech model (Whisper large-v3 by default); he picks the Jobber
client/property from the top 3 fuzzy matches; the request goes to the AI
assistant "Quote Processor" as a signed webhook. Quote Processor drafts the
quote in Jobber and calls back /quotes/api/callback with the Jobber quote id.
The tech reviews the draft as Jobber has it (every number shown comes from
Jobber), asks for changes by voice, and sends / shows / approves / parks it.

Hooked into app.py with init_quotes(app, csrf, DB_PATH, ...); see QUOTES_README.md.

Rules kept here:
- Prices only ever come from the draft in Jobber (or, while Jobber can't be
  read, from the quote Quote Processor reports it built in Jobber, labelled
  as such). Nothing here computes, guesses or edits a price.
- Tokens and the webhook secret stay on the server; the phone never sees them.
- "Send to client" and "Client approved" are off for a tech until the office
  turns them on (Quotes > Settings). New techs can only save drafts.
- Every request, edit, send, approval and status change is in quote_audit.
"""
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
import uuid
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from functools import wraps
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import requests as http_requests
from flask import Blueprint, Response, abort, jsonify, redirect, render_template_string, request, send_file, session, \
    url_for

TZ = ZoneInfo('America/New_York')

# ── configuration (env) ──────────────────────────────────────────────────────
QUOTE_PROCESSOR_WEBHOOK_URL = os.environ.get('QUOTE_PROCESSOR_WEBHOOK_URL', '').strip()
QUOTE_PROCESSOR_WEBHOOK_SECRET = os.environ.get('QUOTE_PROCESSOR_WEBHOOK_SECRET', '')
# Optional bearer key for the webhook, such as a Grok Bot routine's key (sent as Authorization: Bearer <key>).
QUOTE_PROCESSOR_WEBHOOK_KEY = os.environ.get('QUOTE_PROCESSOR_WEBHOOK_KEY', '').strip()
CALLBACK_URL = (os.environ.get('CALLBACK_URL') or os.environ.get('QUOTES_CALLBACK_URL') or '').strip()
DELAY_MINUTES = int(os.environ.get('QUOTES_DELAY_MINUTES', '10') or 10)
OFFICE_EMAIL = os.environ.get('QUOTES_OFFICE_EMAIL', '') or os.environ.get('NOTIFICATION_EMAIL', '')
QUOTES_USERS = {u.strip().lower() for u in os.environ.get('QUOTES_USERS', '').split(',') if u.strip()}
# How "Send to client" / "Client approved" reach Jobber: auto = Jobber's API when it has the
# mutation, else Quote Processor does it; jobber = only the API; quote_processor = always Quote Processor.
ACTIONS_VIA = os.environ.get('QUOTES_ACTIONS_VIA', 'auto').strip().lower() or 'auto'
CLAUDE_MODEL = os.environ.get('QUOTES_CLAUDE_MODEL', 'claude-opus-5-5')
CALLBACK_MAX_SKEW = int(os.environ.get('QUOTES_CALLBACK_MAX_SKEW_SECONDS', '600') or 600)
WEBHOOK_MAX_ATTEMPTS = int(os.environ.get('QUOTES_WEBHOOK_MAX_ATTEMPTS', '14') or 14)
PHOTO_URL_DAYS = 7
MAX_AUDIO_BYTES = 25 * 1024 * 1024
MAX_PHOTO_BYTES = 15 * 1024 * 1024
MAX_PHOTOS = 12

# Speech to text. Picked from the keys that are set, first match wins:
#   QUOTES_STT_API_KEY (+ QUOTES_STT_URL / QUOTES_STT_MODEL): any OpenAI-compatible /audio/transcriptions
#   GROQ_API_KEY: Groq's Whisper large-v3 (fast, robust to accents and mixed Spanish/English)
#   XAI_API_KEY: xAI's grok-voice-transcribe-2.0 (the same key Pumps' Grok uses; follows language switches)
#   OPENAI_API_KEY: OpenAI's gpt-4o-transcribe
_GROQ_KEY = os.environ.get('GROQ_API_KEY', '').strip()
_XAI_KEY = os.environ.get('XAI_API_KEY', '').strip()
_OPENAI_KEY = os.environ.get('OPENAI_API_KEY', '').strip()
_STT_KEY = os.environ.get('QUOTES_STT_API_KEY', '').strip()
if _STT_KEY:
    STT_PROVIDER, STT_API_KEY = 'custom', _STT_KEY
elif _GROQ_KEY:
    STT_PROVIDER, STT_API_KEY = 'groq', _GROQ_KEY
elif _XAI_KEY:
    STT_PROVIDER, STT_API_KEY = 'xai', _XAI_KEY
elif _OPENAI_KEY:
    STT_PROVIDER, STT_API_KEY = 'openai', _OPENAI_KEY
else:
    STT_PROVIDER, STT_API_KEY = '', ''
STT_URL = os.environ.get('QUOTES_STT_URL', '').strip() or {
    'xai': 'https://api.x.ai/v1/stt',
    'openai': 'https://api.openai.com/v1/audio/transcriptions',
}.get(STT_PROVIDER, 'https://api.groq.com/openai/v1/audio/transcriptions')
if STT_PROVIDER != 'custom' and 'api.x.ai' in STT_URL:
    STT_PROVIDER = 'xai'
STT_MODEL = os.environ.get('QUOTES_STT_MODEL', '').strip() or (
    'grok-voice-transcribe-2.0' if STT_PROVIDER == 'xai'
    else 'gpt-4o-transcribe' if 'api.openai.com' in STT_URL else 'whisper-large-v3')
STT_LANGUAGE = os.environ.get('QUOTES_STT_LANGUAGE', '').strip()   # unset = detect (best for mixed speech)
# Steers spelling toward our words. Bilingual on purpose: Whisper keeps code-switching when the prompt does.
STT_PROMPT = os.environ.get('QUOTES_STT_PROMPT', '') or (
    "Cotización para María Peralta, 154 Torrey Pines Point. Replace two 1-inch valves, cambiar dos válvulas "
    "de una pulgada, 6 pop-ups, popis, rotores, rotors, spray heads, nozzles, boquillas, drip, goteo, 50 ft of "
    "wire, 50 pies de cable, alambre, solenoide, controller, timer, reloj, backflow, PVC, cople, codo, tee, "
    "zona, válvula maestra, Rain Bird, Hunter, Toro, two men four hours, dos hombres cuatro horas.")

# xAI takes key terms (each at most 50 characters) instead of a prompt.
STT_KEYTERMS = [t.strip() for t in (os.environ.get('QUOTES_STT_KEYTERMS', '') or (
    'pop-up, popis, rotor, rotores, spray head, nozzle, boquilla, drip, goteo, válvula, valve, solenoide, '
    'controller, reloj, backflow, PVC, cople, codo, zona, válvula maestra, Rain Bird, Hunter, Toro, '
    'cotización, Stahlman-England')).split(',') if t.strip()][:100]

JOBBER_GQL = 'https://api.getjobber.com/api/graphql'

STAFF_ROLES = ('office', 'admin')
TECH_ROLES = ('technician',)
SETTINGS_ROLES = ('office', 'admin')

# Statuses. "Active" ones are waiting on Quote Processor or a Jobber step.
STATUSES = ('needs_client', 'sending', 'drafting', 'revising', 'acting', 'ready', 'needs_info',
            'sent', 'waiting', 'approved', 'draft_saved', 'failed')
ACTIVE = ('sending', 'drafting', 'revising', 'acting')
REVIEWABLE = ('ready', 'needs_info', 'sent', 'waiting', 'approved', 'draft_saved', 'failed')
ACTIONS = ('send_to_client', 'approve', 'waiting', 'save_draft')

bp = Blueprint('quotes', __name__)
_cfg = {}
_worker_lock = threading.Lock()


class JobberError(RuntimeError):
    pass


# ── basics ───────────────────────────────────────────────────────────────────

def _now():
    return datetime.now(TZ).replace(microsecond=0)


def _now_text():
    return _now().isoformat()


def _parse_ts(text):
    try:
        dt = datetime.fromisoformat(str(text or '').replace('Z', '+00:00'))
    except ValueError:
        return None
    return dt.replace(tzinfo=TZ) if dt.tzinfo is None else dt.astimezone(TZ)


def _conn():
    conn = sqlite3.connect(_cfg['db_path'], timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def _j(text, default=None):
    try:
        return json.loads(text) if text else default
    except (TypeError, ValueError):
        return default


def _clean(value, limit=4000):
    s = str(value).strip() if value is not None else ''
    return s[:limit]


def init_db():
    conn = sqlite3.connect(_cfg['db_path'])
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS quote_requests (
                  id TEXT PRIMARY KEY,
                  client_ref TEXT UNIQUE,
                  tech_username TEXT NOT NULL,
                  tech_name TEXT,
                  tech_phone TEXT,
                  language TEXT,
                  ui_language TEXT,
                  transcript TEXT,
                  transcript_en TEXT,
                  client_id TEXT,
                  client_name TEXT,
                  property_id TEXT,
                  property_address TEXT,
                  photo_ids TEXT,
                  status TEXT NOT NULL,
                  status_note TEXT,
                  pending_action TEXT,
                  prev_status TEXT,
                  revision INTEGER NOT NULL DEFAULT 0,
                  jobber_quote_id TEXT,
                  jobber_quote_number TEXT,
                  jobber_quote_url TEXT,
                  jobber_status TEXT,
                  snapshot TEXT,
                  snapshot_at TEXT,
                  poll_fingerprint TEXT,
                  qp_notes TEXT,
                  stage_started_at TEXT,
                  callback_at TEXT,
                  delayed_at TEXT,
                  job_id TEXT,
                  job_number TEXT,
                  visit_date TEXT,
                  follow_up_on TEXT,
                  follow_up_notified_at TEXT,
                  created_at TEXT NOT NULL,
                  updated_at TEXT NOT NULL)''')
    c.execute('CREATE INDEX IF NOT EXISTS idx_quote_requests_tech ON quote_requests(tech_username, updated_at)')
    c.execute('CREATE INDEX IF NOT EXISTS idx_quote_requests_status ON quote_requests(status)')
    c.execute('''CREATE TABLE IF NOT EXISTS quote_changes (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  request_id TEXT NOT NULL,
                  revision INTEGER NOT NULL,
                  text TEXT NOT NULL,
                  text_en TEXT,
                  language TEXT,
                  requested_by TEXT,
                  created_at TEXT NOT NULL,
                  completed_at TEXT)''')
    c.execute('CREATE INDEX IF NOT EXISTS idx_quote_changes_req ON quote_changes(request_id, id)')
    # Webhook deliveries to Quote Processor, retried with backoff until delivered or given up.
    c.execute('''CREATE TABLE IF NOT EXISTS quote_outbox (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  delivery_id TEXT UNIQUE NOT NULL,
                  request_id TEXT,
                  kind TEXT NOT NULL,
                  payload TEXT NOT NULL,
                  attempts INTEGER NOT NULL DEFAULT 0,
                  next_attempt_at REAL NOT NULL,
                  claimed_until REAL NOT NULL DEFAULT 0,
                  last_status INTEGER,
                  last_error TEXT,
                  delivered_at TEXT,
                  gave_up_at TEXT,
                  created_at TEXT NOT NULL)''')
    c.execute('CREATE INDEX IF NOT EXISTS idx_quote_outbox_due ON quote_outbox(delivered_at, gave_up_at, next_attempt_at)')
    # Append-only: who did what to which quote, and when.
    c.execute('''CREATE TABLE IF NOT EXISTS quote_audit (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  request_id TEXT,
                  at TEXT NOT NULL,
                  actor TEXT,
                  action TEXT NOT NULL,
                  detail TEXT,
                  source TEXT NOT NULL DEFAULT 'app')''')
    c.execute('CREATE INDEX IF NOT EXISTS idx_quote_audit_req ON quote_audit(request_id, id)')
    c.execute('''CREATE TABLE IF NOT EXISTS quote_tech_settings (
                  username TEXT PRIMARY KEY,
                  can_send INTEGER NOT NULL DEFAULT 0,
                  can_approve INTEGER NOT NULL DEFAULT 0,
                  phone TEXT,
                  updated_by TEXT,
                  updated_at TEXT)''')
    c.execute('CREATE TABLE IF NOT EXISTS quote_settings (key TEXT PRIMARY KEY, value TEXT)')
    c.execute('''CREATE TABLE IF NOT EXISTS quote_photos (
                  id TEXT PRIMARY KEY,
                  username TEXT,
                  request_id TEXT,
                  file_name TEXT NOT NULL,
                  content_type TEXT,
                  size INTEGER,
                  created_at TEXT NOT NULL)''')
    # Phone-made ids for things sent from the offline queue, so a resend never makes a second one.
    c.execute('''CREATE TABLE IF NOT EXISTS quote_client_refs (
                  ref TEXT PRIMARY KEY,
                  request_id TEXT,
                  kind TEXT,
                  created_at TEXT NOT NULL)''')
    c.execute('''CREATE TABLE IF NOT EXISTS quote_schedule_queue (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  request_id TEXT NOT NULL,
                  client_name TEXT,
                  property_address TEXT,
                  job_number TEXT,
                  requested_by TEXT,
                  preferred_date TEXT,
                  note TEXT,
                  created_at TEXT NOT NULL,
                  done_at TEXT,
                  done_by TEXT)''')
    c.execute('''CREATE TABLE IF NOT EXISTS quote_translations (
                  key TEXT PRIMARY KEY,
                  lang TEXT,
                  source TEXT,
                  translated TEXT,
                  created_at TEXT)''')
    conn.commit()
    conn.close()


def audit(conn, request_id, actor, action, detail='', source='app'):
    conn.execute('INSERT INTO quote_audit (request_id, at, actor, action, detail, source) VALUES (?,?,?,?,?,?)',
                 (request_id, _now_text(), actor or '', action, _clean(detail, 2000), source))


def get_setting(key, default=''):
    conn = _conn()
    try:
        row = conn.execute('SELECT value FROM quote_settings WHERE key=?', (key,)).fetchone()
        return row['value'] if row and row['value'] is not None else default
    finally:
        conn.close()


def set_setting(key, value):
    conn = _conn()
    try:
        conn.execute('INSERT INTO quote_settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                     (key, value))
        conn.commit()
    finally:
        conn.close()


def office_email():
    return get_setting('office_email', '') or OFFICE_EMAIL


def _notify_office(subject, html):
    fn = _cfg.get('notify')
    to = office_email()
    if not fn or not to:
        print(f'ℹ Quotes: office not emailed ({subject}) - no office email set or email not configured')
        return False
    try:
        ok, err = fn(to, subject, html)
        if not ok:
            print(f'⚠ Quotes: could not email the office: {err}')
        return ok
    except Exception as e:  # noqa: BLE001 - an email failure must never break the flow
        print(f'⚠ Quotes: could not email the office: {e}')
        return False


def _esc(v):
    return (str(v or '').replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('"', '&quot;'))


# ── who may do what ──────────────────────────────────────────────────────────

def quotes_allowed():
    if 'username' not in session:
        return False
    if session.get('role') not in STAFF_ROLES + TECH_ROLES:
        return False
    if QUOTES_USERS and session.get('role') in TECH_ROLES:
        return session['username'].lower() in QUOTES_USERS
    return True


def settings_allowed():
    return 'username' in session and session.get('role') in SETTINGS_ROLES


def is_staff():
    return session.get('role') in STAFF_ROLES


def tech_settings(username, conn=None):
    own = conn is None
    conn = conn or _conn()
    try:
        row = conn.execute('SELECT * FROM quote_tech_settings WHERE lower(username)=lower(?)', (username,)).fetchone()
        return dict(row) if row else {'username': username, 'can_send': 0, 'can_approve': 0, 'phone': ''}
    finally:
        if own:
            conn.close()


def permissions(username=None, role=None):
    username = username or session.get('username', '')
    role = role or session.get('role', '')
    if role in STAFF_ROLES:
        return {'can_send': True, 'can_approve': True, 'staff': True}
    ts = tech_settings(username)
    return {'can_send': bool(ts['can_send']), 'can_approve': bool(ts['can_approve']), 'staff': False}


def _api_login(fn):
    @wraps(fn)
    def wrapper(*a, **kw):
        if 'username' not in session:
            return jsonify({'ok': False, 'error': 'signed_out', 'message': 'Sign in again'}), 401
        if not quotes_allowed():
            return jsonify({'ok': False, 'error': 'forbidden'}), 403
        return fn(*a, **kw)
    return wrapper


def _api_settings(fn):
    @wraps(fn)
    def wrapper(*a, **kw):
        if not settings_allowed():
            return jsonify({'ok': False, 'error': 'forbidden'}), 403
        return fn(*a, **kw)
    return wrapper


def _load_request(conn, request_id, for_update=False):
    row = conn.execute('SELECT * FROM quote_requests WHERE id=?', (request_id,)).fetchone()
    if not row:
        return None
    if not is_staff() and row['tech_username'].lower() != session.get('username', '').lower():
        return None
    return row


# ── signing (both directions use the same shared secret) ─────────────────────

def sign(secret, body, timestamp=None):
    """HMAC-SHA256 hex of "<timestamp>.<raw body>" (or of the raw body when no timestamp is used)."""
    msg = (f'{timestamp}.'.encode() + body) if timestamp is not None else body
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()


def signed_headers(secret, body, delivery_id='', request_id=''):
    ts = str(int(time.time()))
    return {'Content-Type': 'application/json', 'User-Agent': 'StahlmanEngland-OfficeApp-Quotes/1.0',
            'X-Quotes-Timestamp': ts, 'X-Quotes-Signature': 'sha256=' + sign(secret, body, ts),
            'X-Quotes-Delivery-Id': delivery_id, 'X-Quotes-Request-Id': request_id}


def verify_signature(secret, body, signature, timestamp=None, now=None):
    """True when the signature matches. With a timestamp it must be within CALLBACK_MAX_SKEW seconds."""
    if not secret or not signature:
        return False
    sig = signature.split('=', 1)[1] if signature.lower().startswith('sha256=') else signature
    sig = sig.strip().lower()
    if timestamp:
        try:
            if abs((now or time.time()) - int(timestamp)) > CALLBACK_MAX_SKEW:
                return False
        except ValueError:
            return False
        return hmac.compare_digest(sign(secret, body, timestamp), sig)
    return hmac.compare_digest(sign(secret, body), sig)


def _public_base():
    base = (_cfg.get('website_url') or '').rstrip('/')
    if base and 'localhost' not in base:
        return base
    if CALLBACK_URL:
        p = urlsplit(CALLBACK_URL)
        return f'{p.scheme}://{p.netloc}'
    return base


def callback_url():
    return CALLBACK_URL or (_public_base() + '/quotes/api/callback' if _public_base() else '')


def photo_url(photo_id, days=PHOTO_URL_DAYS):
    exp = int(time.time()) + days * 86400
    sig = hmac.new(_cfg['secret_key'].encode(), f'{photo_id}.{exp}'.encode(), hashlib.sha256).hexdigest()[:32]
    return f'{_public_base()}/quotes/photo/{photo_id}?e={exp}&s={sig}'


def _photo_sig_ok(photo_id, exp, sig):
    try:
        if int(exp) < time.time():
            return False
    except (TypeError, ValueError):
        return False
    want = hmac.new(_cfg['secret_key'].encode(), f'{photo_id}.{exp}'.encode(), hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(want, str(sig or ''))


# ── outbox: signed webhook delivery with backoff ─────────────────────────────

BACKOFF = (0, 15, 30, 60, 120, 300, 600, 900, 1800, 3600)


def qp_configured():
    return bool(QUOTE_PROCESSOR_WEBHOOK_URL and QUOTE_PROCESSOR_WEBHOOK_SECRET)


def enqueue(conn, request_id, kind, payload):
    delivery_id = 'dlv_' + uuid.uuid4().hex
    body = dict(payload, type=kind, delivery_id=delivery_id)
    conn.execute('INSERT INTO quote_outbox (delivery_id, request_id, kind, payload, next_attempt_at, created_at) '
                 'VALUES (?,?,?,?,?,?)', (delivery_id, request_id, kind, json.dumps(body, ensure_ascii=False),
                                          time.time(), _now_text()))
    return delivery_id


def _post_webhook(body_bytes, delivery_id, request_id):
    headers = signed_headers(QUOTE_PROCESSOR_WEBHOOK_SECRET, body_bytes, delivery_id, request_id or '')
    if QUOTE_PROCESSOR_WEBHOOK_KEY:
        headers['Authorization'] = f'Bearer {QUOTE_PROCESSOR_WEBHOOK_KEY}'
    return http_requests.post(QUOTE_PROCESSOR_WEBHOOK_URL, data=body_bytes, headers=headers, timeout=20)


def deliver_due(limit=20):
    """Send every outbox row that is due. Safe to run from several workers at once (rows are claimed)."""
    if not qp_configured():
        return 0
    sent = 0
    now = time.time()
    conn = _conn()
    try:
        ids = [r['id'] for r in conn.execute(
            'SELECT id FROM quote_outbox WHERE delivered_at IS NULL AND gave_up_at IS NULL AND next_attempt_at<=? '
            'AND claimed_until<? ORDER BY id LIMIT ?', (now, now, limit))]
    finally:
        conn.close()
    for oid in ids:
        conn = _conn()
        try:
            claimed = conn.execute('UPDATE quote_outbox SET claimed_until=? WHERE id=? AND claimed_until<? '
                                   'AND delivered_at IS NULL AND gave_up_at IS NULL', (time.time() + 60, oid, time.time()))
            conn.commit()
            if not claimed.rowcount:
                continue
            row = conn.execute('SELECT * FROM quote_outbox WHERE id=?', (oid,)).fetchone()
        finally:
            conn.close()
        if _deliver_one(row):
            sent += 1
    return sent


def _deliver_one(row):
    body = row['payload'].encode()
    status, err, retry_after, data = None, '', None, {}
    try:
        r = _post_webhook(body, row['delivery_id'], row['request_id'])
        status = r.status_code
        try:
            data = r.json() if r.content else {}
        except ValueError:
            data = {}
        if status >= 300:
            err = f'HTTP {status}: {r.text[:300]}'
            ra = r.headers.get('Retry-After')
            if ra and ra.isdigit():
                retry_after = int(ra)
    except http_requests.RequestException as e:
        err = f'Could not reach Quote Processor: {e}'[:400]
    attempts = row['attempts'] + 1
    conn = _conn()
    try:
        if status is not None and 200 <= status < 300:
            conn.execute('UPDATE quote_outbox SET attempts=?, last_status=?, last_error=NULL, delivered_at=?, '
                         'claimed_until=0 WHERE id=?', (attempts, status, _now_text(), row['id']))
            _on_delivered(conn, row, data if isinstance(data, dict) else {})
            conn.commit()
            return True
        if attempts >= WEBHOOK_MAX_ATTEMPTS:
            conn.execute('UPDATE quote_outbox SET attempts=?, last_status=?, last_error=?, gave_up_at=?, claimed_until=0 '
                         'WHERE id=?', (attempts, status, err, _now_text(), row['id']))
            _on_gave_up(conn, row, err)
        else:
            wait = BACKOFF[min(attempts, len(BACKOFF) - 1)]
            if retry_after:
                wait = max(wait, min(retry_after, 3600))
            conn.execute('UPDATE quote_outbox SET attempts=?, last_status=?, last_error=?, next_attempt_at=?, '
                         'claimed_until=0 WHERE id=?', (attempts, status, err, time.time() + wait, row['id']))
        conn.commit()
        return False
    finally:
        conn.close()


def _on_delivered(conn, row, data):
    rid = row['request_id']
    if not rid:
        return
    audit(conn, rid, 'Quote Processor', 'webhook delivered', f"{row['kind']} (attempt {row['attempts'] + 1})", 'webhook')
    req = conn.execute('SELECT * FROM quote_requests WHERE id=?', (rid,)).fetchone()
    if not req:
        return
    if row['kind'] == 'quote.request' and req['status'] == 'sending':
        conn.execute("UPDATE quote_requests SET status='drafting', updated_at=? WHERE id=?", (_now_text(), rid))
    # Quote Processor may answer the webhook with the quote id it is drafting into: keep it so Jobber can be polled.
    qid = data.get('jobber_quote_id') or data.get('quote_id')
    if qid and not req['jobber_quote_id']:
        conn.execute('UPDATE quote_requests SET jobber_quote_id=?, jobber_quote_number=COALESCE(?, jobber_quote_number) '
                     'WHERE id=?', (str(qid), data.get('quote_number') or data.get('jobber_quote_number'), rid))


def _on_gave_up(conn, row, err):
    rid = row['request_id']
    if not rid:
        return
    req = conn.execute('SELECT * FROM quote_requests WHERE id=?', (rid,)).fetchone()
    audit(conn, rid, 'system', 'webhook gave up', err, 'webhook')
    if req and req['status'] in ACTIVE:
        back = 'failed' if row['kind'] == 'quote.request' else (req['prev_status'] or 'ready')
        conn.execute('UPDATE quote_requests SET status=?, status_note=?, pending_action=NULL, updated_at=? WHERE id=?',
                     (back, 'Quote Processor could not be reached. The office has been notified.', _now_text(), rid))
    threading.Thread(target=_notify_office, daemon=True, args=(
        f"Quotes: Quote Processor unreachable ({(req['client_name'] if req else '') or rid})",
        f"<p>The Office App gave up sending a {_esc(row['kind'])} to Quote Processor after "
        f"{row['attempts'] + 1} tries.</p><p>Last error: {_esc(err)}</p>"
        f"<p>Request {_esc(rid)} from {_esc(req['tech_name'] if req else '')}.</p>")).start()


# ── Jobber (through the Office App's existing Jobber connection) ─────────────

# The only Jobber mutations this module may run, and only from a person's click.
SEND_MUTATIONS = ('quoteSend', 'quoteSendEmail', 'sendQuote', 'quoteSendToClient')
APPROVE_MUTATIONS = ('quoteApprove', 'quoteMarkApproved', 'quoteMarkAsApproved', 'approveQuote')
MARK_SENT_MUTATIONS = ('quoteMarkSent', 'quoteMarkAsSent', 'markQuoteSent')
JOB_FROM_QUOTE_MUTATIONS = ('jobCreate',)
VISIT_MUTATIONS = ('visitCreate', 'jobAddVisit', 'jobCreateVisit', 'jobVisitCreate')
NOTE_MUTATIONS = ('quoteCreateNote',)
ALLOWED_MUTATIONS = frozenset(SEND_MUTATIONS + APPROVE_MUTATIONS + MARK_SENT_MUTATIONS + JOB_FROM_QUOTE_MUTATIONS
                              + VISIT_MUTATIONS + NOTE_MUTATIONS)


def jobber_connected():
    try:
        return bool(_cfg.get('jobber_connected') and _cfg['jobber_connected']())
    except Exception:  # noqa: BLE001
        return False


def _mutation_names(query):
    m = re.search(r'\bmutation\b[^{]*\{(.*)\}\s*$', query, re.S)
    if not m:
        return []
    body, depth, names, i = m.group(1), 0, [], 0
    while i < len(body):
        ch = body[i]
        if ch in '{(':
            depth += 1
        elif ch in '})':
            depth -= 1
        elif depth == 0:
            w = re.match(r'(\w+)\s*(?::\s*(\w+))?', body[i:])
            if w:
                names.append(w.group(2) or w.group(1))
                i += w.end()
                continue
        i += 1
    return names


def jobber_gql(query, variables=None, budget=60):
    """One Jobber GraphQL call with backoff for rate limits (HTTP 429 and Jobber's THROTTLED points bucket),
    Jobber's own timeouts (502-504) and an expired token. budget: most seconds to spend waiting."""
    if re.match(r'\s*mutation\b', query):
        names = _mutation_names(query)
        bad = [n for n in names if n not in ALLOWED_MUTATIONS]
        if not names or bad:
            raise JobberError(f'Blocked Jobber mutation {bad or "(unreadable)"}')
    if not _cfg.get('jobber_token'):
        raise JobberError('Jobber is not connected to the Office App')
    force, waited, delay, reason = False, 0.0, 2.0, ''
    for _ in range(12):
        try:
            token = _cfg['jobber_token'](force)
        except Exception as e:  # noqa: BLE001
            raise JobberError(str(e)) from e
        try:
            r = http_requests.post(JOBBER_GQL, timeout=45, json={'query': query, 'variables': variables or {}},
                                   headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json',
                                            'X-JOBBER-GRAPHQL-VERSION': _cfg.get('jobber_version') or '2025-04-16'})
        except http_requests.RequestException as e:
            reason = f'network: {e}'
            r = None
        if r is not None and r.status_code == 401 and not force:
            force = True
            continue
        wait = None
        if r is None or r.status_code in (429, 502, 503, 504):
            ra = r.headers.get('Retry-After') if r is not None else None
            wait = float(ra) if ra and ra.replace('.', '', 1).isdigit() else delay
            reason = reason if r is None else f'HTTP {r.status_code}'
        elif r.status_code >= 400:
            raise JobberError(f'Jobber API HTTP {r.status_code}')
        else:
            out = r.json()
            errors = out.get('errors') or []
            if errors and any((e.get('extensions') or {}).get('code') == 'THROTTLED' for e in errors):
                cost = (out.get('extensions') or {}).get('cost') or {}
                need, ts = cost.get('requestedQueryCost') or 0, cost.get('throttleStatus') or {}
                short = need - (ts.get('currentlyAvailable') or 0)
                wait = max(delay, short / (ts.get('restoreRate') or 500) + 1) if need else delay
                reason = 'rate limited'
            elif errors:
                raise JobberError(' | '.join(e.get('message', '?') for e in errors))
            else:
                return out.get('data') or {}
        wait = min(wait, 30)
        if waited + wait > budget:
            break
        time.sleep(wait)
        waited += wait
        delay = min(delay * 2, 30)
    raise JobberError(f'Jobber is busy, try again in a minute ({reason or "rate limited"})')


def _first_working(queries, variables, budget=60):
    """Run the first query this Jobber API version accepts (field names differ between versions)."""
    last = None
    for q in queries:
        try:
            return jobber_gql(q, variables, budget=budget)
        except JobberError as e:
            last = e
            if re.search(r"doesn't exist|does not exist|isn't a defined|not defined|Unknown|argument", str(e), re.I):
                continue
            raise
    raise last or JobberError('No query worked')


_SCHEMA_CACHE = {}
_TYPE_Q = 'kind name ofType { kind name ofType { kind name ofType { kind name } } }'


def _type_ref(t):
    nn = lst = False
    while t and t.get('kind') in ('NON_NULL', 'LIST'):
        if t['kind'] == 'NON_NULL':
            nn = True
        else:
            lst = True
        t = t.get('ofType')
    return nn, lst, (t or {}).get('name')


def _mutation_schema():
    if 'mutations' not in _SCHEMA_CACHE:
        data = jobber_gql('query { __schema { mutationType { fields { name type { ' + _TYPE_Q + ' } '
                          'args { name type { ' + _TYPE_Q + ' } } } } } }')
        _SCHEMA_CACHE['mutations'] = {f['name']: f for f in
                                      (((data.get('__schema') or {}).get('mutationType') or {}).get('fields') or [])}
    return _SCHEMA_CACHE['mutations']


def _type_fields(name):
    key = f'type:{name}'
    if key not in _SCHEMA_CACHE:
        data = jobber_gql('query($n: String!) { __type(name: $n) { name inputFields { name type { ' + _TYPE_Q +
                          ' } } fields { name type { ' + _TYPE_Q + ' } } } }', {'n': name})
        _SCHEMA_CACHE[key] = data.get('__type') or {}
    return _SCHEMA_CACHE[key]


def try_mutation(candidates, values, want=None):
    """Run the first candidate mutation Jobber has whose required arguments we can fill from values (by name,
    including fields of an input object). None when Jobber has none of them. Raises JobberError on refusal."""
    values = {k: v for k, v in values.items() if v not in (None, '')}
    schema = _mutation_schema()
    for name in candidates:
        f = schema.get(name)
        if not f or name not in ALLOWED_MUTATIONS:
            continue
        args, decls, ok = {}, [], True
        for a in f.get('args') or []:
            nn, lst, tname = _type_ref(a['type'])
            if a['name'] in values:
                args[a['name']] = values[a['name']]
            else:
                inner = _type_fields(tname).get('inputFields') if tname else None
                if inner is None:
                    if nn:
                        ok = False
                    continue
                obj = {}
                for fld in inner:
                    fnn = _type_ref(fld['type'])[0]
                    if fld['name'] in values:
                        obj[fld['name']] = values[fld['name']]
                    elif fnn:
                        ok = False
                if not obj and not nn:
                    continue
                args[a['name']] = obj
            decl_t = tname + ('!' if nn else '')
            decls.append(f"${a['name']}: {'[' + decl_t + ']' if lst else decl_t}")
        if not ok:
            continue
        payload_t = _type_ref(f['type'])[2]
        pfields = {x['name'] for x in (_type_fields(payload_t).get('fields') or [])} if payload_t else set()
        sel = ['userErrors { message }'] if 'userErrors' in pfields else ['__typename']
        for obj, sub in (want or {}).items():
            if obj in pfields:
                sel.append(f'{obj} {{ {sub} }}')
        q = (f"mutation Quotes({', '.join(decls)}) {{ {name}("
             f"{', '.join(a + ': $' + a for a in args)}) {{ {' '.join(sel)} }} }}")
        data = jobber_gql(q, args)
        payload = data.get(name) or {}
        errs = payload.get('userErrors') or []
        if errs:
            raise JobberError('Jobber: ' + '; '.join(e.get('message', '?') for e in errs))
        return {'mutation': name, **payload}
    return None


# ── fuzzy client / property search ───────────────────────────────────────────

_ABBR = {'point': 'pt', 'pointe': 'pt', 'drive': 'dr', 'street': 'st', 'avenue': 'ave', 'av': 'ave', 'lane': 'ln',
         'court': 'ct', 'boulevard': 'blvd', 'road': 'rd', 'circle': 'cir', 'place': 'pl', 'terrace': 'ter',
         'trail': 'trl', 'parkway': 'pkwy', 'highway': 'hwy', 'north': 'n', 'south': 's', 'east': 'e', 'west': 'w',
         'calle': 'st', 'avenida': 'ave', 'cove': 'cv', 'way': 'way', 'square': 'sq'}
_STOP = {'the', 'de', 'la', 'el', 'del', 'los', 'las', 'for', 'para', 'mr', 'mrs', 'ms', 'sr', 'sra', 'senora',
         'senor', 'and', 'y', 'hoa', 'inc', 'llc'}


def fold(text):
    s = unicodedata.normalize('NFKD', str(text or '').lower())
    s = ''.join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r'[^a-z0-9 ]+', ' ', s).strip()


def _tokens(text, address=False):
    out = []
    for t in fold(text).split():
        t = _ABBR.get(t, t) if address else t
        if t and t not in _STOP:
            out.append(t)
    return out


def _tok_sim(a, b):
    return 1.0 if a == b else SequenceMatcher(None, a, b).ratio()


def similarity(query, target, address=False):
    """0..1: how well target matches what the tech said/typed (accents, abbreviations and misspellings forgiven)."""
    qt, tt = _tokens(query, address), _tokens(target, address)
    if not qt or not tt:
        return 0.0
    whole = SequenceMatcher(None, ' '.join(qt), ' '.join(tt)).ratio()
    per = [max(_tok_sim(q, t) for t in tt) for q in qt]
    cover = sum(p for p in per if p >= 0.75) / len(qt)
    score = max(whole, cover * 0.97)
    if address:
        qn = [t for t in qt if t.isdigit()]
        tn = [t for t in tt if t.isdigit()]
        if qn and tn:
            score = min(1.0, score + 0.12) if qn[0] == tn[0] else score * 0.6
    return round(score, 3)


_ADDR_RE = re.compile(r'\b(\d{1,6}\s+[A-Za-zÀ-ÿ0-9 .\'-]{2,60}?\b(?:point|pointe|pt|drive|dr|street|st|avenue|ave|av|'
                      r'lane|ln|court|ct|boulevard|blvd|road|rd|circle|cir|place|pl|terrace|ter|trail|trl|parkway|'
                      r'pkwy|way|cove|cv|loop|run|path|bend|square|sq|highway|hwy)\b\.?)', re.I)
_NAME_RE = re.compile(r'\b(?:quote\s+for|estimate\s+for|cotizaci[oó]n\s+(?:para|de)|para\s+(?:la\s+)?(?:se[nñ]ora|'
                      r'se[nñ]or|sra\.?|sr\.?)?|for|cliente)\s+([A-Za-zÀ-ÿ\'. -]{2,60}?)(?=,|\.|\s+\d|\s+en\s|\s+at\s|$)',
                      re.I)


def guess_client(text):
    """(name, address) a tech most likely said, without AI. Used when Claude isn't configured."""
    text = str(text or '')
    addr = (_ADDR_RE.search(text) or [None, ''])[1] if _ADDR_RE.search(text) else ''
    m = _NAME_RE.search(text)
    name = m.group(1).strip(' .,') if m else ''
    name = re.sub(r'^(?:(?:la|el|the)\s+)?(?:se[nñ]ora|se[nñ]or|sra\.?|sr\.?|mrs\.?|mr\.?|ms\.?|miss)\s+', '', name,
                  flags=re.I).strip()
    if name and fold(name) in ('a', 'the', 'la', 'el'):
        name = ''
    return name, addr.strip(' .,')


CLIENT_QUERIES = [
    'query($q: String!) { clients(searchTerm: $q, first: 15) { nodes { id name isArchived isLead '
    'emails { address primary } phones { number primary } billingAddress { street1 city } '
    'properties { id address { street1 street2 city province postalCode } } } } }',
    'query($q: String!) { clients(searchTerm: $q, first: 15) { nodes { id name isArchived isLead '
    'emails { address primary } phones { number primary } billingAddress { street1 city } '
    'properties { nodes { id address { street1 street2 city province postalCode } } } } } }',
    'query($q: String!) { clients(searchTerm: $q, first: 15) { nodes { id name '
    'billingAddress { street1 city } properties { id address { street1 street2 city } } } } }',
    'query($q: String!) { clients(searchTerm: $q, first: 15) { nodes { id name billingAddress { street1 city } } } }',
]
PROPERTY_QUERIES = [
    'query($q: String!) { properties(searchTerm: $q, first: 15) { nodes { id address { street1 street2 city province '
    'postalCode } client { id name isArchived isLead emails { address primary } phones { number primary } } } } }',
]


def _addr_label(a):
    a = a or {}
    line = ', '.join(x for x in [a.get('street1'), a.get('street2'), a.get('city')] if x)
    return line


def _search_terms(name, address):
    terms = []
    if name:
        terms.append(name)
        toks = sorted(_tokens(name), key=len, reverse=True)
        if toks and toks[0] != fold(name):
            terms.append(toks[0])
    if address:
        at = fold(address).split()
        nums = [t for t in at if t.isdigit()]
        words = [t for t in at if not t.isdigit() and len(t) > 2 and t not in _ABBR and t not in _ABBR.values()]
        if nums and words:
            terms.append(f'{nums[0]} {words[0]}')
        if words:
            terms.append(' '.join(words[:2]))
    seen, out = set(), []
    for t in terms:
        k = fold(t)
        if k and k not in seen:
            seen.add(k)
            out.append(t)
    return out[:4]


def score_pair(name_q, addr_q, client_name, prop_label):
    ns = similarity(name_q, client_name) if name_q else 0.0
    ps = similarity(addr_q, prop_label, address=True) if addr_q and prop_label else 0.0
    if name_q and addr_q:
        return round(0.5 * ns + 0.5 * ps if prop_label else 0.6 * ns, 3)
    return round(ns if name_q else ps, 3)


def search_clients(name, address, limit=3):
    """Top Jobber (client, property) pairs for what the tech said, best first."""
    if not (name or address):
        return []
    found = {}

    def add(client, prop):
        if not client or client.get('isArchived'):
            return
        label = _addr_label((prop or {}).get('address')) if prop else _addr_label(client.get('billingAddress'))
        score = score_pair(name, address, client.get('name') or '', label)
        if client.get('isLead'):
            score -= 0.05
        key = (client['id'], (prop or {}).get('id') or '')
        emails = [e.get('address') for e in client.get('emails') or [] if e.get('address')]
        phones = [p.get('number') for p in client.get('phones') or [] if p.get('number')]
        if key not in found or found[key]['score'] < score:
            found[key] = {'client_id': client['id'], 'client_name': client.get('name') or '',
                          'property_id': (prop or {}).get('id') or '', 'address': label,
                          'has_email': bool(emails), 'has_phone': bool(phones), 'score': round(score, 3)}

    errors = []
    for term in _search_terms(name, address):
        try:
            data = _first_working(CLIENT_QUERIES, {'q': term}, budget=12)
        except JobberError as e:
            errors.append(str(e))
            continue
        for c in (data.get('clients') or {}).get('nodes') or []:
            props = c.get('properties') or []
            if isinstance(props, dict):
                props = props.get('nodes') or []
            if props:
                for p in props:
                    add(c, p)
            else:
                add(c, None)
        if any(v['score'] >= 0.9 for v in found.values()):
            break
    if address and not any(v['score'] >= 0.9 for v in found.values()):
        for term in _search_terms('', address)[:1]:
            try:
                data = _first_working(PROPERTY_QUERIES, {'q': term}, budget=10)
                for p in (data.get('properties') or {}).get('nodes') or []:
                    add(p.get('client'), p)
            except JobberError:
                pass
    if not found and errors:
        raise JobberError(errors[0])
    return sorted(found.values(), key=lambda v: -v['score'])[:limit]


# ── a quote as Jobber has it ─────────────────────────────────────────────────

_LINES_FULL = 'lineItems { nodes { id name description quantity unitPrice totalPrice optional } }'
_LINES_FIRST = 'lineItems(first: 100) { nodes { id name description quantity unitPrice totalPrice } }'
_LINES_LIST = 'lineItems { name description quantity unitPrice totalPrice }'
_QUOTE_HEAD = ('id quoteNumber title quoteStatus jobberWebUri updatedAt client { id name emails { address primary } '
               'phones { number primary } } property { id address { street1 street2 city province postalCode } }')
QUOTE_QUERIES = [
    f'query($id: EncodedId!) {{ quote(id: $id) {{ {_QUOTE_HEAD} amounts {{ subtotal taxAmount total }} {_LINES_FULL} }} }}',
    f'query($id: EncodedId!) {{ quote(id: $id) {{ {_QUOTE_HEAD} amounts {{ subtotal total }} {_LINES_FIRST} }} }}',
    f'query($id: EncodedId!) {{ quote(id: $id) {{ {_QUOTE_HEAD} amounts {{ total }} {_LINES_LIST} }} }}',
    'query($id: EncodedId!) { quote(id: $id) { id quoteNumber title quoteStatus amounts { total } '
    'lineItems { nodes { name description quantity unitPrice totalPrice } } } }',
]
NEEDS_PRICING = re.compile(r'needs?\s*pric|price\s*(?:tbd|pending|needed)|\btbd\b|to be (?:priced|determined)|'
                           r'necesita\s+precio|sin\s+precio|por\s+cotizar', re.I)
ESTIMATE = re.compile(r'\bestimat|\best\.(?!\w)|\bestimado|\baprox|\bapprox|allowance', re.I)
NO_CHARGE = re.compile(r'no\s*charge|\bn/?c\b|\bfree\b|incluid|included|sin\s+cargo|complimentary', re.I)


def _num(v):
    if v in (None, ''):
        return None
    try:
        return round(float(v), 2)
    except (TypeError, ValueError):
        return None


def line_flag(line):
    text = f"{line.get('name') or ''} {line.get('description') or ''}"
    if NEEDS_PRICING.search(text):
        return 'needs_pricing'
    price, total = line.get('unit_price'), line.get('total')
    if not line.get('optional') and not (price or total) and not NO_CHARGE.search(text):
        return 'needs_pricing'
    if ESTIMATE.search(text):
        return 'estimate'
    return None


def normalize_quote(q, source='jobber'):
    """Jobber's quote -> what the phone shows. Every number is copied as Jobber has it, never computed,
    except the total, which falls back to the sum of Jobber's own line totals only if Jobber sends none."""
    q = q or {}
    raw = q.get('lineItems') or q.get('line_items') or []
    if isinstance(raw, dict):
        raw = raw.get('nodes') or []
    lines = []
    for li in raw:
        line = {'name': li.get('name') or '', 'description': li.get('description') or '',
                'qty': _num(li.get('quantity')),
                'unit_price': _num(li.get('unitPrice', li.get('unit_price'))),
                'total': _num(li.get('totalPrice', li.get('total'))), 'optional': bool(li.get('optional'))}
        line['flag'] = line_flag(line)
        lines.append(line)
    amounts = q.get('amounts') or {}
    total = _num(amounts.get('total', q.get('total')))
    if total is None and lines and all(l['total'] is not None for l in lines):
        total = round(sum(l['total'] for l in lines if not l['optional']), 2)
    client = q.get('client') or {}
    prop = q.get('property') or {}
    return {'id': q.get('id'), 'number': str(q.get('quoteNumber') or q.get('quote_number') or ''),
            'title': q.get('title') or '', 'status': (q.get('quoteStatus') or q.get('status') or '').lower(),
            'url': q.get('jobberWebUri') or q.get('url') or '',
            'client_name': client.get('name') or q.get('client_name') or '',
            'has_email': bool([e for e in client.get('emails') or [] if e.get('address')]),
            'has_phone': bool([p for p in client.get('phones') or [] if p.get('number')]),
            'address': _addr_label(prop.get('address')) or q.get('address') or '',
            'lines': lines, 'subtotal': _num(amounts.get('subtotal', q.get('subtotal'))),
            'tax': _num(amounts.get('taxAmount', q.get('tax'))), 'total': total,
            'needs_pricing': sum(1 for l in lines if l['flag'] == 'needs_pricing'),
            'estimates': sum(1 for l in lines if l['flag'] == 'estimate'),
            'updated_at': q.get('updatedAt') or '', 'source': source, 'fetched_at': _now_text()}


def fetch_quote(quote_id, budget=40):
    data = _first_working(QUOTE_QUERIES, {'id': quote_id}, budget=budget)
    q = data.get('quote')
    if not q:
        raise JobberError('Jobber has no quote with that id')
    return normalize_quote(q)


def refresh_snapshot(request_id, actor='system'):
    """Read the request's quote from Jobber and store it. Returns the snapshot or None."""
    conn = _conn()
    try:
        req = conn.execute('SELECT * FROM quote_requests WHERE id=?', (request_id,)).fetchone()
    finally:
        conn.close()
    if not req or not req['jobber_quote_id']:
        return None
    try:
        snap = fetch_quote(req['jobber_quote_id'])
    except JobberError as e:
        print(f'⚠ Quotes: could not read Jobber quote for {request_id}: {e}')
        return None
    conn = _conn()
    try:
        conn.execute('UPDATE quote_requests SET snapshot=?, snapshot_at=?, jobber_status=?, '
                     'jobber_quote_number=COALESCE(NULLIF(?, \'\'), jobber_quote_number), '
                     'jobber_quote_url=COALESCE(NULLIF(?, \'\'), jobber_quote_url), updated_at=? WHERE id=?',
                     (json.dumps(snap), _now_text(), snap['status'], snap['number'], snap['url'], _now_text(), request_id))
        conn.commit()
    finally:
        conn.close()
    return snap


# ── speech to text and translation ───────────────────────────────────────────

_LANG_NAMES = {'spanish': 'es', 'english': 'en', 'es': 'es', 'en': 'en'}


def stt_configured():
    return bool(STT_API_KEY and STT_URL)


def transcribe(audio, filename='speech.webm', content_type='audio/webm'):
    """{'text', 'language'} for a recording. Raises RuntimeError when the speech service fails."""
    if not stt_configured():
        raise RuntimeError('Voice is not set up yet (XAI_API_KEY, GROQ_API_KEY or QUOTES_STT_API_KEY). '
                           'Type the request instead.')
    if STT_PROVIDER == 'xai':
        # A list of pairs so key terms can repeat; requests puts these before the file, as xAI requires.
        data = [('model', STT_MODEL)] + [('keyterm', t[:50]) for t in STT_KEYTERMS]
        if STT_LANGUAGE:
            data.append(('language', STT_LANGUAGE))
    else:
        verbose = 'whisper' in STT_MODEL
        data = {'model': STT_MODEL, 'prompt': STT_PROMPT, 'temperature': '0',
                'response_format': 'verbose_json' if verbose else 'json'}
        if STT_LANGUAGE:
            data['language'] = STT_LANGUAGE
    last = ''
    for attempt in range(3):
        try:
            r = http_requests.post(STT_URL, headers={'Authorization': f'Bearer {STT_API_KEY}'}, data=data,
                                   files={'file': (filename, audio, content_type)}, timeout=25)
        except http_requests.RequestException as e:
            last = str(e)
            time.sleep(1 + attempt)
            continue
        if r.status_code in (429, 500, 502, 503, 504):
            last = f'HTTP {r.status_code}'
            time.sleep(min(float(r.headers.get('Retry-After') or 1 + attempt * 2), 6))
            continue
        if r.status_code >= 400:
            raise RuntimeError(f'Speech service said HTTP {r.status_code}: {r.text[:200]}')
        out = r.json()
        text = (out.get('text') or '').strip()
        lang = str(out.get('language') or '').lower()
        return {'text': text, 'language': _LANG_NAMES.get(lang) or _LANG_NAMES.get(lang.split('-')[0], '')}
    raise RuntimeError(f'Speech service is not answering ({last}). Your recording is kept; try again.')


UNDERSTAND_SYSTEM = """You help an irrigation company (Stahlman-England Irrigation, Naples FL) read field technicians' quote requests.
Technicians speak Spanish, English or both in one sentence, with strong accents and irrigation slang. The text is a speech-to-text transcript and can contain recognition mistakes.

Return:
- language: "es", "en" or "mixed" (what the technician mostly spoke).
- english: a faithful English version for an estimator. Translate Spanish, keep English as is, fix obvious speech-recognition slips and expand slang into standard irrigation terms (popis/pop ups -> pop-up spray heads, rotores -> rotors, válvula de una pulgada -> 1-inch valve, alambre/cable -> wire, reloj/timer -> controller, cople -> coupling, codo -> elbow, goteo -> drip, dos hombres cuatro horas -> two men, four hours). Keep every quantity, size, length, labor figure, name and address exactly as said. Never add items, quantities or prices that were not said, and never estimate prices.
- client_name: the client's name if one was said, else "".
- address: the job street address if one was said, else ""."""

UNDERSTAND_SCHEMA = {'type': 'object', 'additionalProperties': False,
                     'required': ['language', 'english', 'client_name', 'address'],
                     'properties': {'language': {'type': 'string', 'enum': ['en', 'es', 'mixed']},
                                    'english': {'type': 'string'}, 'client_name': {'type': 'string'},
                                    'address': {'type': 'string'}}}

TRANSLATE_SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['items'],
                    'properties': {'items': {'type': 'array', 'items': {'type': 'string'}}}}


def _claude_json(system, user, schema, max_tokens=4000):
    client = _cfg.get('anthropic_client')
    if not client:
        return None
    try:
        resp = client.messages.create(
            model=CLAUDE_MODEL, max_tokens=max_tokens, system=system,
            messages=[{'role': 'user', 'content': user}],
            extra_headers={'anthropic-beta': 'server-side-fallback-2026-07-01'},
            extra_body={'output_config': {'effort': 'low', 'format': {'type': 'json_schema', 'schema': schema}},
                        'fallbacks': 'default'})
    except Exception as e:  # noqa: BLE001 - translation is a help, never a blocker
        print(f'⚠ Quotes: Claude call failed: {e}')
        return None
    if getattr(resp, 'stop_reason', '') == 'refusal':
        return None
    text = ''.join(getattr(b, 'text', '') for b in resp.content if getattr(b, 'type', '') == 'text')
    return _j(text)


def understand(transcript):
    """{'language', 'english', 'client_name', 'address'} for a transcript (Claude when set up, else a best guess)."""
    transcript = _clean(transcript, 6000)
    out = _claude_json(UNDERSTAND_SYSTEM, transcript, UNDERSTAND_SCHEMA) if transcript else None
    if isinstance(out, dict) and out.get('english') is not None:
        return {k: _clean(out.get(k), 6000) for k in ('language', 'english', 'client_name', 'address')} | {'ai': True}
    name, addr = guess_client(transcript)
    spanish = bool(re.search(r'[ñáéíóú¿¡]|\b(para|cambiar|válvula|valvula|pulgada|pies|hombres|horas|cotizaci)\b',
                             transcript, re.I))
    return {'language': 'es' if spanish else 'en', 'english': '' if spanish else transcript,
            'client_name': name, 'address': addr, 'ai': False}


def translate_texts(texts, lang):
    """Item names/descriptions for the client view in lang ('es' or 'en'), cached. Numbers are never sent."""
    if lang not in ('es', 'en'):
        return list(texts)
    out, missing = list(texts), []
    conn = _conn()
    try:
        for i, t in enumerate(texts):
            if not t:
                continue
            key = hashlib.sha256(f'{lang}:{t}'.encode()).hexdigest()
            row = conn.execute('SELECT translated FROM quote_translations WHERE key=?', (key,)).fetchone()
            if row:
                out[i] = row['translated']
            else:
                missing.append((i, t, key))
    finally:
        conn.close()
    if missing and _cfg.get('anthropic_client'):
        target = 'Spanish (Latin American, plain and friendly for a homeowner)' if lang == 'es' else 'English'
        res = _claude_json(
            f'Translate each string to {target}. These are line items and notes on an irrigation repair quote. '
            'Keep product brands, model numbers, sizes and measurements unchanged. Return the same number of items '
            'in the same order.', json.dumps([t for _, t, _ in missing], ensure_ascii=False), TRANSLATE_SCHEMA)
        items = (res or {}).get('items') if isinstance(res, dict) else None
        if isinstance(items, list) and len(items) == len(missing):
            conn = _conn()
            try:
                for (i, t, key), tr in zip(missing, items):
                    out[i] = str(tr)
                    conn.execute('INSERT OR REPLACE INTO quote_translations (key, lang, source, translated, created_at) '
                                 'VALUES (?,?,?,?,?)', (key, lang, t, str(tr), _now_text()))
                conn.commit()
            finally:
                conn.close()
    return out


# ── building and sending requests ────────────────────────────────────────────

def _photo_urls(conn, photo_ids):
    urls = []
    for pid in photo_ids or []:
        if conn.execute('SELECT 1 FROM quote_photos WHERE id=?', (pid,)).fetchone():
            urls.append(photo_url(pid))
    return urls


def build_request_payload(conn, req):
    return {'request_id': req['id'], 'revision': req['revision'],
            'tech': {'username': req['tech_username'], 'name': req['tech_name'] or req['tech_username'],
                     'phone': req['tech_phone'] or ''},
            'language': req['language'] or '', 'ui_language': req['ui_language'] or '',
            'client_id': req['client_id'], 'property_id': req['property_id'] or '',
            'client_name': req['client_name'] or '', 'property_address': req['property_address'] or '',
            'transcript': req['transcript'] or '', 'transcript_en': req['transcript_en'] or '',
            'photo_urls': _photo_urls(conn, _j(req['photo_ids'], [])),
            'callback_url': callback_url(), 'timestamp': _now_text()}


def _prepare_and_send(request_id, kind='quote.request', change_id=None, action=None, params=None):
    """Background: fill in the English version if missing, queue the signed webhook and try it right away."""
    try:
        conn = _conn()
        try:
            req = conn.execute('SELECT * FROM quote_requests WHERE id=?', (request_id,)).fetchone()
            if not req:
                return
            if kind == 'quote.request' and not req['transcript_en'] and req['transcript']:
                conn.close()
                u = understand(req['transcript'])
                conn = _conn()
                english = u.get('english') or (req['transcript'] if u.get('language') == 'en' else '')
                conn.execute('UPDATE quote_requests SET transcript_en=?, language=COALESCE(NULLIF(language, \'\'), ?) '
                             'WHERE id=?', (english, u.get('language') or '', request_id))
                conn.commit()
                req = conn.execute('SELECT * FROM quote_requests WHERE id=?', (request_id,)).fetchone()
            payload = build_request_payload(conn, req)
            if kind == 'quote.change_request':
                ch = conn.execute('SELECT * FROM quote_changes WHERE id=?', (change_id,)).fetchone()
                if ch and not ch['text_en']:
                    conn.close()
                    u = understand(ch['text'])
                    conn = _conn()
                    conn.execute('UPDATE quote_changes SET text_en=?, language=? WHERE id=?',
                                 (u.get('english') or (ch['text'] if u.get('language') == 'en' else ''),
                                  u.get('language') or '', change_id))
                    conn.commit()
                    ch = conn.execute('SELECT * FROM quote_changes WHERE id=?', (change_id,)).fetchone()
                payload.update(jobber_quote_id=req['jobber_quote_id'] or '',
                               quote_number=req['jobber_quote_number'] or '',
                               change_request=ch['text'] if ch else '', change_request_en=(ch['text_en'] or '') if ch else '',
                               change_language=(ch['language'] or '') if ch else '')
            elif kind == 'quote.action':
                payload.update(jobber_quote_id=req['jobber_quote_id'] or '', quote_number=req['jobber_quote_number'] or '',
                               action=action, params=params or {})
            enqueue(conn, request_id, kind, payload)
            conn.commit()
        finally:
            conn.close()
        deliver_due()
    except Exception as e:  # noqa: BLE001 - the outbox worker retries; never lose the request
        print(f'⚠ Quotes: could not queue {kind} for {request_id}: {e}')


def _spawn(fn, *args, **kw):
    if _cfg.get('sync'):
        return fn(*args, **kw)
    threading.Thread(target=fn, args=args, kwargs=kw, daemon=True).start()


def _claim_ref(conn, ref, kind):
    """For phone-made ids: the request id already made with this ref, or None (and the ref is now taken)."""
    if not ref:
        return None
    row = conn.execute('SELECT request_id FROM quote_client_refs WHERE ref=?', (ref,)).fetchone()
    if row:
        return row['request_id'] or ''
    conn.execute('INSERT INTO quote_client_refs (ref, kind, created_at) VALUES (?,?,?)', (ref, kind, _now_text()))
    return None


def _set_ref(conn, ref, request_id):
    if ref:
        conn.execute('UPDATE quote_client_refs SET request_id=? WHERE ref=?', (request_id, ref))


def _status(conn, request_id, status, actor, action, detail='', source='app', **fields):
    sets = ['status=?', 'updated_at=?'] + [f'{k}=?' for k in fields]
    conn.execute(f'UPDATE quote_requests SET {", ".join(sets)} WHERE id=?',
                 [status, _now_text()] + list(fields.values()) + [request_id])
    audit(conn, request_id, actor, action, detail, source)


# ── the actions on a drafted quote ───────────────────────────────────────────

def _jobber_note(quote_id, text):
    try:
        try_mutation(NOTE_MUTATIONS, {'quoteId': quote_id, 'message': text}, want={'quoteNote': 'id'})
    except JobberError as e:
        print(f'⚠ Quotes: could not add a Jobber note: {e}')


def _direct_send(req, params):
    return try_mutation(SEND_MUTATIONS, {'quoteId': req['jobber_quote_id'], 'id': req['jobber_quote_id'],
                                         'sendEmail': True, 'sendSms': True, 'email': True, 'sms': True})


def _direct_approve(req, params):
    """Approve in Jobber, make the job, then the visit. Returns a result dict or None when Jobber's API
    can't do a step (Quote Processor then does the whole thing)."""
    qid = req['jobber_quote_id']
    if not try_mutation(APPROVE_MUTATIONS, {'quoteId': qid, 'id': qid}):
        return None
    res = try_mutation(JOB_FROM_QUOTE_MUTATIONS, {'quoteId': qid, 'clientId': req['client_id'],
                                                  'propertyId': req['property_id'], 'title': _snapshot_title(req)},
                       want={'job': 'id jobNumber jobberWebUri'})
    job = (res or {}).get('job') or {}
    if not job.get('id'):
        return None
    out = {'job_id': job['id'], 'job_number': str(job.get('jobNumber') or '')}
    date = (params or {}).get('visit_date')
    if date:
        start = f'{date}T08:00:00' + _now().strftime('%z')[:3] + ':' + _now().strftime('%z')[3:]
        visit = try_mutation(VISIT_MUTATIONS, {'jobId': job['id'], 'title': _snapshot_title(req), 'startAt': start,
                                               'startDate': date, 'date': date}, want={'visit': 'id'})
        out['visit_scheduled'] = bool(visit)
    return out


def _snapshot_title(req):
    snap = _j(req['snapshot'], {}) or {}
    return snap.get('title') or f"Irrigation repair - {req['client_name'] or ''}".strip(' -')


DIRECT = {'send_to_client': _direct_send, 'approve': _direct_approve}
FINAL_STATUS = {'send_to_client': 'sent', 'approve': 'approved', 'waiting': 'waiting', 'save_draft': 'draft_saved'}


def run_action(request_id, action, params, actor):
    """Background: do the action in Jobber, or hand it to Quote Processor when Jobber's API can't."""
    conn = _conn()
    try:
        req = conn.execute('SELECT * FROM quote_requests WHERE id=?', (request_id,)).fetchone()
    finally:
        conn.close()
    if not req:
        return
    result, err = None, ''
    if action in DIRECT and ACTIONS_VIA in ('auto', 'jobber') and req['jobber_quote_id'] and jobber_connected():
        try:
            result = DIRECT[action](req, params)
        except JobberError as e:
            err = str(e)
    conn = _conn()
    try:
        if result is not None:
            fields = {'pending_action': None, 'status_note': None}
            detail = f'in Jobber ({result.get("mutation", "API")})'
            if action == 'approve':
                fields.update(job_id=result.get('job_id'), job_number=result.get('job_number'),
                              visit_date=(params or {}).get('visit_date') if result.get('visit_scheduled') else None)
                detail = f"approved in Jobber, job #{result.get('job_number') or '?'}"
                if (params or {}).get('visit_date') and not result.get('visit_scheduled'):
                    _queue_schedule(conn, req, params, actor, note='Jobber could not add the visit by itself')
            _status(conn, request_id, FINAL_STATUS[action], actor, f'{action} done', detail, 'jobber', **fields)
            conn.commit()
            return
        if ACTIONS_VIA in ('auto', 'quote_processor') and qp_configured():
            audit(conn, request_id, actor, f'{action} handed to Quote Processor',
                  err or "Jobber's API can't do this step by itself", 'app')
            conn.commit()
            conn.close()
            conn = None
            _prepare_and_send(request_id, 'quote.action', action=action, params=params)
            return
        back = req['prev_status'] or 'ready'
        _status(conn, request_id, back, actor, f'{action} failed', err or 'No way to do this from the app',
                pending_action=None, status_note=('Could not do this from the app: ' + (err or 'not supported')
                                                  + '. The office has been notified.'))
        conn.commit()
    finally:
        if conn:
            conn.close()
    _notify_office(f"Quotes: {action.replace('_', ' ')} needs the office ({req['client_name'] or request_id})",
                   f"<p>{_esc(actor)} asked to <b>{_esc(action.replace('_', ' '))}</b> on quote "
                   f"#{_esc(req['jobber_quote_number'])} for {_esc(req['client_name'])}, and the app could not do it: "
                   f"{_esc(err or 'not supported by Jobber or Quote Processor')}.</p>")


def _queue_schedule(conn, req, params, actor, note=''):
    conn.execute('INSERT INTO quote_schedule_queue (request_id, client_name, property_address, job_number, requested_by, '
                 'preferred_date, note, created_at) VALUES (?,?,?,?,?,?,?,?)',
                 (req['id'], req['client_name'], req['property_address'], req['job_number'], actor,
                  (params or {}).get('visit_date') or (params or {}).get('preferred_date') or '',
                  _clean(((params or {}).get('note') or '') + (' - ' + note if note else ''), 500), _now_text()))
    audit(conn, req['id'], actor, 'sent to office scheduling queue', (params or {}).get('note') or note)


# ── the callback from Quote Processor ────────────────────────────────────────

CALLBACK_STATUS = {'drafted': 'drafted', 'draft_created': 'drafted', 'ready': 'drafted', 'created': 'drafted',
                   'completed': 'drafted', 'done': 'drafted', 'revised': 'revised', 'updated': 'revised',
                   'changed': 'revised', 'failed': 'failed', 'error': 'failed', 'needs_info': 'needs_info',
                   'question': 'needs_info', 'in_progress': 'in_progress', 'working': 'in_progress',
                   'action_done': 'action_done', 'action_failed': 'action_failed'}


def handle_callback(data):
    """Apply a verified callback. Returns (http_status, body)."""
    rid = _clean(data.get('request_id'), 80)
    if not rid:
        return 400, {'ok': False, 'error': 'request_id is required'}
    kind = CALLBACK_STATUS.get(str(data.get('status') or '').strip().lower())
    if not kind:
        return 400, {'ok': False, 'error': 'unknown status', 'allowed': sorted(set(CALLBACK_STATUS))}
    notes = _clean(data.get('notes') or data.get('message') or '', 4000)
    qid = _clean(data.get('jobber_quote_id') or data.get('quote_id') or '', 200)
    qnum = _clean(data.get('jobber_quote_number') or data.get('quote_number') or '', 50)
    qurl = _clean(data.get('jobber_quote_url') or data.get('quote_url') or '', 500)
    conn = _conn()
    try:
        req = conn.execute('SELECT * FROM quote_requests WHERE id=?', (rid,)).fetchone()
        if not req:
            return 404, {'ok': False, 'error': 'unknown request_id'}
        now = _now_text()
        actor = 'Quote Processor'
        base = {'callback_at': now, 'delayed_at': None}
        if qid:
            base['jobber_quote_id'] = qid
        if qnum:
            base['jobber_quote_number'] = qnum
        if qurl:
            base['jobber_quote_url'] = qurl
        if notes:
            base['qp_notes'] = notes
        rev = data.get('revision')
        if kind == 'in_progress':
            sets = {k: v for k, v in base.items() if k not in ('delayed_at',)}
            conn.execute(f"UPDATE quote_requests SET {', '.join(k + '=?' for k in sets)}, updated_at=? WHERE id=?",
                         list(sets.values()) + [now, rid])
            audit(conn, rid, actor, 'working', notes, 'callback')
        elif kind in ('drafted', 'revised'):
            if rev is not None and str(rev).isdigit() and int(rev) < req['revision']:
                audit(conn, rid, actor, 'old revision ignored', f'revision {rev} < {req["revision"]}', 'callback')
                conn.commit()
                return 200, {'ok': True, 'ignored': 'older revision'}
            if not (qid or req['jobber_quote_id']):
                return 400, {'ok': False, 'error': 'jobber_quote_id is required for drafted/revised'}
            snap = data.get('quote')
            if isinstance(snap, dict) and (snap.get('lineItems') or snap.get('line_items')):
                # Only shown until the app reads the quote from Jobber itself.
                base['snapshot'] = json.dumps(normalize_quote(snap, source='quote_processor'))
                base['snapshot_at'] = now
            conn.execute('UPDATE quote_changes SET completed_at=? WHERE request_id=? AND completed_at IS NULL', (now, rid))
            new_status = 'ready' if req['status'] in ACTIVE + ('needs_info', 'failed', 'ready') else req['status']
            _status(conn, rid, new_status, actor, 'quote ' + kind,
                    f"Jobber quote #{qnum or req['jobber_quote_number'] or '?'}" + (f' - {notes}' if notes else ''),
                    'callback', status_note=None, pending_action=None, **base)
        elif kind == 'needs_info':
            _status(conn, rid, 'needs_info', actor, 'question for the tech', notes, 'callback',
                    status_note=notes or None, pending_action=None, **base)
        elif kind == 'failed':
            back = 'failed' if req['status'] in ('sending', 'drafting') else (req['prev_status'] or 'ready')
            _status(conn, rid, back, actor, 'failed', notes, 'callback', status_note=notes or 'Quote Processor failed',
                    pending_action=None, **base)
        else:  # action_done / action_failed
            action = data.get('action') or req['pending_action'] or ''
            if kind == 'action_done' and action in FINAL_STATUS:
                extra = dict(base, pending_action=None, status_note=None)
                if action == 'approve':
                    if data.get('job_id'):
                        extra['job_id'] = _clean(data.get('job_id'), 200)
                    if data.get('job_number'):
                        extra['job_number'] = _clean(data.get('job_number'), 50)
                    if data.get('visit_date'):
                        extra['visit_date'] = _clean(data.get('visit_date'), 30)
                _status(conn, rid, FINAL_STATUS[action], actor, f'{action} done', notes, 'callback', **extra)
            else:
                _status(conn, rid, req['prev_status'] or 'ready', actor, f'{action or "action"} failed', notes,
                        'callback', pending_action=None, status_note=notes or 'Quote Processor could not do that', **base)
        conn.commit()
    finally:
        conn.close()
    if kind in ('drafted', 'revised', 'action_done') and (qid or req['jobber_quote_id']) and jobber_connected():
        _spawn(refresh_snapshot, rid)
    return 200, {'ok': True}


# ── background cycle: deliveries, delays, Jobber polling, reminders ──────────

def check_delays(now=None):
    now = now or _now()
    cutoff = (now - timedelta(minutes=DELAY_MINUTES)).isoformat()
    conn = _conn()
    late = []
    try:
        rows = conn.execute(f"SELECT * FROM quote_requests WHERE status IN ({','.join('?' * len(ACTIVE))}) "
                            "AND delayed_at IS NULL AND stage_started_at IS NOT NULL AND stage_started_at<=?",
                            list(ACTIVE) + [cutoff]).fetchall()
        for r in rows:
            done = conn.execute('UPDATE quote_requests SET delayed_at=? WHERE id=? AND delayed_at IS NULL',
                                (now.isoformat(), r['id']))
            if done.rowcount:
                audit(conn, r['id'], 'system', 'delayed', f'No answer from Quote Processor in {DELAY_MINUTES} minutes; '
                                                          'office notified')
                late.append(dict(r))
        conn.commit()
    finally:
        conn.close()
    for r in late:
        _notify_office(f"Quotes: delayed - {r['client_name'] or r['id']}",
                       f"<p>Quote Processor has not answered {_esc(r['tech_name'])}'s request for "
                       f"<b>{_esc(r['client_name'])}</b> ({_esc(r['property_address'])}) in {DELAY_MINUTES} minutes "
                       f"(status: {_esc(r['status'])}).</p><p>Request: {_esc(r['transcript_en'] or r['transcript'])}</p>"
                       f"<p>Request id {_esc(r['id'])}</p>")
    return [r['id'] for r in late]


def poll_jobber():
    """Requests waiting on Quote Processor whose Jobber quote id is known: ready once the draft has line items
    and hasn't changed for a minute (Quote Processor done writing). Sent/waiting quotes: pick up approvals."""
    if not jobber_connected():
        return
    conn = _conn()
    try:
        waiting = conn.execute("SELECT * FROM quote_requests WHERE status IN ('drafting','revising') "
                               "AND jobber_quote_id IS NOT NULL AND jobber_quote_id<>'' ORDER BY updated_at DESC LIMIT 10"
                               ).fetchall()
        out = conn.execute("SELECT * FROM quote_requests WHERE status IN ('sent','waiting') AND jobber_quote_id<>'' "
                           "AND (snapshot_at IS NULL OR snapshot_at<=?) ORDER BY updated_at DESC LIMIT 15",
                           ((_now() - timedelta(minutes=15)).isoformat(),)).fetchall()
    finally:
        conn.close()
    for r in waiting:
        try:
            snap = fetch_quote(r['jobber_quote_id'], budget=20)
        except JobberError:
            continue
        stage = _parse_ts(r['stage_started_at'])
        upd = _parse_ts(snap.get('updated_at'))
        fp = hashlib.sha256(json.dumps([snap['lines'], snap['total'], snap['title']]).encode()).hexdigest()[:16]
        conn = _conn()
        try:
            fresh = upd is None or stage is None or upd >= stage
            if snap['lines'] and fresh and r['poll_fingerprint'] == fp:
                _status(conn, r['id'], 'ready', 'system', 'quote found in Jobber',
                        f"#{snap['number']} (no callback; read from Jobber)", 'jobber', snapshot=json.dumps(snap),
                        snapshot_at=_now_text(), jobber_quote_number=snap['number'] or r['jobber_quote_number'],
                        jobber_status=snap['status'], delayed_at=None, poll_fingerprint=fp)
            else:
                conn.execute('UPDATE quote_requests SET poll_fingerprint=? WHERE id=?', (fp, r['id']))
            conn.commit()
        finally:
            conn.close()
    for r in out:
        try:
            snap = fetch_quote(r['jobber_quote_id'], budget=20)
        except JobberError:
            continue
        conn = _conn()
        try:
            if snap['status'] in ('approved', 'converted'):
                _status(conn, r['id'], 'approved', 'Jobber', 'approved in Jobber', f"Jobber status {snap['status']}",
                        'jobber', snapshot=json.dumps(snap), snapshot_at=_now_text(), jobber_status=snap['status'])
            else:
                conn.execute('UPDATE quote_requests SET snapshot=?, snapshot_at=?, jobber_status=? WHERE id=?',
                             (json.dumps(snap), _now_text(), snap['status'], r['id']))
            conn.commit()
        finally:
            conn.close()


def due_reminders(today=None):
    today = (today or _now().date()).isoformat()
    conn = _conn()
    due = []
    try:
        rows = conn.execute("SELECT * FROM quote_requests WHERE status='waiting' AND follow_up_on IS NOT NULL "
                            "AND follow_up_on<=? AND follow_up_notified_at IS NULL", (today,)).fetchall()
        for r in rows:
            conn.execute('UPDATE quote_requests SET follow_up_notified_at=? WHERE id=?', (_now_text(), r['id']))
            audit(conn, r['id'], 'system', 'follow-up reminder', f"due {r['follow_up_on']}")
            email = None
            try:
                u = conn.execute('SELECT email FROM users WHERE lower(username)=lower(?)', (r['tech_username'],)).fetchone()
                email = u['email'] if u else None
            except sqlite3.Error:
                pass
            due.append((dict(r), email))
        conn.commit()
    finally:
        conn.close()
    fn = _cfg.get('notify')
    for r, email in due:
        html = (f"<p>Follow up on quote #{_esc(r['jobber_quote_number'])} for <b>{_esc(r['client_name'])}</b> "
                f"({_esc(r['property_address'])}). The client hasn't answered yet.</p>"
                f"<p>Haga seguimiento a la cotización #{_esc(r['jobber_quote_number'])} de {_esc(r['client_name'])}.</p>")
        if fn and email:
            try:
                fn(email, f"Follow up: {r['client_name']} quote #{r['jobber_quote_number']}", html)
            except Exception as e:  # noqa: BLE001
                print(f'⚠ Quotes: reminder email failed: {e}')
        _notify_office(f"Quotes follow-up due: {r['client_name']}", html)
    return [r['id'] for r, _ in due]


_last_poll = [0.0]


def run_cycle():
    if not _worker_lock.acquire(blocking=False):
        return
    try:
        deliver_due()
        check_delays()
        if time.time() - _last_poll[0] > 60:
            _last_poll[0] = time.time()
            poll_jobber()
            due_reminders()
    except Exception as e:  # noqa: BLE001 - the next cycle tries again
        print(f'⚠ Quotes cycle: {e}')
    finally:
        _worker_lock.release()


# ── pages ────────────────────────────────────────────────────────────────────

@bp.route('/quotes/')
def page():
    if 'username' not in session:
        return redirect(url_for('login'))
    if not quotes_allowed():
        return redirect(url_for('dashboard'))
    from quotes_page import PAGE_TEMPLATE
    return render_template_string(PAGE_TEMPLATE, full_name=session.get('full_name') or session['username'],
                                  role=session.get('role'), user_lang=session.get('user_lang', 'en'),
                                  perms=permissions(), settings_ok=settings_allowed(),
                                  voice_ok=stt_configured(), qp_ok=qp_configured())


@bp.route('/quotes/admin')
def admin_page():
    if 'username' not in session:
        return redirect(url_for('login'))
    if not settings_allowed():
        return redirect(url_for('dashboard'))
    from quotes_page import ADMIN_TEMPLATE
    return render_template_string(ADMIN_TEMPLATE, full_name=session.get('full_name') or session['username'],
                                  role=session.get('role'))


@bp.route('/quotes/sw.js')
def service_worker():
    from quotes_page import SERVICE_WORKER
    resp = Response(SERVICE_WORKER, mimetype='application/javascript')
    resp.headers['Service-Worker-Allowed'] = '/quotes/'
    resp.headers['Cache-Control'] = 'no-cache'
    return resp


@bp.route('/quotes/manifest.json')
def manifest():
    return jsonify({'name': 'Quotes - Stahlman-England', 'short_name': 'Quotes', 'start_url': '/quotes/',
                    'scope': '/quotes/', 'display': 'standalone', 'background_color': '#ffffff',
                    'theme_color': '#1D4ED8', 'icons': []})


@bp.route('/quotes/photo/<photo_id>')
def photo(photo_id):
    """Photos for Quote Processor: signed, expiring links (no login)."""
    if not re.fullmatch(r'[a-f0-9]{32}', photo_id or '') or not _photo_sig_ok(photo_id, request.args.get('e'),
                                                                             request.args.get('s')):
        abort(404)
    conn = _conn()
    try:
        row = conn.execute('SELECT * FROM quote_photos WHERE id=?', (photo_id,)).fetchone()
    finally:
        conn.close()
    if not row:
        abort(404)
    path = os.path.join(_photo_dir(), row['file_name'])
    if not os.path.isfile(path):
        abort(404)
    return send_file(path, mimetype=row['content_type'] or 'image/jpeg', max_age=3600)


def _photo_dir():
    d = os.path.join(_cfg['data_dir'], 'quote_photos')
    os.makedirs(d, exist_ok=True)
    return d


# ── API used by the phone ────────────────────────────────────────────────────

@bp.route('/quotes/api/csrf')
@_api_login
def api_csrf():
    from flask_wtf.csrf import generate_csrf
    return jsonify({'ok': True, 'token': generate_csrf()})


@bp.route('/quotes/api/transcribe', methods=['POST'])
@_api_login
def api_transcribe():
    f = request.files.get('audio')
    if not f:
        return jsonify({'ok': False, 'error': 'no audio'}), 400
    audio = f.read(MAX_AUDIO_BYTES + 1)
    if not audio or len(audio) > MAX_AUDIO_BYTES:
        return jsonify({'ok': False, 'error': 'Recording is empty or too long'}), 400
    try:
        out = transcribe(audio, f.filename or 'speech.webm', f.mimetype or 'audio/webm')
    except RuntimeError as e:
        return jsonify({'ok': False, 'error': str(e)}), 502
    return jsonify({'ok': True, **out})


@bp.route('/quotes/api/understand', methods=['POST'])
@_api_login
def api_understand():
    data = request.get_json(silent=True) or {}
    return jsonify({'ok': True, **understand(data.get('text') or '')})


@bp.route('/quotes/api/clients/search')
@_api_login
def api_client_search():
    name, address = _clean(request.args.get('name'), 120), _clean(request.args.get('address'), 160)
    q = _clean(request.args.get('q'), 160)
    if q and not (name or address):
        name, address = (q, '') if not re.search(r'\d', q) else ('', q)
        if re.search(r'\d', q) and re.search(r'[A-Za-z]{3,}\s*,', q):
            n, a = q.split(',', 1)
            name, address = n.strip(), a.strip()
    if not jobber_connected():
        return jsonify({'ok': False, 'error': 'Jobber is not connected to the Office App. Ask the office.'}), 503
    try:
        return jsonify({'ok': True, 'results': search_clients(name, address), 'name': name, 'address': address})
    except JobberError as e:
        return jsonify({'ok': False, 'error': str(e)}), 502


@bp.route('/quotes/api/photos', methods=['POST'])
@_api_login
def api_photo_upload():
    f = request.files.get('photo')
    if not f:
        return jsonify({'ok': False, 'error': 'no photo'}), 400
    raw = f.read(MAX_PHOTO_BYTES + 1)
    if not raw or len(raw) > MAX_PHOTO_BYTES:
        return jsonify({'ok': False, 'error': 'Photo is empty or too big'}), 400
    try:
        from PIL import Image, ImageOps
        img = Image.open(io.BytesIO(raw))
        img = ImageOps.exif_transpose(img).convert('RGB')   # also drops EXIF (location) on re-save
        img.thumbnail((2000, 2000))
        buf = io.BytesIO()
        img.save(buf, 'JPEG', quality=85)
        raw = buf.getvalue()
    except Exception:  # noqa: BLE001
        return jsonify({'ok': False, 'error': 'Not a photo'}), 400
    pid = uuid.uuid4().hex
    name = f'{pid}.jpg'
    with open(os.path.join(_photo_dir(), name), 'wb') as fh:
        fh.write(raw)
    conn = _conn()
    try:
        conn.execute('INSERT INTO quote_photos (id, username, file_name, content_type, size, created_at) VALUES (?,?,?,?,?,?)',
                     (pid, session['username'], name, 'image/jpeg', len(raw), _now_text()))
        conn.commit()
    finally:
        conn.close()
    return jsonify({'ok': True, 'id': pid})


@bp.route('/quotes/api/photos/<photo_id>')
@_api_login
def api_photo_view(photo_id):
    conn = _conn()
    try:
        row = conn.execute('SELECT * FROM quote_photos WHERE id=?', (photo_id,)).fetchone()
    finally:
        conn.close()
    if not row or (not is_staff() and (row['username'] or '').lower() != session['username'].lower()):
        abort(404)
    return send_file(os.path.join(_photo_dir(), row['file_name']), mimetype='image/jpeg', max_age=86400)


def _tech_name_phone(conn):
    ts = tech_settings(session['username'], conn)
    return session.get('full_name') or session['username'], ts.get('phone') or ''


@bp.route('/quotes/api/requests', methods=['POST'])
@_api_login
def api_create_request():
    """A new request. With a client it goes to Quote Processor now; without one (recorded offline) it waits
    for the tech to pick the client. Idempotent on client_ref (the phone's id for it)."""
    d = request.get_json(silent=True) or {}
    transcript = _clean(d.get('transcript'), 8000)
    if not transcript:
        return jsonify({'ok': False, 'error': 'Say or type what the quote is for'}), 400
    photo_ids = [p for p in (d.get('photo_ids') or []) if isinstance(p, str) and re.fullmatch(r'[a-f0-9]{32}', p)][:MAX_PHOTOS]
    conn = _conn()
    try:
        existing = _claim_ref(conn, _clean(d.get('client_ref'), 80), 'request')
        if existing:
            conn.commit()
            return jsonify({'ok': True, 'id': existing, 'existing': True})
        rid = 'qr_' + secrets.token_hex(8)
        name, phone = _tech_name_phone(conn)
        now = _now_text()
        client_id = _clean(d.get('client_id'), 200)
        submit = bool(client_id) and d.get('submit', True) is not False
        conn.execute('INSERT INTO quote_requests (id, client_ref, tech_username, tech_name, tech_phone, language, '
                     'ui_language, transcript, transcript_en, client_id, client_name, property_id, property_address, '
                     'photo_ids, status, stage_started_at, created_at, updated_at) VALUES '
                     '(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                     (rid, _clean(d.get('client_ref'), 80) or None, session['username'], name, phone,
                      _clean(d.get('language'), 10), _clean(d.get('ui_language'), 5) or session.get('user_lang', 'en'),
                      transcript, _clean(d.get('transcript_en'), 8000), client_id or None,
                      _clean(d.get('client_name'), 200), _clean(d.get('property_id'), 200) or None,
                      _clean(d.get('property_address'), 300), json.dumps(photo_ids),
                      'sending' if submit else 'needs_client', now if submit else None, now, now))
        conn.execute(f"UPDATE quote_photos SET request_id=? WHERE id IN ({','.join('?' * len(photo_ids)) or 'NULL'})",
                     [rid] + photo_ids)
        _set_ref(conn, _clean(d.get('client_ref'), 80), rid)
        audit(conn, rid, session['username'], 'requested' if submit else 'recorded (client to pick)',
              f"{d.get('client_name') or ''} {d.get('property_address') or ''}".strip()
              + (f' · {len(photo_ids)} photo(s)' if photo_ids else '') + (' · from offline queue' if d.get('offline') else ''))
        conn.commit()
    finally:
        conn.close()
    _log('QUOTE_REQUEST', rid, d.get('client_name') or '')
    if submit:
        _spawn(_prepare_and_send, rid)
    return jsonify({'ok': True, 'id': rid})


@bp.route('/quotes/api/requests/<rid>/submit', methods=['POST'])
@_api_login
def api_submit(rid):
    """Finish a request that was waiting for its client (or resend one that failed)."""
    d = request.get_json(silent=True) or {}
    conn = _conn()
    try:
        req = _load_request(conn, rid)
        if not req:
            return jsonify({'ok': False, 'error': 'not found'}), 404
        if req['status'] not in ('needs_client', 'failed'):
            return jsonify({'ok': True, 'id': rid, 'status': req['status']})
        client_id = _clean(d.get('client_id'), 200) or req['client_id']
        if not client_id:
            return jsonify({'ok': False, 'error': 'Pick the client first'}), 400
        transcript = _clean(d.get('transcript'), 8000) or req['transcript']
        changed_text = transcript != req['transcript']
        now = _now_text()
        conn.execute('UPDATE quote_requests SET client_id=?, client_name=?, property_id=?, property_address=?, '
                     'transcript=?, transcript_en=?, status=\'sending\', status_note=NULL, stage_started_at=?, '
                     'delayed_at=NULL, updated_at=? WHERE id=?',
                     (client_id, _clean(d.get('client_name'), 200) or req['client_name'],
                      _clean(d.get('property_id'), 200) or req['property_id'],
                      _clean(d.get('property_address'), 300) or req['property_address'], transcript,
                      _clean(d.get('transcript_en'), 8000) or ('' if changed_text else req['transcript_en']), now, now, rid))
        audit(conn, rid, session['username'], 'resent' if req['status'] == 'failed' else 'requested',
              f"{d.get('client_name') or req['client_name'] or ''}" + (' · transcript edited' if changed_text else ''))
        conn.commit()
    finally:
        conn.close()
    _spawn(_prepare_and_send, rid)
    return jsonify({'ok': True, 'id': rid})


def _public_request(r, with_detail=False):
    snap = _j(r['snapshot'])
    d = {'id': r['id'], 'status': r['status'], 'client_name': r['client_name'] or '',
         'property_address': r['property_address'] or '', 'quote_number': r['jobber_quote_number'] or '',
         'total': (snap or {}).get('total'), 'created_at': r['created_at'], 'updated_at': r['updated_at'],
         'delayed': bool(r['delayed_at']) and r['status'] in ACTIVE, 'pending_action': r['pending_action'],
         'tech_name': r['tech_name'] or r['tech_username'],
         'follow_up_on': r['follow_up_on'] or '',
         'follow_up_due': bool(r['follow_up_on'] and r['status'] == 'waiting'
                               and r['follow_up_on'] <= _now().date().isoformat()),
         'needs_pricing': (snap or {}).get('needs_pricing', 0)}
    if with_detail:
        conn = _conn()
        try:
            changes = [dict(c) for c in conn.execute(
                'SELECT revision, text, text_en, requested_by, created_at, completed_at FROM quote_changes '
                'WHERE request_id=? ORDER BY id', (r['id'],))]
        finally:
            conn.close()
        d.update(transcript=r['transcript'] or '', transcript_en=r['transcript_en'] or '', language=r['language'] or '',
                 client_id=r['client_id'] or '', property_id=r['property_id'] or '',
                 photo_ids=_j(r['photo_ids'], []), status_note=r['status_note'] or '', qp_notes=r['qp_notes'] or '',
                 snapshot=snap, jobber_quote_url=r['jobber_quote_url'] or '', job_number=r['job_number'] or '',
                 visit_date=r['visit_date'] or '', revision=r['revision'], changes=changes,
                 stage_started_at=r['stage_started_at'] or '', delay_minutes=DELAY_MINUTES)
    return d


@bp.route('/quotes/api/requests')
@_api_login
def api_list():
    conn = _conn()
    try:
        if is_staff() and request.args.get('scope') == 'all':
            rows = conn.execute('SELECT * FROM quote_requests ORDER BY updated_at DESC LIMIT 200').fetchall()
        else:
            rows = conn.execute('SELECT * FROM quote_requests WHERE lower(tech_username)=lower(?) '
                                'ORDER BY updated_at DESC LIMIT 60', (session['username'],)).fetchall()
    finally:
        conn.close()
    return jsonify({'ok': True, 'requests': [_public_request(r) for r in rows], 'perms': permissions()})


@bp.route('/quotes/api/requests/<rid>')
@_api_login
def api_detail(rid):
    conn = _conn()
    try:
        req = _load_request(conn, rid)
    finally:
        conn.close()
    if not req:
        return jsonify({'ok': False, 'error': 'not found'}), 404
    if req['status'] in REVIEWABLE and req['jobber_quote_id'] and request.args.get('refresh') == '1' \
            and jobber_connected():
        refresh_snapshot(rid)
        conn = _conn()
        try:
            req = conn.execute('SELECT * FROM quote_requests WHERE id=?', (rid,)).fetchone()
        finally:
            conn.close()
    return jsonify({'ok': True, 'request': _public_request(req, True), 'perms': permissions()})


@bp.route('/quotes/api/requests/<rid>/translate')
@_api_login
def api_translate(rid):
    lang = request.args.get('lang', 'es')
    conn = _conn()
    try:
        req = _load_request(conn, rid)
    finally:
        conn.close()
    if not req:
        return jsonify({'ok': False, 'error': 'not found'}), 404
    snap = _j(req['snapshot'], {}) or {}
    texts = [snap.get('title') or ''] + [x for l in snap.get('lines') or [] for x in (l['name'], l['description'])]
    out = translate_texts(texts, lang)
    lines = [{'name': out[1 + 2 * i], 'description': out[2 + 2 * i]} for i in range(len(snap.get('lines') or []))]
    return jsonify({'ok': True, 'lang': lang, 'title': out[0] if out else '', 'lines': lines,
                    'translated': bool(_cfg.get('anthropic_client'))})


@bp.route('/quotes/api/requests/<rid>/changes', methods=['POST'])
@_api_login
def api_change(rid):
    d = request.get_json(silent=True) or {}
    text = _clean(d.get('text'), 4000)
    if not text:
        return jsonify({'ok': False, 'error': 'Say or type the change'}), 400
    conn = _conn()
    try:
        req = _load_request(conn, rid)
        if not req:
            return jsonify({'ok': False, 'error': 'not found'}), 404
        if _claim_ref(conn, _clean(d.get('client_ref'), 80), 'change') is not None:
            conn.commit()
            return jsonify({'ok': True, 'existing': True})
        if req['status'] in ('approved',):
            return jsonify({'ok': False, 'error': 'This quote is already approved. Ask the office to change it.'}), 409
        if req['status'] in ACTIVE:
            return jsonify({'ok': False, 'error': 'Quote Processor is still working on this quote. Wait a moment.'}), 409
        if not req['jobber_quote_id']:
            return jsonify({'ok': False, 'error': 'There is no draft in Jobber yet'}), 409
        rev = req['revision'] + 1
        now = _now_text()
        cur = conn.execute('INSERT INTO quote_changes (request_id, revision, text, text_en, language, requested_by, created_at) '
                           'VALUES (?,?,?,?,?,?,?)', (rid, rev, text, _clean(d.get('text_en'), 4000),
                                                      _clean(d.get('language'), 10), session['username'], now))
        _set_ref(conn, _clean(d.get('client_ref'), 80), rid)
        _status(conn, rid, 'revising', session['username'], 'asked for a change', text, revision=rev,
                prev_status=req['status'], stage_started_at=now, delayed_at=None, status_note=None)
        conn.commit()
        change_id = cur.lastrowid
    finally:
        conn.close()
    _log('QUOTE_CHANGE', rid, text[:120])
    _spawn(_prepare_and_send, rid, 'quote.change_request', change_id=change_id)
    return jsonify({'ok': True})


@bp.route('/quotes/api/requests/<rid>/actions', methods=['POST'])
@_api_login
def api_action(rid):
    d = request.get_json(silent=True) or {}
    action = d.get('action')
    if action not in ACTIONS:
        return jsonify({'ok': False, 'error': 'unknown action'}), 400
    perms = permissions()
    if action == 'send_to_client' and not perms['can_send']:
        return jsonify({'ok': False, 'error': 'The office has not turned on "Send to client" for you yet.'}), 403
    if action == 'approve' and not perms['can_approve']:
        return jsonify({'ok': False, 'error': 'The office has not turned on "Client approved" for you yet.'}), 403
    params = {}
    if action == 'approve':
        sched = d.get('schedule') or {}
        mode = sched.get('mode') if sched.get('mode') in ('date', 'office') else 'office'
        date = _clean(sched.get('date'), 10)
        if mode == 'date' and not re.fullmatch(r'\d{4}-\d{2}-\d{2}', date):
            return jsonify({'ok': False, 'error': 'Pick a visit date'}), 400
        params = {'schedule': mode, 'visit_date': date if mode == 'date' else '', 'note': _clean(sched.get('note'), 300)}
    elif action == 'waiting':
        fu = _clean(d.get('follow_up_on'), 10)
        if fu and not re.fullmatch(r'\d{4}-\d{2}-\d{2}', fu):
            return jsonify({'ok': False, 'error': 'Bad reminder date'}), 400
        params = {'follow_up_on': fu}
    elif action == 'send_to_client':
        params = {'channels': [c for c in (d.get('channels') or ['email', 'sms']) if c in ('email', 'sms')]}
    actor = session['username']
    conn = _conn()
    try:
        req = _load_request(conn, rid)
        if not req:
            return jsonify({'ok': False, 'error': 'not found'}), 404
        if _claim_ref(conn, _clean(d.get('client_ref'), 80), 'action:' + action) is not None:
            conn.commit()
            return jsonify({'ok': True, 'existing': True})
        if req['status'] in ACTIVE:
            return jsonify({'ok': False, 'error': 'Still working on this quote. Wait a moment.'}), 409
        if not req['jobber_quote_id']:
            return jsonify({'ok': False, 'error': 'There is no draft in Jobber yet'}), 409
        if req['status'] == 'approved' and action != 'save_draft':
            return jsonify({'ok': False, 'error': 'Already approved'}), 409
        snap = _j(req['snapshot'], {}) or {}
        if action in ('send_to_client', 'approve') and snap.get('needs_pricing'):
            return jsonify({'ok': False, 'error': 'needs_pricing', 'message': 'Some items still need pricing. '
                            'Save the draft for the office to price them first.'}), 409
        if action == 'send_to_client' and snap and not (snap.get('has_email') or snap.get('has_phone')) \
                and snap.get('source') == 'jobber':
            return jsonify({'ok': False, 'error': 'This client has no email or phone in Jobber. Ask the office.'}), 409
        if action in ('waiting', 'save_draft'):
            fields = {'pending_action': None, 'status_note': None}
            if action == 'waiting':
                fields.update(follow_up_on=params['follow_up_on'] or None, follow_up_notified_at=None)
            _status(conn, rid, FINAL_STATUS[action], actor, action.replace('_', ' '),
                    f"reminder {params['follow_up_on']}" if params.get('follow_up_on') else '', **fields)
            conn.commit()
            note = (f"{session.get('full_name') or actor}: client is thinking it over (waiting on client)"
                    + (f"; follow up {params['follow_up_on']}" if params.get('follow_up_on') else '')
                    if action == 'waiting' else f"{session.get('full_name') or actor} saved this draft for office review")
            if jobber_connected():
                _spawn(_jobber_note, req['jobber_quote_id'], note)
            if action == 'save_draft':
                _spawn(_notify_office, f"Quotes: draft to review - {req['client_name']} #{req['jobber_quote_number']}",
                       f"<p>{_esc(session.get('full_name') or actor)} saved quote #{_esc(req['jobber_quote_number'])} "
                       f"for <b>{_esc(req['client_name'])}</b> ({_esc(req['property_address'])}) as a draft for the "
                       f"office to review.</p>" + (f"<p><a href=\"{_esc(req['jobber_quote_url'])}\">Open in Jobber</a></p>"
                                                    if req['jobber_quote_url'] else ''))
            return jsonify({'ok': True, 'status': FINAL_STATUS[action]})
        if action == 'approve' and params['schedule'] == 'office':
            _queue_schedule(conn, req, params, actor)
        _status(conn, rid, 'acting', actor, f'{action.replace("_", " ")} requested', json.dumps(params),
                pending_action=action, prev_status=req['status'], stage_started_at=_now_text(), delayed_at=None,
                status_note=None)
        conn.commit()
    finally:
        conn.close()
    _log('QUOTE_' + action.upper(), rid, '')
    if action == 'approve' and params['schedule'] == 'office':
        _spawn(_notify_office, f"Quotes: approved, needs scheduling - {req['client_name']}",
               f"<p>{_esc(session.get('full_name') or actor)} says <b>{_esc(req['client_name'])}</b> approved quote "
               f"#{_esc(req['jobber_quote_number'])}. It's in the office scheduling queue (Quotes &gt; Settings).</p>")
    _spawn(run_action, rid, action, params, actor)
    return jsonify({'ok': True, 'status': 'acting'})


def _log(action, target, details):
    fn = _cfg.get('log_activity')
    if fn:
        try:
            fn(session.get('username'), action, 'quote', target, details)
        except Exception:  # noqa: BLE001
            pass


# ── callback endpoint (Quote Processor -> Office App) ────────────────────────

def _bearer_ok(headers):
    """An AI bot that cannot compute an HMAC may send the shared secret itself: Authorization: Bearer <secret>."""
    auth = headers.get('Authorization') or ''
    if not QUOTE_PROCESSOR_WEBHOOK_SECRET or not auth.lower().startswith('bearer '):
        return False
    return hmac.compare_digest(auth[7:].strip().encode(), QUOTE_PROCESSOR_WEBHOOK_SECRET.encode())


@bp.route('/quotes/api/callback', methods=['POST'])
def api_callback():
    body = request.get_data(cache=False) or b''
    if not QUOTE_PROCESSOR_WEBHOOK_SECRET:
        return jsonify({'ok': False, 'error': 'callback not configured'}), 503
    sig = request.headers.get('X-Quotes-Signature') or request.headers.get('X-Signature') or ''
    ts = request.headers.get('X-Quotes-Timestamp') or request.headers.get('X-Timestamp')
    if not (verify_signature(QUOTE_PROCESSOR_WEBHOOK_SECRET, body, sig, ts) or _bearer_ok(request.headers)):
        return jsonify({'ok': False, 'error': 'bad signature'}), 401
    try:
        data = json.loads(body or b'{}')
    except ValueError:
        return jsonify({'ok': False, 'error': 'invalid JSON'}), 400
    if not isinstance(data, dict):
        return jsonify({'ok': False, 'error': 'invalid JSON'}), 400
    code, out = handle_callback(data)
    return jsonify(out), code


# ── settings API (office) ────────────────────────────────────────────────────

@bp.route('/quotes/api/admin/state')
@_api_settings
def api_admin_state():
    conn = _conn()
    try:
        try:
            users = [dict(u) for u in conn.execute(
                "SELECT username, full_name, email, tech_type FROM users WHERE role='technician' ORDER BY full_name")]
        except sqlite3.Error:
            users = []
        settings = {r['username'].lower(): dict(r) for r in conn.execute('SELECT * FROM quote_tech_settings')}
        techs = []
        for u in users:
            s = settings.get(u['username'].lower(), {})
            techs.append({'username': u['username'], 'full_name': u['full_name'] or u['username'],
                          'tech_type': u.get('tech_type') or '', 'can_send': bool(s.get('can_send')),
                          'can_approve': bool(s.get('can_approve')), 'phone': s.get('phone') or '',
                          'updated_by': s.get('updated_by') or '', 'updated_at': s.get('updated_at') or ''})
        reqs = [_public_request(r) for r in conn.execute('SELECT * FROM quote_requests ORDER BY updated_at DESC LIMIT 100')]
        queue = [dict(q) for q in conn.execute('SELECT * FROM quote_schedule_queue WHERE done_at IS NULL ORDER BY id')]
        stuck = [dict(o) for o in conn.execute(
            'SELECT id, request_id, kind, attempts, last_status, last_error, gave_up_at, created_at FROM quote_outbox '
            'WHERE delivered_at IS NULL ORDER BY id DESC LIMIT 30')]
    finally:
        conn.close()
    return jsonify({'ok': True, 'techs': techs, 'requests': reqs, 'queue': queue, 'outbox': stuck,
                    'settings': {'office_email': office_email()},
                    'integration': {'webhook_url': bool(QUOTE_PROCESSOR_WEBHOOK_URL),
                                    'webhook_secret': bool(QUOTE_PROCESSOR_WEBHOOK_SECRET), 'webhook_key': bool(QUOTE_PROCESSOR_WEBHOOK_KEY),
                                    'callback_url': callback_url(), 'callback_url_set': bool(CALLBACK_URL),
                                    'jobber': jobber_connected(), 'voice': stt_configured(),
                                    'voice_model': STT_MODEL if stt_configured() else '',
                                    'translation': bool(_cfg.get('anthropic_client')),
                                    'actions_via': ACTIONS_VIA, 'delay_minutes': DELAY_MINUTES}})


@bp.route('/quotes/api/admin/tech', methods=['POST'])
@_api_settings
def api_admin_tech():
    d = request.get_json(silent=True) or {}
    username = _clean(d.get('username'), 80)
    if not username:
        return jsonify({'ok': False, 'error': 'username required'}), 400
    conn = _conn()
    try:
        old = tech_settings(username, conn)
        new = {'can_send': int(bool(d.get('can_send', old['can_send']))),
               'can_approve': int(bool(d.get('can_approve', old['can_approve']))),
               'phone': _clean(d.get('phone', old.get('phone') or ''), 40)}
        conn.execute('INSERT INTO quote_tech_settings (username, can_send, can_approve, phone, updated_by, updated_at) '
                     'VALUES (?,?,?,?,?,?) ON CONFLICT(username) DO UPDATE SET can_send=excluded.can_send, '
                     'can_approve=excluded.can_approve, phone=excluded.phone, updated_by=excluded.updated_by, '
                     'updated_at=excluded.updated_at',
                     (old['username'] if old.get('updated_at') else username, new['can_send'], new['can_approve'],
                      new['phone'], session['username'], _now_text()))
        changes = [f"{k} {'on' if new[k] else 'off'}" for k in ('can_send', 'can_approve') if int(bool(old[k])) != new[k]]
        if (old.get('phone') or '') != new['phone']:
            changes.append('phone changed')
        if changes:
            audit(conn, None, session['username'], 'tech settings', f"{username}: {', '.join(changes)}", 'settings')
        conn.commit()
    finally:
        conn.close()
    return jsonify({'ok': True})


@bp.route('/quotes/api/admin/settings', methods=['POST'])
@_api_settings
def api_admin_settings():
    d = request.get_json(silent=True) or {}
    email = _clean(d.get('office_email'), 200)
    if email and not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email):
        return jsonify({'ok': False, 'error': 'That is not an email address'}), 400
    set_setting('office_email', email)
    conn = _conn()
    try:
        audit(conn, None, session['username'], 'settings', f'office email {email or "(default)"}', 'settings')
        conn.commit()
    finally:
        conn.close()
    return jsonify({'ok': True})


@bp.route('/quotes/api/admin/ping', methods=['POST'])
@_api_settings
def api_admin_ping():
    if not qp_configured():
        return jsonify({'ok': False, 'error': 'Set QUOTE_PROCESSOR_WEBHOOK_URL and QUOTE_PROCESSOR_WEBHOOK_SECRET'}), 400
    body = json.dumps({'type': 'ping', 'delivery_id': 'dlv_' + uuid.uuid4().hex, 'callback_url': callback_url(),
                       'timestamp': _now_text()}).encode()
    try:
        r = _post_webhook(body, 'ping', '')
        return jsonify({'ok': 200 <= r.status_code < 300, 'status': r.status_code, 'body': r.text[:300]})
    except http_requests.RequestException as e:
        return jsonify({'ok': False, 'error': str(e)[:300]})


@bp.route('/quotes/api/admin/queue/<int:qid>/done', methods=['POST'])
@_api_settings
def api_admin_queue_done(qid):
    conn = _conn()
    try:
        row = conn.execute('SELECT * FROM quote_schedule_queue WHERE id=?', (qid,)).fetchone()
        if not row:
            return jsonify({'ok': False, 'error': 'not found'}), 404
        conn.execute('UPDATE quote_schedule_queue SET done_at=?, done_by=? WHERE id=?', (_now_text(), session['username'], qid))
        audit(conn, row['request_id'], session['username'], 'scheduled by office', row['preferred_date'] or '')
        conn.commit()
    finally:
        conn.close()
    return jsonify({'ok': True})


@bp.route('/quotes/api/admin/outbox/<int:oid>/retry', methods=['POST'])
@_api_settings
def api_admin_retry(oid):
    conn = _conn()
    try:
        row = conn.execute('SELECT * FROM quote_outbox WHERE id=?', (oid,)).fetchone()
        if not row:
            return jsonify({'ok': False, 'error': 'not found'}), 404
        conn.execute('UPDATE quote_outbox SET gave_up_at=NULL, attempts=0, next_attempt_at=?, claimed_until=0 WHERE id=?',
                     (time.time(), oid))
        if row['request_id']:
            audit(conn, row['request_id'], session['username'], 'webhook retried by office', row['kind'])
        conn.commit()
    finally:
        conn.close()
    _spawn(deliver_due)
    return jsonify({'ok': True})


@bp.route('/quotes/api/requests/<rid>/audit')
@_api_login
def api_audit(rid):
    conn = _conn()
    try:
        req = _load_request(conn, rid)
        if not req:
            return jsonify({'ok': False, 'error': 'not found'}), 404
        rows = [dict(a) for a in conn.execute('SELECT at, actor, action, detail, source FROM quote_audit '
                                              'WHERE request_id=? ORDER BY id', (rid,))]
    finally:
        conn.close()
    return jsonify({'ok': True, 'audit': rows})


# ── wiring ───────────────────────────────────────────────────────────────────

def init_quotes(app, csrf, db_path, *, data_dir, secret_key, website_url='', jobber_token=None, jobber_connected=None,
                jobber_version='', anthropic_client=None, notify=None, log_activity=None, scheduler_cls=None):
    """jobber_token(force_refresh) and jobber_connected() are the Office App's existing Jobber connection
    (the one made in Pumps); notify(to, subject, html) -> (ok, error) sends email."""
    _cfg.update(db_path=db_path, data_dir=data_dir, secret_key=secret_key, website_url=website_url,
                jobber_token=jobber_token, jobber_connected=jobber_connected, jobber_version=jobber_version,
                anthropic_client=anthropic_client, notify=notify, log_activity=log_activity)
    init_db()
    app.register_blueprint(bp)
    if csrf is not None:
        csrf.exempt(api_callback)   # signed with the shared secret instead
    if not qp_configured():
        print('⚠ Quotes: QUOTE_PROCESSOR_WEBHOOK_URL / QUOTE_PROCESSOR_WEBHOOK_SECRET not set - requests wait in the queue')
    if os.environ.get('QUOTES_AUTO_RUN', 'true').lower() in ('0', 'false', 'no', 'off'):
        return
    if scheduler_cls:
        try:
            sched = scheduler_cls()
            sched.add_job(run_cycle, 'interval', seconds=20, id='quotes_cycle', max_instances=1, coalesce=True)
            sched.start()
            print('✓ Quotes: webhook retries, delay alerts and Jobber checks every 20 seconds')
            return
        except Exception as e:  # noqa: BLE001
            print(f'⚠ Quotes scheduler: {e}')

    def loop():
        while True:
            time.sleep(20)
            run_cycle()
    threading.Thread(target=loop, daemon=True, name='quotes-cycle').start()
