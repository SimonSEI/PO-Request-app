"""Admin Panel pages: the menu (/office_admin), technician accounts (/manage_techs and its service and
install tabs) and office accounts (/manage_office_admins). Same style as HR (hr_page.py) and the dashboard.
In script, anything typed by a person goes through esc() or textContent."""

_HEAD = r'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__ — The Office App</title>
<meta name="csrf-token" content="{{ csrf_token() }}">
<style>
:root{--brand:#1F3FBF;--brand-d:#18329B;--brand-l:#EEF2FD;--ink:#101828;--ink2:#475467;--mute:#667085;--bg:#F7F8FA;--line:#E4E7EC;--line2:#F0F2F5;--ctl:#D0D5DD;
--ok:#067647;--ok-l:#ECFDF3;--warn:#B54708;--warn-l:#FFFAEB;--bad:#B42318;--bad-l:#FEF3F2;--sh:0 1px 2px rgba(16,24,40,.05)}
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:Inter,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:var(--bg);color:var(--ink);font-size:14px;line-height:1.5;-webkit-font-smoothing:antialiased}
a{color:var(--brand);text-decoration:none}
button{font-family:inherit}
:focus-visible{outline:2px solid var(--brand);outline-offset:2px}
[hidden]{display:none!important}
.i{width:18px;height:18px;flex-shrink:0;fill:none;stroke:currentColor;stroke-width:1.75;stroke-linecap:round;stroke-linejoin:round}
.top{background:#fff;border-bottom:1px solid var(--line);padding:0 28px;height:64px;display:flex;align-items:center;gap:16px;position:sticky;top:0;z-index:50}
.top a{color:var(--ink2);font-size:13px;font-weight:500;white-space:nowrap}
.top a:hover{color:var(--ink)}
.top .back{display:flex;align-items:center;gap:6px;height:28px;padding-right:16px;border-right:1px solid var(--line)}
.top .name{font-size:15px;font-weight:600;letter-spacing:-.1px;white-space:nowrap}
.top .sp{flex:1}
.top .who{font-size:13px;font-weight:500;color:var(--ink2);padding-right:16px;border-right:1px solid var(--line);white-space:nowrap}
main{max-width:1056px;margin:0 auto;padding:36px 28px 64px}
.ph{display:flex;align-items:flex-start;gap:16px;margin-bottom:24px}
.ph>div{flex:1}
h1{font-size:24px;font-weight:600;letter-spacing:-.5px;line-height:1.3;margin-bottom:4px}
.sub{color:var(--ink2);max-width:70ch}
.btn{display:inline-flex;align-items:center;justify-content:center;gap:7px;border:1px solid var(--ctl);background:#fff;color:#344054;padding:8px 14px;border-radius:8px;font-size:14px;line-height:20px;font-weight:500;cursor:pointer;white-space:nowrap;box-shadow:var(--sh)}
.btn:hover{background:#F9FAFB}
.btn.pri{background:var(--brand);border-color:var(--brand);color:#fff}
.btn.pri:hover{background:var(--brand-d)}
.btn.bad{color:var(--bad)}
.btn.bad:hover{background:var(--bad-l);border-color:#FDA29B}
.btn.del{background:#D92D20;border-color:#D92D20;color:#fff}
.btn.del:hover{background:var(--bad)}
.btn:disabled{opacity:.55;cursor:default}
.btn .i{width:16px;height:16px}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(320px,100%),1fr));gap:16px}
.tile{display:flex;gap:14px;padding:18px;background:#fff;border:1px solid var(--line);border-radius:10px;box-shadow:var(--sh);color:inherit;transition:border-color .15s,box-shadow .15s}
.tile:hover{border-color:#98A2B3;box-shadow:0 4px 12px -2px rgba(16,24,40,.08)}
.tile .ico{width:40px;height:40px;border-radius:8px;background:var(--brand-l);color:var(--brand);display:flex;align-items:center;justify-content:center;flex-shrink:0}
.tile b{display:block;font-size:15px;font-weight:600;letter-spacing:-.1px;margin-bottom:2px}
.tile span{color:var(--ink2)}
.tabs{display:flex;gap:20px;border-bottom:1px solid var(--line);margin-bottom:20px}
.tabs a{padding:10px 0;font-weight:500;color:var(--mute);border-bottom:2px solid transparent;margin-bottom:-1px}
.tabs a:hover{color:var(--ink)}
.tabs a.on{color:var(--brand);border-color:var(--brand)}
.find{display:flex;align-items:center;gap:14px;margin-bottom:14px}
.find .box{position:relative;flex:0 1 340px}
.find .i{position:absolute;left:12px;top:11px;color:var(--mute);pointer-events:none}
.find input{padding-left:38px}
.muted{color:var(--mute);font-size:13px}
input,textarea{width:100%;padding:9px 12px;border:1px solid var(--ctl);border-radius:8px;font:inherit;line-height:20px;color:var(--ink);background:#fff;box-shadow:var(--sh)}
input::placeholder{color:#7A8499}
input:focus,textarea:focus{outline:none;border-color:var(--brand);box-shadow:0 0 0 3px rgba(31,63,191,.14)}
.people{background:#fff;border:1px solid var(--line);border-radius:10px;box-shadow:var(--sh)}
.people>details:not(:last-child),.people>.none:not(:last-child){border-bottom:1px solid var(--line)}
summary{list-style:none;display:grid;grid-template-columns:36px minmax(0,1.5fr) minmax(0,1.5fr) minmax(0,1.2fr) 70px 18px;gap:14px;align-items:center;padding:14px 18px;cursor:pointer;border-radius:10px}
summary::-webkit-details-marker{display:none}
summary:hover{background:#F9FAFB}
summary .chev{color:var(--mute);transition:transform .15s}
details[open] summary .chev{transform:rotate(180deg)}
.av{width:36px;height:36px;border-radius:50%;background:#EAECF0;color:#344054;display:flex;align-items:center;justify-content:center;font-weight:600;font-size:13px}
.nm{font-weight:600}
.cut{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.pill{display:inline-block;font-size:12px;font-weight:500;padding:1px 8px;border-radius:6px;background:#F2F4F7;color:#344054;white-space:nowrap}
.pill.ok{background:var(--ok-l);color:var(--ok)}.pill.warn{background:var(--warn-l);color:var(--warn)}.pill.bad{background:var(--bad-l);color:var(--bad)}
.more{padding:4px 18px 20px 68px}
.kv{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:14px 20px;margin-bottom:18px}
.kv dt{font-size:13px;color:var(--mute)}
.kv dd{overflow-wrap:anywhere}
.acct-code{font:inherit}
.never{color:var(--warn)}
.row{display:flex;gap:10px;flex-wrap:wrap}
.none{color:var(--mute);text-align:center;padding:36px 18px}
.ov{position:fixed;inset:0;background:rgba(16,24,40,.5);display:none;z-index:100;align-items:flex-start;justify-content:center;padding:40px 16px;overflow:auto}
.ov.open{display:flex}
.modal{background:#fff;border-radius:12px;width:100%;max-width:560px;max-height:calc(100vh - 80px);max-height:calc(100dvh - 80px);display:flex;flex-direction:column;box-shadow:0 20px 40px -8px rgba(16,24,40,.28)}
.mh{padding:18px 24px;border-bottom:1px solid var(--line);display:flex;align-items:center;gap:10px}
.mh h2{font-size:16px;font-weight:600;overflow-wrap:anywhere}
.mh .x{margin-left:auto;background:none;border:0;border-radius:6px;width:32px;height:32px;display:flex;align-items:center;justify-content:center;cursor:pointer;color:var(--mute);flex-shrink:0}
.mh .x:hover{background:#F2F4F7;color:var(--ink)}
.mb{padding:24px;overflow:auto;flex:1 1 auto}
.mb>p{color:var(--ink2);margin-bottom:18px;overflow-wrap:anywhere}
.mb>p:last-child{margin-bottom:0}
.mf{padding:16px 24px;border-top:1px solid var(--line);display:flex;gap:10px;justify-content:flex-end;flex-wrap:wrap}
.f{margin-bottom:16px}
.f:last-child{margin-bottom:0}
.f label,.f .l{display:block;font-size:13px;font-weight:500;color:#344054;margin-bottom:6px}
.f .line{display:flex;gap:8px}
.f .big{font-size:16px;font-weight:600;overflow-wrap:anywhere}
.f textarea{height:210px;font-size:13px;resize:vertical}
.hint{font-size:13px;color:var(--mute);margin-top:6px}
.two{display:grid;grid-template-columns:1fr 1fr;gap:0 16px}
.seg{display:flex;gap:20px}
.seg label{display:flex;align-items:center;gap:8px;font-size:14px;font-weight:400;color:var(--ink);margin:0;cursor:pointer}
.seg input{width:16px;height:16px;accent-color:var(--brand);box-shadow:none}
.st{border-radius:8px;padding:10px 14px;margin-top:16px;font-weight:500;overflow-wrap:anywhere}
.st:empty{display:none}
.st.ok{background:var(--ok-l);color:var(--ok)}
.st.err{background:var(--bad-l);color:var(--bad)}
.po{padding:12px 0;border-bottom:1px solid var(--line2);display:flex;gap:14px;align-items:center}
.po:first-child{padding-top:0}.po:last-child{border-bottom:0;padding-bottom:0}
.po>div{flex:1;min-width:0}
.po b{font-weight:600;overflow-wrap:anywhere}
@media(max-width:760px){
  .top{padding:0 16px;height:58px;gap:12px}
  .top .who{display:none}
  .top .back{padding-right:12px}
  main{padding:24px 16px 48px}
  .ph{flex-direction:column}
  .ph .btn{width:100%}
  .find .box{flex:1}
  input,textarea,.f textarea{font-size:16px}
  summary{grid-template-columns:36px minmax(0,1fr) 18px;padding:14px 16px;gap:12px}
  summary .wide{display:none}
  .more{padding:4px 16px 18px}
  .more .btn{flex:1 1 140px}
  .two{grid-template-columns:1fr}
  .ov{padding:16px 12px}
  .modal{max-height:calc(100vh - 32px);max-height:calc(100dvh - 32px)}
  .mb{padding:18px}.mh,.mf{padding:14px 18px}
  .mf .btn{flex:1 1 auto}
}
@media(prefers-reduced-motion:reduce){*{transition:none!important}}
</style>
</head>
<body>
<header class="top">
  <a class="back" href="{{ url_for('__BACK__') }}"><svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="m14 6-6 6 6 6"/></svg>__BACKNAME__</a>
  <span class="name">__TITLE__</span>
  <span class="sp"></span>
  <span class="who">{{ full_name }}</span>
  <a href="{{ url_for('logout') }}">Sign Out</a>
</header>
'''


def _page(title, back, back_name, body):
    return (_HEAD.replace('__TITLE__', title).replace('__BACKNAME__', back_name).replace('__BACK__', back)
            + body + '\n</body>\n</html>')


ADMIN_HOME_TEMPLATE = _page('Admin Panel', 'dashboard', 'Apps', r'''<main>
  <div class="ph"><div><h1>Admin Panel</h1><p class="sub">Manage who can sign in and what they can do.</p></div></div>
  <div class="tiles">
    <a class="tile" href="{{ url_for('manage_techs') }}">
      <span class="ico"><svg class="i" viewBox="0 0 24 24" aria-hidden="true"><circle cx="9" cy="8" r="3.500"/><path d="M2.500 20c0-3.500 2.900-5.500 6.500-5.500s6.500 2 6.500 5.500M16 4.800a3.500 3.500 0 0 1 0 6.400M18 14.900c2.100.7 3.500 2.400 3.500 5.100"/></svg></span>
      <div><b>Technicians</b><span>Add service and install techs, reset passwords, email login links and see each tech's POs.</span></div>
    </a>
    <a class="tile" href="{{ url_for('manage_office_admins') }}">
      <span class="ico"><svg class="i" viewBox="0 0 24 24" aria-hidden="true"><rect x="4.500" y="10.500" width="15" height="10.500" rx="2"/><path d="M8 10.500V7a4 4 0 0 1 8 0v3.500"/></svg></span>
      <div><b>Office accounts</b><span>Add or remove office logins, change usernames and reset passwords.</span></div>
    </a>
    <a class="tile" href="{{ url_for('quotes.admin_page') }}">
      <span class="ico"><svg class="i" viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="2.500" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3.500"/></svg></span>
      <div><b>Quotes settings</b><span>Choose which techs can send and approve quotes, who gets the alerts, and see every quote request.</span></div>
    </a>
  </div>
</main>''')

_PEOPLE = r'''{%- macro person(p, kind) -%}
{%- set name = p[2] or p[1] -%}
<details data-search="{{ ((p[2] or '') ~ ' ' ~ (p[1] or ''))|lower }}" data-id="{{ p[0] }}" data-acct="{{ {'id': p[0], 'username': p[1] or '', 'name': name, 'email': p[3] or ''}|tojson|forceescape }}">
  <summary>
    <span class="av">{{ name[:1]|upper }}</span>
    <div class="cut"><div class="nm cut">{{ name }}</div><div class="muted cut"><code class="acct-code">{{ p[1] }}</code></div></div>
    <div class="cut wide">{% if p[3] %}{{ p[3] }}{% else %}<span class="muted">No email on file</span>{% endif %}</div>
    <div class="wide{{ '' if p[5] else ' never' }}">{{ p[5]|login_when }}</div>
    <div class="muted wide">{% if kind != 'office' %}{% set n = tech_pos[p[0]]|length %}{{ n }} PO{{ '' if n == 1 else 's' }}{% endif %}</div>
    <svg class="i chev" viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>
  </summary>
  <div class="more">
    <dl class="kv">
      <div><dt>Role</dt><dd>{{ 'Office' if kind == 'office' else 'Technician · ' ~ kind|title }}</dd></div>
      <div><dt>Email</dt><dd>{{ p[3] or 'None on file' }}</dd></div>
      <div><dt>Last sign-in</dt><dd>{{ p[5]|login_when }}</dd></div>
      <div><dt>Added</dt><dd>{{ (p[4] or '')[:10] or 'Unknown' }}</dd></div>
    </dl>
    <div class="row">
      {% if kind != 'office' %}<button type="button" class="btn" data-do="pos">View POs</button>{% endif %}
      <button type="button" class="btn" data-do="reset">Reset password</button>
      {% if kind != 'office' and p[3] %}<button type="button" class="btn" data-do="link">Email setup link</button>{% endif %}
      <button type="button" class="btn" data-do="rename">Change username</button>
      <button type="button" class="btn bad" data-do="delete">Delete</button>
    </div>
  </div>
</details>
{%- endmacro -%}
<main>
__TOP__
  <div class="find">
    <div class="box"><svg class="i" viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="6.500"/><path d="m16 16 4.500 4.500"/></svg>
      <input type="search" id="tech-search" placeholder="Search by name or username" aria-label="Search by name or username" autocomplete="off"></div>
    <span class="muted" id="count" aria-live="polite"></span>
  </div>
  <div class="people" id="people">
__LIST__
    <div class="none" id="none" hidden></div>
  </div>
</main>

<div class="ov" id="add-modal"><form class="modal" role="dialog" aria-modal="true" aria-labelledby="add-title">
  <div class="mh"><h2 id="add-title">__ADDTITLE__</h2>__X__</div>
  <div class="mb">
__KIND__
    <div class="two">
      <div class="f"><label for="n-name">Full name</label><input id="n-name" required autocomplete="off"></div>
      <div class="f"><label for="n-user">Username</label><input id="n-user" required autocomplete="off" autocapitalize="none" spellcheck="false"></div>
    </div>
    <div class="f"><label for="n-email">Email__OPT__</label><input id="n-email" type="email" autocomplete="off"__REQ__></div>
    <div class="f"><label for="n-pw">Password</label><div class="line"><input id="n-pw" required minlength="6" autocomplete="off" spellcheck="false"><button type="button" class="btn" data-gen="n-pw">New suggestion</button></div>
      <div class="hint">We suggested one. You can type your own, at least 6 characters.</div></div>
    <div class="st" role="status"></div>
  </div>
  <div class="mf"><button type="button" class="btn" data-close>Cancel</button><button class="btn pri">Add account</button></div>
</form></div>

<div class="ov" id="acct-modal"><form class="modal" role="dialog" aria-modal="true" aria-labelledby="am-title">
  <div class="mh"><h2 id="am-title"></h2>__X__</div>
  <div class="mb">
    <p id="am-sub"></p>
    <div class="f"><span class="l">Username</span><div class="big" id="am-user"></div></div>
    <div class="f" id="am-edit"><label for="am-pw">New password</label><div class="line"><input id="am-pw" required minlength="6" autocomplete="off" spellcheck="false"><button type="button" class="btn" data-gen="am-pw">New suggestion</button></div>
      <div class="hint">It can't be looked up later, so copy the welcome message once it's saved.</div></div>
    <div class="f" id="am-show"><span class="l">Password</span><div class="big" id="am-shown"></div></div>
    <div class="f" id="am-msgbox"><label for="am-msg">Welcome message</label><textarea id="am-msg" readonly></textarea></div>
    <div class="st" role="status"></div>
  </div>
  <div class="mf"><button type="button" class="btn" data-close id="am-close"></button><button type="button" class="btn" id="am-link">__LINKLABEL__</button><button type="button" class="btn pri" id="am-copy">Copy message</button><button class="btn pri" id="am-save">Save password</button></div>
</form></div>

<div class="ov" id="ask-modal"><form class="modal" role="dialog" aria-modal="true" aria-labelledby="ask-title">
  <div class="mh"><h2 id="ask-title"></h2>__X__</div>
  <div class="mb"><p id="ask-text"></p>
    <div class="f" id="ask-box"><label for="ask-in">New username</label><input id="ask-in" autocomplete="off" autocapitalize="none" spellcheck="false"><div class="hint">Letters, numbers and . _ - @ only, no spaces.</div></div>
    <div class="st" role="status"></div></div>
  <div class="mf"><button type="button" class="btn" data-close>Cancel</button><button class="btn pri" id="ask-ok"></button></div>
</form></div>

<div class="ov" id="po-modal"><div class="modal" role="dialog" aria-modal="true" aria-labelledby="po-title">
  <div class="mh"><h2 id="po-title"></h2>__X__</div><div class="mb" id="po-list"></div>
</div></div>

<script>
const OFFICE=__OFFICE__, APP_URL='__APP_URL__', POS={{ (tech_pos or {})|tojson }};
const $=id=>document.getElementById(id);
const esc=s=>String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let cur=null, dirty=false, busy=false, back=null;

function show(id,focus){back=back||document.activeElement;$(id).classList.add('open');status(id,'');const f=focus&&$(focus);if(f){f.focus();f.select();}else{const b=$(id).querySelector('.mf .btn:not([hidden]), .x');if(b)b.focus();}}
function hide(){document.querySelectorAll('.ov.open').forEach(o=>o.classList.remove('open'));if(dirty)location.reload();if(back)back.focus();back=null;}
function status(id,text,ok){const s=$(id).querySelector('.st');if(s){s.textContent=text||'';s.className='st '+(ok?'ok':'err');}}
async function post(url,body){
  try{const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':document.querySelector('meta[name=csrf-token]').content},body:JSON.stringify(body)});return await r.json();}
  catch(e){return {success:false,error:'That didn\'t go through. Refresh the page and try again.'};}
}
// One request at a time: a second click while saving does nothing.
async function run(modal,btn,url,body){if(busy)return null;busy=btn.disabled=true;status(modal,'');const j=await post(url,body);busy=btn.disabled=false;if(!j.success)status(modal,j.error||'Something went wrong');return j.success?j:null;}

function tempPassword(){
  const w=['Blue','Pump','Lake','Sun','Pine','Rock','Wave','Bird','Tree','Gold','Fish','Leaf','Moon','Star','Palm','Reef','Bear','Wolf','Hawk','Rain','Snow','Sand','Corn','Mint','Plum','Lime','Kite','Boat','Dock','Bell','Lamp','Road'];
  const r=crypto.getRandomValues(new Uint32Array(3));
  return w[r[0]%w.length]+'-'+w[r[1]%w.length]+'-'+(100+r[2]%900);
}
function welcomeText(a,pw){
  return 'Subject: Your Office App login\n\nHi '+(a.name||a.username).split(' ')[0]+',\n\nYour Office App account is ready. Here are your login details:\n\n'+
    'App link: '+APP_URL+'\nUsername: '+a.username+'\nPassword: '+pw+'\n\n'+
    'Add the app to your home screen so it opens like a regular app:\n\n'+
    'iPhone (Safari):\n  1. Open '+APP_URL+' in Safari.\n  2. Tap the Share button (square with an arrow).\n  3. Tap "Add to Home Screen", then "Add".\n\n'+
    'Android (Chrome):\n  1. Open '+APP_URL+' in Chrome.\n  2. Tap the menu (three dots, top right).\n  3. Tap "Add to Home screen" (or "Install app"), then "Add".\n\n'+
    'Sign in with the username and password above. If you have any trouble, just let the office know.\n\nThanks!';
}

// Reset-password and new-account dialog. pw is set once the password is saved.
function account(a,title,sub,pw){
  cur=a;$('am-title').textContent=title;$('am-sub').textContent=sub;$('am-user').textContent=a.username;
  $('am-edit').hidden=$('am-save').hidden=!!pw;$('am-show').hidden=$('am-msgbox').hidden=$('am-copy').hidden=!pw;
  $('am-link').hidden=OFFICE||!a.email;$('am-close').textContent=pw?'Done':'Cancel';
  if(pw){$('am-shown').textContent=pw;$('am-msg').value=welcomeText(a,pw);}else $('am-pw').value=tempPassword();
  show('acct-modal',pw?'':'am-pw');
}
$('acct-modal').firstElementChild.addEventListener('submit',async e=>{
  e.preventDefault();if($('am-save').hidden)return;
  const pw=$('am-pw').value.trim();
  if(pw.length<6)return status('acct-modal','Password must be at least 6 characters');
  const j=await run('acct-modal',$('am-save'),OFFICE?'/edit_office_admin_password':'/reset_tech_password',{[OFFICE?'admin_id':'tech_id']:cur.id,password:pw});
  if(j){account(cur,'Password reset for '+cur.name,'Now send them their new login. The password is not shown again after you close this.',pw);status('acct-modal','Password saved',true);}
});
$('am-copy').addEventListener('click',async()=>{
  const t=$('am-msg');
  try{await navigator.clipboard.writeText(t.value);}catch(e){t.select();document.execCommand('copy');}
  status('acct-modal','Message copied. Paste it into a text or email.',true);
});
$('am-link').addEventListener('click',()=>setupLink(cur));

function ask(o){
  $('ask-title').textContent=o.title;$('ask-text').textContent=o.text;$('ask-ok').textContent=o.ok;$('ask-ok').className='btn '+(o.danger?'del':'pri');
  $('ask-box').hidden=o.value===undefined;$('ask-in').value=o.value||'';ask.go=o.go;
  document.querySelectorAll('.ov.open').forEach(m=>m.classList.remove('open'));
  show('ask-modal',o.value===undefined?'':'ask-in');
}
$('ask-modal').firstElementChild.addEventListener('submit',e=>{e.preventDefault();ask.go($('ask-in').value.trim(),$('ask-ok'));});

function setupLink(a){
  ask({title:'Email a setup link',text:'Email '+a.email+' a link to choose their own password? It works once and expires in 24 hours.',ok:'Send link',
    go:async(v,b)=>{const j=await run('ask-modal',b,'/send_tech_setup_link',{tech_id:a.id});if(j){status('ask-modal',j.message,true);b.disabled=true;}}});
  $('ask-ok').disabled=false;
}
const DO={
  reset:a=>account(a,'Reset password for '+a.name,'Pick a new password and save it, then copy the welcome message to send them.'),
  link:setupLink,
  rename:a=>ask({title:'Change username',text:a.name+' signs in as "'+a.username+'" now. They\'ll use the new username from now on, and their records move with them.',ok:'Change username',value:a.username,
    go:async(v,b)=>{if(!v||v===a.username)return hide();if(await run('ask-modal',b,'/office_admin/rename_user',{user_id:a.id,username:v}))location.reload();}}),
  delete:a=>ask({title:'Delete '+a.name+'?',text:OFFICE?'They won\'t be able to sign in any more. This can\'t be undone.':'They won\'t be able to sign in any more. Their PO history is kept. This can\'t be undone.',ok:'Delete account',danger:true,
    go:async(v,b)=>{if(await run('ask-modal',b,OFFICE?'/delete_office_admin':'/delete_tech',{[OFFICE?'admin_id':'user_id']:a.id}))location.reload();}}),
  pos:a=>{
    $('po-title').textContent='POs from '+a.name;
    $('po-list').innerHTML=(POS[a.id]||[]).map(p=>{
      const t=p[1]||'', x=t==='service'?'S':t==='install'?'I':'', st=String(p[3]||'');
      const num=x?x+'-'+String(p[0]).padStart(5,'0'):p[0], cost=parseFloat(p[5]);
      return '<div class="po"><div><b>'+esc(num)+' · '+esc(t==='service'&&p[6]?p[6]:p[2])+'</b><div class="muted">'+esc((p[4]||'').slice(0,10)||'No date')+(cost?' · $'+cost.toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2}):'')+'</div></div>'+
        '<span class="pill '+(st==='approved'?'ok':st==='denied'?'bad':'warn')+'">'+esc(st.charAt(0).toUpperCase()+st.slice(1).replace(/_/g,' '))+'</span></div>';
    }).join('')||'<p>No POs from this technician yet.</p>';
    show('po-modal');}
};
$('people').addEventListener('click',e=>{const b=e.target.closest('[data-do]');if(b){$('ask-ok').disabled=false;DO[b.dataset.do](JSON.parse(b.closest('details').dataset.acct));}});

$('add').addEventListener('click',()=>{$('add-modal').firstElementChild.reset();$('n-pw').value=tempPassword();show('add-modal','n-name');});
$('add-modal').firstElementChild.addEventListener('submit',async e=>{
  e.preventDefault();
  const f={full_name:$('n-name').value.trim(),username:$('n-user').value.trim(),email:$('n-email').value.trim(),password:$('n-pw').value.trim()};
  const k=document.querySelector('[name=kind]:checked');if(k)f.tech_type=k.value;
  const j=await run('add-modal',e.submitter||e.target.querySelector('.pri'),OFFICE?'/add_office_admin':'/add_tech',f);
  if(!j)return;
  dirty=true;$('add-modal').classList.remove('open');
  account({id:j.tech_id,username:j.username||f.username,name:f.full_name,email:f.email},f.full_name+' is set up','Send them their login now. The password is not shown again after you close this.',f.password);
});

document.querySelectorAll('[data-gen]').forEach(b=>b.addEventListener('click',()=>{$(b.dataset.gen).value=tempPassword();}));
document.querySelectorAll('[data-close]').forEach(b=>b.addEventListener('click',hide));
document.querySelectorAll('.ov').forEach(o=>o.addEventListener('mousedown',e=>{if(e.target===o)hide();}));
document.addEventListener('keydown',e=>{
  const o=document.querySelector('.ov.open');if(!o)return;
  if(e.key==='Escape')hide();
  if(e.key==='Tab'){const f=[...o.querySelectorAll('button,input,textarea')].filter(x=>x.offsetParent&&!x.disabled),a=f[0],z=f[f.length-1];
    if(e.shiftKey&&document.activeElement===a){e.preventDefault();z.focus();}else if(!e.shiftKey&&document.activeElement===z){e.preventDefault();a.focus();}}
});

const cards=[...document.querySelectorAll('[data-search]')];
function find(){
  const q=$('tech-search').value.trim().toLowerCase();let n=0;
  cards.forEach(c=>{const hit=c.dataset.search.includes(q);c.hidden=!hit;if(hit)n++;});
  $('count').textContent=q?n+' of '+cards.length:cards.length+(cards.length===1?' account':' accounts');
  $('none').hidden=n>0;$('none').textContent=cards.length?'No one matches your search.':'No accounts here yet.';
}
$('tech-search').addEventListener('input',find);find();
</script>'''

_X = ('<button type="button" class="x" data-close aria-label="Close"><svg class="i" viewBox="0 0 24 24" aria-hidden="true">'
      '<path d="M6 6l12 12M18 6 6 18"/></svg></button>')


def _people(office, app_url, **parts):
    body = _PEOPLE
    for key, value in dict(parts, X=_X, OFFICE='true' if office else 'false', APP_URL=app_url).items():
        body = body.replace(f'__{key}__', value)
    return body


def techs_template(app_url):
    return _page('Technicians', 'office_admin', 'Admin Panel', _people(
        False, app_url, ADDTITLE='Add a technician', OPT=' (optional)', REQ='', LINKLABEL='Email a link',
        TOP='''  <div class="ph"><div><h1>Technicians</h1><p class="sub">Open a name to reset a password, change a username or see their POs.</p></div>
    <button type="button" class="btn pri" id="add">Add technician</button></div>
  <nav class="tabs" aria-label="Technician type">
    <a href="{{ url_for('manage_techs') }}"{% if not kind %} class="on" aria-current="page"{% endif %}>All</a>
    <a href="{{ url_for('manage_service_techs') }}"{% if kind == 'service' %} class="on" aria-current="page"{% endif %}>Service</a>
    <a href="{{ url_for('manage_install_techs') }}"{% if kind == 'install' %} class="on" aria-current="page"{% endif %}>Install</a>
  </nav>''',
        LIST='''    {% for t in techs %}{{ person(t, t[7]) }}
    {% endfor %}''',
        KIND='''    <div class="f"><span class="l">Type</span><div class="seg">
      <label><input type="radio" name="kind" value="service"{% if kind != 'install' %} checked{% endif %}> Service</label>
      <label><input type="radio" name="kind" value="install"{% if kind == 'install' %} checked{% endif %}> Install</label></div></div>'''))


def office_accounts_template(app_url):
    return _page('Office accounts', 'office_admin', 'Admin Panel', _people(
        True, app_url, ADDTITLE='Add an office account', OPT='', REQ=' required', LINKLABEL='', KIND='',
        TOP='''  <div class="ph"><div><h1>Office accounts</h1><p class="sub">Everyone here can open the office side of the app and manage these logins.</p></div>
    <button type="button" class="btn pri" id="add">Add office account</button></div>''',
        LIST='''    {% for a in admins %}{{ person(a, 'office') }}
    {% endfor %}'''))
