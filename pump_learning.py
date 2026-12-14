"""Pump Assistant learning: lessons from finished jobs, weak spots flagged during visits, and suggested fixes.

1. Lessons. When a tech taps Visit done, Pump Manager saves a lesson (save_lesson): the symptom, the real cause,
   the fix, what was checked first that turned out wrong, and what would have found it sooner. Later briefings and
   the fast local model get the lessons that match the job (same client, equipment or symptom), so the order of
   checks moves toward what actually fixed it.
2. Weak spots. The Pump Assistant flags moments that went badly (flag_moment): the tech had to repeat or correct
   something, a hand-off, a slow or failed answer, the mic or voice failing. Questions left unanswered are found
   here. weak_spots() sums a week of them with examples.
3. Suggested fixes. Once a week the report goes to Pump Manager, which proposes fixes (suggest_fix): a new rule
   for the fast model, or a ready-to-paste coding prompt. A person approves each one in the office (never the
   agent API). Approved rules are given to the fast model; coding prompts always carry the standing rules.

Nothing here is ever deleted: lessons can be hidden, fixes dismissed (Dec 2026).
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

from pump_photos import TZ, now_text

LEARNING_ACTIONS = ('save_lesson', 'flag_moment', 'suggest_fix')
FLAG_KINDS = ('repeat', 'correction', 'handoff', 'slow', 'local_ai_failed', 'error', 'mic', 'voice', 'other')
FLAG_LABELS = {
    'repeat': 'Tech had to repeat or ask again',
    'correction': 'Tech corrected the answer',
    'handoff': 'Handed to Pump Manager',
    'slow': 'Slow answer',
    'local_ai_failed': 'Fast model failed',
    'error': 'Error',
    'mic': 'Mic trouble',
    'voice': 'Voice trouble',
    'other': 'Other',
    'unanswered': 'Question never answered',
}
FIX_KINDS = ('qwen_rule', 'code', 'other')
FIX_STATUSES = ('new', 'approved', 'done', 'dismissed')
PRIORITIES = ('high', 'medium', 'low')
SIZES = ('small', 'medium', 'large')
MAX_RULES = 12
RULE_CHARS = 300
UNANSWERED_MINUTES = 10

# Copied into every coding prompt, whatever Pump Manager wrote, so no suggested change can quietly drop them.
STANDING_RULES = """Standing rules (do not change any of these):
- SCADA stays strictly read only: never add start, stop, reset, acknowledge, setpoint or any other write or command.
  Keep assert_read_only and every write/command block as it is.
