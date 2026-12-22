"""
HR: one place for everything people-related in the Office App.

Two sides, one page (/hr):
  * Employee side - every staff login (office, admin, technician). Your own profile and
    emergency contact, time off (request, balances, history), your documents and company
    policies to read and acknowledge, certifications, questions to HR, announcements and
    the staff directory.
  * Admin side - HR admins only. Employee records (job, pay, manager, status), hiring and
    onboarding/offboarding checklists, time-off approvals and balances, documents and
    acknowledgements, certification expiry, performance notes and reviews, HR requests,
    announcements, company holidays, reports/CSV export and an audit trail.

Who is an HR admin (see hr_admin()):
  * role 'admin', always;
  * usernames in the HR_ADMINS Railway variable (comma-separated);
  * usernames added on the admin side (Settings -> HR admins);
  * while neither list names anyone, every 'office' login (so the app works on day one).
Property-manager logins never see HR.

Code: this file + hr_page.py (the page). Hooked into app.py with init_hr(...). Tables are in
the same SQLite database and start with hr_. Uploaded files live in DATA_DIR/hr_files.
See HR_README.md.
"""
import csv
import io
import json
import os
import re
import secrets
import sqlite3
import threading
from datetime import date, datetime, timedelta

from flask import Blueprint, Response, jsonify, redirect, render_template_string, request, send_file, session
from markupsafe import Markup
from werkzeug.utils import secure_filename

bp = Blueprint('hr', __name__)

_cfg = {}

STAFF_ROLES = ('office', 'admin', 'technician')
HR_ADMINS_ENV = {u.strip().lower() for u in os.environ.get('HR_ADMINS', '').split(',') if u.strip()}

LEAVE_TYPES = ['Vacation', 'Sick', 'Personal', 'Bereavement', 'Jury duty', 'Unpaid']
PTO_TYPES = ('Vacation', 'Personal')          # come out of the PTO balance
LEAVE_STATUSES = ['Pending', 'Approved', 'Denied', 'Cancelled']
EMPLOYMENT_TYPES = ['Full-time', 'Part-time', 'Seasonal', 'Contractor']
PAY_TYPES = ['Hourly', 'Salary']
EMP_STATUSES = ['Active', 'On leave', 'Terminated']
# Seeded once when hr_holidays has no rows for 2027. Admins can add or remove days after that.
HOLIDAYS_2027 = [
    ('2027-01-01', "New Year's Day"),
    ('2027-05-31', 'Memorial Day'),
    ('2027-07-05', 'Independence Day Observed'),
    ('2027-09-06', 'Labor Day'),
    ('2027-11-25', 'Thanksgiving'),
    ('2027-11-26', 'Day After Thanksgiving'),
    ('2027-12-24', 'Christmas Eve'),
    ('2027-12-25', 'Christmas Day'),
    ('2027-12-26', 'Company Holiday'),
    ('2027-12-27', 'Company Holiday'),
    ('2027-12-28', 'Company Holiday'),
    ('2027-12-29', 'Company Holiday'),
    ('2027-12-30', 'Company Holiday'),
    ('2027-12-31', "New Year's Eve"),
]
PLACEHOLDER_USERNAMES = frozenset(f'tech{i}' for i in range(1, 6))
PLACEHOLDER_NAMES = frozenset({'tech one', 'tech two', 'tech three', 'tech four', 'tech five'})
DOC_CATEGORIES = ['Policy', 'Handbook', 'Benefits', 'Pay stub', 'Tax form', 'Contract', 'Certification',
                  'Review', 'Other']
REQUEST_CATEGORIES = ['Question', 'Payroll', 'Benefits', 'Time off', 'Address or name change',
                      'Complaint or concern', 'Other']
NOTE_KINDS = ['Note', 'Review', 'Recognition', 'Coaching', 'Warning']
ALLOWED_EXT = {'.pdf', '.doc', '.docx', '.xls', '.xlsx', '.csv', '.txt', '.png', '.jpg', '.jpeg', '.heic', '.gif'}

ONBOARDING_ITEMS = [
    'Offer letter signed', 'Form I-9 completed (with ID checked)', 'Form W-4 completed',
    'Direct deposit form', 'Emergency contact on file', 'Employee handbook acknowledged',
    'Office App login created', 'Uniform / boots / PPE issued', 'Truck, keys and fuel card assigned',
    'Safety training completed', 'Added to Jobber', 'First-week check-in with manager']
OFFBOARDING_ITEMS = [
    'Final timesheet approved', 'Final paycheck scheduled', 'Truck, keys and fuel card returned',
    'Phone, tablet and tools returned', 'Uniform returned', 'Office App login removed',
    'Removed from Jobber', 'Benefits / COBRA notice sent', 'Exit conversation held']

# Fields an employee may change on their own record.
SELF_FIELDS = ['preferred_name', 'phone', 'personal_email', 'address', 'city', 'state', 'zip',
               'emergency_name', 'emergency_phone', 'emergency_relation', 'shirt_size']
ADMIN_FIELDS = SELF_FIELDS + ['first_name', 'last_name', 'email', 'birth_date', 'job_title', 'department',
                              'manager_id', 'employment_type', 'pay_type', 'pay_rate', 'hire_date', 'status',
                              'pto_days', 'sick_days', 'username', 'notes']
# What every employee can see about colleagues.
DIRECTORY_FIELDS = ['id', 'first_name', 'last_name', 'preferred_name', 'job_title', 'department', 'email', 'phone']


# ── basics ───────────────────────────────────────────────────────────────────

def _conn():
    c = sqlite3.connect(_cfg['db_path'], timeout=30)
    c.row_factory = sqlite3.Row
    return c


def _now():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _today():
    return date.today()


def _clean(v, limit=500):
    if v is None:
        return ''
    return str(v).strip()[:limit]


def _esc(v):
    return str(Markup.escape(v or ''))


def _parse_date(v):
    v = _clean(v, 20)
    if not v:
        return None
    try:
        return datetime.strptime(v, '%Y-%m-%d').date()
    except ValueError:
        return False


def weekdays_between(start, end, holidays=None):
    """Mon–Fri days from start to end, both inclusive, skipping company holidays."""
    holidays = holidays or ()
    n, d = 0, start
    while d <= end:
        if d.weekday() < 5 and d not in holidays:
            n += 1
        d += timedelta(days=1)
    return n


def _is_placeholder_login(username, full_name=''):
    return ((username or '').strip().lower() in PLACEHOLDER_USERNAMES
            or (full_name or '').strip().lower() in PLACEHOLDER_NAMES)


def init_db():
    c = _conn()
    c.executescript('''
    CREATE TABLE IF NOT EXISTS hr_employees (
        id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT,
        first_name TEXT, last_name TEXT, preferred_name TEXT, email TEXT, phone TEXT, personal_email TEXT,
        address TEXT, city TEXT, state TEXT, zip TEXT, birth_date TEXT, shirt_size TEXT,
        emergency_name TEXT, emergency_phone TEXT, emergency_relation TEXT,
        job_title TEXT, department TEXT, manager_id INTEGER, employment_type TEXT DEFAULT 'Full-time',
        pay_type TEXT DEFAULT 'Hourly', pay_rate REAL, hire_date TEXT, status TEXT DEFAULT 'Active',
        termination_date TEXT, termination_reason TEXT, rehire_eligible INTEGER DEFAULT 1,
        pto_days REAL DEFAULT 10, sick_days REAL DEFAULT 5, notes TEXT,
        created_at TEXT, updated_at TEXT);
    CREATE UNIQUE INDEX IF NOT EXISTS hr_employees_username ON hr_employees(LOWER(username))
        WHERE username IS NOT NULL AND username != '';
    CREATE TABLE IF NOT EXISTS hr_leave (
        id INTEGER PRIMARY KEY AUTOINCREMENT, employee_id INTEGER NOT NULL, type TEXT, start_date TEXT,
        end_date TEXT, half_day INTEGER DEFAULT 0, days REAL, note TEXT, status TEXT DEFAULT 'Pending',
        decided_by TEXT, decided_at TEXT, decision_note TEXT, created_by TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS hr_documents (
        id INTEGER PRIMARY KEY AUTOINCREMENT, employee_id INTEGER, title TEXT, category TEXT,
        filename TEXT, stored_name TEXT, requires_ack INTEGER DEFAULT 0, visible_to_employee INTEGER DEFAULT 1,
        uploaded_by TEXT, uploaded_at TEXT);
    CREATE TABLE IF NOT EXISTS hr_acks (
        document_id INTEGER, employee_id INTEGER, acked_at TEXT, PRIMARY KEY (document_id, employee_id));
    CREATE TABLE IF NOT EXISTS hr_certs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, employee_id INTEGER, name TEXT, number TEXT,
        issued TEXT, expires TEXT, notes TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS hr_announcements (
        id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, body TEXT, pinned INTEGER DEFAULT 0,
        author TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS hr_requests (
        id INTEGER PRIMARY KEY AUTOINCREMENT, employee_id INTEGER, category TEXT, subject TEXT, body TEXT,
        confidential INTEGER DEFAULT 0, status TEXT DEFAULT 'Open', reply TEXT, replied_by TEXT,
        replied_at TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS hr_notes (
        id INTEGER PRIMARY KEY AUTOINCREMENT, employee_id INTEGER, kind TEXT, title TEXT, body TEXT,
        shared INTEGER DEFAULT 0, author TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS hr_checklist (
        id INTEGER PRIMARY KEY AUTOINCREMENT, employee_id INTEGER, kind TEXT, item TEXT,
        done INTEGER DEFAULT 0, done_by TEXT, done_at TEXT, sort INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS hr_admins (username TEXT PRIMARY KEY, added_by TEXT, added_at TEXT);
    CREATE TABLE IF NOT EXISTS hr_audit (
        id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, actor TEXT, action TEXT, detail TEXT);
    CREATE TABLE IF NOT EXISTS hr_holidays (
        id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT NOT NULL UNIQUE, name TEXT NOT NULL, year INTEGER NOT NULL);
    CREATE INDEX IF NOT EXISTS hr_holidays_year ON hr_holidays(year);
    ''')
    _seed_holidays(c)
    c.commit()
    c.close()
    os.makedirs(_files_dir(), exist_ok=True)


