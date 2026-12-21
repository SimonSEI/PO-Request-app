"""Sign-in helper pages: forgot password, set a new password (from an email link), and
change password while signed in. They share one look with the sign-in page."""

_HEAD = r'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{% block title %}{% endblock %} — The Office App</title>
<style>
:root{--brand:#2563EB;--brand-d:#1D4ED8;--ink:#0F172A;--ink2:#475569;--mute:#94A3B8;--line:#E2E8F0}
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:Inter,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;min-height:100vh;display:flex;align-items:center;justify-content:center;
  padding:24px;background:linear-gradient(150deg,#0B1426 0%,#132044 60%,#1E2A5A 100%);color:var(--ink)}
.wrap{width:100%;max-width:420px}
.brand{display:flex;align-items:center;justify-content:center;gap:10px;color:#fff;margin-bottom:20px;font-weight:700;font-size:15px}
.brand .dot{width:34px;height:34px;border-radius:10px;background:linear-gradient(135deg,#3B82F6,#6366F1);display:flex;align-items:center;justify-content:center;font-size:17px}
.card{background:#fff;border-radius:18px;box-shadow:0 30px 80px rgba(0,0,0,.35);padding:32px 30px}
h1{font-size:24px;font-weight:800;letter-spacing:-.3px;margin-bottom:6px}
.sub{color:var(--ink2);font-size:14px;line-height:1.6;margin-bottom:22px}
.msg{border-radius:10px;padding:12px 14px;margin-bottom:16px;font-size:14px;font-weight:500;line-height:1.5}
.msg.error{background:#FEF2F2;border:1px solid #FECACA;color:#B91C1C}
.msg.success,.msg.info{background:#F0FDF4;border:1px solid #BBF7D0;color:#166534}
.fg{margin-bottom:16px}
label{display:block;font-size:13px;font-weight:600;margin-bottom:6px}
.pw{position:relative}
input{width:100%;padding:13px 14px;border:1.5px solid var(--line);border-radius:10px;font:inherit;font-size:15px;color:var(--ink);background:#fff}
input:focus{outline:none;border-color:var(--brand);box-shadow:0 0 0 4px rgba(37,99,235,.1)}
.pw input{padding-right:64px}
.eye{position:absolute;right:8px;top:50%;transform:translateY(-50%);background:none;border:0;color:var(--brand);font:inherit;font-size:13px;font-weight:600;cursor:pointer;padding:6px}
.btn{width:100%;padding:14px;background:var(--brand);color:#fff;border:0;border-radius:10px;font:inherit;font-size:15px;font-weight:700;cursor:pointer;box-shadow:0 4px 14px rgba(37,99,235,.35)}
.btn:hover{background:var(--brand-d)}
.links{margin-top:18px;text-align:center;font-size:14px}
.links a{color:var(--brand);text-decoration:none;font-weight:600}
.meter{height:5px;border-radius:100px;background:#E2E8F0;margin-top:8px;overflow:hidden}
.meter i{display:block;height:100%;width:0;transition:width .2s,background .2s}
.hint{font-size:12px;color:var(--mute);margin-top:6px}
.who{background:#F1F5F9;border-radius:10px;padding:10px 14px;font-size:14px;margin-bottom:18px;color:var(--ink2)}
.who b{color:var(--ink)}
.foot{text-align:center;color:rgba(255,255,255,.4);font-size:12px;margin-top:18px}
</style>
</head>
<body>
<div class="wrap">
  <div class="brand"><span class="dot">🏢</span> The Office App</div>
  <div class="card">
    {% with messages = get_flashed_messages(with_categories=true) %}{% for cat, m in messages %}
      <div class="msg {{ cat if cat in ('error','success','info') else ('success' if '✓' in m else 'error') }}">{{ m }}</div>
    {% endfor %}{% endwith %}
'''

_FOOT = r'''
  </div>
  <div class="foot">&copy; Stahlman-England Irrigation, Inc.</div>
</div>
<script>
document.querySelectorAll('.eye').forEach(b=>b.addEventListener('click',()=>{const i=b.previousElementSibling;i.type=i.type==='password'?'text':'password';b.textContent=i.type==='password'?'Show':'Hide';}));
const pw=document.getElementById('pw1'), m=document.getElementById('meter');
if(pw&&m){pw.addEventListener('input',()=>{const v=pw.value;let s=0;if(v.length>=6)s++;if(v.length>=10)s++;if(/[A-Z]/.test(v)&&/[a-z]/.test(v))s++;if(/\d/.test(v)||/[^A-Za-z0-9]/.test(v))s++;
  const c=['#DC2626','#F59E0B','#EAB308','#22C55E','#059669'][s];m.firstElementChild.style.width=(v?Math.max(12,s*25):0)+'%';m.firstElementChild.style.background=c;});}
</script>
</body>
</html>'''


def _page(title, body):
    return _HEAD.replace('{% block title %}{% endblock %}', title) + body + _FOOT


_NEW_PW_FIELDS = r'''
    <div class="fg"><label for="pw1">New password</label><div class="pw"><input type="password" id="pw1" name="password" required minlength="6" autocomplete="new-password" placeholder="At least 6 characters"><button type="button" class="eye">Show</button></div>
      <div class="meter" id="meter"><i></i></div><div class="hint">Longer is stronger. A short phrase works well.</div></div>
    <div class="fg"><label for="pw2">Type it again</label><div class="pw"><input type="password" id="pw2" name="confirm_password" required minlength="6" autocomplete="new-password"><button type="button" class="eye">Show</button></div></div>
'''

FORGOT_TEMPLATE = _page('Forgot password', r'''
    <h1>Forgot your password?</h1>
    <p class="sub">Enter the email address or username on your account. We'll email you a link to choose a new password.</p>
    <form method="POST">
      <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
      <div class="fg"><label for="ident">Email or username</label><input id="ident" name="email" required autofocus autocomplete="username" value="{{ ident or '' }}" placeholder="you@stahlman-england.com"></div>
      <button class="btn" type="submit">Email me a reset link</button>
    </form>
    <div class="links"><a href="{{ url_for('login') }}">← Back to sign in</a></div>
''')

RESET_TEMPLATE = _page('Choose a new password', r'''
    <h1>{{ 'Set your password' if setup else 'Choose a new password' }}</h1>
    <p class="sub">You'll be signed in as soon as it's saved.</p>
    <div class="who">Account: <b>{{ username }}</b>{% if email %} · {{ email }}{% endif %}</div>
    <form method="POST">
      <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
      <input type="text" name="username" value="{{ username }}" autocomplete="username" hidden>
''' + _NEW_PW_FIELDS + r'''
      <button class="btn" type="submit">Save password and sign in</button>
    </form>
''')

CHANGE_TEMPLATE = _page('Change password', r'''
    <h1>Change your password</h1>
    <p class="sub">Signed in as <b>{{ username }}</b>.</p>
    <form method="POST">
      <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
      <input type="text" name="username" value="{{ username }}" autocomplete="username" hidden>
      <div class="fg"><label for="pw0">Current password</label><div class="pw"><input type="password" id="pw0" name="current_password" required autocomplete="current-password" autofocus><button type="button" class="eye">Show</button></div>
        <div class="hint">Forgot it? <a href="{{ url_for('forgot_password') }}">Get a reset link by email</a>.</div></div>
''' + _NEW_PW_FIELDS + r'''
      <button class="btn" type="submit">Change password</button>
    </form>
    <div class="links"><a href="{{ url_for('dashboard') }}">← Back to apps</a></div>
''')