- There must be no way to delete field photos. Keep all photo, thread and read-only SCADA rules intact.
- Never hardcode, log or paste secrets (device tokens, API keys, webhook secrets, LOCAL_AI_KEY and the like).
- A typed property search must never save a GPS pin; only a real on-site confirm saves a pin.
- Don't change existing APIs or their rules; add to them only.
- The Pump Assistant posts replies only as local_ollama, never as Pump Manager.
- Jobber is only changed by a person's click.
- Add tests that would have caught the problem, and run the full test suites before finishing."""

_STOP = set('the and for with this that from have has was were are not but you your its it our out off any all '
            'can cant could would should what when where which who why how there their them then than into onto '
            'about after before again just also only very more most some such each other here been being does did '
            'done dont doesnt didnt pump pumps job site tech said says check'.split())


def ensure_tables(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS pump_lessons (
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      case_id INTEGER,
                      review_id INTEGER,
                      client_name TEXT DEFAULT '',
                      equipment TEXT DEFAULT '',
                      symptom TEXT DEFAULT '',
                      cause TEXT DEFAULT '',
                      fix TEXT DEFAULT '',
                      first_check TEXT DEFAULT '',
                      faster TEXT DEFAULT '',
                      tags TEXT DEFAULT '[]',
                      source TEXT DEFAULT 'pump_manager',
                      hidden INTEGER DEFAULT 0,
                      created_at TEXT NOT NULL,
                      updated_at TEXT NOT NULL)''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_pump_lessons_case ON pump_lessons(case_id, id)')
    conn.execute('''CREATE TABLE IF NOT EXISTS pump_flags (
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      case_id INTEGER DEFAULT 0,
                      kind TEXT NOT NULL,
                      detail TEXT DEFAULT '',
                      question TEXT DEFAULT '',
                      answer TEXT DEFAULT '',
                      device_name TEXT DEFAULT '',
                      created_at TEXT NOT NULL)''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_pump_flags_time ON pump_flags(created_at)')
    conn.execute('''CREATE TABLE IF NOT EXISTS pump_fixes (
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      kind TEXT NOT NULL,
                      title TEXT NOT NULL,
                      problem TEXT DEFAULT '',
                      evidence TEXT DEFAULT '',
                      change TEXT DEFAULT '',
                      files TEXT DEFAULT '',
                      priority TEXT DEFAULT 'medium',
                      size TEXT DEFAULT 'small',
                      status TEXT DEFAULT 'new',
                      note TEXT DEFAULT '',
                      created_at TEXT NOT NULL,
                      updated_at TEXT NOT NULL,
                      decided_at TEXT DEFAULT '',
                      decided_by TEXT DEFAULT '')''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_pump_fixes_status ON pump_fixes(status, id)')


def _text(value, limit):
    return ' '.join(str(value or '').split())[:limit]


def _since(days):
    return (datetime.now(TZ) - timedelta(days=days)).strftime('%Y-%m-%d %H:%M:%S')


def _words(text):
    return {w for w in re.findall(r'[a-z0-9]+(?:\.[0-9]+)?', str(text or '').lower())
            if (len(w) >= 3 or any(c.isdigit() for c in w)) and w not in _STOP}


# ── 1. Lessons ──────────────────────────────────────────────────────────────

def _lesson_public(row):
    d = dict(row)
    try:
        tags = json.loads(d.get('tags') or '[]')
    except ValueError:
        tags = []
    return {
        'id': d['id'], 'case_id': d.get('case_id'), 'review_id': d.get('review_id'),
        'client_name': d.get('client_name') or '', 'equipment': d.get('equipment') or '',
        'symptom': d.get('symptom') or '', 'cause': d.get('cause') or '', 'fix': d.get('fix') or '',
        'first_check': d.get('first_check') or '', 'faster': d.get('faster') or '',
        'tags': tags if isinstance(tags, list) else [], 'hidden': bool(d.get('hidden')),
        'created_at': d.get('created_at') or '', 'updated_at': d.get('updated_at') or '',
    }


def save_lesson(conn, body):
    """Pump Manager's lesson from a finished visit. The same review_id updates the lesson instead of adding one."""
    cid = body.get('case_id')
    if not str(cid).isdigit():
        raise ValueError('case_id is required')
    case = conn.execute('SELECT id, client_name, title FROM pump_cases WHERE id=?', (int(cid),)).fetchone()
    if not case:
        raise ValueError(f'No job {cid}')
    fields = {
        'symptom': _text(body.get('symptom'), 400),
        'cause': _text(body.get('cause'), 400),
        'fix': _text(body.get('fix'), 600),
        'first_check': _text(body.get('first_check'), 400),
        'faster': _text(body.get('faster'), 400),
        'equipment': _text(body.get('equipment'), 300),
    }
    if not fields['symptom'] or not (fields['cause'] or fields['fix']):
        raise ValueError('A lesson needs the symptom and the cause or fix')
    tags = body.get('tags') or []
    if isinstance(tags, str):
        tags = [t for t in re.split(r'[,;]', tags)]
    if not isinstance(tags, list):
        raise ValueError('tags is a short list of words')
    tags = [_text(t, 40).lower() for t in tags if _text(t, 40)][:10]
    review_id = body.get('review_id')
    review_id = int(review_id) if str(review_id or '').isdigit() else None
    now = now_text()
    existing = conn.execute('SELECT id FROM pump_lessons WHERE review_id=? AND case_id=?',
                            (review_id, int(cid))).fetchone() if review_id else None
    client = _text(body.get('client_name'), 120) or (case['client_name'] or '')
    if existing:
        conn.execute('''UPDATE pump_lessons SET client_name=?, equipment=?, symptom=?, cause=?, fix=?, first_check=?,
                        faster=?, tags=?, updated_at=? WHERE id=?''',
                     (client, fields['equipment'], fields['symptom'], fields['cause'], fields['fix'],
                      fields['first_check'], fields['faster'], json.dumps(tags), now, existing['id']))
        lesson_id = existing['id']
    else:
        cur = conn.execute('''INSERT INTO pump_lessons (case_id, review_id, client_name, equipment, symptom, cause, fix,
                              first_check, faster, tags, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)''',
                           (int(cid), review_id, client, fields['equipment'], fields['symptom'], fields['cause'],
                            fields['fix'], fields['first_check'], fields['faster'], json.dumps(tags), now, now))
        lesson_id = cur.lastrowid
    row = conn.execute('SELECT * FROM pump_lessons WHERE id=?', (lesson_id,)).fetchone()
    return {**_lesson_public(row), 'updated': bool(existing)}


