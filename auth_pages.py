"""Sign in, forgot password, set a new password (from an email link), and change password while
signed in. One shared layout, in the same style as HR (hr_page.py) and the dashboard."""

_HEAD = r'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{% block title %}{% endblock %} — The Office App</title>
<style>
:root{--brand:#1F3FBF;--brand-d:#18329B;--ink:#101828;--ink2:#475467;--mute:#667085;--bg:#F7F8FA;--line:#E4E7EC;--ctl:#D0D5DD}
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:Inter,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;font-size:14px;line-height:1.5;min-height:100vh;min-height:100dvh;display:flex;align-items:center;justify-content:center;
  padding:72px 16px 32px;background:var(--bg);color:var(--ink);-webkit-font-smoothing:antialiased}
:focus-visible{outline:2px solid var(--brand);outline-offset:2px}
b{font-weight:600}
a{color:var(--brand);text-decoration:none;font-weight:500}
a:hover{text-decoration:underline}
.wrap{width:100%;max-width:408px}
.brand{display:flex;align-items:center;justify-content:center;gap:12px;margin-bottom:24px;font-weight:600;font-size:16px;letter-spacing:-.1px}
.brand img{width:36px;height:36px;border-radius:8px}
.card{background:#fff;border:1px solid var(--line);border-radius:12px;box-shadow:0 1px 2px rgba(16,24,40,.05),0 8px 24px -8px rgba(16,24,40,.08);padding:32px}
h1{font-size:22px;font-weight:600;letter-spacing:-.4px;line-height:1.3;margin-bottom:4px}
.sub{color:var(--ink2);margin-bottom:24px}
.msg{border-radius:8px;padding:10px 14px;margin-bottom:20px;font-weight:500}
.msg.error{background:#FEF3F2;border:1px solid #FECDCA;color:#B42318}
.msg.success,.msg.info{background:#ECFDF3;border:1px solid #ABEFC6;color:#067647}
.fg{margin-bottom:18px}
label{display:block;font-size:13px;font-weight:500;color:#344054;margin-bottom:6px}
.lbl-row{display:flex;justify-content:space-between;align-items:baseline;gap:12px}
.lbl-row a{font-size:13px}
.pw{position:relative}
input{width:100%;padding:11px 12px;border:1px solid var(--ctl);border-radius:8px;font:inherit;font-size:16px;line-height:20px;color:var(--ink);background:#fff;box-shadow:0 1px 2px rgba(16,24,40,.05)}
input::placeholder{color:#7A8499}
input:focus{outline:none;border-color:var(--brand);box-shadow:0 0 0 3px rgba(31,63,191,.14)}
.pw input{padding-right:78px}
.eye{position:absolute;right:6px;top:50%;transform:translateY(-50%);background:none;border:0;border-radius:6px;color:var(--ink2);font:inherit;font-size:13px;font-weight:500;cursor:pointer;padding:6px 8px}
.eye:hover{background:#F2F4F7;color:var(--ink)}
.remember{display:flex;align-items:center;gap:9px;font-size:14px;font-weight:400;color:var(--ink);margin:0 0 20px;cursor:pointer}
.remember input{width:16px;height:16px;accent-color:var(--brand);box-shadow:none;flex-shrink:0}
.btn{width:100%;padding:11px 14px;background:var(--brand);color:#fff;border:0;border-radius:8px;font:inherit;font-size:15px;font-weight:600;cursor:pointer;transition:background .12s}
.btn:hover{background:var(--brand-d)}
.links,.help{margin-top:20px;text-align:center}
.help{color:var(--mute);font-size:13px}
.meter{height:5px;border-radius:100px;background:#EAECF0;margin-top:10px;overflow:hidden}
.meter i{display:block;height:100%;width:0;transition:width .2s,background .2s}
.hint{font-size:13px;color:var(--mute);margin-top:6px}
.who{background:#F9FAFB;border:1px solid var(--line);border-radius:8px;padding:10px 14px;margin-bottom:20px;color:var(--ink2);overflow-wrap:anywhere}
.who b{color:var(--ink)}
.foot{text-align:center;color:var(--mute);font-size:13px;margin-top:24px}
.lang{position:absolute;top:16px;right:16px;height:36px;padding:0 12px;background:none;border:0;border-radius:8px;font:inherit;font-weight:500;color:var(--ink2);cursor:pointer}
.lang:hover{background:#EAECF0;color:var(--ink)}
@media(max-width:480px){.card{padding:24px 20px}}
@media(prefers-reduced-motion:reduce){*{transition:none!important}}
</style>
</head>
<body>
<div class="wrap">
  <div class="brand"><img src="/office-icons/icon-192.png" alt="">The Office App</div>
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
document.querySelectorAll('.eye:not([onclick])').forEach(b=>b.addEventListener('click',()=>{const i=b.previousElementSibling;i.type=i.type==='password'?'text':'password';b.textContent=i.type==='password'?'Show':'Hide';}));
const pw=document.getElementById('pw1'), m=document.getElementById('meter');
if(pw&&m){pw.addEventListener('input',()=>{const v=pw.value;let s=0;if(v.length>=6)s++;if(v.length>=10)s++;if(/[A-Z]/.test(v)&&/[a-z]/.test(v))s++;if(/\d/.test(v)||/[^A-Za-z0-9]/.test(v))s++;
  const c=['#D92D20','#F79009','#EAAA08','#17B26A','#067647'][s];m.firstElementChild.style.width=(v?Math.max(12,s*25):0)+'%';m.firstElementChild.style.background=c;});}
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
    <div class="links"><a href="{{ url_for('login') }}">Back to sign in</a></div>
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
    <div class="links"><a href="{{ url_for('dashboard') }}">Back to apps</a></div>
''')

LOGIN_TEMPLATE = _page('Sign in', r'''
    <button class="lang" id="langToggleBtn" type="button" onclick="toggleLanguage()">Español</button>
    <h1 data-i18n="form_title">Sign in to your account</h1>
    <p class="sub" data-i18n="form_sub">Use your username or work email</p>
    <form method="POST" action="{{ url_for('login') }}">
      <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
      {% if next %}<input type="hidden" name="next" value="{{ next }}">{% endif %}
      <div class="fg"><label for="li-user" data-i18n="username_label">Username or email</label>
        <input id="li-user" type="text" name="username" required autofocus autocomplete="username" autocapitalize="none" autocorrect="off" spellcheck="false" value="{{ last }}"></div>
      <div class="fg"><div class="lbl-row"><label for="li-pw" data-i18n="password_label">Password</label><a href="{{ url_for('forgot_password') }}" data-i18n="forgot_password">Forgot password?</a></div>
        <div class="pw"><input id="li-pw" type="password" name="password" required autocomplete="current-password"><button type="button" class="eye" id="pw-eye" onclick="togglePw()" data-i18n="show">Show</button></div></div>
      <label class="remember"><input type="checkbox" name="remember" value="1" checked> <span data-i18n="remember">Keep me signed in for 30 days</span></label>
      <button class="btn btn-login" type="submit" data-i18n="login_btn">Sign In</button>
    </form>
    <p class="help" data-i18n="help_line">New here or locked out? Use “Forgot password?” with your work email, or ask the office.</p>
<script>
const T={en:{form_title:'Sign in to your account',form_sub:'Use your username or work email',username_label:'Username or email',password_label:'Password',login_btn:'Sign In',forgot_password:'Forgot password?',remember:'Keep me signed in for 30 days',show:'Show',hide:'Hide',help_line:'New here or locked out? Use “Forgot password?” with your work email, or ask the office.'},es:{form_title:'Inicie sesión en su cuenta',form_sub:'Use su usuario o correo de trabajo',username_label:'Usuario o correo',password_label:'Contraseña',login_btn:'Iniciar Sesión',forgot_password:'¿Olvidó su contraseña?',remember:'Mantener la sesión iniciada por 30 días',show:'Ver',hide:'Ocultar',help_line:'¿Es nuevo o no puede entrar? Use “¿Olvidó su contraseña?” con su correo de trabajo, o pregunte en la oficina.'}};
let lang=localStorage.getItem('techDashLang')==='es'?'es':'en';
function togglePw(){const i=document.getElementById('li-pw'),b=document.getElementById('pw-eye'),show=i.type==='password';i.type=show?'text':'password';b.setAttribute('data-i18n',show?'hide':'show');b.textContent=T[lang][show?'hide':'show'];}
function applyLang(l){document.querySelectorAll('[data-i18n]').forEach(el=>{const v=T[l][el.getAttribute('data-i18n')];if(v)el.textContent=v;});
  document.documentElement.lang=l;document.getElementById('langToggleBtn').textContent=l==='es'?'English':'Español';}
function toggleLanguage(){lang=lang==='en'?'es':'en';localStorage.setItem('techDashLang',lang);applyLang(lang);}
applyLang(lang);
</script>
''')
