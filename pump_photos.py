"""Field stills, the tech/Pump Manager thread, and pump-site pins.

Photos are JPEG stills on the Pumps volume (DATA_DIR/pump_photos). Nothing in
this module deletes a photo, a site pin, or a thread message. Only the TOP_PHOTOS
best stills of a job are shown (curate); the rest are hidden, never deleted, and
stay in the job's "Hidden photos" fold. A confirmed GPS
point updates that pump's one row; it is not a location trail.

Jobber's property address can include coordinates (address.coordinates). When
those are missing, addresses are geocoded with the US Census Bureau geocoder
(no key) and cached. No paid geocoder and no vision model is called.
"""

from __future__ import annotations

import base64
import io
import json
import math
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo('America/New_York')
MAX_EDGE = 1920
JPEG_QUALITY = 82
THUMB_EDGE = 360
FINGER_PX = 16
DEFAULT_DUP_THRESHOLD = 18.0
DEFAULT_RECENT = 8
TOP_PHOTOS = 5          # a job shows its 5 most useful stills; the rest are hidden (kept, never deleted)
BLACK_BRIGHTNESS = 22.0  # mean brightness (0-255) below this: a covered lens or a pocket, never shown on its own
REVIEW_CAP = 24
MAX_IMAGE_PIXELS = 40_000_000
MAX_RAW_BYTES = 12 * 1024 * 1024
TECH_RADIUS_M = 200
ADDRESS_RADIUS_M = 400
ALTERNATIVE_RADIUS_M = 800
SOURCES = ('interval', 'tap', 'upload')
REQUEST_TYPES = ('ask', 'visit_done', 'followup', 'brief')
# A pre-arrival briefing: asked for when a tech picks a job, so Pump Manager can look the job over before anyone is
# waiting on it. One per job per BRIEF_FRESH_HOURS; a second tech (or a reload) gets the same one.
BRIEF_FRESH_HOURS = 12
BRIEF_RESEND_MINUTES = 20
BRIEF_LABEL = 'Asked Pump Manager for a pre-arrival briefing'
BRIEF_QUESTION = (
    'Pre-arrival briefing: a tech has picked this job and is on the way. First read the lessons from past visits '
    'that match this job (GET /pumps/api/agent/lessons?case_id=<job_id>): when one fits, lead with what it says to '
    'check first. Then, before they get there, look over the job: '
    "the pumps and controls on site, their manuals, the client's Jobber history and how we handle this client, notes "
    'from past visits and past problems, and the latest SCADA readings if this site has a station. Reply with '
    'reply_to_tech using this request_id, in under 150 words, read aloud to the tech: what equipment is there, what '
    'went wrong before, what SCADA shows now, the likely causes to check first, and any parts or tools to bring. '
    'Say plainly when something is unknown.')
DIRECT_ACTIONS = (
    'upload_photo', 'set_photo_flags', 'reply_to_tech', 'request_review',
    'tick_steps', 'confirm_pump_location', 'request_argos_action',
)
_STEP = re.compile(r'^\s*(\d+)[.)]\s+(\S.*)$')
_VIDEO_BRANDS = (b'isom', b'iso2', b'mp41', b'mp42', b'avc1', b'dash', b'M4V ', b'qt  ')


def now_text():
    return datetime.now(TZ).replace(microsecond=0).strftime('%Y-%m-%d %H:%M:%S')


def review_recent_n():
    raw = os.environ.get('PHOTO_REVIEW_RECENT', '').strip()
    try:
        n = int(raw) if raw else DEFAULT_RECENT
    except ValueError:
        n = DEFAULT_RECENT
    return max(1, min(n, REVIEW_CAP))


def dup_threshold():
    raw = os.environ.get('PHOTO_DUP_THRESHOLD', '').strip()
    try:
        value = float(raw) if raw else DEFAULT_DUP_THRESHOLD
    except ValueError:
        value = DEFAULT_DUP_THRESHOLD
    return max(0.0, min(value, 80.0))


def geocode_region():
    return (os.environ.get('PUMP_GEOCODE_REGION', 'FL') or 'FL').strip()


def geocode_enabled():
    return os.environ.get('PUMP_GEOCODE', '1').strip().lower() not in ('0', 'false', 'no', 'off')