def hide_lesson(conn, lesson_id, hidden=True):
    row = conn.execute('SELECT id FROM pump_lessons WHERE id=?', (int(lesson_id),)).fetchone()
    if not row:
        raise ValueError(f'No lesson {lesson_id}')
    conn.execute('UPDATE pump_lessons SET hidden=?, updated_at=? WHERE id=?', (1 if hidden else 0, now_text(), row['id']))
    return _lesson_public(conn.execute('SELECT * FROM pump_lessons WHERE id=?', (row['id'],)).fetchone())


def find_lessons(conn, *, case_id=None, q='', limit=5):
    """The lessons that best match a job and/or a question: the same job or client first, then shared words in the
    equipment, symptom and tags. Each has a short 'why'."""
    limit = max(1, min(int(limit or 5), 20))
    client, job_words = '', set()
    if case_id:
        case = conn.execute('SELECT client_name, title FROM pump_cases WHERE id=?', (int(case_id),)).fetchone()
        if case:
            client = (case['client_name'] or '').strip().lower()
            job_words = _words(case['title'])
    q_words = _words(q)
    scored = []
    for row in conn.execute('SELECT * FROM pump_lessons WHERE hidden=0 ORDER BY id DESC LIMIT 2000'):
        lesson = _lesson_public(row)
        score, why = 0.0, []
        if case_id and lesson['case_id'] == int(case_id):
            score += 6
            why.append('this job')
        elif client and lesson['client_name'].strip().lower() == client:
            score += 4
            why.append('same client')
        kit = _words(lesson['equipment'] + ' ' + ' '.join(lesson['tags']))
        symptom = _words(lesson['symptom'])
        rest = _words(' '.join((lesson['cause'], lesson['fix'], lesson['first_check'])))
        shared_job = job_words & (kit | symptom)
        if shared_job:
            score += 1.5 * len(shared_job)
            why.append('same equipment' if job_words & kit else 'similar job')
        if q_words:
            hit = 2 * len(q_words & symptom) + 1.5 * len(q_words & kit) + 0.5 * len(q_words & rest)
            if hit:
                score += hit
                why.append('similar symptom' if q_words & symptom else 'similar words')
        if score > 0:
            scored.append((score, lesson['id'], {**lesson, 'why': ', '.join(why), 'score': round(score, 1)}))
    scored.sort(key=lambda t: (-t[0], -t[1]))
    return [s[2] for s in scored[:limit]]