def _seed_holidays(c):
    """Preload 2027 company holidays when that year has none yet."""
    if c.execute("SELECT COUNT(*) FROM hr_holidays WHERE year=2027").fetchone()[0]:
        return
    for d, name in HOLIDAYS_2027:
        c.execute("INSERT OR IGNORE INTO hr_holidays (date, name, year) VALUES (?, ?, 2027)", (d, name))


def _holiday_dates(c, start=None, end=None):
    sql, args = "SELECT date FROM hr_holidays", []
    if start and end:
        sql += " WHERE date>=? AND date<=?"
        args = [start.isoformat() if hasattr(start, 'isoformat') else str(start),
                end.isoformat() if hasattr(end, 'isoformat') else str(end)]
    out = set()
    for (v,) in c.execute(sql, args):
        d = _parse_date(v)
        if d:
            out.add(d)
    return out


def _leave_days_in_range(row, start, end, holidays):
    """Work days of a leave request that fall between start and end (inclusive)."""
    rs, re = _parse_date(row['start_date']), _parse_date(row['end_date'])
    if not rs or not re:
        return 0.0
    s, e = max(rs, start), min(re, end)
    if e < s:
        return 0.0
    if row['half_day'] and rs == re:
        return 0.5 if start <= rs <= end and rs.weekday() < 5 and rs not in holidays else 0.0
    return float(weekdays_between(s, e, holidays))


def _files_dir():
    return os.path.join(_cfg['data_dir'], 'hr_files')


def _audit(c, action, detail=''):
    c.execute("INSERT INTO hr_audit (at, actor, action, detail) VALUES (?, ?, ?, ?)",
              (_now(), session.get('username', '?'), action, _clean(detail, 1000)))


# ── access ───────────────────────────────────────────────────────────────────

def _listed_admins(c=None):
    own = c is None
    c = c or _conn()
    try:
        names = {r[0].lower() for r in c.execute("SELECT username FROM hr_admins")}
    finally:
        if own:
            c.close()
    return names | HR_ADMINS_ENV


def hr_allowed():
    return 'username' in session and session.get('role') in STAFF_ROLES


def hr_admin():
    if not hr_allowed():
        return False
    role = session.get('role')
    if role == 'admin':
        return True
    listed = _listed_admins()
    if listed:
        return session['username'].lower() in listed
    return role == 'office'


def _admin_emails():
    """Email addresses of everyone who is an HR admin (for notifications)."""
    c = _conn()
    try:
        listed = _listed_admins(c)
        rows = c.execute("SELECT username, role, email FROM users WHERE email IS NOT NULL AND email != ''").fetchall()
    finally:
        c.close()
    out = []
    for r in rows:
        u = (r['username'] or '').lower()
        if r['role'] == 'admin' or (u in listed if listed else r['role'] == 'office'):
            out.append(r['email'])
    return sorted(set(out))


def _notify(to, subject, body):
    """Best-effort email in the background; HR never fails because mail did."""
    fn = _cfg.get('notify')
    if not fn or not to:
        return
    recipients = [to] if isinstance(to, str) else list(to)
    html = ('<html><body style="font-family:Arial,sans-serif;color:#0F172A;padding:16px">'
            '<div style="max-width:600px;margin:0 auto;background:#F8FAFC;padding:24px;border-radius:10px">'
            f'<h2 style="color:#1E3A8A;margin-top:0">{_esc(subject)}</h2>{body}'
            f'<p style="margin-top:24px"><a href="{_esc(_cfg.get("website_url", ""))}/hr" '
            'style="background:#2563EB;color:#fff;padding:10px 18px;border-radius:6px;text-decoration:none">'
            'Open HR</a></p></div></body></html>')

    def run():
        for r in recipients:
            try:
                fn(r, subject, html)
            except Exception as e:  # pragma: no cover
                print(f"⚠ HR email to {r} failed: {e}")
    if _cfg.get('sync_mail'):
        run()
    else:
        threading.Thread(target=run, daemon=True).start()


def _deny():
    return jsonify({'success': False, 'error': 'Only HR admins can do that.'}), 403


def _bad(msg, code=400):
    return jsonify({'success': False, 'error': msg}), code


def _need_login():
    if not hr_allowed():
        return jsonify({'success': False, 'error': 'Please sign in again.'}), 401
    return None


# ── employees ────────────────────────────────────────────────────────────────

def _emp_dict(row, admin=False):
    d = dict(row)
    d['name'] = display_name(d)
    if not admin:
        for k in ('pay_rate', 'pay_type', 'notes', 'termination_reason', 'rehire_eligible'):
            d.pop(k, None)
    return d


def display_name(d):
    first = d.get('preferred_name') or d.get('first_name') or ''
    return (f"{first} {d.get('last_name') or ''}".strip()) or d.get('username') or 'Employee'


def _split_name(full):
    parts = (full or '').strip().split(' ', 1)
    return parts[0], (parts[1] if len(parts) > 1 else '')


def _employee_for_user(c, create=True):
    """The current login's employee record; made from the login on first visit."""
    username = session.get('username', '')
    row = c.execute("SELECT * FROM hr_employees WHERE LOWER(username)=?", (username.lower(),)).fetchone()
    if row or not create:
        return row
    u = c.execute("SELECT full_name, email, role, tech_type, created_date FROM users WHERE LOWER(username)=?",
                  (username.lower(),)).fetchone()
    first, last = _split_name((u['full_name'] if u else '') or session.get('full_name') or username)
    title = ''
    dept = ''
    if u:
        if u['role'] == 'technician':
            title = 'Install Technician' if u['tech_type'] == 'install' else 'Service Technician'
            dept = 'Installation' if u['tech_type'] == 'install' else 'Service'
        elif u['role'] in ('office', 'admin'):
            dept = 'Office'
    c.execute("""INSERT INTO hr_employees (username, first_name, last_name, email, job_title, department,
                 status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, 'Active', ?, ?)""",
              (username, first, last, (u['email'] if u else '') or '', title, dept, _now(), _now()))
    c.commit()
    return c.execute("SELECT * FROM hr_employees WHERE LOWER(username)=?", (username.lower(),)).fetchone()


def _balances(c, emp, year=None):
    year = year or _today().year
    jan1, dec31 = date(year, 1, 1), date(year, 12, 31)
    holidays = _holiday_dates(c)
    rows = c.execute("""SELECT type, status, days, start_date, end_date, half_day FROM hr_leave
                        WHERE employee_id=? AND status IN ('Approved','Pending')
                        AND start_date<=? AND end_date>=?""",
                     (emp['id'], dec31.isoformat(), jan1.isoformat())).fetchall()
    used = {'pto': 0.0, 'sick': 0.0, 'other': 0.0}
    pending = {'pto': 0.0, 'sick': 0.0, 'other': 0.0}
    for r in rows:
        bucket = 'pto' if r['type'] in PTO_TYPES else 'sick' if r['type'] == 'Sick' else 'other'
        (used if r['status'] == 'Approved' else pending)[bucket] += _leave_days_in_range(r, jan1, dec31, holidays)
    pto, sick = float(emp['pto_days'] or 0), float(emp['sick_days'] or 0)
    return {'year': year,
            'pto': {'allowed': pto, 'used': used['pto'], 'pending': pending['pto'], 'left': pto - used['pto']},
            'sick': {'allowed': sick, 'used': used['sick'], 'pending': pending['sick'], 'left': sick - used['sick']},
            'other_used': used['other']}


