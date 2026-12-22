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
.card{background:#fff;border:1px solid var(--line);border-radius:12px;box-shadow:0 1px 2px rgba(16,24,40,.05),0 8px 24px -8px rgba(16,24,40,.08);padding:32px}
h1{font-size:22px;font-weight:600;letter-spacing:-.4px;line-height:1.3;margin-bottom:4px}
.sub{color:var(--ink2);margin-bottom:24px}
.msg{border-radius:8px;padding:10px 14px;margin-bottom:20px;font-weight:500}
.msg.error{background:#FEF3F2;border:1px solid #FECDCA;color:#B42318}
.msg.success,.msg.info{background:#ECFDF3;border:1px solid #ABEFC6;color:#067647}
.fg{margin-bottom:18px}
label{display:block;font-size:13px;font-weight:500;color:#344054;margin-bottom:6px}
.pw{position:relative}
input{width:100%;padding:11px 12px;border:1px solid var(--ctl);border-radius:8px;font:inherit;font-size:16px;line-height:20px;color:var(--ink);background:#fff;box-shadow:0 1px 2px rgba(16,24,40,.05)}
input::placeholder{color:#7A8499}
input:focus{outline:none;border-color:var(--brand);box-shadow:0 0 0 3px rgba(31,63,191,.14)}
.pw input{padding-right:78px}
.eye{position:absolute;right:6px;top:50%;transform:translateY(-50%);background:none;border:0;border-radius:6px;color:var(--ink2);font:inherit;font-size:13px;font-weight:500;cursor:pointer;padding:6px 8px}
.eye:hover{background:#F2F4F7;color:var(--ink)}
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
@media(max-width:480px){.card{padding:24px 20px}}
@media(prefers-reduced-motion:reduce){*{transition:none!important}}
</style>
</head>
<body>
<div class="wrap">
  <div class="brand"><img src="/ui/logo.png" alt="Stahlman-England" width="50" height="27">The Office App</div>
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

# The two-panel sign-in page the office asked to keep.
LOGIN_TEMPLATE = '''
<!DOCTYPE html>
<html lang="en">
<head>
    <title>The Office App — Stahlman-England</title>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <style>
        :root {
            --brand:        #1F3FBF;
            --brand-dark:   #18329B;
            --brand-glow:   rgba(31,63,191,.18);
            --hero-bg:      #0E1250;
            --hero-mid:     #13186F;
            --text-p:       #101828;
            --text-s:       #475467;
            --text-m:       #667085;
            --bg:           #F7F8FA;
            --border:       #D0D5DD;
        }
        *, *::before, *::after { margin: 0; padding: 0; box-sizing: border-box; }
        html, body { height: 100%; }
        body { font-family: 'Inter', system-ui, sans-serif; display: flex; min-height: 100vh; background: var(--bg); }

        /* ── HERO PANEL ─────────────────────────────────────────────────── */
        .hero { flex: 0 0 55%; background: linear-gradient(145deg, var(--hero-bg) 0%, var(--hero-mid) 100%);
            display: flex; flex-direction: column; justify-content: space-between;
            padding: 48px 56px; position: relative; overflow: hidden; }
        .hero-grid { position: absolute; inset: 0;
            background-image: linear-gradient(rgba(255,255,255,0.03) 1px, transparent 1px),
                              linear-gradient(90deg, rgba(255,255,255,0.03) 1px, transparent 1px);
            background-size: 56px 56px; }
        .hero-orb1 { position: absolute; width: 520px; height: 520px; border-radius: 50%; top: -180px; right: -180px;
            background: radial-gradient(circle, rgba(255,255,255,.07) 0%, transparent 65%); pointer-events: none; }
        .hero-orb2 { position: absolute; width: 380px; height: 380px; border-radius: 50%; bottom: -120px; left: -100px;
            background: radial-gradient(circle, rgba(255,255,255,.05) 0%, transparent 65%); pointer-events: none; }

        .hero-top { position: relative; z-index: 2; display: flex; align-items: center; gap: 14px; }
        .hero-logo { background: #fff; border-radius: 9px; padding: 6px 8px; display: flex; }
        .hero-logo-txt { display: flex; flex-direction: column; }
        .hero-logo-txt .co { font-size: 16px; font-weight: 700; color: #fff; line-height: 1.2; }
        .hero-logo-txt .sub { font-size: 10px; font-weight: 500; color: rgba(255,255,255,.45);
            text-transform: uppercase; letter-spacing: 1.6px; }
        .hero-sep { width: 1px; height: 30px; background: rgba(255,255,255,.18); }
        .hero-appname { font-size: 15px; font-weight: 600; color: rgba(255,255,255,.8); }

        .hero-mid-block { position: relative; z-index: 2; }
        .hero-chip { display: inline-flex; align-items: center; gap: 8px;
            background: rgba(255,255,255,.08); border: 1px solid rgba(255,255,255,.18);
            border-radius: 100px; padding: 6px 14px; margin-bottom: 28px;
            font-size: 11px; font-weight: 700; color: #D5DCF8;
            text-transform: uppercase; letter-spacing: 1px; }
        .hero-chip::before { content: ''; width: 6px; height: 6px; border-radius: 50%;
            background: #8EA2EF; }
        @keyframes blink { 0%,100%{opacity:1} 50%{opacity:.3} }
        .hero-h1 { font-size: 40px; font-weight: 600; color: #fff; line-height: 1.12;
            letter-spacing: -1px; margin-bottom: 20px; }
        .hero-h1 span { color: #B7C4F5; }
        .hero-p { font-size: 16px; color: rgba(255,255,255,.75); line-height: 1.6;
            max-width: 380px; margin-bottom: 44px; }
        .hero-features { display: flex; flex-direction: column; gap: 14px; }
        .feat { display: flex; align-items: center; gap: 14px; }
        .feat-icon { color: #fff; width: 36px; height: 36px; border-radius: 10px; flex-shrink: 0;
            background: rgba(255,255,255,.07); border: 1px solid rgba(255,255,255,.1);
            display: flex; align-items: center; justify-content: center; font-size: 16px; }
        .feat-txt { font-size: 14px; font-weight: 500; color: rgba(255,255,255,.7); }

        .hero-bottom { position: relative; z-index: 2; display: flex; gap: 36px;
            padding-top: 32px; border-top: 1px solid rgba(255,255,255,.08); }
        .hstat .n { font-size: 22px; font-weight: 700; color: #fff; }
        .hstat .l { font-size: 11px; color: rgba(255,255,255,.4); margin-top: 3px; text-transform: uppercase; letter-spacing: .8px; }

        /* ── FORM PANEL ─────────────────────────────────────────────────── */
        .form-panel { flex: 1; display: flex; flex-direction: column;
            align-items: center; justify-content: center; padding: 56px 48px; background: var(--bg); }
        .form-box { width: 100%; max-width: 400px; }
        .form-eyebrow { font-size: 12px; font-weight: 700; color: var(--brand);
            text-transform: uppercase; letter-spacing: 1.2px; margin-bottom: 10px; }
        .form-title { font-size: 26px; font-weight: 600; color: var(--text-p);
            letter-spacing: -.4px; margin-bottom: 8px; }
        .form-sub { font-size: 15px; color: var(--text-s); margin-bottom: 38px; line-height: 1.6; }
        .err-alert { display: flex; align-items: center; gap: 10px; background: #FEF2F2;
            border: 1px solid #FECACA; border-radius: 10px; padding: 14px 16px;
            margin-bottom: 24px; font-size: 14px; color: #B91C1C; font-weight: 500; }
        .fg { margin-bottom: 22px; }
        .fg label { display: block; font-size: 14px; font-weight: 600;
            color: var(--text-p); margin-bottom: 8px; }
        .fg input { width: 100%; padding: 12px 14px; background: #fff;
            border: 1.5px solid var(--border); border-radius: 10px; font-size: 15px;
            font-family: inherit; color: var(--text-p); outline: none;
            transition: border-color .2s, box-shadow .2s; }
        .fg input::placeholder { color: var(--text-m); }
        .fg input:focus { border-color: var(--brand); box-shadow: 0 0 0 3px rgba(31,63,191,.14); }
        .btn-login { width: 100%; padding: 13px; background: var(--brand); color: #fff;
            border: none; border-radius: 10px; font-size: 15px; font-weight: 600;
            font-family: inherit; cursor: pointer; margin-top: 6px;
            transition: background .2s, box-shadow .2s, transform .15s;
            box-shadow: 0 1px 2px var(--brand-glow); letter-spacing: .2px; }
        .btn-login:hover { background: var(--brand-dark);  }
        .btn-login:active { transform: translateY(0); }
        .form-links { display: flex; justify-content: space-between; align-items: center;
            margin-top: 22px; font-size: 14px; }
        .form-links a { color: var(--brand); text-decoration: none; font-weight: 500; }
        .form-links a:hover { color: var(--brand-dark); text-decoration: underline; }
        .form-links .dot { color: var(--text-m); }
        .ok-alert { background:#F0FDF4; border:1px solid #BBF7D0; border-radius:10px; padding:14px 16px;
            margin-bottom:24px; font-size:14px; color:#166534; font-weight:500; }
        .lbl-row { display:flex; justify-content:space-between; align-items:baseline; }
        .lbl-row a { font-size:13px; color:var(--brand); text-decoration:none; font-weight:600; }
        .lbl-row a:hover { text-decoration:underline; }
        .pw-wrap { position:relative; }
        .pw-wrap input { padding-right:70px; }
        .pw-eye { position:absolute; right:8px; top:50%; transform:translateY(-50%); background:none; border:0;
            color:var(--brand); font:inherit; font-size:13px; font-weight:600; cursor:pointer; padding:6px 8px; }
        .remember { display:flex; align-items:center; gap:9px; font-size:14px; color:var(--text-s); margin:2px 0 18px; cursor:pointer; }
        .remember input { width:17px; height:17px; accent-color:var(--brand); }
        .help-line { margin-top:20px; font-size:13px; color:var(--text-m); text-align:center; line-height:1.6; }
        .form-footer { margin-top: 48px; text-align: center; font-size: 13px; color: var(--text-m); }

        /* language button */
        .lang-btn { position: fixed; top: 20px; right: 24px; z-index: 999;
            background: rgba(255,255,255,.9); backdrop-filter: blur(8px);
            border: 1px solid var(--border); border-radius: 8px; padding: 7px 14px;
            font-size: 13px; font-weight: 500; cursor: pointer; font-family: inherit;
            color: var(--text-s); box-shadow: 0 2px 8px rgba(0,0,0,.06);
            transition: all .2s; }
        .lang-btn:hover { background: #fff; box-shadow: 0 4px 14px rgba(0,0,0,.1); }
        .lang-btn.es-active { background: #1F3FBF; color: #fff; border-color: #1F3FBF; }

        @media (max-width: 800px) {
            .hero { display: none; }
            .form-panel { background: linear-gradient(160deg,#0E1250 0%,#13186F 100%); padding: 48px 28px; }
            .form-box { background: #fff; border-radius: 20px; padding: 36px 28px;
                box-shadow: 0 32px 80px rgba(0,0,0,.4); }
            .form-panel { padding-top: 72px; }
            .lang-btn { top: 16px; right: 16px; }
        }
    </style>
<meta name="csrf-token" content="{{ csrf_token() }}">
    <script>
    (function(){
        var _csrfToken = document.cookie.split(';').map(function(c){return c.trim();})
            .filter(function(c){return c.startsWith('csrf_token=');})
            .map(function(c){return c.split('=')[1];})[0] || '';
        var _origFetch = window.fetch;
        window.fetch = function(url, opts){
            opts = opts || {};
            if(!opts.method || opts.method.toUpperCase() === 'GET' || opts.method.toUpperCase() === 'HEAD'){
                return _origFetch.call(this, url, opts);
            }
            opts.headers = opts.headers || {};
            if(opts.headers instanceof Headers){
                if(!opts.headers.has('X-CSRFToken')) opts.headers.set('X-CSRFToken', _csrfToken);
            } else {
                if(!opts.headers['X-CSRFToken']) opts.headers['X-CSRFToken'] = _csrfToken;
            }
            return _origFetch.call(this, url, opts);
        };
        var _origXhrOpen = XMLHttpRequest.prototype.open;
        var _origXhrSend = XMLHttpRequest.prototype.send;
        XMLHttpRequest.prototype.open = function(method){
            this._xhrMethod = method;
            return _origXhrOpen.apply(this, arguments);
        };
        XMLHttpRequest.prototype.send = function(){
            if(this._xhrMethod && this._xhrMethod.toUpperCase() !== 'GET'){
                this.setRequestHeader('X-CSRFToken', _csrfToken);
            }
            return _origXhrSend.apply(this, arguments);
        };
    })();
    </script>
</head>
<body>
<button class="lang-btn" id="langToggleBtn" onclick="toggleLanguage()">Español</button>

<div class="hero">
    <div class="hero-grid"></div>
    <div class="hero-orb1"></div>
    <div class="hero-orb2"></div>

    <div class="hero-top">
        <span class="hero-logo"><img src="/ui/logo.png" alt="" width="58" height="31"></span>
        <div class="hero-logo-txt">
            <span class="co">Stahlman-England</span>
            <span class="sub">Irrigation &amp; Landscaping</span>
        </div>
        <div class="hero-sep"></div>
        <span class="hero-appname">The Office App</span>
    </div>

    <div class="hero-mid-block">
        <div class="hero-chip">Office Platform</div>
        <h1 class="hero-h1">Operations made<br><span>effortless</span></h1>
        <p class="hero-p">Your complete platform for purchase orders, invoicing, and team management.</p>
        <div class="hero-features">
            <div class="feat"><div class="feat-icon">{{ icon('po') }}</div><span class="feat-txt">Submit &amp; track PO requests in real time</span></div>
            <div class="feat"><div class="feat-icon">{{ icon('receipt') }}</div><span class="feat-txt">Automatic invoice matching and review</span></div>
            <div class="feat"><div class="feat-icon">{{ icon('users') }}</div><span class="feat-txt">Manage your entire field team in one place</span></div>
        </div>
    </div>

    <div class="hero-bottom">
        <div class="hstat"><div class="n">40+</div><div class="l">Years of service</div></div>
        <div class="hstat"><div class="n">100%</div><div class="l">Team visibility</div></div>
        <div class="hstat"><div class="n">Live</div><div class="l">PO tracking</div></div>
    </div>
</div>

<div class="form-panel">
    <div class="form-box">
        <p class="form-eyebrow" data-i18n="eyebrow">Welcome back</p>
        <h1 class="form-title" data-i18n="form_title">Sign in to your account</h1>
        <p class="form-sub" data-i18n="form_sub">Use your username or work email</p>
        {% with messages = get_flashed_messages(with_categories=true) %}
            {% for cat, message in messages %}
                {% if cat == 'success' or '✓' in message %}<div class="ok-alert">{{ message }}</div>
                {% else %}<div class="err-alert">⚠&nbsp; {{ message }}</div>{% endif %}
            {% endfor %}
        {% endwith %}
        <form method="POST" action="{{ url_for('login') }}">
            <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
            {% if next %}<input type="hidden" name="next" value="{{ next }}">{% endif %}
            <div class="fg">
                <label for="li-user" data-i18n="username_label">Username or email</label>
                <input id="li-user" type="text" name="username" required autofocus autocomplete="username" autocapitalize="none" autocorrect="off" spellcheck="false" value="{{ last }}" data-i18n-ph="username_ph" placeholder="Your username or work email">
            </div>
            <div class="fg">
                <div class="lbl-row"><label for="li-pw" data-i18n="password_label">Password</label><a href="{{ url_for('forgot_password') }}" data-i18n="forgot_password">Forgot password?</a></div>
                <div class="pw-wrap">
                    <input id="li-pw" type="password" name="password" required autocomplete="current-password" data-i18n-ph="password_ph" placeholder="Enter your password">
                    <button type="button" class="pw-eye" id="pw-eye" onclick="togglePw()" data-i18n="show">Show</button>
                </div>
            </div>
            <label class="remember"><input type="checkbox" name="remember" value="1" checked> <span data-i18n="remember">Keep me signed in for 30 days</span></label>
            <button class="btn-login" type="submit" data-i18n="login_btn">Sign In</button>
        </form>
        <p class="help-line" data-i18n="help_line">New here or locked out? Use “Forgot password?” with your work email, or ask the office.</p>
        <div class="form-footer">&copy; Stahlman-England Irrigation, Inc.</div>
    </div>
</div>
<script>
    const T={en:{eyebrow:'Welcome back',form_title:'Sign in to your account',form_sub:'Use your username or work email',username_label:'Username or email',password_label:'Password',login_btn:'Sign In',forgot_password:'Forgot password?',remember:'Keep me signed in for 30 days',show:'Show',hide:'Hide',username_ph:'Your username or work email',password_ph:'Enter your password',help_line:'New here or locked out? Use “Forgot password?” with your work email, or ask the office.'},es:{eyebrow:'Bienvenido de nuevo',form_title:'Inicie sesión en su cuenta',form_sub:'Use su usuario o correo de trabajo',username_label:'Usuario o correo',password_label:'Contraseña',login_btn:'Iniciar Sesión',forgot_password:'¿Olvidó su contraseña?',remember:'Mantener la sesión iniciada por 30 días',show:'Ver',hide:'Ocultar',username_ph:'Su usuario o correo de trabajo',password_ph:'Ingrese su contraseña',help_line:'¿Es nuevo o no puede entrar? Use “¿Olvidó su contraseña?” con su correo de trabajo, o pregunte en la oficina.'}};
    function togglePw(){const i=document.getElementById('li-pw'),b=document.getElementById('pw-eye');const show=i.type==='password';i.type=show?'text':'password';b.setAttribute('data-i18n',show?'hide':'show');b.textContent=T[lang][show?'hide':'show'];}
    let lang=localStorage.getItem('techDashLang')||'en';
    function applyLang(l){const t=T[l];document.querySelectorAll('[data-i18n]').forEach(el=>{const k=el.getAttribute('data-i18n');if(t[k])el.textContent=t[k];});document.querySelectorAll('[data-i18n-ph]').forEach(el=>{const k=el.getAttribute('data-i18n-ph');if(t[k])el.placeholder=t[k];});const b=document.getElementById('langToggleBtn');if(b){b.textContent=l==='es'?'English':'Español';l==='es'?b.classList.add('es-active'):b.classList.remove('es-active');}}
    function toggleLanguage(){lang=lang==='en'?'es':'en';localStorage.setItem('techDashLang',lang);applyLang(lang);}
    applyLang(lang);
</script>
</body>
</html>
'''