def lesson_line(lesson):
    """One lesson as a short line for a prompt."""
    bits = [f"{lesson.get('symptom')}"]
    if lesson.get('equipment'):
        bits.append(f"on {lesson['equipment']}")
    line = ' '.join(bits) + ': ' + (lesson.get('cause') or '')
    if lesson.get('fix'):
        line += f"; fixed by {lesson['fix']}"
    if lesson.get('first_check'):
        line += f"; checked first (wrong): {lesson['first_check']}"
    if lesson.get('faster'):
        line += f"; faster: {lesson['faster']}"
    return _text(line, 500)


def recent_lessons(conn, limit=50):
    return [_lesson_public(r) for r in conn.execute('SELECT * FROM pump_lessons ORDER BY id DESC LIMIT ?', (int(limit),))]


# ── 2. Weak spots ───────────────────────────────────────────────────────────

def record_flag(conn, body):
    """A moment that went badly, from the Pump Assistant. The same kind on the same job and question within two
    minutes is counted once."""
    kind = str(body.get('kind') or '').strip().lower()
    if kind not in FLAG_KINDS:
        raise ValueError('kind is one of ' + ', '.join(FLAG_KINDS))
    cid = body.get('case_id')
    case_id = int(cid) if str(cid or '').isdigit() else 0
    question = _text(body.get('question'), 400)
    since = (datetime.now(TZ) - timedelta(minutes=2)).strftime('%Y-%m-%d %H:%M:%S')
    same = conn.execute('SELECT id FROM pump_flags WHERE kind=? AND case_id=? AND question=? AND created_at>=?',
                        (kind, case_id, question, since)).fetchone()
    if same:
        return {'id': same['id'], 'kind': kind, 'already': True}
    cur = conn.execute('''INSERT INTO pump_flags (case_id, kind, detail, question, answer, device_name, created_at)
                          VALUES (?,?,?,?,?,?,?)''',
                       (case_id, kind, _text(body.get('detail'), 300), question, _text(body.get('answer'), 600),
                        _text(body.get('device_name'), 80), now_text()))
    return {'id': cur.lastrowid, 'kind': kind, 'already': False}


def weak_spots(conn, days=7):
    """A week (or `days`) of flags, counted by kind with the latest examples, plus how questions were answered and
    the questions that were never answered."""
    days = max(1, min(int(days or 7), 90))
    since = _since(days)
    counts, examples = {}, {}
    for row in conn.execute('SELECT * FROM pump_flags WHERE created_at>=? ORDER BY id DESC', (since,)):
        kind = row['kind']
        counts[kind] = counts.get(kind, 0) + 1
        if len(examples.setdefault(kind, [])) < 4:
            examples[kind].append({'case_id': row['case_id'] or None, 'question': row['question'],
                                   'answer': row['answer'], 'detail': row['detail'], 'at': row['created_at']})
    answers = {'fast_model': 0, 'handed_off': 0, 'pump_manager': 0, 'briefings': 0}
    for row in conn.execute("SELECT source, request_type FROM pump_tech_messages WHERE role='manager' AND created_at>=?",
                            (since,)):
        if row['source'] == 'local_ollama':
            answers['handed_off' if row['request_type'] == 'interim' else 'fast_model'] += 1
        elif row['request_type'] == 'briefing':
            answers['briefings'] += 1
        else:
            answers['pump_manager'] += 1
    late = (datetime.now(TZ) - timedelta(minutes=UNANSWERED_MINUTES)).strftime('%Y-%m-%d %H:%M:%S')
    unanswered = [{'case_id': r['case_id'], 'question': r['question'], 'at': r['created_at'], 'review_id': r['id']}
                  for r in conn.execute(
                      "SELECT id, case_id, question, created_at FROM pump_photo_reviews WHERE status='pending' "
                      "AND request_type != 'brief' AND created_at>=? AND created_at<? ORDER BY id DESC LIMIT 20",
                      (since, late))]
    if unanswered:
        counts['unanswered'] = len(unanswered)
        examples['unanswered'] = [{'case_id': u['case_id'], 'question': u['question'], 'answer': '', 'detail': '',
                                   'at': u['at']} for u in unanswered[:4]]
    asked = sum(answers[k] for k in ('fast_model', 'handed_off')) or 0
    lessons = conn.execute('SELECT COUNT(*) FROM pump_lessons WHERE created_at>=?', (since,)).fetchone()[0]
    visits = conn.execute("SELECT COUNT(*) FROM pump_photo_reviews WHERE request_type='visit_done' AND created_at>=?",
                          (since,)).fetchone()[0]
    ranked = sorted(counts.items(), key=lambda kv: -kv[1])
    return {
        'days': days, 'since': since,
        'counts': dict(ranked),
        'labels': {k: FLAG_LABELS.get(k, k) for k in counts},
        'examples': examples,
        'answers': answers,
        'handoff_rate': round(answers['handed_off'] / asked, 2) if asked else None,
        'unanswered': unanswered,
        'visits_done': visits,
        'lessons_added': lessons,
        'open_fixes': conn.execute("SELECT COUNT(*) FROM pump_fixes WHERE status='new'").fetchone()[0],
    }


