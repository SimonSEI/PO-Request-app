"""The HR page (/hr). One template: the employee side for everyone, the admin side for HR admins.
All data comes from hr.py's JSON API; everything shown is escaped with esc()."""

HR_TEMPLATE = r'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>HR — The Office App</title>
<meta name="csrf-token" content="{{ csrf_token() }}">
<style>
:root{--brand:#1F3FBF;--brand-d:#18329B;--brand-l:#EEF2FD;--navy:#13186F;--ink:#101828;--ink2:#475467;--mute:#667085;
--bg:#F7F8FA;--card:#fff;--line:#E4E7EC;--line2:#F0F2F5;--ctl:#D0D5DD;--ok:#067647;--ok-l:#ECFDF3;--warn:#B54708;--warn-l:#FFFAEB;
--bad:#B42318;--bad-l:#FEF3F2;--r:10px;--sh:0 1px 2px rgba(16,24,40,.05)}
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:Inter,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:var(--bg);color:var(--ink);font-size:14px;line-height:1.5;-webkit-font-smoothing:antialiased}
a{color:var(--brand);text-decoration:none}
a:hover{text-decoration:underline}
b{font-weight:600}
button{font-family:inherit}
:focus-visible{outline:2px solid var(--brand);outline-offset:2px}
.i{width:18px;height:18px;flex-shrink:0;fill:none;stroke:currentColor;stroke-width:1.75;stroke-linecap:round;stroke-linejoin:round;vertical-align:-4px}
.btn .i{width:16px;height:16px;vertical-align:0}
.top{background:#fff;border-bottom:1px solid var(--line);padding:0 28px;height:64px;display:flex;align-items:center;gap:16px;position:sticky;top:0;z-index:50}
.top .back{color:var(--ink2);font-size:13px;font-weight:500;display:flex;align-items:center;gap:6px;padding-right:16px;border-right:1px solid var(--line);height:28px}
.top .back:hover{color:var(--ink);text-decoration:none}
.top h1{font-size:15px;font-weight:600;letter-spacing:-.1px}
.top .sp{flex:1}
.switch{display:flex;background:#F2F4F7;border-radius:8px;padding:3px}
.switch button{background:none;border:0;color:var(--ink2);padding:6px 14px;border-radius:6px;font-size:13px;font-weight:500;cursor:pointer}
.switch button.on{background:#fff;color:var(--ink);font-weight:600;box-shadow:0 1px 2px rgba(16,24,40,.12)}
.who{font-size:13px;font-weight:500;color:var(--ink2);padding-left:16px;border-left:1px solid var(--line)}
.shell{display:flex;min-height:calc(100vh - 64px)}
nav.side{width:236px;flex-shrink:0;padding:20px 14px;position:sticky;top:64px;align-self:flex-start;height:calc(100vh - 64px);overflow:auto;background:#fff;border-right:1px solid var(--line)}
nav.side .grp{font-size:12px;font-weight:500;color:var(--mute);padding:0 10px 6px}
nav.side .grp:not(:first-child){margin-top:22px}
nav.side button{display:flex;width:100%;align-items:center;gap:10px;background:none;border:0;padding:8px 10px;margin-bottom:2px;border-radius:7px;font-size:14px;font-weight:500;color:var(--ink2);cursor:pointer;text-align:left}
nav.side button:hover{background:#F5F6F8;color:var(--ink)}
nav.side button.on{background:var(--brand-l);color:var(--brand)}
.ct{margin-left:auto;background:var(--warn-l);color:var(--warn);border:1px solid #FEDF89;font-size:11px;font-weight:600;border-radius:100px;padding:0 7px;line-height:18px}
main{flex:1;padding:32px 36px 56px;min-width:0;max-width:1240px}
h2{font-size:24px;font-weight:600;letter-spacing:-.5px;line-height:1.3;margin-bottom:4px}
.sub{color:var(--ink2);margin-bottom:24px;max-width:70ch}
.grid{display:grid;gap:20px}
.g4+.g2{margin-top:20px}
.g2{grid-template-columns:repeat(auto-fit,minmax(min(400px,100%),1fr))}
.g4{grid-template-columns:repeat(auto-fit,minmax(200px,1fr));align-items:stretch}
.card{background:var(--card);border:1px solid var(--line);border-radius:var(--r);box-shadow:var(--sh);padding:20px}
.card h3{font-size:15px;font-weight:600;letter-spacing:-.1px;margin-bottom:12px;display:flex;align-items:center;gap:8px;min-height:28px}
.card h3 .r{margin-left:auto}
.stat .l{font-size:13px;color:var(--ink2);font-weight:500}
.stat .n{font-size:28px;font-weight:600;letter-spacing:-.8px;line-height:1.25;margin-top:6px;font-variant-numeric:tabular-nums}
.stat .x{font-size:13px;color:var(--mute);margin-top:4px}
.stat[onclick]{transition:border-color .15s}
.stat[onclick]:hover{border-color:#98A2B3}
.bar{height:6px;background:#EAECF0;border-radius:100px;overflow:hidden;margin:10px 0 6px}
.bar i{display:block;height:100%;background:var(--brand);border-radius:100px}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
th{font-size:12px;color:var(--mute);font-weight:500;text-align:left;padding:8px 12px;border-bottom:1px solid var(--line);white-space:nowrap}
td{padding:12px;border-bottom:1px solid var(--line2);vertical-align:middle}
th:first-child,td:first-child{padding-left:4px}
tr:last-child td{border-bottom:0}
tr.click{cursor:pointer}
tr.click:hover td{background:#F9FAFB}
.tbl{overflow-x:auto}
.pill{display:inline-block;font-size:12px;font-weight:500;padding:1px 8px;border-radius:6px;background:#F2F4F7;color:#344054;white-space:nowrap}
.p-Pending,.p-Open,.p-soon{background:var(--warn-l);color:var(--warn)}
.p-Approved,.p-Active,.p-Answered,.p-ok{background:var(--ok-l);color:var(--ok)}
.p-Denied,.p-Terminated,.p-expired{background:var(--bad-l);color:var(--bad)}
.p-Cancelled,.p-Closed{background:#F2F4F7;color:var(--ink2)}
.p-On{background:var(--brand-l);color:var(--brand)}
.btn{display:inline-flex;align-items:center;justify-content:center;gap:7px;border:1px solid var(--ctl);background:#fff;color:#344054;padding:8px 14px;border-radius:8px;font-size:14px;line-height:20px;font-weight:500;cursor:pointer;white-space:nowrap;box-shadow:var(--sh);transition:background .12s}
.btn:hover{background:#F9FAFB;text-decoration:none}
.btn.pri{background:var(--brand);border-color:var(--brand);color:#fff}
.btn.pri:hover{background:var(--brand-d)}
.btn.ok{background:var(--brand);border-color:var(--brand);color:#fff}
.btn.ok:hover{background:var(--brand-d)}
.btn.bad{color:var(--bad)}
.btn.bad:hover{background:var(--bad-l);border-color:#FDA29B}
.btn.sm{padding:4px 10px;font-size:13px}
.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.row .sp{flex:1}
.empty{color:var(--mute);padding:20px 0;text-align:center}
.list>div{padding:12px 0;border-bottom:1px solid var(--line2);display:flex;gap:12px;align-items:center}
.list>div:first-child{padding-top:4px}
.list>div:last-child{border-bottom:0;padding-bottom:0}
.muted{color:var(--mute);font-size:13px}
.f{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:16px}
.f label{display:block;font-size:13px;font-weight:500;color:#344054;margin-bottom:6px}
.f .full{grid-column:1/-1}
input,select,textarea{width:100%;padding:9px 12px;border:1px solid var(--ctl);border-radius:8px;font:inherit;line-height:20px;color:var(--ink);background:#fff;box-shadow:var(--sh)}
select{appearance:none;padding-right:34px;background:#fff url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='16' height='16' fill='none' stroke='%23667085' stroke-width='1.75' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m4 6 4 4 4-4'/%3E%3C/svg%3E") no-repeat right 11px center}
input::placeholder,textarea::placeholder{color:#7A8499}
input:focus,select:focus,textarea:focus{outline:none;border-color:var(--brand);box-shadow:0 0 0 3px rgba(31,63,191,.14)}
textarea{min-height:90px;resize:vertical}
input[type=checkbox]{width:16px;height:16px;accent-color:var(--brand);box-shadow:none;flex-shrink:0}
.f .chk,.chk{display:flex;align-items:center;gap:9px;font-size:14px;font-weight:400;color:var(--ink);margin-bottom:0}
.sec{font-size:14px;font-weight:600;color:var(--ink);margin-top:12px;padding-top:20px;border-top:1px solid var(--line);grid-column:1/-1}
.f>.sec:first-child{margin-top:0;padding-top:0;border-top:0}
.ann{padding:14px 0;border-bottom:1px solid var(--line2)}
.ann:last-child{border-bottom:0;padding-bottom:0}
h3+.ann{padding-top:0}
.ann b{display:block}
.ann p{white-space:pre-wrap;color:var(--ink2);margin:2px 0 6px}
.reply{background:#F9FAFB;border:1px solid var(--line);border-radius:8px;padding:12px 14px!important;margin:12px 0 0}
.banner{background:#fff;border:1px solid var(--line);box-shadow:var(--sh);border-radius:var(--r);padding:12px 16px;margin-bottom:12px;display:flex;gap:12px;align-items:center}
.banner>.i{color:var(--warn)}
.banner+.grid,.banner+.card{margin-top:20px}
.tabs{display:flex;gap:20px;border-bottom:1px solid var(--line);margin:0 0 20px;overflow-x:auto}
.tabs button{background:none;border:0;border-bottom:2px solid transparent;padding:10px 0;font-size:14px;font-weight:500;color:var(--mute);cursor:pointer;white-space:nowrap}
.tabs button:hover{color:var(--ink)}
.tabs button.on{color:var(--brand);border-color:var(--brand)}
.ov{position:fixed;inset:0;background:rgba(16,24,40,.5);display:none;z-index:100;align-items:flex-start;justify-content:center;padding:40px 16px;overflow:auto}
.ov.show{display:flex}
.modal{background:#fff;border-radius:12px;width:100%;max-width:600px;max-height:calc(100vh - 80px);max-height:calc(100dvh - 80px);display:flex;flex-direction:column;box-shadow:0 20px 40px -8px rgba(16,24,40,.28)}
.modal.wide{max-width:940px}
.modal .mh{padding:18px 24px;border-bottom:1px solid var(--line);display:flex;align-items:center;gap:10px}
.modal .mh h3{font-size:16px;font-weight:600}
.modal .mh .x{margin-left:auto;background:none;border:0;border-radius:6px;width:32px;height:32px;display:flex;align-items:center;justify-content:center;cursor:pointer;color:var(--mute)}
.modal .mh .x:hover{background:#F2F4F7;color:var(--ink)}
.modal .mb{padding:24px;overflow:auto;flex:1 1 auto}
.modal .mf{padding:16px 24px;border-top:1px solid var(--line);display:flex;gap:10px;justify-content:flex-end}
.toast{position:fixed;bottom:24px;left:50%;transform:translateX(-50%);background:var(--ink);color:#fff;padding:11px 18px;border-radius:8px;font-weight:500;z-index:200;display:none;max-width:90vw;box-shadow:0 12px 24px -6px rgba(16,24,40,.3)}
.toast.err{background:var(--bad)}
.av{width:36px;height:36px;border-radius:50%;background:#EAECF0;color:#344054;display:flex;align-items:center;justify-content:center;font-weight:600;flex-shrink:0;font-size:13px}
.ic{width:36px;height:36px;border-radius:8px;border:1px solid var(--line);color:var(--ink2);display:flex;align-items:center;justify-content:center;flex-shrink:0}
.search{max-width:280px}
.mob{display:none}
@media(max-width:480px){.top img{display:none}.top{gap:8px}.top h1{font-size:14px;letter-spacing:-.01em}.top .switch button{padding-left:8px;padding-right:8px}}
@media(max-width:860px){
  nav.side,.who{display:none}
  .mob{display:flex;gap:20px;padding:0 16px;overflow-x:auto;background:#fff;border-bottom:1px solid var(--line);scrollbar-width:none}
  .mob::-webkit-scrollbar{display:none}
  .mob button{background:none;border:0;border-bottom:2px solid transparent;padding:12px 0;font-size:14px;font-weight:500;color:var(--mute);white-space:nowrap;display:flex;align-items:center;gap:6px}
  .mob button.on{color:var(--brand);border-color:var(--brand)}
  main{padding:24px 16px 48px}
  .top{padding:0 16px;height:58px;gap:10px}
  .top .back{padding-right:10px}
  .top h1{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .switch button{padding:6px 10px}
  .grid{gap:16px}
  .card{padding:16px}
  .search{max-width:none;flex:1 1 100%}
  .search:last-child{margin-bottom:16px}
  #dirtbl :is(th,td):nth-child(4),#dirtbl :is(th,td):nth-child(5){display:none}
  input,select,textarea{font-size:16px}
  .ov{padding:0}
  .modal{border-radius:0;height:100dvh;max-height:none}
  .modal .mb{padding:20px 16px}
  .modal .mh,.modal .mf{padding-left:16px;padding-right:16px}
}
@media(prefers-reduced-motion:reduce){*{transition:none!important}}
</style>
</head>
<body>
<header class="top">
  <a class="back" href="/dashboard"><svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="M19 12H5M11 18l-6-6 6-6"/></svg>Apps</a>
  <img src="/ui/logo.png" alt="Stahlman-England" width="50" height="27">
  <h1>Human Resources</h1>
  <span class="sp"></span>
  {% if is_admin %}
  <div class="switch" role="tablist" aria-label="Side">
    <button id="sw-emp" onclick="setView('emp')">Employee</button>
    <button id="sw-admin" onclick="setView('admin')">Admin</button>
  </div>
  {% endif %}
  <span class="who">{{ full_name }}</span>
</header>
<div class="mob" id="mobnav"></div>
<div class="shell">
  <nav class="side" id="side"></nav>
  <main id="main"><div class="empty">Loading…</div></main>
</div>
<div class="ov" id="ov" onclick="if(event.target===this)closeModal()"><div class="modal" id="modal"></div></div>
<div class="toast" id="toast"></div>

<script>
const IS_ADMIN = {{ is_admin|tojson }};
const LEAVE_TYPES = {{ leave_types|tojson }}, REQ_CATS = {{ request_categories|tojson }};
const EMP_TYPES = {{ employment_types|tojson }}, PAY_TYPES = {{ pay_types|tojson }}, EMP_STATUSES = {{ emp_statuses|tojson }};
const DOC_CATS = {{ doc_categories|tojson }}, NOTE_KINDS = {{ note_kinds|tojson }};
const NAV = {
  emp: [['Me',[['home','home','Home'],['timeoff','cal','Time off'],['profile','user','My profile'],['docs','doc','Documents'],['ask','msg','Ask HR']]],
        ['Company',[['directory','book','Directory']]]],
  admin: [['Manage',[['overview','chart','Overview'],['people','users','Employees'],['aleave','cal','Time off'],['adocs','doc','Documents'],['areq','msg','Requests']]],
          ['Company',[['announce','horn','Announcements'],['settings','gear','Settings & audit']]]]
};
const ICONS={home:'<path d="m3 10 9-7 9 7v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1z"/>',
 cal:'<rect x="3" y="4" width="18" height="17" rx="2"/><path d="M3 9.5h18M8 2v4M16 2v4"/>',
 user:'<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4 3.6-6.5 8-6.5s8 2.5 8 6.5"/>',
 users:'<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c0-3.5 2.9-5.5 6.5-5.5s6.5 2 6.5 5.5M16 4.8a3.5 3.5 0 0 1 0 6.4M18 14.9c2.1.7 3.5 2.4 3.5 5.1"/>',
 doc:'<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M8 13h8M8 17h5"/>',
 msg:'<path d="M21 14a2 2 0 0 1-2 2H8l-5 5V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
 book:'<path d="M5 3h13a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5z"/><path d="M5 3v18M2.5 8H5M2.5 12H5M2.5 16H5"/><circle cx="12.5" cy="10" r="2"/><path d="M9 16c0-1.8 1.6-2.8 3.5-2.8S16 14.200 16 16"/>',
 chart:'<path d="M4 20V11M10 20V4M16 20v-6M21 20H3"/>',
 horn:'<path d="M3 10v4a1 1 0 0 0 1 1h3l9 4V5L7 9H4a1 1 0 0 0-1 1zM19.500 9.500a4 4 0 0 1 0 5"/>',
 gear:'<path d="M4 7h9M19 7h1M4 17h1M11 17h9"/><circle cx="16" cy="7" r="2.500"/><circle cx="8" cy="17" r="2.500"/>',
 alert:'<path d="M12 3 2 20.500h20z"/><path d="M12 10v4.500M12 17.500v.01"/>',
 badge:'<circle cx="12" cy="9" r="6"/><path d="m8.500 14-1.500 8 5-3 5 3-1.500-8"/>',
 gift:'<rect x="3" y="8" width="18" height="4.500" rx="1"/><path d="M5 12.500V21h14v-8.500M12 8v13M12 8S10.500 3 8 3a2.500 2.500 0 0 0 0 5h4zM12 8s1.500-5 4-5a2.500 2.500 0 0 1 0 5h-4z"/>',
 link:'<path d="M10 14a5 5 0 0 0 7.500.5l3-3a5 5 0 0 0-7-7l-1.500 1.500M14 10a5 5 0 0 0-7.500-.5l-3 3a5 5 0 0 0 7 7L12 18"/>',
 plus:'<path d="M12 5v14M5 12h14"/>',up:'<path d="M12 16V4M7 9l5-5 5 5M4 20h16"/>',down:'<path d="M12 4v12M7 11l5 5 5-5M4 20h16"/>',
 x:'<path d="M6 6l12 12M18 6 6 18"/>'};
function I(n){return `<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${ICONS[n]}</svg>`;}
let view = 'emp', tab = 'home', ME = null, badges = {};

function esc(s){return String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function csrf(){const m=document.cookie.match(/(?:^|; )csrf_token=([^;]+)/);return m?decodeURIComponent(m[1]):document.querySelector('meta[name=csrf-token]').content;}
async function api(url, body, isForm){
  const o = body===undefined ? {} : {method:'POST', headers:{'X-CSRFToken':csrf()}, body: isForm?body:JSON.stringify(body)};
  if(body!==undefined && !isForm) o.headers['Content-Type']='application/json';
  let r; try{ r = await fetch(url, o); }catch(e){ toast('Could not reach the server - check your connection', true); throw e; }
  if(r.status===401){ location.href='/login?next=/hr'; throw new Error('login'); }
  const j = await r.json().catch(()=>({success:false,error:'Server error '+r.status}));
  if(!j.success){ toast(j.error||'Something went wrong', true); throw new Error(j.error); }
  return j;
}
function toast(msg, err){const t=document.getElementById('toast');t.textContent=msg;t.className='toast'+(err?' err':'');t.style.display='block';clearTimeout(t._h);t._h=setTimeout(()=>t.style.display='none',err?6000:3000);}
function fmtD(s){if(!s)return '';const d=new Date(s.length===10?s+'T12:00:00':s.replace(' ','T'));return isNaN(d)?s:d.toLocaleDateString(undefined,{month:'short',day:'numeric',year:'numeric'});}
function fmtDT(s){if(!s)return '';const d=new Date(s.replace(' ','T'));return isNaN(d)?s:d.toLocaleString(undefined,{month:'short',day:'numeric',hour:'numeric',minute:'2-digit'});}
function range(r){return r.start_date===r.end_date?fmtD(r.start_date)+(r.half_day?' (half day)':''):fmtD(r.start_date)+' – '+fmtD(r.end_date);}
function pill(s){return `<span class="pill p-${esc(String(s).split(' ')[0])}">${esc(s)}</span>`;}
function days(n){n=+n||0;return (n%1?n.toFixed(1):n)+' day'+(n===1?'':'s');}
function initials(n){return esc((n||'?').split(' ').map(x=>x[0]).join('').slice(0,2).toUpperCase());}
function opts(list, sel){return list.map(v=>`<option${v===sel?' selected':''}>${esc(v)}</option>`).join('');}
function val(id){const e=document.getElementById(id);return e?(e.type==='checkbox'?e.checked:e.value):'';}
function openModal(title, body, foot, wide){const m=document.getElementById('modal');m.className='modal'+(wide?' wide':'');
  m.innerHTML=`<div class="mh"><h3>${esc(title)}</h3><button class="x" onclick="closeModal()" aria-label="Close">${I('x')}</button></div><div class="mb">${body}</div>${foot?`<div class="mf">${foot}</div>`:''}`;
  document.getElementById('ov').classList.add('show');}
function closeModal(){document.getElementById('ov').classList.remove('show');}
document.addEventListener('keydown',e=>{if(e.key==='Escape')closeModal();});

function setView(v){ if(v==='admin'&&!IS_ADMIN) v='emp'; view=v; tab=NAV[v][0][1][0][0]; localStorage.setItem('hrView',v); drawNav(); go(tab); }
function drawNav(){
  if(IS_ADMIN){document.getElementById('sw-emp').classList.toggle('on',view==='emp');document.getElementById('sw-admin').classList.toggle('on',view==='admin');}
  let h='', m='';
  for(const [g,items] of NAV[view]){ h+=`<div class="grp">${esc(g)}</div>`; for(const [id,ic,label] of items){
    h+=`<button id="nav-${id}" class="${id===tab?'on':''}" onclick="go('${id}')">${I(ic)}${esc(label)}${badges[id]?`<span class="ct">${badges[id]}</span>`:''}</button>`;
    m+=`<button class="${id===tab?'on':''}" onclick="go('${id}')">${esc(label)}${badges[id]?`<span class="ct">${badges[id]}</span>`:''}</button>`; } }
  document.getElementById('side').innerHTML=h; const mn=document.getElementById('mobnav'), sx=mn.scrollLeft; mn.innerHTML=m; mn.scrollLeft=sx;
  const on=mn.querySelector('.on'); if(on&&(on.offsetLeft<sx||on.offsetLeft+on.offsetWidth>sx+mn.clientWidth)) mn.scrollLeft=on.offsetLeft-16;
}
function go(t){ closeModal(); tab=t; location.hash=view+'/'+t; drawNav(); const fn=VIEWS[t]; document.getElementById('main').innerHTML='<div class="empty">Loading…</div>'; if(fn) fn().catch(e=>{if(e.message!=='stale')console.error(e);}); window.scrollTo(0,0); }
// A slow page must not draw over the one opened after it.
function M(t,h){if(t!==tab)throw new Error('stale');document.getElementById('main').innerHTML=h;}

/* ───────────── EMPLOYEE SIDE ───────────── */
async function loadMe(){ ME = await api('/hr/api/me'); badges.docs = ME.to_acknowledge||0; return ME; }

function balanceCard(label, b, color){
  const pct = b.allowed ? Math.min(100, (b.used/b.allowed)*100) : 0;
  return `<div class="card stat"><div class="l">${label}</div><div class="n">${days(b.left)}</div><div class="bar"><i style="width:${pct}%;background:${color}"></i></div>
  <div class="x">${+b.used} of ${days(b.allowed)} used${b.pending?` · ${days(b.pending)} pending`:''}</div></div>`;
}

const VIEWS = {};
VIEWS.home = async()=>{
  const d = await loadMe(); drawNav();
  const me=d.me, first=(me.preferred_name||me.first_name||'there');
  const upcoming = d.leave.filter(l=>['Pending','Approved'].includes(l.status) && l.end_date >= new Date().toISOString().slice(0,10));
  const pendingAck = d.documents.filter(x=>x.requires_ack && !x.acked_at && !x.mine);
  const certAlerts = d.certs.filter(c=>c.state==='expired'||c.state==='soon');
  M('home',`<h2>Welcome, ${esc(first)}</h2><p class="sub">${esc(me.job_title||'')}${me.department?' · '+esc(me.department):''}${me.manager_name?' · Reports to '+esc(me.manager_name):''}</p>
  ${pendingAck.length?`<div class="banner">${I('doc')} <span>You have <b>${pendingAck.length}</b> document${pendingAck.length>1?'s':''} to read and acknowledge.</span><span style="flex:1"></span><button class="btn sm" onclick="go('docs')">Review</button></div>`:''}
  ${!me.emergency_phone?`<div class="banner">${I('alert')} <span>Please add an emergency contact so we know who to call.</span><span style="flex:1"></span><button class="btn sm" onclick="go('profile')">Add now</button></div>`:''}
  ${certAlerts.map(c=>`<div class="banner">${I('badge')} <span><b>${esc(c.name)}</b> ${c.state==='expired'?'has expired':'expires '+fmtD(c.expires)}. Let the office know when it is renewed.</span></div>`).join('')}
  <div class="grid g4">${balanceCard('PTO left · '+d.balances.year, d.balances.pto, '#1F3FBF')}${balanceCard('Sick days left', d.balances.sick, '#1F3FBF')}
    <div class="card stat"><div class="l">Quick actions</div><div class="row" style="margin-top:10px"><button class="btn pri" onclick="leaveForm()">${I('cal')}Request time off</button><button class="btn" onclick="askForm()">${I('msg')}Ask HR</button></div></div></div>
  <div class="grid g2">
    <div class="card"><h3>Announcements</h3>${d.announcements.length?d.announcements.map(a=>`<div class="ann"><b>${esc(a.title)}${a.pinned?' <span class="pill">Pinned</span>':''}</b><p>${esc(a.body)}</p><span class="muted">${esc(a.author)} · ${fmtD(a.created_at)}</span></div>`).join(''):'<div class="empty">No announcements right now.</div>'}</div>
    <div><div class="card" style="margin-bottom:16px"><h3>My upcoming time off</h3>${upcoming.length?`<div class="list">${upcoming.map(l=>`<div><div style="flex:1"><b>${esc(l.type)}</b><div class="muted">${range(l)} · ${days(l.days)}</div></div>${pill(l.status)}</div>`).join('')}</div>`:'<div class="empty">Nothing booked.</div>'}</div>
    <div class="card"><h3>Out today</h3>${d.whos_off.length?`<div class="list">${d.whos_off.map(w=>`<div><div class="av">${initials(w.name)}</div><div style="flex:1"><b>${esc(w.name)}</b><div class="muted">Back after ${fmtD(w.until)}</div></div></div>`).join('')}</div>`:'<div class="empty">Everyone is in today.</div>'}</div></div>
  </div>`);
};

function leaveForm(adminEmpId, people){
  const today=new Date().toISOString().slice(0,10);
  openModal(adminEmpId===undefined?'Request time off':'Add time off',
  `<div class="f">${people?`<div class="full"><label>Employee</label><select id="lv-emp">${people.map(p=>`<option value="${p.id}">${esc(p.name)}</option>`).join('')}</select></div>`:''}
  <div><label>Type</label><select id="lv-type">${opts(LEAVE_TYPES)}</select></div><div></div>
  <div><label>First day</label><input type="date" id="lv-start" value="${today}" onchange="if(val('lv-end')<this.value)document.getElementById('lv-end').value=this.value"></div>
  <div><label>Last day</label><input type="date" id="lv-end" value="${today}"></div>
  <div class="full"><label class="chk"><input type="checkbox" id="lv-half"> Half day (one day only)</label></div>
  <div class="full"><label>Note (optional)</label><textarea id="lv-note" placeholder="Anything the office should know. You don't need to give a medical reason."></textarea></div>
  ${people?`<div class="full"><label class="chk"><input type="checkbox" id="lv-approve" checked> Mark as approved</label></div>`:''}</div>
  <p class="muted" style="margin-top:10px">Weekends are not counted.</p>`,
  `<button class="btn" onclick="closeModal()">Cancel</button><button class="btn pri" onclick="submitLeave(${people?'true':'false'})">${people?'Add':'Send request'}</button>`);
}
async function submitLeave(admin){
  const body={type:val('lv-type'),start_date:val('lv-start'),end_date:val('lv-end'),half_day:val('lv-half'),note:val('lv-note')};
  if(admin){ body.employee_id=val('lv-emp'); body.approve=val('lv-approve'); await api('/hr/api/admin/leave', body); }
  else await api('/hr/api/me/leave', body);
  closeModal(); toast(admin?'Time off added':'Request sent - you will get an email when it is decided'); go(tab);
}
async function cancelLeave(id){ if(!confirm('Cancel this time off?'))return; await api(`/hr/api/me/leave/${id}/cancel`,{}); toast('Cancelled'); go('timeoff'); }

VIEWS.timeoff = async()=>{
  const d = await loadMe(); drawNav();
  const today=new Date().toISOString().slice(0,10);
  M('timeoff',`<div class="row"><div><h2>Time off</h2><p class="sub">Balances reset each January. Requests go to HR for approval.</p></div><span class="sp"></span><button class="btn pri" onclick="leaveForm()">${I('cal')}Request time off</button></div>
  <div class="grid g4">${balanceCard('PTO (vacation + personal)', d.balances.pto,'#1F3FBF')}${balanceCard('Sick', d.balances.sick,'#1F3FBF')}
  <div class="card stat"><div class="l">Other leave this year</div><div class="n">${days(d.balances.other_used)}</div><div class="x">Bereavement, jury duty, unpaid</div></div></div>
  <div class="card" style="margin-top:20px"><h3>My requests</h3>${d.leave.length?`<div class="tbl"><table><tr><th>Type</th><th>Dates</th><th>Days</th><th>Status</th><th>Note</th><th></th></tr>
  ${d.leave.map(l=>`<tr><td><b>${esc(l.type)}</b></td><td>${range(l)}</td><td>${l.days}</td><td>${pill(l.status)}${l.decided_by&&l.status!=='Pending'?`<div class="muted">by ${esc(l.decided_by)}</div>`:''}</td>
  <td>${esc(l.note)}${l.decision_note?`<div class="muted">HR: ${esc(l.decision_note)}</div>`:''}</td>
  <td>${(l.status==='Pending'||(l.status==='Approved'&&l.start_date>=today))?`<button class="btn sm bad" onclick="cancelLeave(${l.id})">Cancel</button>`:''}</td></tr>`).join('')}</table></div>`:'<div class="empty">No requests yet.</div>'}</div>`);
};

const PROFILE_FIELDS=[['sec','Contact'],['preferred_name','Preferred name'],['phone','Mobile phone','tel'],['personal_email','Personal email','email'],['shirt_size','Shirt size'],
 ['address','Street address','text','full'],['city','City'],['state','State'],['zip','ZIP'],
 ['sec','Emergency contact'],['emergency_name','Name'],['emergency_phone','Phone','tel'],['emergency_relation','Relationship']];
function fieldsHtml(list, obj, prefix){return list.map(([k,l,t,cls])=>k==='sec'?`<div class="sec">${esc(l)}</div>`:
  `<div class="${cls||''}"><label for="${prefix}${k}">${esc(l)}</label><input id="${prefix}${k}" type="${t||'text'}" value="${esc(obj[k]||'')}"></div>`).join('');}

VIEWS.profile = async()=>{
  const d = await loadMe(); drawNav(); const me=d.me;
  M('profile',`<h2>My profile</h2><p class="sub">Keep your contact details current. Job and pay details are kept by HR - use <a href="#" onclick="go('ask');return false">Ask HR</a> to change them.</p>
  <div class="grid g2"><div class="card"><h3>Personal details</h3><div class="f">${fieldsHtml(PROFILE_FIELDS, me, 'p-')}</div>
    <div class="row" style="margin-top:16px"><span class="sp"></span><button class="btn pri" onclick="saveProfile()">Save changes</button></div></div>
  <div><div class="card" style="margin-bottom:16px"><h3>Job</h3><table>
    ${[['Name',(me.first_name||'')+' '+(me.last_name||'')],['Job title',me.job_title],['Department',me.department],['Manager',me.manager_name],['Employment',me.employment_type],['Start date',fmtD(me.hire_date)],['Work email',me.email],['Login',me.username]]
      .map(([a,b])=>`<tr><td class="muted" style="width:40%">${a}</td><td>${esc(b||'—')}</td></tr>`).join('')}</table>
    <div class="row" style="margin-top:12px"><a class="btn" href="/account/password">Change my password</a></div></div>
  <div class="card" style="margin-bottom:16px"><h3>Licenses & certifications</h3>${d.certs.length?`<div class="list">${d.certs.map(c=>`<div><div style="flex:1"><b>${esc(c.name)}</b><div class="muted">${c.number?'#'+esc(c.number)+' · ':''}${c.expires?'Expires '+fmtD(c.expires):'No expiry'}</div></div>${c.state==='ok'?'<span class="pill p-ok">Valid</span>':c.state==='soon'?'<span class="pill p-soon">Expiring soon</span>':c.state==='expired'?'<span class="pill p-expired">Expired</span>':''}</div>`).join('')}</div>`:'<div class="empty">None on file.</div>'}</div>
  <div class="card"><h3>Reviews & recognition</h3>${d.reviews.length?d.reviews.map(n=>`<div class="ann"><b>${esc(n.kind)}${n.title?': '+esc(n.title):''}</b><p>${esc(n.body)}</p><span class="muted">${esc(n.author)} · ${fmtD(n.created_at)}</span></div>`).join(''):'<div class="empty">Nothing shared with you yet.</div>'}</div></div></div>`);
};
async function saveProfile(){const body={};PROFILE_FIELDS.forEach(([k])=>{if(k!=='sec')body[k]=val('p-'+k);});await api('/hr/api/me/profile',body);toast('Saved');}

VIEWS.docs = async()=>{
  const d = await loadMe(); drawNav();
  const company=d.documents.filter(x=>!x.mine), mine=d.documents.filter(x=>x.mine);
  const row=x=>`<div><div class="ic">${I('doc')}</div><div style="flex:1"><a href="/hr/files/${x.id}" target="_blank" rel="noopener"><b>${esc(x.title)}</b></a><div class="muted">${esc(x.category)} · ${fmtD(x.uploaded_at)}</div></div>
    ${x.requires_ack?(x.acked_at?`<span class="pill p-ok">Acknowledged ${fmtD(x.acked_at)}</span>`:`<button class="btn sm pri" onclick="ack(${x.id})">I have read this</button>`):''}</div>`;
  M('docs',`<h2>Documents</h2><p class="sub">Company policies and the documents HR has shared with you.</p><div class="grid g2">
  <div class="card"><h3>Company policies & handbook</h3>${company.length?`<div class="list">${company.map(row).join('')}</div>`:'<div class="empty">Nothing posted yet.</div>'}</div>
  <div class="card"><h3>My documents</h3>${mine.length?`<div class="list">${mine.map(row).join('')}</div>`:'<div class="empty">No personal documents yet. Pay stubs, tax forms and signed paperwork HR shares with you appear here.</div>'}</div></div>`);
};
async function ack(id){ if(!confirm('Confirm that you have read and understood this document?'))return; await api(`/hr/api/me/ack/${id}`,{}); toast('Thank you - acknowledged'); go('docs'); }

function askForm(){openModal('Ask HR',`<div class="f"><div><label>Topic</label><select id="q-cat">${opts(REQ_CATS)}</select></div><div></div>
  <div class="full"><label>Subject</label><input id="q-sub" maxlength="200"></div><div class="full"><label>Message</label><textarea id="q-body" style="min-height:140px"></textarea></div>
  <div class="full"><label class="chk"><input type="checkbox" id="q-conf"> Confidential - only HR admins see it, and the message is not put in emails</label></div></div>`,
  `<button class="btn" onclick="closeModal()">Cancel</button><button class="btn pri" onclick="sendAsk()">Send</button>`);}
async function sendAsk(){await api('/hr/api/me/requests',{category:val('q-cat'),subject:val('q-sub'),body:val('q-body'),confidential:val('q-conf')});closeModal();toast('Sent to HR');go('ask');}
VIEWS.ask = async()=>{
  const d = await loadMe(); drawNav();
  M('ask',`<div class="row"><div><h2>Ask HR</h2><p class="sub">Questions about pay, benefits, time off, a change of address, or a concern you want to raise.</p></div><span class="sp"></span><button class="btn pri" onclick="askForm()">${I('msg')}New request</button></div>
  <div class="card">${d.requests.length?`<div class="list">${d.requests.map(q=>`<div style="display:block"><div class="row"><b>${esc(q.subject)}</b>${pill(q.status)}${q.confidential?'<span class="pill">Confidential</span>':''}<span class="sp"></span><span class="muted">${esc(q.category)} · ${fmtD(q.created_at)}</span></div>
  <p style="white-space:pre-wrap;color:var(--ink2);margin-top:6px">${esc(q.body)}</p>${q.reply?`<div class="ann reply"><b>Reply from ${esc(q.replied_by)}</b><p>${esc(q.reply)}</p><span class="muted">${fmtDT(q.replied_at)}</span></div>`:''}</div>`).join('')}</div>`:'<div class="empty">You have not sent anything yet.</div>'}</div>`);
};

VIEWS.directory = async()=>{
  const d = await api('/hr/api/directory');
  window._dir=d.people;
  M('directory',`<div class="row"><div><h2>Directory</h2><p class="sub">${d.people.length} people</p></div><span class="sp"></span><input class="search" placeholder="Search name, title, department…" oninput="drawDir(this.value)"></div><div class="card"><div class="tbl" id="dirtbl"></div></div>`);
  drawDir('');
};
function drawDir(q){q=q.toLowerCase();const rows=window._dir.filter(p=>!q||[p.name,p.job_title,p.department,p.email].join(' ').toLowerCase().includes(q));
  document.getElementById('dirtbl').innerHTML=rows.length?`<table><tr><th></th><th>Name</th><th>Title</th><th>Department</th><th>Email</th><th>Phone</th></tr>${rows.map(p=>`<tr><td style="width:44px"><div class="av">${initials(p.name)}</div></td><td><b>${esc(p.name)}</b></td><td>${esc(p.job_title)}</td><td>${esc(p.department)}</td><td>${p.email?`<a href="mailto:${esc(p.email)}">${esc(p.email)}</a>`:''}</td><td>${p.phone?`<a href="tel:${esc(p.phone)}">${esc(p.phone)}</a>`:''}</td></tr>`).join('')}</table>`:'<div class="empty">No matches.</div>';}

/* ───────────── ADMIN SIDE ───────────── */
let PEOPLE=[];
async function loadPeople(){const d=await api('/hr/api/admin/employees');PEOPLE=d.employees;return d;}

VIEWS.overview = async()=>{
  const d = await api('/hr/api/admin/overview');
  badges.aleave=d.pending_leave.length; badges.areq=d.open_requests; drawNav();
  const dept=Object.entries(d.by_dept).sort((a,b)=>b[1]-a[1]);
  M('overview',`<h2>HR overview</h2><p class="sub">What needs your attention today.</p>
  <div class="grid g4">
    <div class="card stat"><div class="l">Active employees</div><div class="n">${d.headcount}</div><div class="x">${d.new_hires_90} hired in the last 90 days</div></div>
    <div class="card stat" style="cursor:pointer" onclick="go('aleave')"><div class="l">Time off to approve</div><div class="n" style="color:${d.pending_leave.length?'var(--warn)':'inherit'}">${d.pending_leave.length}</div><div class="x">${d.whos_off.length} out today</div></div>
    <div class="card stat" style="cursor:pointer" onclick="go('areq')"><div class="l">Open HR requests</div><div class="n" style="color:${d.open_requests?'var(--warn)':'inherit'}">${d.open_requests}</div></div>
    <div class="card stat"><div class="l">Certifications</div><div class="n" style="color:${d.certs.length?'var(--bad)':'inherit'}">${d.certs.length}</div><div class="x">expired or expiring in 60 days</div></div></div>
  <div class="grid g2">
    <div class="card"><h3>Waiting for approval<span class="r"><button class="btn sm" onclick="go('aleave')">All time off</button></span></h3>${d.pending_leave.length?`<div class="list">${d.pending_leave.map(l=>`<div><div class="av">${initials(l.name)}</div><div style="flex:1"><b>${esc(l.name)}</b> · ${esc(l.type)}<div class="muted">${range(l)} · ${days(l.days)}${l.note?' · '+esc(l.note):''}</div></div><button class="btn sm ok" onclick="decide(${l.id},'Approved')">Approve</button><button class="btn sm bad" onclick="decide(${l.id},'Denied')">Deny</button></div>`).join('')}</div>`:'<div class="empty">Nothing waiting.</div>'}</div>
    <div class="card"><h3>Out this week</h3>${d.whos_off_week.length?`<div class="list">${d.whos_off_week.map(w=>`<div><div class="av">${initials(w.name)}</div><div style="flex:1"><b>${esc(w.name)}</b><div class="muted">${esc(w.type)} · ${range(w)}</div></div></div>`).join('')}</div>`:'<div class="empty">Nobody is out this week.</div>'}</div>
    <div class="card"><h3>Onboarding and offboarding</h3>${d.checklists.length?`<div class="list">${d.checklists.map(o=>`<div style="cursor:pointer" onclick="openEmp(${o.id},'check')"><div style="flex:1"><b>${esc(o.name)}</b> <span class="muted">${esc(o.kind)}</span><div class="bar"><i style="width:${o.done/o.total*100}%"></i></div></div><span class="muted">${o.done}/${o.total}</span></div>`).join('')}</div>`:'<div class="empty">Nothing in progress.</div>'}</div>
    <div class="card"><h3>Birthdays and anniversaries</h3>${d.upcoming.length?`<div class="list">${d.upcoming.map(u=>`<div><div class="ic">${I(u.kind==='Birthday'?'gift':'badge')}</div><div style="flex:1"><b>${esc(u.name)}</b><div class="muted">${u.kind==='Birthday'?'Birthday':u.years+'-year work anniversary'} · ${fmtD(u.date)}</div></div><span class="muted">${u.in_days===0?'Today':'in '+u.in_days+'d'}</span></div>`).join('')}</div>`:'<div class="empty">No birthdays or anniversaries soon.</div>'}</div>
    <div class="card"><h3>Certifications to renew</h3>${d.certs.length?`<div class="list">${d.certs.map(c=>`<div><div style="flex:1"><b>${esc(c.name)}</b> · ${esc(c.cert_name)}<div class="muted">${c.state==='expired'?'Expired':'Expires'} ${fmtD(c.expires)}</div></div>${c.state==='expired'?'<span class="pill p-expired">Expired</span>':'<span class="pill p-soon">Soon</span>'}</div>`).join('')}</div>`:'<div class="empty">Nothing expiring.</div>'}</div>
    <div class="card"><h3>Headcount by department</h3>${dept.length?dept.map(([k,v])=>`<div class="row" style="margin-bottom:6px"><span style="width:130px">${esc(k)}</span><div class="bar" style="flex:1;margin:0"><i style="width:${v/d.headcount*100}%"></i></div><b style="width:30px;text-align:right">${v}</b></div>`).join(''):'<div class="empty">No employees yet. <a href="#" onclick="go(\'people\');return false">Add them</a>.</div>'}
      ${d.missing_emergency.length?`<p class="muted" style="margin-top:12px">No emergency contact on file: ${d.missing_emergency.map(esc).join(', ')}</p>`:''}</div>
  </div>`);
};
async function decide(id, status){
  let note='';
  if(status==='Denied'){ note=prompt('Reason to share with the employee (optional):',''); if(note===null) return; }
  await api(`/hr/api/admin/leave/${id}`,{status,note}); toast(status==='Approved'?'Approved - they have been emailed':status==='Denied'?'Denied - they have been emailed':'Cancelled'); go(tab);
}

VIEWS.people = async()=>{
  const d = await loadPeople();
  window._unlinked=d.unlinked_logins;
  M('people',`<div class="row"><div><h2>Employees</h2><p class="sub">${PEOPLE.filter(p=>p.status!=='Terminated').length} active · ${PEOPLE.filter(p=>p.status==='Terminated').length} former</p></div><span class="sp"></span>
    <input class="search" id="pq" placeholder="Search…" oninput="drawPeople()"><select id="pst" style="width:auto" onchange="drawPeople()"><option value="cur">Current</option><option value="Terminated">Former</option><option value="">Everyone</option></select>
    <a class="btn" href="/hr/api/admin/export.csv">${I('down')}Export CSV</a><button class="btn pri" onclick="empForm()">${I('plus')}Add employee</button></div>
  ${d.unlinked_logins.length?`<div class="banner">${I('link')} <span><b>${d.unlinked_logins.length}</b> Office App login${d.unlinked_logins.length>1?'s have':' has'} no employee record yet.</span><span style="flex:1"></span><button class="btn sm" onclick="importLogins()">Create records for them</button></div>`:''}
  <div class="card"><div class="tbl" id="ptbl"></div></div>`);
  drawPeople();
};
function drawPeople(){
  const q=(val('pq')||'').toLowerCase(), st=val('pst');
  const rows=PEOPLE.filter(p=>(st==='cur'?p.status!=='Terminated':!st||p.status===st)&&(!q||[p.name,p.job_title,p.department,p.username,p.email].join(' ').toLowerCase().includes(q)));
  document.getElementById('ptbl').innerHTML=rows.length?`<table><tr><th></th><th>Name</th><th>Title</th><th>Department</th><th>Manager</th><th>Start date</th><th>Status</th><th>Login</th></tr>
  ${rows.map(p=>`<tr class="click" onclick="openEmp(${p.id})"><td style="width:44px"><div class="av">${initials(p.name)}</div></td><td><b>${esc(p.name)}</b><div class="muted">${esc(p.employment_type||'')}</div></td><td>${esc(p.job_title)}</td><td>${esc(p.department)}</td><td>${esc(p.manager_name)}</td><td>${fmtD(p.hire_date)}</td><td>${pill(p.status)}</td><td>${p.has_login?'<span class="pill p-ok">'+esc(p.username)+'</span>':'<span class="muted">none</span>'}</td></tr>`).join('')}</table>`:'<div class="empty">No employees match.</div>';
}
async function importLogins(){const d=await api('/hr/api/admin/import-logins',{});toast(`Added ${d.added} employee record${d.added===1?'':'s'}`);go('people');}

const EMP_FIELDS=[['sec','Name & contact'],['first_name','First name'],['last_name','Last name'],['preferred_name','Preferred name'],['email','Work email','email'],['phone','Mobile phone','tel'],['personal_email','Personal email','email'],
 ['address','Street address','text','full'],['city','City'],['state','State'],['zip','ZIP'],['birth_date','Date of birth','date'],['shirt_size','Shirt size'],
 ['sec','Emergency contact'],['emergency_name','Name'],['emergency_phone','Phone','tel'],['emergency_relation','Relationship']];
function jobFields(e){
  const mgr=PEOPLE.filter(p=>p.id!==e.id&&p.status!=='Terminated');
  return `<div class="sec">Job & pay (admins only)</div>
  <div><label>Job title</label><input id="e-job_title" value="${esc(e.job_title||'')}"></div>
  <div><label>Department</label><input id="e-department" list="depts" value="${esc(e.department||'')}"><datalist id="depts">${['Service','Installation','Pumps','Office','Management','Maintenance'].map(x=>`<option>${x}</option>`).join('')}</datalist></div>
  <div><label>Manager</label><select id="e-manager_id"><option value="">—</option>${mgr.map(p=>`<option value="${p.id}"${p.id===e.manager_id?' selected':''}>${esc(p.name)}</option>`).join('')}</select></div>
  <div><label>Employment type</label><select id="e-employment_type">${opts(EMP_TYPES,e.employment_type)}</select></div>
  <div><label>Start date</label><input type="date" id="e-hire_date" value="${esc(e.hire_date||'')}"></div>
  <div><label>Status</label><select id="e-status">${opts(EMP_STATUSES.filter(s=>s!=='Terminated'||e.status==='Terminated'),e.status||'Active')}</select></div>
  <div><label>Pay type</label><select id="e-pay_type">${opts(PAY_TYPES,e.pay_type)}</select></div>
  <div><label>Pay rate ($/hr or $/yr)</label><input type="number" step="0.01" min="0" id="e-pay_rate" value="${e.pay_rate==null?'':e.pay_rate}"></div>
  <div><label>PTO days per year</label><input type="number" step="0.5" min="0" id="e-pto_days" value="${e.pto_days==null?10:e.pto_days}"></div>
  <div><label>Sick days per year</label><input type="number" step="0.5" min="0" id="e-sick_days" value="${e.sick_days==null?5:e.sick_days}"></div>
  <div><label>Office App login (username)</label><input id="e-username" value="${esc(e.username||'')}" placeholder="leave blank if none"></div>
  <div class="full"><label>Private HR notes</label><textarea id="e-notes">${esc(e.notes||'')}</textarea></div>`;
}
function collectEmp(){const b={};EMP_FIELDS.forEach(([k])=>{if(k!=='sec')b[k]=val('e-'+k);});
  ['job_title','department','manager_id','employment_type','hire_date','status','pay_type','pay_rate','pto_days','sick_days','username','notes'].forEach(k=>b[k]=val('e-'+k));return b;}
async function empForm(){
  if(!PEOPLE.length) await loadPeople();
  openModal('Add employee',`<div class="f">${fieldsHtml(EMP_FIELDS,{},'e-')}${jobFields({})}
   <div class="sec">Getting started</div>
   <div class="full"><label class="chk"><input type="checkbox" id="e-onb" checked> Add the onboarding checklist</label></div>
   <div class="full"><label class="chk"><input type="checkbox" id="e-login" onchange="document.getElementById('e-lrole').disabled=!this.checked"> Create an Office App login and email them a link to set their password</label></div>
   <div><label>Login type</label><select id="e-lrole" disabled><option value="technician">Technician</option><option value="office">Office</option></select></div></div>`,
  `<button class="btn" onclick="closeModal()">Cancel</button><button class="btn pri" onclick="createEmp()">Add employee</button>`, true);
}
async function createEmp(){const b=collectEmp();b.onboarding=val('e-onb');b.create_login=val('e-login');b.login_role=val('e-lrole');
  const d=await api('/hr/api/admin/employees',b);closeModal();toast(d.message);await loadPeople();openEmp(d.id);}

let EMP=null, empTab='details';
async function openEmp(id, t){
  if(!PEOPLE.length) await loadPeople();
  const d=await api(`/hr/api/admin/employees/${id}`); EMP=d.employee; empTab=t||empTab||'details'; drawEmp();
}
function drawEmp(){
  const e=EMP, tabs=[['details','Details'],['leave','Time off'],['docs','Documents'],['certs','Certifications'],['notes','Notes & reviews'],['check','Checklists'],['access','Login & status']];
  let body=`<div class="row" style="margin-bottom:14px"><div class="av" style="width:48px;height:48px;font-size:16px">${initials(e.name)}</div><div><b style="font-size:16px">${esc(e.name)}</b><div class="muted">${esc(e.job_title||'No title')}${e.department?' · '+esc(e.department):''} · ${pill(e.status)}</div></div></div>
  <div class="tabs">${tabs.map(([k,l])=>`<button class="${k===empTab?'on':''}" onclick="empTab='${k}';drawEmp()">${l}</button>`).join('')}</div>`;
  let foot='';
  if(empTab==='details'){ body+=`<div class="f">${fieldsHtml(EMP_FIELDS,e,'e-')}${jobFields(e)}</div>`; foot=`<button class="btn" onclick="closeModal()">Close</button><button class="btn pri" onclick="saveEmp()">Save changes</button>`; }
  if(empTab==='leave'){ const b=e.balances; body+=`<div class="grid g4" style="margin-bottom:14px">${balanceCard('PTO left',b.pto,'#1F3FBF')}${balanceCard('Sick left',b.sick,'#1F3FBF')}</div>
    <div class="row" style="margin-bottom:8px"><span class="sp"></span><button class="btn" onclick="leaveForm(${e.id},[{id:${e.id},name:${esc(JSON.stringify(e.name))}}])">${I('plus')}Add time off</button></div>
    ${e.leave.length?`<table><tr><th>Type</th><th>Dates</th><th>Days</th><th>Status</th><th></th></tr>${e.leave.map(l=>`<tr><td>${esc(l.type)}</td><td>${range(l)}</td><td>${l.days}</td><td>${pill(l.status)}</td><td>${l.status==='Pending'?`<button class="btn sm ok" onclick="decide(${l.id},'Approved').then(()=>openEmp(${e.id}))">Approve</button> <button class="btn sm bad" onclick="decide(${l.id},'Denied').then(()=>openEmp(${e.id}))">Deny</button>`:l.status==='Approved'?`<button class="btn sm bad" onclick="decide(${l.id},'Cancelled').then(()=>openEmp(${e.id}))">Cancel</button>`:''}</td></tr>`).join('')}</table>`:'<div class="empty">No time off on record.</div>'}`; }
  if(empTab==='docs'){ body+=`${e.acks_missing.length?`<div class="banner">Not yet acknowledged: ${e.acks_missing.map(x=>esc(x.title)).join(', ')}</div>`:''}
    <div class="card" style="margin-bottom:14px"><div class="f"><div><label>File</label><input type="file" id="d-file"></div><div><label>Title</label><input id="d-title" placeholder="e.g. W-4 2027"></div>
    <div><label>Category</label><select id="d-cat">${opts(DOC_CATS,'Other')}</select></div><div><label class="chk" style="margin-top:26px"><input type="checkbox" id="d-vis" checked> Employee can see it</label></div></div>
    <div class="row" style="margin-top:10px"><span class="sp"></span><button class="btn pri" onclick="uploadDoc(${e.id})">Upload</button></div></div>
    ${e.documents.length?`<div class="list">${e.documents.map(x=>`<div><div style="flex:1"><a href="/hr/files/${x.id}" target="_blank" rel="noopener"><b>${esc(x.title)}</b></a><div class="muted">${esc(x.category)} · ${fmtD(x.uploaded_at)} · ${x.visible_to_employee?'visible to employee':'HR only'}</div></div><button class="btn sm bad" onclick="delDoc(${x.id},${e.id})">Delete</button></div>`).join('')}</div>`:'<div class="empty">No personal documents.</div>'}`; }
  if(empTab==='certs'){ body+=`<div class="card" style="margin-bottom:14px"><div class="f"><div><label>License / certification</label><input id="c-name" placeholder="e.g. Backflow tester, CDL, OSHA 10"></div><div><label>Number</label><input id="c-num"></div>
    <div><label>Issued</label><input type="date" id="c-iss"></div><div><label>Expires</label><input type="date" id="c-exp"></div></div><div class="row" style="margin-top:10px"><span class="sp"></span><button class="btn pri" onclick="addCert(${e.id})">Add</button></div></div>
    ${e.certs.length?`<table><tr><th>Name</th><th>Number</th><th>Issued</th><th>Expires</th><th></th></tr>${e.certs.map(c=>`<tr><td><b>${esc(c.name)}</b></td><td>${esc(c.number)}</td><td>${fmtD(c.issued)}</td><td>${fmtD(c.expires)} ${c.state==='expired'?'<span class="pill p-expired">Expired</span>':c.state==='soon'?'<span class="pill p-soon">Soon</span>':''}</td><td><button class="btn sm bad" onclick="delCert(${c.id},${e.id})">Remove</button></td></tr>`).join('')}</table>`:'<div class="empty">None on file.</div>'}`; }
  if(empTab==='notes'){ body+=`<div class="card" style="margin-bottom:14px"><div class="f"><div><label>Kind</label><select id="n-kind">${opts(NOTE_KINDS)}</select></div><div><label>Title</label><input id="n-title" placeholder="e.g. 2026 annual review"></div>
    <div class="full"><label>Note</label><textarea id="n-body"></textarea></div><div class="full"><label class="chk"><input type="checkbox" id="n-shared"> Share with the employee (they see it under My profile and get an email)</label></div></div>
    <div class="row" style="margin-top:10px"><span class="sp"></span><button class="btn pri" onclick="addNote(${e.id})">Save note</button></div></div>
    ${e.notes_log.length?e.notes_log.map(n=>`<div class="ann"><div class="row"><b>${esc(n.kind)}${n.title?': '+esc(n.title):''}</b>${n.shared?'<span class="pill p-ok">Shared</span>':'<span class="pill">HR only</span>'}<span class="sp"></span><button class="btn sm bad" onclick="delNote(${n.id},${e.id})">Delete</button></div><p>${esc(n.body)}</p><span class="muted">${esc(n.author)} · ${fmtDT(n.created_at)}</span></div>`).join(''):'<div class="empty">No notes yet.</div>'}`; }
  if(empTab==='check'){ const groups={};e.checklist.forEach(k=>(groups[k.kind]=groups[k.kind]||[]).push(k));
    body+=Object.keys(groups).length?Object.entries(groups).map(([kind,items])=>`<div class="card" style="margin-bottom:14px"><h3>${esc(kind)} <span class="muted">${items.filter(i=>i.done).length}/${items.length}</span></h3>
      <div class="list">${items.map(i=>`<div><label class="chk" style="flex:1"><input type="checkbox" ${i.done?'checked':''} onchange="toggleCheck(${i.id})"> <span style="${i.done?'text-decoration:line-through;color:var(--mute)':''}">${esc(i.item)}</span></label>${i.done?`<span class="muted">${esc(i.done_by)} · ${fmtD(i.done_at)}</span>`:''}<button class="btn sm" onclick="delCheck(${i.id})" title="Remove" aria-label="Remove">${I('x')}</button></div>`).join('')}</div>
      <div class="row" style="margin-top:10px"><input id="ck-${kind}" placeholder="Add an item…"><button class="btn" onclick="addCheck('${kind}')">Add</button></div></div>`).join('')
      :`<div class="empty">No checklists.</div>`;
    body+=`<div class="row"><button class="btn" onclick="addCheck('Onboarding',true)">${I('plus')}Onboarding checklist</button><button class="btn" onclick="addCheck('Offboarding',true)">${I('plus')}Offboarding checklist</button></div>`; }
  if(empTab==='access'){ body+=`<div class="card" style="margin-bottom:14px"><h3>Office App login</h3>${e.login_off?`<p><b>${esc(e.username)}</b> <span class="pill p-expired">Turned off</span></p><p class="muted" style="margin-top:6px">They can't sign in or reset the password.${e.status==='Terminated'?' Rehire them to turn it back on.':''}</p>${e.status==='Terminated'?'':`<div class="row" style="margin-top:10px"><button class="btn" onclick="makeLogin(${e.id})">Turn on and email a set-password link</button></div>`}`:e.has_login?`<p>Signs in as <b>${esc(e.username)}</b>.</p><div class="row" style="margin-top:10px"><button class="btn" onclick="makeLogin(${e.id})">Email a set-password link</button></div>`
      :`<p class="muted">No login yet. One is made from their name, and a link to set their password goes to their work email${e.email?' ('+esc(e.email)+')':' (add one on Details first)'}.</p><div class="row" style="margin-top:10px"><select id="l-role" style="width:auto"><option value="technician">Technician</option><option value="office">Office</option></select><button class="btn pri" onclick="makeLogin(${e.id})">Create login</button></div>`}</div>
    <div class="card">${e.status==='Terminated'?`<h3>Former employee</h3><p>Left ${fmtD(e.termination_date)}${e.termination_reason?': '+esc(e.termination_reason):''}. ${e.rehire_eligible?'Eligible for rehire.':'Not eligible for rehire.'}</p><div class="row" style="margin-top:10px"><button class="btn pri" onclick="rehire(${e.id})">Rehire</button></div>`
      :`<h3>End employment</h3><div class="f"><div><label>Last day</label><input type="date" id="t-date" value="${new Date().toISOString().slice(0,10)}"></div><div></div><div class="full"><label>Reason (HR only)</label><textarea id="t-reason"></textarea></div>
       <div class="full"><label class="chk"><input type="checkbox" id="t-rehire" checked> Eligible for rehire</label></div>${e.has_login&&!e.login_off?`<div class="full"><label class="chk"><input type="checkbox" id="t-login" checked> Turn off their Office App login</label></div>`:''}</div>
       <div class="row" style="margin-top:10px"><span class="sp"></span><button class="btn bad" onclick="terminate(${e.id})">End employment</button></div>`}</div>`; }
  openModal('Employee record', body, foot, true);
}
async function saveEmp(){await api(`/hr/api/admin/employees/${EMP.id}`,collectEmp());toast('Saved');await loadPeople();openEmp(EMP.id);if(tab==='people')drawPeople();}
async function uploadDoc(eid, company){
  const f=document.getElementById(company?'cd-file':'d-file').files[0]; if(!f) return toast('Choose a file',true);
  const fd=new FormData(); fd.append('file',f); fd.append('title',val(company?'cd-title':'d-title')); fd.append('category',val(company?'cd-cat':'d-cat'));
  if(company){fd.append('requires_ack',val('cd-ack')?'1':'0');fd.append('announce',val('cd-mail')?'1':'0');} else {fd.append('employee_id',eid);fd.append('visible_to_employee',val('d-vis')?'1':'0');}
  await api('/hr/api/admin/documents',fd,true); toast('Uploaded'); if(company){closeModal();go('adocs');} else openEmp(eid);
}
async function delDoc(id,eid){if(!confirm('Delete this document?'))return;await api(`/hr/api/admin/documents/${id}/delete`,{});toast('Deleted');eid?openEmp(eid):go('adocs');}
async function addCert(eid){await api('/hr/api/admin/certs',{employee_id:eid,name:val('c-name'),number:val('c-num'),issued:val('c-iss'),expires:val('c-exp')});toast('Added');openEmp(eid);}
async function delCert(id,eid){if(!confirm('Remove this certification?'))return;await api(`/hr/api/admin/certs/${id}/delete`,{});openEmp(eid);}
async function addNote(eid){await api('/hr/api/admin/notes',{employee_id:eid,kind:val('n-kind'),title:val('n-title'),body:val('n-body'),shared:val('n-shared')});toast('Saved');openEmp(eid);}
async function delNote(id,eid){if(!confirm('Delete this note?'))return;await api(`/hr/api/admin/notes/${id}/delete`,{});openEmp(eid);}
async function toggleCheck(id){await api(`/hr/api/admin/checklist/${id}/toggle`,{});openEmp(EMP.id);}
async function delCheck(id){await api(`/hr/api/admin/checklist/${id}/delete`,{});openEmp(EMP.id);}
async function addCheck(kind, whole){await api('/hr/api/admin/checklist',{employee_id:EMP.id,kind,item:whole?'':val('ck-'+kind)});openEmp(EMP.id);}
async function makeLogin(eid){const d=await api(`/hr/api/admin/employees/${eid}/login`,{role:val('l-role')||'technician'});toast(d.message);await loadPeople();openEmp(eid);}
async function terminate(eid){if(!confirm('End this person\'s employment? Their pending time off is cancelled and the offboarding checklist is added.'))return;
  const d=await api(`/hr/api/admin/employees/${eid}/terminate`,{date:val('t-date'),reason:val('t-reason'),rehire_eligible:val('t-rehire'),disable_login:val('t-login')});toast(d.message);await loadPeople();empTab='check';openEmp(eid);if(tab==='people')drawPeople();}
async function rehire(eid){if(!confirm('Rehire with today as the start date?'))return;const d=await api(`/hr/api/admin/employees/${eid}/rehire`,{});toast(d.message);await loadPeople();empTab='check';openEmp(eid);}

VIEWS.aleave = async()=>{
  const st=window._lvst||'', yr=window._lvyr||new Date().getFullYear();
  const d=await api(`/hr/api/admin/leave?status=${encodeURIComponent(st)}&year=${yr}`); if(!PEOPLE.length) await loadPeople();
  badges.aleave=d.leave.filter(l=>l.status==='Pending').length; drawNav();
  const years=[0,-1,1].map(n=>new Date().getFullYear()+n).sort();
  M('aleave',`<div class="row"><div><h2>Time off</h2><p class="sub">Approve requests, add time off for someone, and see everyone's balances.</p></div><span class="sp"></span>
   <select style="width:auto" onchange="window._lvst=this.value;go('aleave')"><option value="">All statuses</option>${['Pending','Approved','Denied','Cancelled'].map(s=>`<option${s===st?' selected':''}>${s}</option>`).join('')}</select>
   <select style="width:auto" onchange="window._lvyr=this.value;go('aleave')">${years.map(y=>`<option${y==yr?' selected':''}>${y}</option>`).join('')}</select>
   <button class="btn pri" onclick="leaveForm(0, PEOPLE.filter(p=>p.status!=='Terminated'))">${I('plus')}Add time off</button></div>
  <div class="card" style="margin-bottom:16px"><h3>Requests</h3>${d.leave.length?`<div class="tbl"><table><tr><th>Employee</th><th>Type</th><th>Dates</th><th>Days</th><th>Status</th><th>Note</th><th></th></tr>
  ${d.leave.map(l=>`<tr><td><b>${esc(l.name)}</b></td><td>${esc(l.type)}</td><td>${range(l)}</td><td>${l.days}</td><td>${pill(l.status)}${l.decided_by&&l.status!=='Pending'?`<div class="muted">${esc(l.decided_by)}</div>`:''}</td><td>${esc(l.note)}</td>
  <td style="white-space:nowrap">${l.status==='Pending'?`<button class="btn sm ok" onclick="decide(${l.id},'Approved')">Approve</button> <button class="btn sm bad" onclick="decide(${l.id},'Denied')">Deny</button>`:l.status==='Approved'?`<button class="btn sm" onclick="decide(${l.id},'Cancelled')">Cancel</button>`:''}</td></tr>`).join('')}</table></div>`:'<div class="empty">No time off for these filters.</div>'}</div>
  <div class="card"><h3>Balances · ${yr}</h3><div class="tbl"><table><tr><th>Employee</th><th>PTO allowed</th><th>PTO used</th><th>PTO pending</th><th>PTO left</th><th>Sick allowed</th><th>Sick used</th><th>Sick left</th><th>Other</th></tr>
  ${d.balances.map(b=>`<tr class="click" onclick="empTab='leave';openEmp(${b.id})"><td><b>${esc(b.name)}</b></td><td>${b.pto.allowed}</td><td>${b.pto.used}</td><td>${b.pto.pending||''}</td><td style="font-weight:700;color:${b.pto.left<0?'var(--bad)':'inherit'}">${b.pto.left}</td><td>${b.sick.allowed}</td><td>${b.sick.used}</td><td style="font-weight:700;color:${b.sick.left<0?'var(--bad)':'inherit'}">${b.sick.left}</td><td>${b.other_used||''}</td></tr>`).join('')}</table></div></div>`);
};

VIEWS.adocs = async()=>{
  const d=await api('/hr/api/admin/documents');
  M('adocs',`<div class="row"><div><h2>Company documents</h2><p class="sub">Handbook, policies and benefits information everyone can read. Personal documents are on each employee's record.</p></div><span class="sp"></span><button class="btn pri" onclick="companyDocForm()">${I('up')}Upload</button></div>
  ${d.documents.length?d.documents.map(x=>`<div class="card" style="margin-bottom:12px"><div class="row"><div class="ic">${I('doc')}</div><div style="flex:1"><a href="/hr/files/${x.id}" target="_blank" rel="noopener"><b>${esc(x.title)}</b></a><div class="muted">${esc(x.category)} · uploaded ${fmtD(x.uploaded_at)} by ${esc(x.uploaded_by)}</div></div>
   ${x.requires_ack?`<span class="pill ${x.not_acked.length?'p-soon':'p-ok'}">${x.acked.length}/${x.acked.length+x.not_acked.length} acknowledged</span>`:''}<button class="btn sm bad" onclick="delDoc(${x.id})">Delete</button></div>
   ${x.requires_ack&&x.not_acked.length?`<p class="muted" style="margin-top:8px">Still to acknowledge: ${x.not_acked.map(esc).join(', ')}</p>`:''}</div>`).join(''):'<div class="card"><div class="empty">Nothing uploaded yet. Start with the employee handbook.</div></div>'}`);
};
function companyDocForm(){openModal('Upload a company document',`<div class="f"><div class="full"><label>File</label><input type="file" id="cd-file"></div><div><label>Title</label><input id="cd-title" placeholder="e.g. Employee Handbook 2027"></div><div><label>Category</label><select id="cd-cat">${opts(DOC_CATS,'Policy')}</select></div>
  <div class="full"><label class="chk"><input type="checkbox" id="cd-ack" checked> Everyone must read and acknowledge it</label></div><div class="full"><label class="chk"><input type="checkbox" id="cd-mail"> Email everyone that it was posted</label></div></div>`,
  `<button class="btn" onclick="closeModal()">Cancel</button><button class="btn pri" onclick="uploadDoc(0,true)">Upload</button>`);}

VIEWS.areq = async()=>{
  const d=await api('/hr/api/admin/requests'); window._reqs=d.requests;
  badges.areq=d.requests.filter(q=>q.status==='Open').length; drawNav();
  M('areq',`<h2>HR requests</h2><p class="sub">Questions and concerns sent from the employee side.</p><div class="card">${d.requests.length?`<div class="list">${d.requests.map(q=>`<div style="display:block">
   <div class="row"><b>${esc(q.subject)}</b>${pill(q.status)}${q.confidential?'<span class="pill">Confidential</span>':''}<span class="sp"></span><span class="muted">${esc(q.name)} · ${esc(q.category)} · ${fmtDT(q.created_at)}</span></div>
   <p style="white-space:pre-wrap;color:var(--ink2);margin:6px 0">${esc(q.body)}</p>
   ${q.reply?`<div class="ann reply" style="margin-bottom:12px"><b>Reply from ${esc(q.replied_by)}</b><p>${esc(q.reply)}</p></div>`:''}
   <div class="row"><button class="btn sm pri" onclick="replyReq(${q.id})">Reply</button>${q.status!=='Closed'?`<button class="btn sm" onclick="closeReq(${q.id})">Close</button>`:`<button class="btn sm" onclick="reopenReq(${q.id})">Reopen</button>`}</div></div>`).join('')}</div>`:'<div class="empty">No requests yet.</div>'}</div>`);
};
function replyReq(id){openModal('Reply',`<textarea id="r-body" style="min-height:160px" placeholder="Your reply is emailed to them${''}"></textarea>`,`<button class="btn" onclick="closeModal()">Cancel</button><button class="btn pri" onclick="sendReply(${id})">Send reply</button>`);}
async function sendReply(id){await api(`/hr/api/admin/requests/${id}`,{reply:val('r-body'),status:'Answered'});closeModal();toast('Reply sent');go('areq');}
async function closeReq(id){await api(`/hr/api/admin/requests/${id}`,{status:'Closed'});go('areq');}
async function reopenReq(id){await api(`/hr/api/admin/requests/${id}`,{status:'Open'});go('areq');}

VIEWS.announce = async()=>{
  const d=await loadMe();
  M('announce',`<div class="row"><div><h2>Announcements</h2><p class="sub">Shown on everyone's HR home page.</p></div><span class="sp"></span><button class="btn pri" onclick="annForm()">${I('plus')}New announcement</button></div>
  <div class="card">${d.announcements.length?d.announcements.map(a=>`<div class="ann"><div class="row"><b>${esc(a.title)}${a.pinned?' <span class="pill">Pinned</span>':''}</b><span class="sp"></span><button class="btn sm bad" onclick="delAnn(${a.id})">Delete</button></div><p>${esc(a.body)}</p><span class="muted">${esc(a.author)} · ${fmtD(a.created_at)}</span></div>`).join(''):'<div class="empty">No announcements.</div>'}</div>`);
};
function annForm(){openModal('New announcement',`<div class="f"><div class="full"><label>Title</label><input id="a-title"></div><div class="full"><label>Message</label><textarea id="a-body" style="min-height:140px"></textarea></div>
  <div class="full"><label class="chk"><input type="checkbox" id="a-pin"> Pin to the top</label></div><div class="full"><label class="chk"><input type="checkbox" id="a-mail"> Also email everyone</label></div></div>`,
  `<button class="btn" onclick="closeModal()">Cancel</button><button class="btn pri" onclick="postAnn()">Post</button>`);}
async function postAnn(){await api('/hr/api/admin/announcements',{title:val('a-title'),body:val('a-body'),pinned:val('a-pin'),email:val('a-mail')});closeModal();toast('Posted');go('announce');}
async function delAnn(id){if(!confirm('Delete this announcement?'))return;await api(`/hr/api/admin/announcements/${id}/delete`,{});go('announce');}

VIEWS.settings = async()=>{
  const d=await api('/hr/api/admin/settings');
  M('settings',`<h2>Settings & audit</h2><p class="sub">Who can use the admin side, and a record of every change.</p><div class="grid g2">
  <div class="card"><h3>HR admins</h3><p class="muted" style="margin-bottom:10px">Only these people can open the admin side. Everyone else only ever sees their own information.</p>
   <div class="list">${d.env.map(u=>`<div><b style="flex:1">${esc(u)}</b><span class="pill">Set in Railway</span></div>`).join('')}
   ${d.listed.map(u=>`<div><b style="flex:1">${esc(u.username)}</b><span class="muted">added by ${esc(u.added_by)}</span><button class="btn sm bad" onclick="setAdmin('${esc(u.username)}',true)">Remove</button></div>`).join('')}</div>
   <div class="row" style="margin-top:12px"><select id="adm-new" style="flex:1">${d.staff.map(s=>`<option value="${esc(s.username)}">${esc(s.full_name||s.username)} (${esc(s.username)})</option>`).join('')}</select><button class="btn pri" onclick="setAdmin(val('adm-new'))">Add HR admin</button></div></div>
  <div class="card"><h3>Audit trail</h3><div style="max-height:480px;overflow:auto"><table>${d.audit.map(a=>`<tr><td class="muted" style="white-space:nowrap">${fmtDT(a.at)}</td><td><b>${esc(a.actor)}</b> <span class="muted">${esc(a.action)}</span><div>${esc(a.detail)}</div></td></tr>`).join('')||'<tr><td class="empty">Nothing yet.</td></tr>'}</table></div></div></div>`);
};
async function setAdmin(u, remove){if(remove&&!confirm('Remove '+u+' as an HR admin?'))return;await api('/hr/api/admin/admins',{username:u,remove:!!remove});toast('Saved');go('settings');}

/* start */
(function(){
  const h=location.hash.slice(1).split('/');
  view = (IS_ADMIN && (h[0]==='admin' || (!h[0] && localStorage.getItem('hrView')==='admin'))) ? 'admin' : 'emp';
  const all=NAV[view].flatMap(g=>g[1].map(i=>i[0]));
  tab = all.includes(h[1]) ? h[1] : all[0];
  drawNav(); go(tab);
  if(IS_ADMIN) api('/hr/api/admin/overview').then(d=>{badges.aleave=d.pending_leave.length;badges.areq=d.open_requests;drawNav();}).catch(()=>{});
})();
</script>
</body>
</html>
'''