def _validate_employee(data, partial=False, c=None, emp_id=None):
    out, errors = {}, []
    for k in ADMIN_FIELDS:
        if k not in data:
            continue
        v = data[k]
        if k in ('birth_date', 'hire_date'):
            d = _parse_date(v)
            if d is False:
                errors.append(f'{k.replace("_", " ").capitalize()} must be a real date')
                continue
            out[k] = d.isoformat() if d else None
        elif k in ('pay_rate', 'pto_days', 'sick_days'):
            if v in (None, ''):
                out[k] = None if k == 'pay_rate' else 0
                continue
            try:
                out[k] = round(float(v), 2)
                if out[k] < 0:
                    raise ValueError
            except (TypeError, ValueError):
                errors.append(f'{k.replace("_", " ").capitalize()} must be a number')
        elif k == 'manager_id':
            out[k] = int(v) if str(v or '').isdigit() else None
            if out[k] and emp_id and out[k] == emp_id:
                errors.append('Someone cannot be their own manager')
        elif k == 'employment_type':
            out[k] = v if v in EMPLOYMENT_TYPES else 'Full-time'
        elif k == 'pay_type':
            out[k] = v if v in PAY_TYPES else 'Hourly'
        elif k == 'status':
            out[k] = v if v in EMP_STATUSES else 'Active'
        elif k == 'username':
            out[k] = _clean(v, 80).lower() or None
        elif k == 'notes':
            out[k] = _clean(v, 5000)
        else:
            out[k] = _clean(v, 200)
    if not partial and not (out.get('first_name') or out.get('last_name')):
        errors.append('A first or last name is required')
    for k in ('email', 'personal_email'):
        if out.get(k) and not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', out[k]):
            errors.append(f'{"Work" if k == "email" else "Personal"} email does not look right')
    if c is not None and out.get('username'):
        row = c.execute("SELECT id FROM hr_employees WHERE LOWER(username)=? AND id != ?",
                        (out['username'], emp_id or 0)).fetchone()
        if row:
            errors.append(f'Login "{out["username"]}" is already linked to another employee')
    return out, errors


def _employee_detail(c, emp_id):
    emp = c.execute("SELECT * FROM hr_employees WHERE id=?", (emp_id,)).fetchone()
    if not emp:
        return None
    d = _emp_dict(emp, admin=True)
    if emp['manager_id']:
        m = c.execute("SELECT * FROM hr_employees WHERE id=?", (emp['manager_id'],)).fetchone()
        d['manager_name'] = display_name(dict(m)) if m else ''
    d['balances'] = _balances(c, emp)
    d['leave'] = [dict(r) for r in c.execute(
        "SELECT * FROM hr_leave WHERE employee_id=? ORDER BY start_date DESC", (emp_id,))]
    d['documents'] = [dict(r) for r in c.execute(
        "SELECT * FROM hr_documents WHERE employee_id=? ORDER BY uploaded_at DESC", (emp_id,))]
    d['certs'] = [_cert_dict(r) for r in c.execute(
        "SELECT * FROM hr_certs WHERE employee_id=? ORDER BY expires", (emp_id,))]
    d['notes_log'] = [dict(r) for r in c.execute(
        "SELECT * FROM hr_notes WHERE employee_id=? ORDER BY created_at DESC", (emp_id,))]
    d['checklist'] = [dict(r) for r in c.execute(
        "SELECT * FROM hr_checklist WHERE employee_id=? ORDER BY kind, sort, id", (emp_id,))]
    d['acks_missing'] = [dict(r) for r in c.execute(
        """SELECT d.id, d.title FROM hr_documents d WHERE d.employee_id IS NULL AND d.requires_ack=1
           AND NOT EXISTS (SELECT 1 FROM hr_acks a WHERE a.document_id=d.id AND a.employee_id=?)""", (emp_id,))]
    d['has_login'] = bool(emp['username'] and c.execute(
        "SELECT 1 FROM users WHERE LOWER(username)=?", (emp['username'].lower(),)).fetchone())
    return d


def _cert_dict(r):
    d = dict(r)
    exp = _parse_date(d.get('expires'))
    d['days_left'] = (exp - _today()).days if exp else None
    d['state'] = ('none' if exp is None else 'expired' if d['days_left'] < 0
                  else 'soon' if d['days_left'] <= 60 else 'ok')
    return d


def _add_checklist(c, emp_id, kind):
    items = ONBOARDING_ITEMS if kind == 'Onboarding' else OFFBOARDING_ITEMS
    have = {r[0] for r in c.execute("SELECT item FROM hr_checklist WHERE employee_id=? AND kind=?", (emp_id, kind))}
    for i, item in enumerate(items):
        if item not in have:
            c.execute("INSERT INTO hr_checklist (employee_id, kind, item, sort) VALUES (?, ?, ?, ?)",
                      (emp_id, kind, item, i))


# ── page ─────────────────────────────────────────────────────────────────────

@bp.route('/hr')
def page():
    if not hr_allowed():
        return redirect('/login?next=/hr')
    from hr_page import HR_TEMPLATE
    return render_template_string(HR_TEMPLATE, is_admin=hr_admin(), full_name=session.get('full_name') or
                                  session['username'], username=session['username'],
                                  leave_types=LEAVE_TYPES, request_categories=REQUEST_CATEGORIES,
                                  employment_types=EMPLOYMENT_TYPES, pay_types=PAY_TYPES, emp_statuses=EMP_STATUSES,
                                  doc_categories=DOC_CATEGORIES, note_kinds=NOTE_KINDS)


# ── employee side ────────────────────────────────────────────────────────────

@bp.route('/hr/api/me')
def api_me():
    if (r := _need_login()):
        return r
    c = _conn()
    try:
        emp = _employee_for_user(c)
        eid = emp['id']
        me = _emp_dict(emp)
        if emp['manager_id']:
            m = c.execute("SELECT * FROM hr_employees WHERE id=?", (emp['manager_id'],)).fetchone()
            me['manager_name'] = display_name(dict(m)) if m else ''
        docs = [dict(r) for r in c.execute(
            """SELECT d.*, a.acked_at FROM hr_documents d
               LEFT JOIN hr_acks a ON a.document_id=d.id AND a.employee_id=?
               WHERE (d.employee_id IS NULL OR (d.employee_id=? AND d.visible_to_employee=1))
               ORDER BY d.employee_id IS NOT NULL, d.uploaded_at DESC""", (eid, eid))]
        for d in docs:
            d.pop('stored_name', None)
            d['mine'] = d['employee_id'] is not None
        return jsonify({
            'success': True, 'is_admin': hr_admin(), 'me': me, 'balances': _balances(c, emp),
            'leave': [dict(r) for r in c.execute(
                "SELECT * FROM hr_leave WHERE employee_id=? ORDER BY start_date DESC LIMIT 100", (eid,))],
            'documents': docs,
            'to_acknowledge': sum(1 for d in docs if d['requires_ack'] and not d['acked_at'] and not d['mine']),
            'certs': [_cert_dict(r) for r in c.execute(
                "SELECT * FROM hr_certs WHERE employee_id=? ORDER BY expires", (eid,))],
            'requests': [dict(r) for r in c.execute(
                "SELECT * FROM hr_requests WHERE employee_id=? ORDER BY created_at DESC LIMIT 50", (eid,))],
            'reviews': [dict(r) for r in c.execute(
                "SELECT id, kind, title, body, author, created_at FROM hr_notes WHERE employee_id=? AND shared=1 "
                "ORDER BY created_at DESC", (eid,))],
            'announcements': [dict(r) for r in c.execute(
                "SELECT * FROM hr_announcements ORDER BY pinned DESC, created_at DESC LIMIT 20")],
            'whos_off': _whos_off(c),
        })
    finally:
        c.close()


def _whos_off(c, day=None):
    day = (day or _today()).isoformat()
    rows = c.execute("""SELECT e.*, l.type, l.end_date FROM hr_leave l JOIN hr_employees e ON e.id=l.employee_id
                        WHERE l.status='Approved' AND l.start_date<=? AND l.end_date>=? ORDER BY e.first_name""",
                     (day, day)).fetchall()
    # Everyone sees who's out, not why: sick/bereavement show as "Out".
    return [{'name': display_name(dict(r)), 'until': r['end_date'],
             'type': r['type'] if hr_admin() else 'Out'} for r in rows]


@bp.route('/hr/api/me/profile', methods=['POST'])
def api_me_profile():
    if (r := _need_login()):
        return r
    data = request.get_json(silent=True) or {}
    upd, errors = _validate_employee({k: data[k] for k in SELF_FIELDS if k in data}, partial=True)
    if errors:
        return _bad('; '.join(errors))
    c = _conn()
    try:
        emp = _employee_for_user(c)
        if upd:
            sets = ', '.join(f'{k}=?' for k in upd)
            c.execute(f"UPDATE hr_employees SET {sets}, updated_at=? WHERE id=?", (*upd.values(), _now(), emp['id']))
            _audit(c, 'profile.self_update', f"{display_name(dict(emp))}: {', '.join(upd)}")
            c.commit()
        return jsonify({'success': True})
    finally:
        c.close()