# ── 3. Suggested fixes ──────────────────────────────────────────────────────

def _fix_public(row):
    d = dict(row)
    out = {k: d.get(k) or '' for k in ('kind', 'title', 'problem', 'evidence', 'change', 'files', 'priority', 'size',
                                       'status', 'note', 'created_at', 'updated_at', 'decided_at', 'decided_by')}
    out['id'] = d['id']
    out['prompt'] = coding_prompt(out) if out['kind'] == 'code' else out['change']
    return out


def coding_prompt(fix):
    """The ready-to-paste prompt for Cursor (or Claude Code): Pump Manager's change, the evidence, and the standing
    rules, always."""
    parts = [f"Pump Assistant improvement: {fix.get('title')}"]
    if fix.get('problem'):
        parts.append('Problem: ' + fix['problem'])
    if fix.get('evidence'):
        parts.append('Evidence from the field:\n' + fix['evidence'])
    if fix.get('files'):
        parts.append('Where to look: ' + fix['files'])
    parts.append('What to change and what "fixed" means:\n' + (fix.get('change') or ''))
    parts.append(STANDING_RULES)
    return '\n\n'.join(parts)


def save_fix(conn, body):
    """Pump Manager's suggested fix. The same title while still new updates it instead of adding another."""
    kind = str(body.get('kind') or '').strip().lower()
    if kind not in FIX_KINDS:
        raise ValueError('kind is qwen_rule, code or other')
    title = _text(body.get('title'), 120)
    change = str(body.get('change') or body.get('prompt') or body.get('rule') or '').strip()
    if not title or not change:
        raise ValueError('A suggested fix needs a title and the change (the rule or the coding prompt)')
    change = change[:RULE_CHARS] if kind == 'qwen_rule' else change[:6000]
    if kind == 'qwen_rule':
        change = ' '.join(change.split())
    priority = str(body.get('priority') or 'medium').lower()
    size = str(body.get('size') or 'small').lower()
    values = (_text(body.get('problem'), 1000), str(body.get('evidence') or '').strip()[:3000], change,
              _text(body.get('files'), 500), priority if priority in PRIORITIES else 'medium',
              size if size in SIZES else 'small')
    now = now_text()
    same = conn.execute("SELECT id FROM pump_fixes WHERE title=? AND status='new'", (title,)).fetchone()
    if same:
        conn.execute('''UPDATE pump_fixes SET kind=?, problem=?, evidence=?, change=?, files=?, priority=?, size=?,
                        updated_at=? WHERE id=?''', (kind, *values, now, same['id']))
        fix_id = same['id']
    else:
        cur = conn.execute('''INSERT INTO pump_fixes (kind, title, problem, evidence, change, files, priority, size,
                              status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?, 'new', ?, ?)''',
                           (kind, title, *values, now, now))
        fix_id = cur.lastrowid
    return {**_fix_public(conn.execute('SELECT * FROM pump_fixes WHERE id=?', (fix_id,)).fetchone()),
            'updated': bool(same)}