def ensure_tables(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS pump_photos (
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      case_id INTEGER NOT NULL,
                      created_at TEXT NOT NULL,
                      device_name TEXT DEFAULT '',
                      caption TEXT DEFAULT '',
                      source TEXT DEFAULT 'tap',
                      width INTEGER DEFAULT 0,
                      height INTEGER DEFAULT 0,
                      byte_size INTEGER DEFAULT 0,
                      sha TEXT DEFAULT '',
                      rel_path TEXT DEFAULT '',
                      thumb_path TEXT DEFAULT '',
                      fingerprint TEXT DEFAULT '',
                      lat REAL,
                      lng REAL,
                      relevant INTEGER DEFAULT 0,
                      hidden INTEGER DEFAULT 0,
                      for_invoice INTEGER DEFAULT 0,
                      reviewed INTEGER DEFAULT 0,
                      reviewed_at TEXT DEFAULT '',
                      reviewer_note TEXT DEFAULT '')''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_pump_photos_case ON pump_photos(case_id, id)')
    # Dec 2026: only the best TOP_PHOTOS stills of a job are shown. quality is the still's sharpness (0-1, or -1 for a
    # black frame); auto_hidden marks what curate hid (it may show it again); kept marks a photo a person un-hid
    # (always shown); archived marks the stills hidden in the Dec 2026 clear-out (curate leaves them hidden).
    have = {r[1] for r in conn.execute('PRAGMA table_info(pump_photos)')}
    for column, kind in (('quality', 'REAL'), ('auto_hidden', 'INTEGER DEFAULT 0'), ('kept', 'INTEGER DEFAULT 0'),
                         ('archived', 'INTEGER DEFAULT 0')):
        if column not in have:
            conn.execute(f'ALTER TABLE pump_photos ADD COLUMN {column} {kind}')
    conn.execute('CREATE TABLE IF NOT EXISTS pump_photo_migrations (name TEXT PRIMARY KEY, done_at TEXT NOT NULL)')
    if not conn.execute("SELECT 1 FROM pump_photo_migrations WHERE name='hide_all_2026_12'").fetchone():
        # The office asked for a clean start (Dec 2026): every still saved so far is hidden, not deleted. A person can
        # still open the job's "Hidden photos" and un-hide one.
        conn.execute('UPDATE pump_photos SET hidden=1, archived=1')
        conn.execute("INSERT INTO pump_photo_migrations (name, done_at) VALUES ('hide_all_2026_12', ?)", (now_text(),))
    conn.execute('CREATE INDEX IF NOT EXISTS idx_pump_photos_reviewed ON pump_photos(reviewed, id)')
    conn.execute('''CREATE TABLE IF NOT EXISTS pump_tech_messages (
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      case_id INTEGER NOT NULL,
                      role TEXT NOT NULL,
                      text TEXT DEFAULT '',
                      request_type TEXT DEFAULT '',
                      photo_ids TEXT DEFAULT '[]',
                      steps_json TEXT DEFAULT '[]',
                      device_name TEXT DEFAULT '',
                      review_id INTEGER,
                      pending INTEGER DEFAULT 0,
                      created_at TEXT NOT NULL)''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_pump_tech_messages_case ON pump_tech_messages(case_id, id)')
    # Who wrote a manager reply: '' for Pump Manager, 'local_ollama' for the office's own fast model (Dec 2026).
    if 'source' not in {r[1] for r in conn.execute('PRAGMA table_info(pump_tech_messages)')}:
        conn.execute("ALTER TABLE pump_tech_messages ADD COLUMN source TEXT DEFAULT ''")
    conn.execute('''CREATE TABLE IF NOT EXISTS pump_photo_reviews (
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      case_id INTEGER NOT NULL,
                      request_type TEXT NOT NULL,
                      question TEXT DEFAULT '',
                      photo_ids TEXT DEFAULT '[]',
                      device_name TEXT DEFAULT '',
                      message_id INTEGER,
                      status TEXT DEFAULT 'pending',
                      reply_text TEXT DEFAULT '',
                      reply_message_id INTEGER,
                      created_at TEXT NOT NULL,
                      replied_at TEXT DEFAULT '')''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_pump_photo_reviews_status ON pump_photo_reviews(status, id)')
    conn.execute('''CREATE TABLE IF NOT EXISTS pump_sites (
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      client_name TEXT DEFAULT '',
                      address TEXT DEFAULT '',
                      address_key TEXT DEFAULT '',
                      pump_name TEXT DEFAULT '',
                      case_id INTEGER,
                      jobber_property_id TEXT DEFAULT '',
                      lat REAL,
                      lng REAL,
                      source TEXT DEFAULT '',
                      updated_at TEXT DEFAULT '')''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_pump_sites_case ON pump_sites(case_id)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_pump_sites_addr ON pump_sites(address_key)')
    conn.execute('''CREATE TABLE IF NOT EXISTS pump_geocode_cache (
                      address_key TEXT PRIMARY KEY,
                      address TEXT DEFAULT '',
                      lat REAL,
                      lng REAL,
                      source TEXT DEFAULT '',
                      updated_at TEXT DEFAULT '')''')


def _json_list(raw):
    try:
        data = json.loads(raw or '[]')
    except (TypeError, ValueError):
        return []
    return data if isinstance(data, list) else []


def _coord(value, lo, hi, label):
    if value is None or value == '':
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f'{label} must be a number')
    if number != number or number in (float('inf'), float('-inf')) or not (lo <= number <= hi):
        raise ValueError(f'{label} is out of range')
    return number


def _reject_video(data):
    if not data:
        raise ValueError('The photo was empty')
    if data[:4] == b'\x1a\x45\xdf\xa3':
        raise ValueError('Video is not stored. Send a still photo.')
    if data[:4] == b'RIFF' and data[8:12] == b'AVI ':
        raise ValueError('Video is not stored. Send a still photo.')
    if len(data) >= 12 and data[4:8] == b'ftyp' and data[8:12] in _VIDEO_BRANDS:
        raise ValueError('Video is not stored. Send a still photo.')


def fingerprint_bytes(image):
    from PIL import Image
    small = image.convert('L').resize((FINGER_PX, FINGER_PX), Image.Resampling.BOX)
    return small.tobytes()


def mean_abs_diff(a, b):
    if not a or not b or len(a) != len(b):
        return 999.0
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def is_near_duplicate(a, b, threshold=None):
    return mean_abs_diff(a, b) < (dup_threshold() if threshold is None else threshold)


def still_quality(thumb):
    """Sharpness of a still from its thumbnail, 0 (flat or blurred) to 1 (crisp), or -1 for a black frame."""
    try:
        from PIL import Image, ImageFilter, ImageStat
        image = Image.open(io.BytesIO(thumb)).convert('L')
    except Exception:  # noqa: BLE001 - an unreadable thumb just isn't ranked up
        return 0.0
    if ImageStat.Stat(image).mean[0] < BLACK_BRIGHTNESS:
        return -1.0
    edges = ImageStat.Stat(image.filter(ImageFilter.FIND_EDGES)).mean[0]
    return round(min(edges / 25.0, 1.0), 3)


def compress_still(data):
    """JPEG still, thumbnail, width, height, fingerprint. Raises ValueError if it is not a still."""
    from PIL import Image, ImageOps, UnidentifiedImageError
    if not isinstance(data, (bytes, bytearray)):
        raise ValueError('The photo was empty')
    data = bytes(data)
    if len(data) > MAX_RAW_BYTES:
        raise ValueError('That photo is too large')
    _reject_video(data)
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValueError('That file is not a still photo. Video is not stored.') from exc
    if image.width * image.height > MAX_IMAGE_PIXELS:
        raise ValueError('That photo is too large')
    try:
        image = ImageOps.exif_transpose(image)
    except Exception:
        pass
    if getattr(image, 'is_animated', False):
        try:
            image.seek(0)
        except EOFError:
            pass
    if image.mode != 'RGB':
        image = image.convert('RGB')
    image.thumbnail((MAX_EDGE, MAX_EDGE), Image.Resampling.LANCZOS)
    finger = fingerprint_bytes(image)
    out = io.BytesIO()
    image.save(out, format='JPEG', quality=JPEG_QUALITY, optimize=True)
    thumb = image.copy()
    thumb.thumbnail((THUMB_EDGE, THUMB_EDGE), Image.Resampling.LANCZOS)
    thumb_buf = io.BytesIO()
    thumb.save(thumb_buf, format='JPEG', quality=70, optimize=True)
    return out.getvalue(), thumb_buf.getvalue(), image.width, image.height, finger


def _photos_root(data_dir):
    root = os.path.realpath(os.path.join(data_dir, 'pump_photos'))
    os.makedirs(root, exist_ok=True)
    return root


def safe_photo_path(data_dir, rel):
    root = _photos_root(data_dir)
    path = os.path.realpath(os.path.join(data_dir, rel or ''))
    if path != root and not path.startswith(root + os.sep):
        raise ValueError('Photo path is not in pump photo storage')
    return path


def photo_public(row, url):
    d = dict(row)
    join = '&' if '?' in url else '?'
    return {
        'id': d['id'],
        'case_id': d['case_id'],
        'created_at': d.get('created_at') or '',
        'device_name': d.get('device_name') or '',
        'caption': d.get('caption') or '',
        'source': d.get('source') or '',
        'width': d.get('width') or 0,
        'height': d.get('height') or 0,
        'bytes': d.get('byte_size') or 0,
        'lat': d.get('lat'),
        'lng': d.get('lng'),
        'relevant': bool(d.get('relevant')),
        'hidden': bool(d.get('hidden')),
        'for_invoice': bool(d.get('for_invoice')),
        'reviewed': bool(d.get('reviewed')),
        'reviewed_at': d.get('reviewed_at') or '',
        'note': d.get('reviewer_note') or '',
        'url': url,
        'thumb_url': url + join + 'thumb=1',
    }


def office_photo_url(photo_id):
    return f'/pumps/api/photos/{int(photo_id)}/file'


def agent_photo_url(photo_id):
    return f'/pumps/api/agent/photos/{int(photo_id)}'


def get_photo(conn, photo_id):
    if not str(photo_id).isdigit():
        return None
    return conn.execute('SELECT * FROM pump_photos WHERE id=?', (int(photo_id),)).fetchone()


def list_photos(conn, case_id=None, *, for_invoice=False, unreviewed=False, url_for=office_photo_url, limit=300,
                include_hidden=True):
    where, args = [], []
    if not include_hidden:
        where.append('hidden=0')
    if case_id is not None:
        where.append('case_id=?')
        args.append(int(case_id))
    if for_invoice:
        where.append('for_invoice=1')
    if unreviewed:
        where.append('reviewed=0')
    sql = 'SELECT * FROM pump_photos'
    if where:
        sql += ' WHERE ' + ' AND '.join(where)
    sql += ' ORDER BY id DESC LIMIT ?'
    args.append(int(limit))
    rows = list(conn.execute(sql, args))
    rows.reverse()
    return [photo_public(r, url_for(r['id'])) for r in rows]


def unreviewed_photos(conn, limit=100):
    rows = conn.execute(
        '''SELECT p.*, c.title AS job_title, c.client_name AS job_client
           FROM pump_photos p LEFT JOIN pump_cases c ON c.id=p.case_id
           WHERE p.reviewed=0 ORDER BY p.id DESC LIMIT ?''', (int(limit),)).fetchall()
    out = []
    for r in rows:
        item = photo_public(r, agent_photo_url(r['id']))
        item['job_title'] = r['job_title'] or ''
        item['client_name'] = r['job_client'] or ''
        out.append(item)
    return out


def read_photo_bytes(data_dir, row, thumb=False):
    rel = (row['thumb_path'] if thumb and row['thumb_path'] else row['rel_path']) or ''
    path = safe_photo_path(data_dir, rel)
    if not os.path.isfile(path):
        raise ValueError('Photo file is missing')
    with open(path, 'rb') as fh:
        return fh.read()


def _last_interval_finger(conn, case_id):
    row = conn.execute(
        "SELECT fingerprint FROM pump_photos WHERE case_id=? AND source='interval' AND fingerprint!='' "
        "ORDER BY id DESC LIMIT 1", (int(case_id),)).fetchone()
    if not row or not row['fingerprint']:
        return b''
    try:
        return base64.b64decode(row['fingerprint'])
    except (ValueError, TypeError):
        return b''


def save_photo(conn, data_dir, *, case_id, raw, device_name='', caption='', source='tap', lat=None, lng=None):
    """Store one still, or skip a near-duplicate interval frame. Does not commit. Never deletes."""
    case_id = int(case_id)
    case = conn.execute('SELECT id FROM pump_cases WHERE id=?', (case_id,)).fetchone()
    if not case:
        raise ValueError(f'No job {case_id}')
    source = (source or 'tap').strip().lower()
    if source not in SOURCES:
        raise ValueError('source is interval, tap, or upload')
    lat = _coord(lat, -90, 90, 'lat')
    lng = _coord(lng, -180, 180, 'lng')
    jpeg, thumb, width, height, finger = compress_still(raw)
    if source == 'interval':
        prev = _last_interval_finger(conn, case_id)
        if prev and is_near_duplicate(prev, finger):
            return {'skipped': True, 'reason': 'duplicate', 'case_id': case_id}
    caption = (caption or '').strip()[:500]
    device_name = (device_name or '').strip()[:80]
    created = now_text()
    import hashlib
    sha = hashlib.sha256(jpeg).hexdigest()
    cur = conn.execute(
        '''INSERT INTO pump_photos (case_id, created_at, device_name, caption, source, width, height, byte_size,
             sha, fingerprint, lat, lng, quality) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)''',
        (case_id, created, device_name, caption, source, width, height, len(jpeg), sha,
         base64.b64encode(finger).decode('ascii'), lat, lng, still_quality(thumb)))
    photo_id = cur.lastrowid
    folder = os.path.join(_photos_root(data_dir), str(case_id))
    os.makedirs(folder, exist_ok=True)
    rel = os.path.join('pump_photos', str(case_id), f'{photo_id}.jpg')
    thumb_rel = os.path.join('pump_photos', str(case_id), f'{photo_id}_thumb.jpg')
    with open(safe_photo_path(data_dir, rel), 'wb') as fh:
        fh.write(jpeg)
    with open(safe_photo_path(data_dir, thumb_rel), 'wb') as fh:
        fh.write(thumb)
    conn.execute('UPDATE pump_photos SET rel_path=?, thumb_path=? WHERE id=?', (rel.replace(os.sep, '/'),
                                                                                 thumb_rel.replace(os.sep, '/'), photo_id))
    curate(conn, case_id)
    row = get_photo(conn, photo_id)
    return {'skipped': False, 'photo': photo_public(row, agent_photo_url(photo_id))}


def _asked_with(conn, case_id):
    """Photo ids the tech sent with a question (the stills they meant), from the job's messages and reviews."""
    ids = set()
    for table in ('pump_tech_messages', 'pump_photo_reviews'):
        for row in conn.execute(f"SELECT photo_ids FROM {table} WHERE case_id=? AND photo_ids NOT IN ('', '[]')",
                                (int(case_id),)):
            ids.update(i for i in _json_list(row['photo_ids']) if isinstance(i, int))
    return ids


def curate(conn, case_id, keep=TOP_PHOTOS):
    """Show only a job's `keep` most useful stills and hide the rest (hidden, never deleted). Does not commit.

    Ranked by: a person un-hid it, Pump Manager or the office marked it relevant, the tech sent it with a question
    (or captioned it), tapped or uploaded rather than an automatic still, then sharpness, then newest. Black frames
    and near-duplicates of a photo already shown are left out. A photo a person hid stays hidden, and the Dec 2026
    clear-out's photos stay hidden unless a person un-hides one."""
    rows = [r for r in conn.execute('SELECT * FROM pump_photos WHERE case_id=? ORDER BY id DESC', (int(case_id),))
            if (r['kept'] or not r['archived']) and not (r['hidden'] and not r['auto_hidden'] and not r['kept'])]
    asked = _asked_with(conn, case_id)

    def rank(r):
        quality = r['quality'] if r['quality'] is not None else 0.0
        return ((1000 if r['kept'] else 0) + (500 if r['relevant'] else 0)
                + (50 if r['id'] in asked or (r['caption'] or '').strip() else 0)
                + (30 if (r['source'] or '') in ('tap', 'upload') else 0)
                + (-1000 if quality < 0 else 20 * quality), r['id'])
    chosen, fingers = set(), []
    for r in sorted(rows, key=rank, reverse=True):
        must = bool(r['kept'] or r['relevant'])
        if not must and (len(chosen) >= keep or (r['quality'] is not None and r['quality'] < 0)):
            continue
        try:
            finger = base64.b64decode(r['fingerprint'] or '')
        except (ValueError, TypeError):
            finger = b''
        if not must and finger and any(is_near_duplicate(f, finger) for f in fingers):
            continue
        chosen.add(r['id'])
        if finger:
            fingers.append(finger)
    for r in rows:
        if r['id'] in chosen and r['hidden']:
            conn.execute('UPDATE pump_photos SET hidden=0, auto_hidden=0 WHERE id=?', (r['id'],))
        elif r['id'] not in chosen and not r['hidden']:
            conn.execute('UPDATE pump_photos SET hidden=1, auto_hidden=1 WHERE id=?', (r['id'],))
    return sorted(chosen)


def _flag_bit(value):
    if value is None or value == '':
        return None
    if isinstance(value, bool):
        return 1 if value else 0
    return 0 if str(value).strip().lower() in ('0', 'false', 'no', 'off') else 1


def set_flags(conn, photo_id, *, relevant=None, hidden=None, for_invoice=None, reviewed=None, note=None):
    row = get_photo(conn, photo_id)
    if not row:
        raise ValueError(f'No photo {photo_id}')
    bits = {
        'relevant': _flag_bit(relevant),
        'hidden': _flag_bit(hidden),
        'for_invoice': _flag_bit(for_invoice),
        'reviewed': _flag_bit(reviewed),
    }
    note_given = note is not None
    if all(v is None for v in bits.values()) and not note_given:
        raise ValueError('Say which flag to set, or a note')
    if bits['reviewed'] is None and (any(v is not None for k, v in bits.items() if k != 'reviewed') or note_given):
        bits['reviewed'] = 1
    sets, args = [], []
    for key, value in bits.items():
        if value is None:
            continue
        sets.append(f'{key}=?')
        args.append(value)
    if bits.get('reviewed') == 1:
        sets.append('reviewed_at=?')
        args.append(now_text())
    elif bits.get('reviewed') == 0:
        sets.append('reviewed_at=?')
        args.append('')
    if note_given:
        sets.append('reviewer_note=?')
        args.append(str(note).strip()[:500])
    if bits['hidden'] is not None:  # a person's choice: un-hidden stays shown, hidden stays hidden
        sets.append('kept=?')
        args.append(1 - bits['hidden'])
        sets.append('auto_hidden=0')
    args.append(row['id'])
    conn.execute(f"UPDATE pump_photos SET {', '.join(sets)} WHERE id=?", args)
    curate(conn, row['case_id'])
    return photo_public(get_photo(conn, row['id']), agent_photo_url(row['id']))


def normalize_steps(text, steps):
    items = []
    if isinstance(steps, list):
        for step in steps:
            if isinstance(step, dict):
                label = str(step.get('text') or step.get('label') or '').strip()
            else:
                label = str(step or '').strip()
            if label:
                items.append(label[:300])
    if not items and text:
        for line in str(text).splitlines():
            match = _STEP.match(line)
            if match:
                items.append(match.group(2).strip()[:300])
    return [{'n': i + 1, 'text': label, 'done': False, 'done_at': ''} for i, label in enumerate(items[:20])]


def _message_public(row):
    d = dict(row)
    return {
        'id': d['id'],
        'case_id': d['case_id'],
        'role': d.get('role') or '',
        'text': d.get('text') or '',
        'request_type': d.get('request_type') or '',
        'photo_ids': _json_list(d.get('photo_ids')),
        'steps': _json_list(d.get('steps_json')),
        'device_name': d.get('device_name') or '',
        'review_id': d.get('review_id'),
        'pending': bool(d.get('pending')),
        'source': d.get('source') or '',
        'created_at': d.get('created_at') or '',
    }


def _review_public(row):
    d = dict(row)
    return {
        'id': d['id'],
        'case_id': d['case_id'],
        'job_id': d['case_id'],
        'request_type': d.get('request_type') or '',
        'question': d.get('question') or '',
        'photo_ids': _json_list(d.get('photo_ids')),
        'device_name': d.get('device_name') or '',
        'message_id': d.get('message_id'),
        'status': d.get('status') or '',
        'reply_text': d.get('reply_text') or '',
        'reply_message_id': d.get('reply_message_id'),
        'created_at': d.get('created_at') or '',
        'replied_at': d.get('replied_at') or '',
    }


def choose_review_photos(conn, case_id, photo_ids, recent_n=None):
    recent_n = review_recent_n() if recent_n is None else max(1, min(int(recent_n), REVIEW_CAP))
    rows = []
    if photo_ids:
        seen = set()
        for raw in photo_ids:
            try:
                photo_id = int(raw)
            except (TypeError, ValueError):
                continue
            if photo_id <= 0 or photo_id in seen:
                continue
            seen.add(photo_id)
            row = conn.execute('SELECT * FROM pump_photos WHERE id=? AND case_id=?', (photo_id, int(case_id))).fetchone()
            if row:
                rows.append(row)
    else:
        rows = list(conn.execute(
            'SELECT * FROM pump_photos WHERE case_id=? ORDER BY id DESC LIMIT 80', (int(case_id),)))
        rows.reverse()
    taps = [r for r in rows if (r['source'] or '') in ('tap', 'upload')]
    intervals = [r for r in rows if (r['source'] or '') == 'interval'][-recent_n:]
    chosen, seen = [], set()
    for row in list(intervals) + taps:
        if row['id'] in seen:
            continue
        seen.add(row['id'])
        chosen.append(row)
    if len(chosen) > REVIEW_CAP:
        tap_ids = {r['id'] for r in taps}
        kept_taps = [r for r in chosen if r['id'] in tap_ids]
        kept_intervals = [r for r in chosen if r['id'] not in tap_ids]
        room = max(0, REVIEW_CAP - len(kept_taps))
        chosen = kept_intervals[-room:] + kept_taps
        if len(chosen) > REVIEW_CAP:
            chosen = chosen[-REVIEW_CAP:]
    return [r['id'] for r in chosen]


def create_review(conn, *, case_id, request_type, question, photo_ids, device_name=''):
    case_id = int(case_id)
    case = conn.execute('SELECT id, title, client_name FROM pump_cases WHERE id=?', (case_id,)).fetchone()
    if not case:
        raise ValueError(f'No job {case_id}')
    request_type = (request_type or '').strip().lower()
    if request_type not in REQUEST_TYPES:
        raise ValueError('request_type is ask, visit_done, followup, or brief')
    if request_type == 'brief':
        return _create_brief(conn, case_id, device_name)
    question = (question or '').strip()[:2000]
    if request_type == 'ask' and not question:
        raise ValueError('Write the question for Pump Manager')
    if request_type == 'followup' and not question:
        raise ValueError('Write what to send Pump Manager')
    if request_type == 'visit_done' and not question:
        question = 'Visit done'
    ids = choose_review_photos(conn, case_id, photo_ids)
    device_name = (device_name or '').strip()[:80]
    created = now_text()
    cur = conn.execute(
        '''INSERT INTO pump_tech_messages (case_id, role, text, request_type, photo_ids, device_name, pending, created_at)
           VALUES (?,?,?,?,?,?,1,?)''',
        (case_id, 'tech', question, request_type, json.dumps(ids), device_name, created))
    message_id = cur.lastrowid
    cur = conn.execute(
        '''INSERT INTO pump_photo_reviews (case_id, request_type, question, photo_ids, device_name, message_id, status, created_at)
           VALUES (?,?,?,?,?,?, 'pending', ?)''',
        (case_id, request_type, question, json.dumps(ids), device_name, message_id, created))
    review_id = cur.lastrowid
    conn.execute('UPDATE pump_tech_messages SET review_id=? WHERE id=?', (review_id, message_id))
    review = conn.execute('SELECT * FROM pump_photo_reviews WHERE id=?', (review_id,)).fetchone()
    return _review_public(review)


def _age_minutes(created_at):
    try:
        then = datetime.strptime(str(created_at), '%Y-%m-%d %H:%M:%S').replace(tzinfo=TZ)
    except ValueError:
        return None
    return (datetime.now(TZ) - then).total_seconds() / 60


def _create_brief(conn, case_id, device_name):
    """The job's pre-arrival briefing request. A fresh one (under BRIEF_FRESH_HOURS old) is reused, marked
    existing=True; resend=True when it is still unanswered after BRIEF_RESEND_MINUTES, so Pump Manager is nudged
    again rather than a second briefing being made."""
    since = (datetime.now(TZ) - timedelta(hours=BRIEF_FRESH_HOURS)).strftime('%Y-%m-%d %H:%M:%S')
    row = conn.execute(
        "SELECT * FROM pump_photo_reviews WHERE case_id=? AND request_type='brief' AND created_at>=? "
        'ORDER BY id DESC LIMIT 1', (case_id, since)).fetchone()
    if row:
        age = _age_minutes(row['created_at'])
        resend = row['status'] == 'pending' and (age is None or age >= BRIEF_RESEND_MINUTES)
        return {**_review_public(row), 'existing': True, 'resend': resend}
    device_name = (device_name or '').strip()[:80]
    created = now_text()
    cur = conn.execute(
        '''INSERT INTO pump_tech_messages (case_id, role, text, request_type, photo_ids, device_name, pending, created_at)
           VALUES (?,?,?,?,?,?,1,?)''',
        (case_id, 'tech', BRIEF_LABEL, 'brief', '[]', device_name, created))
    message_id = cur.lastrowid
    cur = conn.execute(
        '''INSERT INTO pump_photo_reviews (case_id, request_type, question, photo_ids, device_name, message_id, status, created_at)
           VALUES (?,?,?,?,?,?, 'pending', ?)''',
        (case_id, 'brief', BRIEF_QUESTION, '[]', device_name, message_id, created))
    review_id = cur.lastrowid
    conn.execute('UPDATE pump_tech_messages SET review_id=? WHERE id=?', (review_id, message_id))
    review = conn.execute('SELECT * FROM pump_photo_reviews WHERE id=?', (review_id,)).fetchone()
    return {**_review_public(review), 'existing': False, 'resend': False}


def briefing_of(reviews):
    """The newest pre-arrival briefing among a job's reviews (newest first), or None."""
    for review in reviews:
        if review['request_type'] == 'brief':
            return {
                'review_id': review['id'],
                'status': review['status'],
                'requested_at': review['created_at'],
                'text': review['reply_text'],
                'message_id': review['reply_message_id'],
                'replied_at': review['replied_at'],
            }
    return None


def list_reviews(conn, *, status=None, case_id=None, limit=100):
    where, args = [], []
    if status:
        if status not in ('pending', 'answered', 'all'):
            raise ValueError('status is pending, answered, or all')
        if status != 'all':
            where.append('status=?')
            args.append(status)
    if case_id is not None:
        where.append('case_id=?')
        args.append(int(case_id))
    sql = 'SELECT * FROM pump_photo_reviews'
    if where:
        sql += ' WHERE ' + ' AND '.join(where)
    sql += ' ORDER BY id DESC LIMIT ?'
    args.append(int(limit))
    return [_review_public(r) for r in conn.execute(sql, args)]


def thread(conn, case_id):
    case_id = int(case_id)
    case = conn.execute('SELECT id, title, client_name FROM pump_cases WHERE id=?', (case_id,)).fetchone()
    if not case:
        raise ValueError(f'No job {case_id}')
    messages = [_message_public(r) for r in conn.execute(
        'SELECT * FROM pump_tech_messages WHERE case_id=? ORDER BY id', (case_id,))]
    reviews = list_reviews(conn, case_id=case_id, limit=200)
    # A briefing being prepared isn't the tech waiting on an answer: no "looking" spinner for it.
    waiting = any(r['status'] == 'pending' and r['request_type'] != 'brief' for r in reviews)
    return {
        'case_id': case_id,
        'job_id': case_id,
        'title': case['title'] or '',
        'client_name': case['client_name'] or '',
        'waiting': waiting,
        'briefing': briefing_of(reviews),
        'messages': messages,
        'reviews': reviews,
    }


REPLY_SOURCES = ('', 'local_ollama')


def reply_to_tech(conn, *, case_id, text, request_id=None, steps=None, source='', interim=False):
    """interim=True (the fast local model only): a holding reply ("checking with Pump Manager") that leaves the
    question open, so Pump Manager still answers it and the tech's phone keeps waiting for that answer."""
    case_id = int(case_id)
    case = conn.execute('SELECT id FROM pump_cases WHERE id=?', (case_id,)).fetchone()
    if not case:
        raise ValueError(f'No job {case_id}')
    text = (text or '').strip()
    if not text:
        raise ValueError('Write the reply')
    text = text[:4000]
    source = (source or '').strip().lower()
    if source not in REPLY_SOURCES:
        raise ValueError('source is local_ollama or empty')
    interim = interim is True
    if interim and source != 'local_ollama':
        raise ValueError('only the fast local model sends a holding reply (interim)')
    parsed = normalize_steps(text, steps)
    review = None
    if request_id not in (None, ''):
        try:
            rid = int(request_id)
        except (TypeError, ValueError):
            raise ValueError('request_id must be a review id')
        review = conn.execute('SELECT * FROM pump_photo_reviews WHERE id=? AND case_id=?', (rid, case_id)).fetchone()
        if not review:
            raise ValueError(f'No review {rid} on job {case_id}')
    else:
        # No request_id: the tech's newest open question, else an open briefing.
        review = conn.execute(
            "SELECT * FROM pump_photo_reviews WHERE case_id=? AND status='pending' "
            "ORDER BY request_type='brief', id DESC LIMIT 1",
            (case_id,)).fetchone()
    created = now_text()
    cur = conn.execute(
        '''INSERT INTO pump_tech_messages (case_id, role, text, request_type, steps_json, review_id, pending, source, created_at)
           VALUES (?,?,?,?,?,?,0,?,?)''',
        (case_id, 'manager', text,
         'interim' if interim else ('briefing' if review and review['request_type'] == 'brief' else 'reply'),
         json.dumps(parsed),
         review['id'] if review else None, source, created))
    message_id = cur.lastrowid
    if review and not interim:
        conn.execute(
            '''UPDATE pump_photo_reviews SET status='answered', reply_text=?, reply_message_id=?, replied_at=? WHERE id=?''',
            (text, message_id, created, review['id']))
        if review['message_id']:
            conn.execute('UPDATE pump_tech_messages SET pending=0 WHERE id=?', (review['message_id'],))
    message = conn.execute('SELECT * FROM pump_tech_messages WHERE id=?', (message_id,)).fetchone()
    return {'message': _message_public(message), 'review_id': review['id'] if review else None}


def tick_steps(conn, *, case_id, message_id, done):
    case_id = int(case_id)
    try:
        message_id = int(message_id)
    except (TypeError, ValueError):
        raise ValueError('message_id is required')
    row = conn.execute(
        "SELECT * FROM pump_tech_messages WHERE id=? AND case_id=? AND role='manager'",
        (message_id, case_id)).fetchone()
    if not row:
        raise ValueError('No Pump Manager steps on that message')
    steps = _json_list(row['steps_json'])
    if not steps:
        raise ValueError('That reply has no steps')
    wanted = set()
    for item in done or []:
        try:
            wanted.add(int(item))
        except (TypeError, ValueError):
            continue
    if not wanted:
        raise ValueError('Say which steps are done')
    changed = False
    for step in steps:
        if int(step.get('n') or 0) in wanted and not step.get('done'):
            step['done'] = True
            step['done_at'] = now_text()
            changed = True
    if changed:
        conn.execute('UPDATE pump_tech_messages SET steps_json=? WHERE id=?', (json.dumps(steps), row['id']))
    fresh = conn.execute('SELECT * FROM pump_tech_messages WHERE id=?', (row['id'],)).fetchone()
    return _message_public(fresh)


def address_key(address):
    text = re.sub(r'[^a-z0-9]+', ' ', (address or '').lower())
    return re.sub(r'\s+', ' ', text).strip()[:200]


def haversine_m(lat1, lng1, lat2, lng2):
    radius = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * radius * math.asin(min(1.0, math.sqrt(a)))


def coordinates_from_jobber(address):
    """Jobber Property.address.coordinates, when the API returns them."""
    coords = (address or {}).get('coordinates') or {}
    lat, lng = coords.get('latitude'), coords.get('longitude')
    if lat is None or lng is None or lat == '' or lng == '':
        return None
    try:
        lat, lng = float(lat), float(lng)
    except (TypeError, ValueError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return None
    return lat, lng


def coordinates_from_census(payload):
    matches = ((payload or {}).get('result') or {}).get('addressMatches') or []
    if not matches:
        return None
    coords = matches[0].get('coordinates') or {}
    lat, lng = coords.get('y'), coords.get('x')
    if lat is None or lng is None:
        return None
    try:
        return float(lat), float(lng)
    except (TypeError, ValueError):
        return None


def geocode_census(address, region=None):
    """US Census Bureau one-line geocoder. No API key. Results are cached by the caller."""
    query = (address or '').strip()
    if not query:
        return None
    region = geocode_region() if region is None else region
    if region and region.lower() not in query.lower().split():
        query = f'{query}, {region}'
    url = 'https://geocoding.geo.census.gov/geocoder/locations/onelineaddress?' + urllib.parse.urlencode({
        'address': query,
        'benchmark': 'Public_AR_Current',
        'format': 'json',
    })
    req = urllib.request.Request(url, headers={'User-Agent': 'StahlmanEngland-Pumps/1.0 (field photos; cached)'})
    with urllib.request.urlopen(req, timeout=8) as resp:
        payload = json.loads(resp.read().decode('utf-8', 'replace'))
    return coordinates_from_census(payload)


def _cache_get(conn, key):
    return conn.execute('SELECT * FROM pump_geocode_cache WHERE address_key=?', (key,)).fetchone()


def _cache_put(conn, key, address, lat, lng, source):
    conn.execute(
        '''INSERT INTO pump_geocode_cache (address_key, address, lat, lng, source, updated_at) VALUES (?,?,?,?,?,?)
           ON CONFLICT(address_key) DO UPDATE SET address=excluded.address, lat=excluded.lat, lng=excluded.lng,
           source=excluded.source, updated_at=excluded.updated_at''',
        (key, (address or '')[:300], lat, lng, source, now_text()))


def _case_address(conn, case_row):
    address = (case_row['site'] or '').strip()
    prop = (case_row['jobber_property_id'] or '').strip() if 'jobber_property_id' in case_row.keys() else ''
    if address and prop:
        return address, prop
    try:
        item = conn.execute(
            "SELECT property_label, property_id FROM pump_jobber_items WHERE case_id=? AND COALESCE(property_label,'')!='' "
            "ORDER BY updated_at DESC LIMIT 1", (case_row['id'],)).fetchone()
    except Exception:
        item = None
    if item:
        address = address or (item['property_label'] or '')
        prop = prop or (item['property_id'] or '')
    return address, prop


def seed_sites(conn):
    """One row per open job that has an address or a Jobber property, plus property rows from maintenance accounts.
    Existing tech pins are left where the tech put them."""
    try:
        cases = conn.execute(
            "SELECT id, title, client_name, site, jobber_property_id FROM pump_cases WHERE status!='cancelled'").fetchall()
    except Exception:
        return
    for case in cases:
        address, prop = _case_address(conn, case)
        if not address and not prop:
            continue
        existing = conn.execute('SELECT * FROM pump_sites WHERE case_id=?', (case['id'],)).fetchone()
        key = address_key(address)
        if existing:
            if existing['source'] == 'tech':
                conn.execute(
                    '''UPDATE pump_sites SET client_name=?, pump_name=?,
                       address=CASE WHEN address='' THEN ? ELSE address END,
                       address_key=CASE WHEN address_key='' THEN ? ELSE address_key END,
                       jobber_property_id=CASE WHEN jobber_property_id='' THEN ? ELSE jobber_property_id END
                       WHERE id=?''',
                    (case['client_name'] or '', case['title'] or '', address, key, prop, existing['id']))
            else:
                conn.execute(
                    '''UPDATE pump_sites SET client_name=?, pump_name=?, address=?, address_key=?, jobber_property_id=?
                       WHERE id=?''',
                    (case['client_name'] or '', case['title'] or '', address, key, prop, existing['id']))
        else:
            conn.execute(
                '''INSERT INTO pump_sites (client_name, address, address_key, pump_name, case_id, jobber_property_id,
                   source, updated_at) VALUES (?,?,?,?,?,?, 'case', ?)''',
                (case['client_name'] or '', address, key, case['title'] or '', case['id'], prop, now_text()))
    try:
        accounts = conn.execute(
            "SELECT name, address FROM pump_maint_accounts WHERE COALESCE(address,'')!=''").fetchall()
    except Exception:
        accounts = []
    for account in accounts:
        key = address_key(account['address'])
        if not key:
            continue
        existing = conn.execute(
            "SELECT id FROM pump_sites WHERE case_id IS NULL AND address_key=?", (key,)).fetchone()
        if existing:
            continue
        conn.execute(
            '''INSERT INTO pump_sites (client_name, address, address_key, pump_name, source, updated_at)
               VALUES (?,?,?,?, 'account', ?)''',
            (account['name'] or '', account['address'] or '', key, '', now_text()))


def fill_coordinates(conn, *, lookup_jobber=None, geocode=None, limit=5):
    """Fill missing pins from the cache, Jobber coordinates, then the Census geocoder. Tech pins are never moved."""
    rows = conn.execute('SELECT * FROM pump_sites WHERE lat IS NULL AND source!=? LIMIT ?', ('tech', int(limit) * 4)).fetchall()
    looked = 0
    for row in rows:
        if looked >= limit:
            break
        lat = lng = None
        source = ''
        prop = (row['jobber_property_id'] or '').strip()
        if prop and lookup_jobber:
            key = 'jobber:' + prop
            hit = _cache_get(conn, key)
            if hit:
                lat, lng, source = hit['lat'], hit['lng'], 'jobber'
            else:
                looked += 1
                found = None
                try:
                    found = lookup_jobber(prop)
                except Exception:
                    found = None
                if found:
                    lat, lng = found
                    source = 'jobber'
                _cache_put(conn, key, row['address'], lat, lng, 'jobber' if found else 'miss')
        if lat is None and (row['address'] or '').strip() and geocode:
            key = address_key(row['address'])
            if key:
                hit = _cache_get(conn, key)
                if hit:
                    lat, lng, source = hit['lat'], hit['lng'], hit['source'] or 'census'
                elif looked < limit:
                    looked += 1
                    found = None
                    try:
                        found = geocode(row['address'])
                    except Exception:
                        found = None
                    if found:
                        lat, lng = found
                        source = 'census'
                    _cache_put(conn, key, row['address'], lat, lng, 'census' if found else 'miss')
        if lat is not None and lng is not None:
            conn.execute(
                "UPDATE pump_sites SET lat=?, lng=?, source=?, updated_at=? WHERE id=? AND source!='tech'",
                (lat, lng, source or 'census', now_text(), row['id']))


def _site_public(row, distance_m=None):
    d = dict(row)
    out = {
        'site_id': d['id'],
        'case_id': d.get('case_id'),
        'client_name': d.get('client_name') or '',
        'address': d.get('address') or '',
        'pump_name': d.get('pump_name') or '',
        'jobber_property_id': d.get('jobber_property_id') or '',
        'lat': d.get('lat'),
        'lng': d.get('lng'),
        'source': d.get('source') or '',
        'updated_at': d.get('updated_at') or '',
    }
    if distance_m is not None:
        out['distance_m'] = round(distance_m, 1)
    return out


def list_sites(conn):
    seed_sites(conn)
    return [_site_public(r) for r in conn.execute('SELECT * FROM pump_sites ORDER BY client_name, pump_name, id')]


def confirm_pump_location(conn, *, case_id, lat, lng, pump_name='', client_name='', address=''):
    """Save this GPS fix on the pump the tech confirmed. Updates that pump's one pin. Not a trail."""
    case_id = int(case_id)
    case = conn.execute('SELECT id, title, client_name, site FROM pump_cases WHERE id=?', (case_id,)).fetchone()
    if not case:
        raise ValueError(f'No job {case_id}')
    lat = _coord(lat, -90, 90, 'lat')
    lng = _coord(lng, -180, 180, 'lng')
    if lat is None or lng is None:
        raise ValueError('lat and lng are required')
    pump_name = (pump_name or case['title'] or '').strip()[:160]
    client_name = (client_name or case['client_name'] or '').strip()[:160]
    address = (address or case['site'] or '').strip()[:300]
    existing = conn.execute('SELECT * FROM pump_sites WHERE case_id=?', (case_id,)).fetchone()
    if existing:
        conn.execute(
            '''UPDATE pump_sites SET lat=?, lng=?, source='tech', pump_name=?, client_name=?,
               address=CASE WHEN ?!='' THEN ? ELSE address END,
               address_key=CASE WHEN ?!='' THEN ? ELSE address_key END, updated_at=? WHERE id=?''',
            (lat, lng, pump_name, client_name, address, address, address, address_key(address), now_text(), existing['id']))
        row = conn.execute('SELECT * FROM pump_sites WHERE id=?', (existing['id'],)).fetchone()
    else:
        conn.execute(
            '''INSERT INTO pump_sites (client_name, address, address_key, pump_name, case_id, lat, lng, source, updated_at)
               VALUES (?,?,?,?,?,?,?, 'tech', ?)''',
            (client_name, address, address_key(address), pump_name, case_id, lat, lng, now_text()))
        row = conn.execute('SELECT * FROM pump_sites WHERE case_id=?', (case_id,)).fetchone()
    return _site_public(row, 0)


def match_location(conn, lat, lng, *, lookup_jobber=None, geocode=None, limit=5):
    lat = _coord(lat, -90, 90, 'lat')
    lng = _coord(lng, -180, 180, 'lng')
    if lat is None or lng is None:
        raise ValueError('lat and lng are required')
    seed_sites(conn)
    fill_coordinates(conn, lookup_jobber=lookup_jobber, geocode=geocode, limit=limit)
    scored = []
    for row in conn.execute('SELECT * FROM pump_sites WHERE lat IS NOT NULL AND lng IS NOT NULL'):
        distance = haversine_m(lat, lng, row['lat'], row['lng'])
        radius = TECH_RADIUS_M if row['source'] == 'tech' else ADDRESS_RADIUS_M
        item = _site_public(row, distance)
        item['within'] = distance <= radius
        scored.append(item)
    scored.sort(key=lambda item: item['distance_m'])
    near = [item for item in scored if item['distance_m'] <= ALTERNATIVE_RADIUS_M][:8]
    best = next((item for item in near if item['within'] and item.get('case_id')), None)
    if best is None:
        best = next((item for item in near if item['within']), None)
    alternatives = [item for item in near if not best or item['site_id'] != best['site_id']]
    for item in (alternatives + ([best] if best else [])):
        item.pop('within', None)
    return {
        'lat': lat,
        'lng': lng,
        'matched': bool(best and best.get('case_id')),
        'job': best,
        'alternatives': alternatives,
    }