def _make_leave(c, emp, data, actor, admin=False):
    typ = data.get('type') if data.get('type') in LEAVE_TYPES else None
    start, end = _parse_date(data.get('start_date')), _parse_date(data.get('end_date') or data.get('start_date'))
    if not typ:
        return None, 'Pick a type of time off'
    if not start or not end:
        return None, 'Pick real start and end dates'
    if end < start:
        return None, 'The end date is before the start date'
    if (end - start).days > 366:
        return None, 'That is more than a year - split it into shorter requests'
    if not admin and end < _today() - timedelta(days=30) and typ != 'Sick':
        return None, 'That date is more than 30 days ago - ask HR to add it'
    half = 1 if data.get('half_day') and start == end else 0
    holidays = _holiday_dates(c, start, end)
    if half:
        if start.weekday() >= 5 or start in holidays:
            return None, 'That date falls on a weekend or company holiday'
        days = 0.5
    else:
        days = float(weekdays_between(start, end, holidays))
        if days == 0:
            return None, 'Those dates fall on a weekend or company holiday'
    clash = c.execute("""SELECT id FROM hr_leave WHERE employee_id=? AND status IN ('Pending','Approved')
                         AND start_date<=? AND end_date>=?""", (emp['id'], end.isoformat(), start.isoformat())).fetchone()
    if clash:
        return None, 'You already have time off on some of those days'
    status = 'Pending'
    if admin and data.get('approve'):
        status = 'Approved'
    cur = c.execute("""INSERT INTO hr_leave (employee_id, type, start_date, end_date, half_day, days, note, status,
                       decided_by, decided_at, created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (emp['id'], typ, start.isoformat(), end.isoformat(), half, days, _clean(data.get('note'), 500),
                     status, actor if status == 'Approved' else None, _now() if status == 'Approved' else None,
                     actor, _now()))
    return cur.lastrowid, None


def _fmt_range(r):
    s, e = r['start_date'], r['end_date']
    return s if s == e else f'{s} to {e}'


@bp.route('/hr/api/me/leave', methods=['POST'])
def api_me_leave():
    if (r := _need_login()):
        return r
    data = request.get_json(silent=True) or {}
    c = _conn()
    try:
        emp = _employee_for_user(c)
        lid, err = _make_leave(c, emp, data, session['username'])
        if err:
            return _bad(err)
        row = c.execute("SELECT * FROM hr_leave WHERE id=?", (lid,)).fetchone()
        _audit(c, 'leave.request', f"{display_name(dict(emp))} {row['type']} {_fmt_range(row)} ({row['days']} days)")
        c.commit()
    finally:
        c.close()
    _notify(_admin_emails(), f"Time-off request: {display_name(dict(emp))}",
            f"<p><strong>{_esc(display_name(dict(emp)))}</strong> asked for <strong>{_esc(row['type'])}</strong> "
            f"on {_esc(_fmt_range(row))} ({row['days']:g} work day{'s' if row['days'] != 1 else ''}).</p>"
            + (f"<p>Note: {_esc(row['note'])}</p>" if row['note'] else ''))
    return jsonify({'success': True, 'id': lid})


@bp.route('/hr/api/me/leave/<int:lid>/cancel', methods=['POST'])
def api_me_leave_cancel(lid):
    if (r := _need_login()):
        return r
    c = _conn()
    try:
        emp = _employee_for_user(c)
        row = c.execute("SELECT * FROM hr_leave WHERE id=? AND employee_id=?", (lid, emp['id'])).fetchone()
        if not row:
            return _bad('Request not found', 404)
        if row['status'] not in ('Pending', 'Approved'):
            return _bad('That request is already closed')
        if row['status'] == 'Approved' and row['start_date'] < _today().isoformat():
            return _bad('That time off has started - ask HR to change it')
        c.execute("UPDATE hr_leave SET status='Cancelled', decided_by=?, decided_at=? WHERE id=?",
                  (session['username'], _now(), lid))
        _audit(c, 'leave.cancel', f"{display_name(dict(emp))} cancelled {_fmt_range(row)}")
        c.commit()
    finally:
        c.close()
    if row['status'] == 'Approved':
        _notify(_admin_emails(), f"Time off cancelled: {display_name(dict(emp))}",
                f"<p>{_esc(display_name(dict(emp)))} cancelled approved {_esc(row['type'])} on {_esc(_fmt_range(row))}.</p>")
    return jsonify({'success': True})


@bp.route('/hr/api/me/requests', methods=['POST'])
def api_me_request():
    if (r := _need_login()):
        return r
    data = request.get_json(silent=True) or {}
    subject, body = _clean(data.get('subject'), 200), _clean(data.get('body'), 5000)
    if not subject or not body:
        return _bad('Add a subject and a message')
    cat = data.get('category') if data.get('category') in REQUEST_CATEGORIES else 'Question'
    conf = 1 if data.get('confidential') else 0
    c = _conn()
    try:
        emp = _employee_for_user(c)
        cur = c.execute("""INSERT INTO hr_requests (employee_id, category, subject, body, confidential, created_at)
                           VALUES (?,?,?,?,?,?)""", (emp['id'], cat, subject, body, conf, _now()))
        _audit(c, 'request.create', f"#{cur.lastrowid} {cat}")
        c.commit()
    finally:
        c.close()
    # Confidential ones don't put the message in an email.
    _notify(_admin_emails(), f"New HR request: {cat}",
            f"<p>{_esc(display_name(dict(emp)))} sent an HR request: <strong>{_esc(subject)}</strong>.</p>"
            + ('<p><em>Marked confidential - read it in the app.</em></p>' if conf else f"<p>{_esc(body)}</p>"))
    return jsonify({'success': True})


@bp.route('/hr/api/me/ack/<int:doc_id>', methods=['POST'])
def api_me_ack(doc_id):
    if (r := _need_login()):
        return r
    c = _conn()
    try:
        emp = _employee_for_user(c)
        doc = c.execute("SELECT * FROM hr_documents WHERE id=? AND employee_id IS NULL", (doc_id,)).fetchone()
        if not doc:
            return _bad('Document not found', 404)
        c.execute("INSERT OR IGNORE INTO hr_acks (document_id, employee_id, acked_at) VALUES (?,?,?)",
                  (doc_id, emp['id'], _now()))
        _audit(c, 'document.ack', f"{display_name(dict(emp))} acknowledged '{doc['title']}'")
        c.commit()
        return jsonify({'success': True})
    finally:
        c.close()


@bp.route('/hr/api/directory')
def api_directory():
    if (r := _need_login()):
        return r
    c = _conn()
    try:
        rows = c.execute("SELECT * FROM hr_employees WHERE status != 'Terminated' ORDER BY first_name, last_name")
        out = []
        for r in rows:
            d = {k: r[k] for k in DIRECTORY_FIELDS}
            d['name'] = display_name(d)
            out.append(d)
        return jsonify({'success': True, 'people': out})
    finally:
        c.close()


@bp.route('/hr/files/<int:doc_id>')
def download(doc_id):
    if not hr_allowed():
        return redirect('/login?next=/hr')
    c = _conn()
    try:
        doc = c.execute("SELECT * FROM hr_documents WHERE id=?", (doc_id,)).fetchone()
        if not doc:
            return 'Not found', 404
        if not hr_admin():
            emp = _employee_for_user(c)
            ok = doc['employee_id'] is None or (doc['employee_id'] == emp['id'] and doc['visible_to_employee'])
            if not ok:
                return 'Not found', 404
    finally:
        c.close()
    path = os.path.join(_files_dir(), doc['stored_name'])
    if not os.path.isfile(path):
        return 'The file is missing', 404
    return send_file(path, as_attachment=request.args.get('dl') == '1', download_name=doc['filename'])


# ── admin side ───────────────────────────────────────────────────────────────

def _admin_guard():
    if not hr_allowed():
        return jsonify({'success': False, 'error': 'Please sign in again.'}), 401
    if not hr_admin():
        return _deny()
    return None


@bp.route('/hr/api/admin/overview')
def api_admin_overview():
    if (r := _admin_guard()):
        return r
    c = _conn()
    try:
        today = _today()
        emps = [dict(r) for r in c.execute("SELECT * FROM hr_employees")]
        active = [e for e in emps if e['status'] != 'Terminated']
        by_dept = {}
        for e in active:
            by_dept[e['department'] or 'Unassigned'] = by_dept.get(e['department'] or 'Unassigned', 0) + 1
        upcoming = []
        for e in active:
            for kind, field in (('Birthday', 'birth_date'), ('Work anniversary', 'hire_date')):
                d = _parse_date(e.get(field))
                if not d:
                    continue
                try:
                    nxt = d.replace(year=today.year)
                except ValueError:          # Feb 29
                    nxt = date(today.year, 3, 1)
                if nxt < today:
                    nxt = nxt.replace(year=today.year + 1) if not (nxt.month == 2 and nxt.day == 29) else date(today.year + 1, 3, 1)
                days = (nxt - today).days
                if days <= 30 and not (kind == 'Work anniversary' and nxt.year == d.year):
                    years = nxt.year - d.year
                    upcoming.append({'name': display_name(e), 'kind': kind, 'date': nxt.isoformat(), 'in_days': days,
                                     'years': years if kind == 'Work anniversary' else None})
        upcoming.sort(key=lambda u: u['in_days'])
        pending = [dict(r) for r in c.execute(
            """SELECT l.*, e.first_name, e.last_name, e.preferred_name FROM hr_leave l
               JOIN hr_employees e ON e.id=l.employee_id WHERE l.status='Pending' ORDER BY l.start_date""")]
        for p in pending:
            p['name'] = display_name(p)
        certs = [_cert_dict(r) | {'cert_name': r['name'], 'name': display_name(dict(r))} for r in c.execute(
            """SELECT c.*, e.first_name, e.last_name, e.preferred_name, e.username FROM hr_certs c
               JOIN hr_employees e ON e.id=c.employee_id WHERE e.status != 'Terminated'
               AND c.expires IS NOT NULL AND c.expires != '' ORDER BY c.expires""")]
        certs = [x for x in certs if x['state'] in ('expired', 'soon')]
        onboarding = [dict(r) for r in c.execute(
            """SELECT e.id, e.first_name, e.last_name, e.preferred_name, k.kind,
                      SUM(k.done) AS done, COUNT(*) AS total FROM hr_checklist k
               JOIN hr_employees e ON e.id=k.employee_id GROUP BY e.id, k.kind HAVING SUM(k.done) < COUNT(*)""")]
        for o in onboarding:
            o['name'] = display_name(o)
        missing_ec = [display_name(e) for e in active if not e.get('emergency_phone')]
        return jsonify({
            'success': True,
            'headcount': len(active), 'by_dept': by_dept,
            'new_hires_90': sum(1 for e in active if (d := _parse_date(e.get('hire_date'))) and d >= today - timedelta(days=90)),
            'pending_leave': pending,
            'open_requests': c.execute("SELECT COUNT(*) FROM hr_requests WHERE status='Open'").fetchone()[0],
            'certs': certs, 'upcoming': upcoming, 'checklists': onboarding,
            'missing_emergency': missing_ec, 'whos_off': _whos_off(c),
            'whos_off_week': _whos_off_range(c, today, today + timedelta(days=6)),
        })
    finally:
        c.close()


def _whos_off_range(c, start, end):
    rows = c.execute("""SELECT l.*, e.first_name, e.last_name, e.preferred_name FROM hr_leave l
                        JOIN hr_employees e ON e.id=l.employee_id WHERE l.status='Approved'
                        AND l.start_date<=? AND l.end_date>=? ORDER BY l.start_date""",
                     (end.isoformat(), start.isoformat())).fetchall()
    return [{'name': display_name(dict(r)), 'type': r['type'], 'start_date': r['start_date'],
             'end_date': r['end_date'], 'days': r['days']} for r in rows]


@bp.route('/hr/api/admin/employees')
def api_admin_employees():
    if (r := _admin_guard()):
        return r
    c = _conn()
    try:
        rows = [dict(r) for r in c.execute("SELECT * FROM hr_employees ORDER BY status='Terminated', first_name, last_name")]
        names = {r['id']: display_name(r) for r in rows}
        logins = {r[0].lower() for r in c.execute("SELECT username FROM users")}
        for r in rows:
            r['name'] = names[r['id']]
            r['manager_name'] = names.get(r['manager_id'], '')
            r['has_login'] = bool(r['username'] and r['username'].lower() in logins)
        unlinked = [dict(r) for r in c.execute(
            """SELECT username, full_name, role, email FROM users WHERE role IN ('office','admin','technician')
               AND LOWER(username) NOT IN (SELECT LOWER(username) FROM hr_employees WHERE username IS NOT NULL)
               ORDER BY full_name""") if not _is_placeholder_login(r['username'], r['full_name'])]
        return jsonify({'success': True, 'employees': rows, 'unlinked_logins': unlinked})
    finally:
        c.close()


@bp.route('/hr/api/admin/employees/<int:eid>')
def api_admin_employee(eid):
    if (r := _admin_guard()):
        return r
    c = _conn()
    try:
        d = _employee_detail(c, eid)
        if not d:
            return _bad('Employee not found', 404)
        return jsonify({'success': True, 'employee': d})
    finally:
        c.close()


@bp.route('/hr/api/admin/employees', methods=['POST'])
def api_admin_employee_create():
    if (r := _admin_guard()):
        return r
    data = request.get_json(silent=True) or {}
    c = _conn()
    try:
        upd, errors = _validate_employee(data, c=c)
        if errors:
            return _bad('; '.join(errors))
        upd.setdefault('status', 'Active')
        cols = ', '.join(upd)
        cur = c.execute(f"INSERT INTO hr_employees ({cols}, created_at, updated_at) VALUES "
                        f"({', '.join('?' * len(upd))}, ?, ?)", (*upd.values(), _now(), _now()))
        eid = cur.lastrowid
        if data.get('onboarding', True):
            _add_checklist(c, eid, 'Onboarding')
        _audit(c, 'employee.create', f"#{eid} {upd.get('first_name', '')} {upd.get('last_name', '')}")
        c.commit()
    finally:
        c.close()
    msg = 'Employee added'
    if data.get('create_login'):
        ok, info = _create_login_for(eid, data.get('login_role') or 'technician')
        msg += f'. {info}'
    return jsonify({'success': True, 'id': eid, 'message': msg})


@bp.route('/hr/api/admin/employees/<int:eid>', methods=['POST'])
def api_admin_employee_update(eid):
    if (r := _admin_guard()):
        return r
    data = request.get_json(silent=True) or {}
    c = _conn()
    try:
        emp = c.execute("SELECT * FROM hr_employees WHERE id=?", (eid,)).fetchone()
        if not emp:
            return _bad('Employee not found', 404)
        upd, errors = _validate_employee(data, partial=True, c=c, emp_id=eid)
        if errors:
            return _bad('; '.join(errors))
        changed = [k for k in upd if str(upd[k] if upd[k] is not None else '') != str(emp[k] if emp[k] is not None else '')]
        if changed:
            sets = ', '.join(f'{k}=?' for k in upd)
            c.execute(f"UPDATE hr_employees SET {sets}, updated_at=? WHERE id=?", (*upd.values(), _now(), eid))
            # Pay changes are logged with old and new values; everything else by field name.
            detail = ', '.join(f"{k}: {emp[k]} → {upd[k]}" if k in ('pay_rate', 'pay_type', 'job_title', 'status')
                               else k for k in changed)
            _audit(c, 'employee.update', f"{display_name(dict(emp))}: {detail}")
            c.commit()
        return jsonify({'success': True})
    finally:
        c.close()


@bp.route('/hr/api/admin/employees/<int:eid>/terminate', methods=['POST'])
def api_admin_terminate(eid):
    if (r := _admin_guard()):
        return r
    data = request.get_json(silent=True) or {}
    d = _parse_date(data.get('date')) or _today()
    c = _conn()
    try:
        emp = c.execute("SELECT * FROM hr_employees WHERE id=?", (eid,)).fetchone()
        if not emp:
            return _bad('Employee not found', 404)
        c.execute("""UPDATE hr_employees SET status='Terminated', termination_date=?, termination_reason=?,
                     rehire_eligible=?, updated_at=? WHERE id=?""",
                  (d.isoformat(), _clean(data.get('reason'), 1000), 1 if data.get('rehire_eligible', True) else 0,
                   _now(), eid))
        c.execute("UPDATE hr_leave SET status='Cancelled', decided_by=?, decided_at=? WHERE employee_id=? "
                  "AND status='Pending'", (session['username'], _now(), eid))
        _add_checklist(c, eid, 'Offboarding')
        _audit(c, 'employee.terminate', f"{display_name(dict(emp))} on {d.isoformat()}")
        c.commit()
    finally:
        c.close()
    msg = 'Marked as no longer employed. The offboarding checklist was added.'
    if data.get('disable_login') and emp['username'] and _cfg.get('disable_login'):
        ok, info = _cfg['disable_login'](emp['username'])
        msg += f' {info}'
    return jsonify({'success': True, 'message': msg})


@bp.route('/hr/api/admin/employees/<int:eid>/rehire', methods=['POST'])
def api_admin_rehire(eid):
    if (r := _admin_guard()):
        return r
    c = _conn()
    try:
        emp = c.execute("SELECT * FROM hr_employees WHERE id=?", (eid,)).fetchone()
        if not emp:
            return _bad('Employee not found', 404)
        c.execute("""UPDATE hr_employees SET status='Active', termination_date=NULL, termination_reason=NULL,
                     hire_date=?, updated_at=? WHERE id=?""", (_today().isoformat(), _now(), eid))
        c.execute("DELETE FROM hr_checklist WHERE employee_id=?", (eid,))
        _add_checklist(c, eid, 'Onboarding')
        _audit(c, 'employee.rehire', display_name(dict(emp)))
        c.commit()
        return jsonify({'success': True})
    finally:
        c.close()


def _create_login_for(eid, role):
    """Make (or reuse) an Office App login for an employee and email them a set-password link."""
    c = _conn()
    try:
        emp = c.execute("SELECT * FROM hr_employees WHERE id=?", (eid,)).fetchone()
    finally:
        c.close()
    if not emp:
        return False, 'Employee not found'
    if not _cfg.get('create_login'):
        return False, 'Logins cannot be made from HR on this server'
    username = (emp['username'] or '').strip().lower()
    if not username:
        base = re.sub(r'[^a-z0-9]', '', ((emp['first_name'] or '')[:1] + (emp['last_name'] or '')).lower()) or 'employee'
        username = base
        c = _conn()
        try:
            n = 2
            while c.execute("SELECT 1 FROM users WHERE LOWER(username)=?", (username,)).fetchone() or \
                    c.execute("SELECT 1 FROM hr_employees WHERE LOWER(username)=? AND id != ?", (username, eid)).fetchone():
                username = f'{base}{n}'
                n += 1
            c.execute("UPDATE hr_employees SET username=? WHERE id=?", (username, eid))
            c.commit()
        finally:
            c.close()
    role = role if role in STAFF_ROLES else 'technician'
    tech_type = 'install' if (emp['department'] or '').lower().startswith('install') else 'service'
    ok, info = _cfg['create_login'](username, display_name(dict(emp)), emp['email'] or '', role,
                                    tech_type if role == 'technician' else None)
    if not ok:
        return False, info
    if emp['email'] and _cfg.get('send_setup_link'):
        sent, smsg = _cfg['send_setup_link'](username)
        return True, f'Login "{username}" is ready. ' + (smsg if sent else f'The setup email did not send: {smsg}')
    return True, f'Login "{username}" is ready. Add a work email to send them a set-password link.'


@bp.route('/hr/api/admin/employees/<int:eid>/login', methods=['POST'])
def api_admin_login(eid):
    if (r := _admin_guard()):
        return r
    data = request.get_json(silent=True) or {}
    ok, info = _create_login_for(eid, data.get('role') or 'technician')
    c = _conn()
    try:
        _audit(c, 'employee.login', f"#{eid}: {info}")
        c.commit()
    finally:
        c.close()
    return jsonify({'success': ok, 'message': info, 'error': None if ok else info})


@bp.route('/hr/api/admin/import-logins', methods=['POST'])
def api_admin_import_logins():
    """Give staff logins that have no employee record one, filled from the login.

    Placeholder technician accounts (tech1–tech5 / Tech One–Tech Five) are skipped.
    Optional JSON/query filters: role=office|admin|technician, or office_only=true
    (office and admin logins only).
    """
    if (r := _admin_guard()):
        return r
    data = request.get_json(silent=True) or {}
    role = _clean(data.get('role') or request.args.get('role'), 40).lower()
    office_only = data.get('office_only') in (True, 1, '1', 'true', 'on') or \
        request.args.get('office_only') in ('1', 'true', 'on')
    if office_only:
        roles = ('office', 'admin')
    elif role in STAFF_ROLES:
        roles = (role,)
    elif role in ('', 'all', 'staff'):
        roles = STAFF_ROLES
    else:
        return _bad('Role must be office, admin or technician')
    placeholders = ','.join('?' * len(roles))
    c = _conn()
    try:
        rows = c.execute(f"""SELECT username, full_name, email, role, tech_type FROM users
                            WHERE role IN ({placeholders}) AND LOWER(username) NOT IN
                            (SELECT LOWER(username) FROM hr_employees WHERE username IS NOT NULL)""",
                         roles).fetchall()
        added, skipped = 0, 0
        for u in rows:
            if _is_placeholder_login(u['username'], u['full_name']):
                skipped += 1
                continue
            first, last = _split_name(u['full_name'] or u['username'])
            if u['role'] == 'technician':
                title = 'Install Technician' if u['tech_type'] == 'install' else 'Service Technician'
                dept = 'Installation' if u['tech_type'] == 'install' else 'Service'
            else:
                title, dept = '', 'Office'
            c.execute("""INSERT INTO hr_employees (username, first_name, last_name, email, job_title, department,
                         status, created_at, updated_at) VALUES (?,?,?,?,?,?,'Active',?,?)""",
                      (u['username'], first, last, u['email'] or '', title, dept, _now(), _now()))
            added += 1
        _audit(c, 'employee.import', f"{added} from logins" + (f", skipped {skipped} placeholder" if skipped else '')
               + (f" ({'office only' if office_only else role})" if (office_only or role) else ''))
        c.commit()
        return jsonify({'success': True, 'added': added, 'skipped': skipped})
    finally:
        c.close()


# time off (admin)

@bp.route('/hr/api/admin/leave')
def api_admin_leave():
    if (r := _admin_guard()):
        return r
    status = request.args.get('status', '')
    year = request.args.get('year', str(_today().year))
    sql = """SELECT l.*, e.first_name, e.last_name, e.preferred_name FROM hr_leave l
             JOIN hr_employees e ON e.id=l.employee_id WHERE l.start_date<=? AND l.end_date>=?"""
    args = [f'{year}-12-31', f'{year}-01-01']
    if status in LEAVE_STATUSES:
        sql += " AND l.status=?"
        args.append(status)
    sql += " ORDER BY l.status='Pending' DESC, l.start_date DESC"
    c = _conn()
    try:
        rows = [dict(r) for r in c.execute(sql, args)]
        for r in rows:
            r['name'] = display_name(r)
        bal = []
        for e in c.execute("SELECT * FROM hr_employees WHERE status != 'Terminated' ORDER BY first_name"):
            b = _balances(c, e, int(year) if year.isdigit() else None)
            bal.append({'id': e['id'], 'name': display_name(dict(e)), **b})
        return jsonify({'success': True, 'leave': rows, 'balances': bal})
    finally:
        c.close()


@bp.route('/hr/api/admin/leave', methods=['POST'])
def api_admin_leave_add():
    if (r := _admin_guard()):
        return r
    data = request.get_json(silent=True) or {}
    c = _conn()
    try:
        emp = c.execute("SELECT * FROM hr_employees WHERE id=?", (data.get('employee_id'),)).fetchone()
        if not emp:
            return _bad('Pick an employee')
        lid, err = _make_leave(c, emp, data, session['username'], admin=True)
        if err:
            return _bad(err)
        _audit(c, 'leave.add', f"{display_name(dict(emp))} #{lid}")
        c.commit()
        return jsonify({'success': True, 'id': lid})
    finally:
        c.close()


@bp.route('/hr/api/admin/leave/<int:lid>', methods=['POST'])
def api_admin_leave_decide(lid):
    if (r := _admin_guard()):
        return r
    data = request.get_json(silent=True) or {}
    status = data.get('status')
    if status not in ('Approved', 'Denied', 'Cancelled'):
        return _bad('Choose approve, deny or cancel')
    c = _conn()
    try:
        row = c.execute("""SELECT l.*, e.first_name, e.last_name, e.preferred_name, e.email, e.username
                           FROM hr_leave l JOIN hr_employees e ON e.id=l.employee_id WHERE l.id=?""", (lid,)).fetchone()
        if not row:
            return _bad('Request not found', 404)
        if row['status'] == status:
            return jsonify({'success': True})
        if row['status'] in ('Cancelled', 'Denied') and status != 'Approved':
            return _bad('That request is already closed')
        c.execute("UPDATE hr_leave SET status=?, decided_by=?, decided_at=?, decision_note=? WHERE id=?",
                  (status, session.get('full_name') or session['username'], _now(),
                   _clean(data.get('note'), 500), lid))
        _audit(c, f'leave.{status.lower()}', f"{display_name(dict(row))} {_fmt_range(row)}")
        email = row['email'] or (c.execute("SELECT email FROM users WHERE LOWER(username)=?",
                                           ((row['username'] or '').lower(),)).fetchone() or [None])[0]
        c.commit()
    finally:
        c.close()
    word = {'Approved': 'approved', 'Denied': 'not approved', 'Cancelled': 'cancelled'}[status]
    _notify(email, f"Your time off was {word}",
            f"<p>Your {_esc(row['type'])} on {_esc(_fmt_range(row))} was <strong>{word}</strong>.</p>"
            + (f"<p>Note from HR: {_esc(data.get('note'))}</p>" if data.get('note') else ''))
    return jsonify({'success': True})


# documents

@bp.route('/hr/api/admin/documents')
def api_admin_documents():
    if (r := _admin_guard()):
        return r
    c = _conn()
    try:
        active = c.execute("SELECT COUNT(*) FROM hr_employees WHERE status != 'Terminated'").fetchone()[0]
        docs = []
        for d in c.execute("SELECT * FROM hr_documents WHERE employee_id IS NULL ORDER BY uploaded_at DESC"):
            dd = dict(d)
            dd.pop('stored_name', None)
            acked = [dict(r) for r in c.execute(
                """SELECT e.id, e.first_name, e.last_name, e.preferred_name, a.acked_at FROM hr_acks a
                   JOIN hr_employees e ON e.id=a.employee_id WHERE a.document_id=? AND e.status != 'Terminated'""",
                (d['id'],))]
            dd['acked'] = [{'name': display_name(a), 'at': a['acked_at']} for a in acked]
            ids = {a['id'] for a in acked}
            dd['not_acked'] = [display_name(dict(e)) for e in c.execute(
                "SELECT * FROM hr_employees WHERE status != 'Terminated'") if e['id'] not in ids] if d['requires_ack'] else []
            dd['active'] = active
            docs.append(dd)
        return jsonify({'success': True, 'documents': docs})
    finally:
        c.close()


@bp.route('/hr/api/admin/documents', methods=['POST'])
def api_admin_document_upload():
    if (r := _admin_guard()):
        return r
    f = request.files.get('file')
    if not f or not f.filename:
        return _bad('Choose a file')
    name = secure_filename(f.filename) or 'document'
    ext = os.path.splitext(name)[1].lower()
    if ext not in ALLOWED_EXT:
        return _bad(f'{ext or "That file type"} is not accepted. Use PDF, Word, Excel, text or a photo.')
    eid = request.form.get('employee_id')
    eid = int(eid) if eid and eid.isdigit() else None
    title = _clean(request.form.get('title'), 200) or os.path.splitext(f.filename)[0]
    cat = request.form.get('category') if request.form.get('category') in DOC_CATEGORIES else 'Other'
    stored = f"{secrets.token_hex(12)}{ext}"
    f.save(os.path.join(_files_dir(), stored))
    c = _conn()
    try:
        if eid and not c.execute("SELECT 1 FROM hr_employees WHERE id=?", (eid,)).fetchone():
            os.remove(os.path.join(_files_dir(), stored))
            return _bad('Employee not found', 404)
        cur = c.execute("""INSERT INTO hr_documents (employee_id, title, category, filename, stored_name, requires_ack,
                           visible_to_employee, uploaded_by, uploaded_at) VALUES (?,?,?,?,?,?,?,?,?)""",
                        (eid, title, cat, name, stored,
                         1 if (request.form.get('requires_ack') in ('1', 'true', 'on') and not eid) else 0,
                         0 if request.form.get('visible_to_employee') in ('0', 'false') else 1,
                         session['username'], _now()))
        _audit(c, 'document.upload', f"'{title}'" + (f" for employee #{eid}" if eid else ' (company)'))
        c.commit()
        doc_id = cur.lastrowid
    finally:
        c.close()
    if not eid and request.form.get('announce') in ('1', 'true', 'on'):
        emails = _all_employee_emails()
        _notify(emails, f"New from HR: {title}",
                f"<p>A new {_esc(cat.lower())} was posted: <strong>{_esc(title)}</strong>."
                + (" Please read it and acknowledge it in the app." if request.form.get('requires_ack') in ('1', 'true', 'on') else '')
                + "</p>")
    return jsonify({'success': True, 'id': doc_id})


def _all_employee_emails():
    c = _conn()
    try:
        out = set()
        for r in c.execute("""SELECT e.email, u.email AS uemail FROM hr_employees e LEFT JOIN users u
                              ON LOWER(u.username)=LOWER(e.username) WHERE e.status != 'Terminated'"""):
            if r['email'] or r['uemail']:
                out.add(r['email'] or r['uemail'])
        return sorted(out)
    finally:
        c.close()


@bp.route('/hr/api/admin/documents/<int:doc_id>/delete', methods=['POST'])
def api_admin_document_delete(doc_id):
    if (r := _admin_guard()):
        return r
    c = _conn()
    try:
        doc = c.execute("SELECT * FROM hr_documents WHERE id=?", (doc_id,)).fetchone()
        if not doc:
            return _bad('Document not found', 404)
        c.execute("DELETE FROM hr_documents WHERE id=?", (doc_id,))
        c.execute("DELETE FROM hr_acks WHERE document_id=?", (doc_id,))
        _audit(c, 'document.delete', f"'{doc['title']}'")
        c.commit()
    finally:
        c.close()
    try:
        os.remove(os.path.join(_files_dir(), doc['stored_name']))
    except OSError:
        pass
    return jsonify({'success': True})


# certifications, notes, checklists

@bp.route('/hr/api/admin/certs', methods=['POST'])
def api_admin_cert_add():
    if (r := _admin_guard()):
        return r
    data = request.get_json(silent=True) or {}
    name = _clean(data.get('name'), 200)
    if not name:
        return _bad('Name the certification or license')
    issued, expires = _parse_date(data.get('issued')), _parse_date(data.get('expires'))
    if issued is False or expires is False:
        return _bad('Dates must be real dates')
    c = _conn()
    try:
        if not c.execute("SELECT 1 FROM hr_employees WHERE id=?", (data.get('employee_id'),)).fetchone():
            return _bad('Employee not found', 404)
        c.execute("INSERT INTO hr_certs (employee_id, name, number, issued, expires, notes, created_at) VALUES (?,?,?,?,?,?,?)",
                  (data.get('employee_id'), name, _clean(data.get('number'), 100),
                   issued.isoformat() if issued else None, expires.isoformat() if expires else None,
                   _clean(data.get('notes'), 500), _now()))
        _audit(c, 'cert.add', f"#{data.get('employee_id')} {name}")
        c.commit()
        return jsonify({'success': True})
    finally:
        c.close()


@bp.route('/hr/api/admin/certs/<int:cid>/delete', methods=['POST'])
def api_admin_cert_delete(cid):
    if (r := _admin_guard()):
        return r
    c = _conn()
    try:
        c.execute("DELETE FROM hr_certs WHERE id=?", (cid,))
        _audit(c, 'cert.delete', f"#{cid}")
        c.commit()
        return jsonify({'success': True})
    finally:
        c.close()


@bp.route('/hr/api/admin/notes', methods=['POST'])
def api_admin_note_add():
    if (r := _admin_guard()):
        return r
    data = request.get_json(silent=True) or {}
    body = _clean(data.get('body'), 10000)
    if not body:
        return _bad('Write the note first')
    kind = data.get('kind') if data.get('kind') in NOTE_KINDS else 'Note'
    c = _conn()
    try:
        emp = c.execute("SELECT * FROM hr_employees WHERE id=?", (data.get('employee_id'),)).fetchone()
        if not emp:
            return _bad('Employee not found', 404)
        shared = 1 if data.get('shared') else 0
        c.execute("INSERT INTO hr_notes (employee_id, kind, title, body, shared, author, created_at) VALUES (?,?,?,?,?,?,?)",
                  (emp['id'], kind, _clean(data.get('title'), 200), body, shared,
                   session.get('full_name') or session['username'], _now()))
        _audit(c, 'note.add', f"{kind} for {display_name(dict(emp))}" + (' (shared)' if shared else ''))
        email = emp['email']
        c.commit()
    finally:
        c.close()
    if shared:
        _notify(email, f"New {kind.lower()} from HR", f"<p>HR added a {_esc(kind.lower())} to your file. "
                "Open HR → My profile to read it.</p>")
    return jsonify({'success': True})


@bp.route('/hr/api/admin/notes/<int:nid>/delete', methods=['POST'])
def api_admin_note_delete(nid):
    if (r := _admin_guard()):
        return r
    c = _conn()
    try:
        c.execute("DELETE FROM hr_notes WHERE id=?", (nid,))
        _audit(c, 'note.delete', f"#{nid}")
        c.commit()
        return jsonify({'success': True})
    finally:
        c.close()


@bp.route('/hr/api/admin/checklist', methods=['POST'])
def api_admin_checklist_add():
    if (r := _admin_guard()):
        return r
    data = request.get_json(silent=True) or {}
    kind = data.get('kind') if data.get('kind') in ('Onboarding', 'Offboarding') else 'Onboarding'
    c = _conn()
    try:
        if not c.execute("SELECT 1 FROM hr_employees WHERE id=?", (data.get('employee_id'),)).fetchone():
            return _bad('Employee not found', 404)
        item = _clean(data.get('item'), 200)
        if item:
            c.execute("INSERT INTO hr_checklist (employee_id, kind, item, sort) VALUES (?,?,?,999)",
                      (data['employee_id'], kind, item))
        else:
            _add_checklist(c, data['employee_id'], kind)
        c.commit()
        return jsonify({'success': True})
    finally:
        c.close()


@bp.route('/hr/api/admin/checklist/<int:kid>/toggle', methods=['POST'])
def api_admin_checklist_toggle(kid):
    if (r := _admin_guard()):
        return r
    c = _conn()
    try:
        row = c.execute("SELECT * FROM hr_checklist WHERE id=?", (kid,)).fetchone()
        if not row:
            return _bad('Not found', 404)
        done = 0 if row['done'] else 1
        c.execute("UPDATE hr_checklist SET done=?, done_by=?, done_at=? WHERE id=?",
                  (done, session['username'] if done else None, _now() if done else None, kid))
        c.commit()
        return jsonify({'success': True, 'done': done})
    finally:
        c.close()


@bp.route('/hr/api/admin/checklist/<int:kid>/delete', methods=['POST'])
def api_admin_checklist_delete(kid):
    if (r := _admin_guard()):
        return r
    c = _conn()
    try:
        c.execute("DELETE FROM hr_checklist WHERE id=?", (kid,))
        c.commit()
        return jsonify({'success': True})
    finally:
        c.close()


# announcements

@bp.route('/hr/api/admin/announcements', methods=['POST'])
def api_admin_announce():
    if (r := _admin_guard()):
        return r
    data = request.get_json(silent=True) or {}
    title, body = _clean(data.get('title'), 200), _clean(data.get('body'), 5000)
    if not title:
        return _bad('Add a title')
    c = _conn()
    try:
        c.execute("INSERT INTO hr_announcements (title, body, pinned, author, created_at) VALUES (?,?,?,?,?)",
                  (title, body, 1 if data.get('pinned') else 0, session.get('full_name') or session['username'], _now()))
        _audit(c, 'announcement.add', title)
        c.commit()
    finally:
        c.close()
    if data.get('email'):
        _notify(_all_employee_emails(), title, f"<p style='white-space:pre-wrap'>{_esc(body)}</p>")
    return jsonify({'success': True})


@bp.route('/hr/api/admin/announcements/<int:aid>/delete', methods=['POST'])
def api_admin_announce_delete(aid):
    if (r := _admin_guard()):
        return r
    c = _conn()
    try:
        c.execute("DELETE FROM hr_announcements WHERE id=?", (aid,))
        _audit(c, 'announcement.delete', f"#{aid}")
        c.commit()
        return jsonify({'success': True})
    finally:
        c.close()


# requests

@bp.route('/hr/api/admin/requests')
def api_admin_requests():
    if (r := _admin_guard()):
        return r
    c = _conn()
    try:
        rows = [dict(r) for r in c.execute(
            """SELECT q.*, e.first_name, e.last_name, e.preferred_name FROM hr_requests q
               JOIN hr_employees e ON e.id=q.employee_id ORDER BY q.status='Open' DESC, q.created_at DESC LIMIT 300""")]
        for r in rows:
            r['name'] = display_name(r)
        return jsonify({'success': True, 'requests': rows})
    finally:
        c.close()


@bp.route('/hr/api/admin/requests/<int:qid>', methods=['POST'])
def api_admin_request_reply(qid):
    if (r := _admin_guard()):
        return r
    data = request.get_json(silent=True) or {}
    reply = _clean(data.get('reply'), 5000)
    status = data.get('status') if data.get('status') in ('Open', 'Answered', 'Closed') else ('Answered' if reply else 'Closed')
    c = _conn()
    try:
        row = c.execute("""SELECT q.*, e.email FROM hr_requests q JOIN hr_employees e ON e.id=q.employee_id
                           WHERE q.id=?""", (qid,)).fetchone()
        if not row:
            return _bad('Request not found', 404)
        if reply:
            c.execute("UPDATE hr_requests SET reply=?, replied_by=?, replied_at=?, status=? WHERE id=?",
                      (reply, session.get('full_name') or session['username'], _now(), status, qid))
        else:
            c.execute("UPDATE hr_requests SET status=? WHERE id=?", (status, qid))
        _audit(c, 'request.update', f"#{qid} → {status}")
        c.commit()
    finally:
        c.close()
    if reply:
        _notify(row['email'], f"HR replied: {row['subject']}",
                "<p>HR answered your request. Open HR → Ask HR to read it.</p>" if row['confidential']
                else f"<p style='white-space:pre-wrap'>{_esc(reply)}</p>")
    return jsonify({'success': True})


# settings: holidays, HR admins, audit, export

@bp.route('/hr/api/admin/holidays')
def api_admin_holidays():
    if (r := _admin_guard()):
        return r
    year = request.args.get('year', str(_today().year))
    c = _conn()
    try:
        if year.isdigit():
            rows = [dict(r) for r in c.execute(
                "SELECT * FROM hr_holidays WHERE year=? ORDER BY date", (int(year),))]
        else:
            rows = [dict(r) for r in c.execute("SELECT * FROM hr_holidays ORDER BY date")]
        years = [r[0] for r in c.execute("SELECT DISTINCT year FROM hr_holidays ORDER BY year")]
        return jsonify({'success': True, 'holidays': rows, 'years': years, 'year': int(year) if year.isdigit() else None})
    finally:
        c.close()


@bp.route('/hr/api/admin/holidays', methods=['POST'])
def api_admin_holiday_add():
    if (r := _admin_guard()):
        return r
    data = request.get_json(silent=True) or {}
    d = _parse_date(data.get('date'))
    name = _clean(data.get('name'), 200)
    if not d:
        return _bad('Pick a real date')
    if not name:
        return _bad('Name the holiday')
    c = _conn()
    try:
        if c.execute("SELECT 1 FROM hr_holidays WHERE date=?", (d.isoformat(),)).fetchone():
            return _bad('That date is already a company holiday')
        cur = c.execute("INSERT INTO hr_holidays (date, name, year) VALUES (?, ?, ?)",
                        (d.isoformat(), name, d.year))
        _audit(c, 'holiday.add', f"{d.isoformat()} {name}")
        c.commit()
        return jsonify({'success': True, 'id': cur.lastrowid})
    finally:
        c.close()


@bp.route('/hr/api/admin/holidays/<int:hid>/delete', methods=['POST'])
def api_admin_holiday_delete(hid):
    if (r := _admin_guard()):
        return r
    c = _conn()
    try:
        row = c.execute("SELECT * FROM hr_holidays WHERE id=?", (hid,)).fetchone()
        if not row:
            return _bad('Holiday not found', 404)
        c.execute("DELETE FROM hr_holidays WHERE id=?", (hid,))
        _audit(c, 'holiday.delete', f"{row['date']} {row['name']}")
        c.commit()
        return jsonify({'success': True})
    finally:
        c.close()


@bp.route('/hr/api/admin/settings')
def api_admin_settings():
    if (r := _admin_guard()):
        return r
    c = _conn()
    try:
        listed = [dict(r) for r in c.execute("SELECT * FROM hr_admins ORDER BY username")]
        role_admins = [r[0] for r in c.execute("SELECT username FROM users WHERE role='admin' ORDER BY username")]
        office = [r[0] for r in c.execute("SELECT username FROM users WHERE role='office' ORDER BY username")]
        staff = [dict(r) for r in c.execute(
            "SELECT username, full_name, role FROM users WHERE role IN ('office','admin','technician') ORDER BY full_name")]
        audit = [dict(r) for r in c.execute("SELECT * FROM hr_audit ORDER BY id DESC LIMIT 200")]
        return jsonify({'success': True, 'listed': listed, 'env': sorted(HR_ADMINS_ENV), 'role_admins': role_admins,
                        'office_fallback': office if not (listed or HR_ADMINS_ENV) else [],
                        'staff': staff, 'audit': audit})
    finally:
        c.close()


@bp.route('/hr/api/admin/admins', methods=['POST'])
def api_admin_admins():
    if (r := _admin_guard()):
        return r
    data = request.get_json(silent=True) or {}
    username = _clean(data.get('username'), 80).lower()
    c = _conn()
    try:
        if data.get('remove'):
            listed = _listed_admins(c)
            if username == session['username'].lower() and session.get('role') != 'admin' and \
                    username not in HR_ADMINS_ENV:
                return _bad('You cannot remove yourself - ask another HR admin')
            c.execute("DELETE FROM hr_admins WHERE username=?", (username,))
            _audit(c, 'admins.remove', username)
        else:
            if not c.execute("SELECT 1 FROM users WHERE LOWER(username)=?", (username,)).fetchone():
                return _bad('No login with that username')
            first = not _listed_admins(c)
            c.execute("INSERT OR IGNORE INTO hr_admins (username, added_by, added_at) VALUES (?,?,?)",
                      (username, session['username'], _now()))
            # Starting the list narrows HR admin to the list, so the person doing it stays on it.
            me = session['username'].lower()
            if first and me != username and session.get('role') != 'admin':
                c.execute("INSERT OR IGNORE INTO hr_admins (username, added_by, added_at) VALUES (?,?,?)",
                          (me, session['username'], _now()))
            _audit(c, 'admins.add', username)
        c.commit()
        return jsonify({'success': True})
    finally:
        c.close()


@bp.route('/hr/api/admin/export.csv')
def api_admin_export():
    if not hr_allowed() or not hr_admin():
        return 'Not allowed', 403
    c = _conn()
    try:
        rows = [dict(r) for r in c.execute("SELECT * FROM hr_employees ORDER BY status, last_name, first_name")]
        names = {r['id']: display_name(r) for r in rows}
        cols = ['id', 'first_name', 'last_name', 'preferred_name', 'username', 'job_title', 'department', 'manager',
                'employment_type', 'status', 'hire_date', 'termination_date', 'pay_type', 'pay_rate', 'email', 'phone',
                'personal_email', 'address', 'city', 'state', 'zip', 'birth_date', 'emergency_name',
                'emergency_phone', 'emergency_relation', 'pto_days', 'sick_days', 'pto_used', 'sick_used']
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(cols)
        for r in rows:
            b = _balances(c, r)
            r['manager'] = names.get(r['manager_id'], '')
            r['pto_used'], r['sick_used'] = b['pto']['used'], b['sick']['used']
            # Neutralise spreadsheet formulas in free text.
            w.writerow([("'" + str(v)) if isinstance(v, str) and v[:1] in '=+-@' else ('' if v is None else v)
                        for v in (r.get(k) for k in cols)])
        _audit(c, 'export.csv', f"{len(rows)} employees")
        c.commit()
    finally:
        c.close()
    return Response(buf.getvalue(), mimetype='text/csv',
                    headers={'Content-Disposition': f'attachment; filename=employees-{_today().isoformat()}.csv'})


# ── setup ────────────────────────────────────────────────────────────────────

def init_hr(app, csrf, db_path, data_dir, notify=None, create_login=None, send_setup_link=None,
            disable_login=None, website_url=''):
    """create_login(username, full_name, email, role, tech_type) -> (ok, message)
    send_setup_link(username) -> (ok, message); disable_login(username) -> (ok, message)
    notify(to, subject, html) -> (ok, error)"""
    _cfg.update(db_path=db_path, data_dir=data_dir, notify=notify, create_login=create_login,
                send_setup_link=send_setup_link, disable_login=disable_login, website_url=website_url.rstrip('/'))
    init_db()
    app.register_blueprint(bp)