def decide_fix(conn, fix_id, status, actor, note=''):
    """A person's decision on a suggested fix (the office page only, never the agent API)."""
    if status not in FIX_STATUSES:
        raise ValueError('status is new, approved, done or dismissed')
    row = conn.execute('SELECT * FROM pump_fixes WHERE id=?', (int(fix_id),)).fetchone()
    if not row:
        raise ValueError(f'No suggested fix {fix_id}')
    if status == 'approved' and row['kind'] == 'qwen_rule':
        active = conn.execute("SELECT COUNT(*) FROM pump_fixes WHERE kind='qwen_rule' AND status='approved' AND id!=?",
                              (row['id'],)).fetchone()[0]
        if active >= MAX_RULES:
            raise ValueError(f'Already {MAX_RULES} rules on: turn one off first')
    now = now_text()
    conn.execute('UPDATE pump_fixes SET status=?, note=?, decided_at=?, decided_by=?, updated_at=? WHERE id=?',
                 (status, _text(note, 300), now if status != 'new' else '', _text(actor, 80) if status != 'new' else '',
                  now, row['id']))
    return _fix_public(conn.execute('SELECT * FROM pump_fixes WHERE id=?', (row['id'],)).fetchone())


def list_fixes(conn, status=None, limit=100):
    if status and status != 'all':
        if status not in FIX_STATUSES:
            raise ValueError('status is new, approved, done, dismissed or all')
        rows = conn.execute('SELECT * FROM pump_fixes WHERE status=? ORDER BY id DESC LIMIT ?', (status, int(limit)))
    else:
        rows = conn.execute('SELECT * FROM pump_fixes ORDER BY id DESC LIMIT ?', (int(limit),))
    return [_fix_public(r) for r in rows]


# Rules the office set directly (Dec 2026), always given to the fast model before the approved ones.
HOUSE_RULES = [
    {'id': -1, 'title': 'Point the camera, never ask for a photo',
     'rule': "Never ask the tech to take or send a photo - the camera is already on. Say \"Point the camera at the "
             "<thing> and let me see it\" (e.g. the pressure gauge, the VFD screen), then look at the next frame."},
]


def assistant_rules(conn):
    """The office's house rules, then the rules a person approved for the fast model, oldest first."""
    return [dict(r) for r in HOUSE_RULES] + [{'id': r['id'], 'rule': r['change'][:RULE_CHARS], 'title': r['title']}
            for r in conn.execute("SELECT id, title, change FROM pump_fixes WHERE kind='qwen_rule' AND status='approved' "
                                  'ORDER BY id LIMIT ?', (MAX_RULES,))]


WEEKLY_INSTRUCTIONS = (
    "Weekly Pump Assistant review. `report` is the last 7 days: moments that went badly (counted, with examples), how "
    "questions were answered, and questions never answered. `code_map` says where things live in the code. "
    "1) For each real problem, decide the best fix: a new rule for the fast model (kind qwen_rule: one sentence, "
    "under 300 characters, said as an instruction to it), a code change (kind code: write `change` as a ready-to-paste "
    "prompt for Cursor saying what to change and what 'fixed' means, with `files` and `evidence`), or nothing. Most "
    "problems need a rule or a lesson, not code; suggest code only when it would clearly help. Save each with the "
    "suggest_fix action (title, kind, problem, evidence, change, files, priority high|medium|low, size "
    "small|medium|large). Rank by how much time it costs techs against the size of the change. Never suggest anything "
    "that writes to SCADA, deletes photos, exposes secrets or changes Jobber without a person's click; the office adds "
    "the standing rules to every coding prompt. 2) Save any lessons the week taught with save_lesson. 3) Send Simon a "
    "short summary: the top three problems and what you suggested. A person approves every fix before it is used.")
