"""Pages for the Quotes module (quotes.py): the technicians' phone app, the office settings page and the
service worker that keeps the phone app usable without signal."""

_HEAD = r'''
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#1D4ED8">
<meta name="csrf-token" content="{{ csrf_token() }}">
<link rel="manifest" href="/quotes/manifest.json">
<style>
:root{--brand:#1F3FBF;--brand-dk:#1F3FBF;--ink:#101828;--ink2:#1F2937;--muted:#475467;--line:#98A2B3;--bg:#fff;
  --soft:#F1F5F9;--ok:#0A6B2E;--ok-bg:#DCFCE7;--warn:#5C3D00;--warn-bg:#FFE08A;--bad:#9F0019;--bad-bg:#FFE1E5;
  --blue-bg:#EEF2FD}
*{box-sizing:border-box;margin:0;padding:0}
html{-webkit-text-size-adjust:100%}
body{font-family:Inter,system-ui,-apple-system,"Segoe UI",Roboto,Arial,sans-serif;background:var(--bg);color:var(--ink);
  font-size:18px;line-height:1.4;min-height:100vh}
button,input,textarea,select{font:inherit;color:inherit}
.topnav{background:#fff;border-bottom:1px solid #E4E7EC;display:flex;align-items:center;justify-content:space-between;
  padding:0 14px;height:60px;position:sticky;top:0;z-index:50;gap:8px}
.nav-left{display:flex;align-items:center;gap:10px;min-width:0}
.nav-co{font-weight:600;font-size:15px;line-height:1.1}
.nav-co small{display:block;font-size:10px;font-weight:700;color:var(--muted);text-transform:uppercase;letter-spacing:1.2px}
.nav-sep{width:2px;height:26px;background:#000}
.nav-app{font-weight:600;font-size:17px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.nav-right{display:flex;gap:8px;align-items:center}
.navbtn{min-height:44px;min-width:44px;padding:0 12px;border:1.5px solid #667085;border-radius:10px;background:#fff;
  font-weight:600;font-size:15px;text-decoration:none;color:#000;display:inline-flex;align-items:center;justify-content:center}
.navbtn.es{background:var(--blue-bg);border-color:var(--brand);color:var(--brand)}
.navback{display:inline-flex;align-items:center;gap:6px;min-height:44px;padding-right:10px;color:var(--muted);font-size:15px;font-weight:600;text-decoration:none}
.wrap{max-width:720px;margin:0 auto;padding:14px 14px 150px}
.banner{padding:12px 14px;font-weight:700;border-bottom:1.5px solid #667085}
.banner.off{background:var(--warn-bg);color:var(--warn)}
.banner.bad{background:var(--bad-bg);color:var(--bad)}
.hidden{display:none!important}
h2{font-size:24px;font-weight:700;margin:6px 0 12px}
h3{font-size:19px;font-weight:700;margin:18px 0 8px}
.muted{color:var(--muted)}
.small{font-size:15px}
.card{border:1.5px solid #667085;border-radius:16px;padding:14px;margin:12px 0;background:#fff}
.btn{display:flex;align-items:center;justify-content:center;gap:10px;width:100%;min-height:64px;padding:12px 16px;
  border-radius:14px;border:2px solid #344054;background:#fff;font-size:20px;font-weight:700;cursor:pointer;
  text-align:center;touch-action:manipulation;-webkit-tap-highlight-color:transparent;text-decoration:none;color:#000}
.btn:active{transform:scale(.98)}
.btn.primary{background:var(--brand-dk);border-color:var(--brand-dk);color:#fff}
.btn.ok{background:var(--ok);border-color:var(--ok);color:#fff}
.btn.warn{background:var(--warn-bg);border-color:#344054}
.btn.bad{background:#fff;border-color:var(--bad);color:var(--bad)}
.btn[disabled],.btn.locked{opacity:.55;cursor:not-allowed}
.btn small{display:block;font-size:14px;font-weight:700}
.row{display:flex;gap:10px}.row>*{flex:1}
.stack>*+*{margin-top:10px}
.bigtalk{width:100%;min-height:min(46vh,330px);border-radius:28px;border:2px solid var(--brand-dk);background:var(--brand-dk);
  color:#fff;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:10px;padding:20px;
  font-weight:700;user-select:none;-webkit-user-select:none;-webkit-touch-callout:none;touch-action:none;cursor:pointer}
.bigtalk .mic{font-size:72px;line-height:1}
.bigtalk .l1{font-size:28px;line-height:1.15;text-align:center}
.bigtalk .l2{font-size:19px;opacity:.9;text-align:center}
.bigtalk .hint{font-size:15px;font-weight:700;opacity:.85}
.talk.rec,.bigtalk.rec{background:#B00020!important;border-color:#344054!important;color:#fff!important;animation:pulse 1.1s infinite}
@keyframes pulse{0%{box-shadow:0 0 0 0 rgba(176,0,32,.6)}70%{box-shadow:0 0 0 18px rgba(176,0,32,0)}100%{box-shadow:0 0 0 0 rgba(176,0,32,0)}}
.talk{user-select:none;-webkit-user-select:none;-webkit-touch-callout:none;touch-action:none}
textarea.big{width:100%;min-height:170px;border:2px solid #344054;border-radius:14px;padding:12px;font-size:20px;line-height:1.4}
input.big{width:100%;min-height:58px;border:2px solid #344054;border-radius:14px;padding:10px 14px;font-size:20px}
.en{background:var(--soft);border-left:6px solid var(--brand);padding:10px 12px;border-radius:8px;font-size:16px;margin-top:10px}
.photos{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}
.photos .ph{position:relative;width:84px;height:84px;border:1.5px solid #667085;border-radius:10px;overflow:hidden}
.photos img{width:100%;height:100%;object-fit:cover}
.photos .x{position:absolute;top:2px;right:2px;background:#000;color:#fff;border:0;border-radius:50%;width:28px;height:28px;font-weight:700}
.pick{display:block;width:100%;text-align:left;border:2px solid #344054;border-radius:14px;padding:14px;margin:10px 0;background:#fff;cursor:pointer}
.pick .n{font-size:22px;font-weight:700}
.pick .a{font-size:18px;margin-top:2px}
.pick .m{font-size:14px;color:var(--muted);margin-top:4px}
.pick.best{border-width:4px;border-color:var(--brand-dk);background:var(--blue-bg)}
.pill{display:inline-block;padding:3px 10px;border-radius:999px;font-size:14px;font-weight:700;border:1.5px solid #667085;white-space:nowrap}
.st-needs_client,.st-needs_info,.st-waiting{background:var(--warn-bg)}
.st-sending,.st-drafting,.st-revising,.st-acting,.st-queued{background:var(--blue-bg)}
.st-ready{background:#fff;border-color:var(--brand-dk);color:var(--brand-dk)}
.st-sent{background:#E0E7FF}
.st-approved{background:var(--ok-bg);color:var(--ok);border-color:var(--ok)}
.st-draft_saved{background:var(--soft)}
.st-failed{background:var(--bad-bg);color:var(--bad);border-color:var(--bad)}
.qitem{display:block;width:100%;text-align:left;border:1.5px solid #667085;border-radius:14px;padding:12px 14px;margin:10px 0;background:#fff;cursor:pointer}
.qitem .top{display:flex;justify-content:space-between;gap:8px;align-items:flex-start}
.qitem .n{font-weight:700;font-size:19px}
.qitem .a{font-size:15px;color:var(--ink2)}
.qitem .b{font-size:14px;color:var(--muted);margin-top:4px;display:flex;gap:10px;flex-wrap:wrap}
.flag{display:inline-block;font-size:13px;font-weight:700;padding:2px 8px;border-radius:6px;border:1.5px solid #667085;margin-top:4px}
.flag.late{background:var(--bad-bg);color:var(--bad);border-color:var(--bad)}
.flag.due{background:var(--warn-bg)}
.steps{display:flex;flex-direction:column;gap:12px;margin:8px 0}
.step{display:flex;gap:12px;align-items:center;font-size:19px;font-weight:600}
.step .dot{width:34px;height:34px;border-radius:50%;border:2px solid #344054;display:flex;align-items:center;justify-content:center;flex:0 0 34px;font-size:18px}
.step.done .dot{background:var(--ok);border-color:var(--ok);color:#fff}
.step.now .dot{background:var(--brand-dk);border-color:var(--brand-dk);color:#fff;animation:pulseb 1.2s infinite}
.step.todo{color:var(--muted)}
@keyframes pulseb{0%{box-shadow:0 0 0 0 rgba(11,63,184,.55)}70%{box-shadow:0 0 0 12px rgba(11,63,184,0)}100%{box-shadow:0 0 0 0 rgba(11,63,184,0)}}
.delayed{background:var(--bad-bg);color:var(--bad);border:3px solid var(--bad);border-radius:14px;padding:14px;font-weight:700;font-size:19px;margin-top:12px}
.note{background:var(--warn-bg);border:1.5px solid #667085;border-radius:12px;padding:12px;font-weight:700;margin:10px 0}
.qtitle{font-size:23px;font-weight:700;line-height:1.2}
.lines{margin-top:10px}
.line{border-top:1.5px solid #667085;padding:12px 4px;display:flex;justify-content:space-between;gap:10px}
.line:last-child{border-bottom:1.5px solid #667085}
.line .nm{font-size:20px;font-weight:600;line-height:1.2}
.line .orig{font-size:13px;color:var(--muted)}
.line .ds{font-size:15px;color:var(--ink2);margin-top:3px}
.line .q{font-size:17px;margin-top:4px}
.line .tot{font-size:21px;font-weight:700;white-space:nowrap;text-align:right}
.line.estimate{background:#FFF4CC;border-left:8px solid #C77700;padding-left:10px}
.line.needs_pricing{background:var(--bad-bg);border-left:8px solid var(--bad);padding-left:10px}
.tag{display:inline-block;font-size:13px;font-weight:700;padding:2px 8px;border-radius:6px;margin-top:4px}
.tag.estimate{background:#C77700;color:#fff}
.tag.needs_pricing{background:var(--bad);color:#fff}
.tag.optional{background:var(--soft);border:1px solid #000}
.totals{margin-top:10px;font-size:19px}
.totals .r{display:flex;justify-content:space-between;padding:4px 4px}
.totals .grand{font-size:28px;font-weight:700;border-top:2px solid #344054;padding-top:8px;margin-top:4px}
.legend{font-size:14px;margin-top:8px;display:flex;gap:10px;flex-wrap:wrap}
.lock{font-size:14px;font-weight:600;color:var(--muted);text-align:center;margin-top:-4px}
.bottombar{position:fixed;left:0;right:0;bottom:0;background:#fff;border-top:1.5px solid #667085;padding:10px 14px calc(10px + env(safe-area-inset-bottom));z-index:40}
.bottombar .inner{max-width:720px;margin:0 auto}
.spin{width:26px;height:26px;border:4px solid #CBD5E1;border-top-color:var(--brand-dk);border-radius:50%;animation:sp 0.8s linear infinite;display:inline-block;vertical-align:middle}
@keyframes sp{to{transform:rotate(360deg)}}
.toast{position:fixed;left:12px;right:12px;bottom:calc(96px + env(safe-area-inset-bottom));background:#000;color:#fff;font-weight:600;padding:14px;border-radius:12px;z-index:200;text-align:center;font-size:17px}
.modal{position:fixed;inset:0;background:rgba(0,0,0,.6);z-index:150;display:flex;align-items:flex-end;justify-content:center}
.modal .sheet{background:#fff;width:100%;max-width:720px;border-radius:20px 20px 0 0;border-top:2px solid #344054;padding:18px 16px calc(18px + env(safe-area-inset-bottom));max-height:92vh;overflow:auto}
.opt{display:flex;align-items:center;gap:12px;border:1.5px solid #667085;border-radius:12px;padding:14px;margin:8px 0;font-size:19px;font-weight:600}
.opt input{width:26px;height:26px}
.clientview{position:fixed;inset:0;background:#fff;z-index:300;overflow:auto;padding:18px 18px 40px}
.clientview .cv{max-width:760px;margin:0 auto}
.cvhead{display:flex;justify-content:space-between;align-items:flex-start;gap:10px;border-bottom:2px solid var(--brand-dk);padding-bottom:10px}
.cvco{font-size:24px;font-weight:700;line-height:1.1}
.cvco small{display:block;font-size:14px;font-weight:700;color:var(--muted);letter-spacing:1px;text-transform:uppercase}
.cvtools{display:flex;gap:8px}
.cvtitle{font-size:30px;font-weight:700;margin:16px 0 4px}
.cvmeta{font-size:19px}
.clientview .line .nm{font-size:23px}
.clientview .line .tot{font-size:23px}
.clientview .totals .grand{font-size:34px}
.hist{font-size:15px;border-left:2px solid var(--brand-dk);padding-left:10px;margin:6px 0}
a.link{color:var(--brand-dk);font-weight:600}
</style>
<script>
(function(){
  function tok(){return (document.cookie.split(';').map(function(c){return c.trim();})
    .filter(function(c){return c.indexOf('csrf_token=')===0;}).map(function(c){return decodeURIComponent(c.split('=')[1]);})[0])
    || (document.querySelector('meta[name=csrf-token]')||{}).content || '';}
  var f=window.fetch;
  window.fetch=function(u,o){o=o||{};var m=(o.method||'GET').toUpperCase();
    if(m!=='GET'&&m!=='HEAD'){o.headers=o.headers||{};if(o.headers instanceof Headers){o.headers.set('X-CSRFToken',tok());}else{o.headers['X-CSRFToken']=tok();}}
    o.credentials=o.credentials||'same-origin';return f.call(this,u,o);};
})();
</script>
'''

PAGE_TEMPLATE = r'''<!DOCTYPE html>
<html lang="{{ user_lang }}">
<head>
<title>Quotes · Cotizaciones — The Office App</title>
''' + _HEAD + r'''
</head>
<body>
<nav class="topnav">
  <div class="nav-left">
    <a class="navback" id="appsBtn" href="/dashboard" aria-label="Back"><svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M19 12H5M11 18l-6-6 6-6"/></svg><span id="appsLbl">Apps</span></a>
    <img src="/ui/logo.png" alt="Stahlman-England" width="50" height="27">
    <div class="nav-app" id="navTitle">Quotes</div>
  </div>
  <div class="nav-right">
    <button class="navbtn" id="langBtn" type="button">ES</button>
    {% if settings_ok %}<a class="navbtn" href="/quotes/admin" title="Settings" aria-label="Settings"><svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" aria-hidden="true"><path d="M4 7h9M19 7h1M4 17h1M11 17h9"/><circle cx="16" cy="7" r="2.500"/><circle cx="8" cy="17" r="2.500"/></svg></a>{% endif %}
  </div>
</nav>
<div class="banner off hidden" id="offBanner"></div>
<div class="banner bad hidden" id="authBanner"></div>

<main class="wrap">
  <!-- HOME -->
  <section id="v-home">
    <button class="bigtalk" id="bigTalk" type="button" aria-label="I need a quote">
      <span class="mic"><svg viewBox="0 0 24 24" width="72" height="72" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v4"/></svg></span>
      <span class="l1" id="bigL1">Necesito una cotización</span>
      <span class="l2" id="bigL2">I need a quote</span>
      <span class="hint" id="bigHint"></span>
    </button>
    <div class="row" style="margin-top:12px">
      <button class="btn" id="typeBtn" type="button"><svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2" y="6" width="20" height="12" rx="2"/><path d="M6 10h.01M10 10h.01M14 10h.01M18 10h.01M7 14h10"/></svg> <span data-t="type_it"></span></button>
      <label class="btn" for="homePhoto"><svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 7h3.500L9 4.500h6L16.500 7H20a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1z"/><circle cx="12" cy="13" r="3.500"/></svg> <span data-t="photos"></span></label>
    </div>
    <input type="file" id="homePhoto" accept="image/*" capture="environment" multiple class="hidden">
    <div class="photos" id="homePhotos"></div>
    <div style="display:flex;justify-content:space-between;align-items:center;margin-top:18px">
      <h2 style="margin:0" data-t="my_quotes"></h2>
      {% if perms.staff %}<select id="scopeSel" class="navbtn" style="font-size:15px"><option value="mine"></option><option value="all"></option></select>{% endif %}
    </div>
    <div id="list"></div>
  </section>

  <!-- TRANSCRIPT -->
  <section id="v-transcript" class="hidden">
    <h2 data-t="what_you_said"></h2>
    <div id="trBusy" class="card hidden"><span class="spin"></span> <b data-t="writing"></b></div>
    <div id="trErr" class="note hidden"></div>
    <textarea class="big" id="trText" placeholder=""></textarea>
    <div id="trEn" class="en hidden"></div>
    <div class="row" style="margin-top:10px">
      <button class="btn talk" id="addTalk" type="button"><svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v4"/></svg> <span data-t="add_voice"></span></button>
      <button class="btn talk" id="redoTalk" type="button">🔁 <span data-t="redo_voice"></span></button>
    </div>
    <div class="lock" data-t="hold_hint"></div>
    <h3 data-t="photos"></h3>
    <div class="photos" id="trPhotos"></div>
    <label class="btn" for="trPhoto" style="margin-top:10px"><svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 7h3.500L9 4.500h6L16.500 7H20a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1z"/><circle cx="12" cy="13" r="3.500"/></svg> <span data-t="add_photo"></span></label>
    <input type="file" id="trPhoto" accept="image/*" capture="environment" multiple class="hidden">
  </section>

  <!-- CLIENT PICK -->
  <section id="v-client" class="hidden">
    <h2 data-t="which_client"></h2>
    <div class="row"><input class="big" id="cSearch" autocomplete="off" enterkeyhint="search"><button class="btn primary" id="cGo" style="flex:0 0 76px" type="button">🔍</button></div>
    <div id="cBusy" class="card hidden"><span class="spin"></span> <b data-t="searching"></b></div>
    <div id="cErr" class="note hidden"></div>
    <div id="cResults"></div>
    <button class="btn" id="cLater" type="button" style="margin-top:14px">💾 <span data-t="pick_later"></span></button>
  </section>

  <!-- CONFIRM -->
  <section id="v-confirm" class="hidden">
    <h2 data-t="check_send"></h2>
    <div class="card">
      <div class="muted small" data-t="client"></div>
      <div style="font-size:22px;font-weight:700" id="cfClient"></div>
      <div id="cfAddr"></div>
      <button class="btn" id="cfChange" type="button" style="min-height:48px;font-size:17px;margin-top:10px" data-t="change_client"></button>
    </div>
    <div class="card">
      <div class="muted small" data-t="request"></div>
      <div id="cfText" style="font-size:19px;white-space:pre-wrap"></div>
      <div id="cfEn" class="en hidden"></div>
      <div class="photos" id="cfPhotos"></div>
      <button class="btn" id="cfEdit" type="button" style="min-height:48px;font-size:17px;margin-top:10px" data-t="edit"></button>
    </div>
  </section>

  <!-- ONE REQUEST: status + review -->
  <section id="v-req" class="hidden"><div id="reqBody"></div></section>
</main>

<div class="bottombar hidden" id="bottom"><div class="inner stack" id="bottomInner"></div></div>
<div class="clientview hidden" id="clientView"></div>
<div class="modal hidden" id="modal"><div class="sheet" id="sheet"></div></div>
<div class="toast hidden" id="toast"></div>

<script>
const BOOT = {lang: {{ user_lang|tojson }}, perms: {{ perms|tojson }}, voiceOk: {{ voice_ok|tojson }},
              qpOk: {{ qp_ok|tojson }}, name: {{ full_name|tojson }}};
</script>
{% raw %}
<script>
const T = {
 en: {title:'Quotes', big1:'I need a quote', big2:'Necesito una cotización', hold:'Hold to talk · or tap to start, tap to stop',
  tap_stop:'Recording… tap to stop', release:'Recording… let go to stop', type_it:'Type it', photos:'Photos', add_photo:'Add photo',
  my_quotes:'My quotes', mine:'Mine', everyone:'Everyone', none_yet:'No quote requests yet. Hold the big button and say what the job needs.',
  what_you_said:'Check what you said', writing:'Writing down what you said…', add_voice:'Add more', redo_voice:'Say it again',
  hold_hint:'Hold to talk, or tap to start and tap to stop. Fix words by typing.', type_here:'Say or type: client, address, parts, labor…',
  next_client:'Next: pick the client →', which_client:'Which client?', searching:'Looking in Jobber…', no_match:'No match in Jobber. Try the last name or the street.',
  pick_later:'Save and pick the client later', check_send:'Check and send', client:'Client', request:'Request', change_client:'Change client',
  edit:'Edit request', send_qp:'Send to Quote Processor', english:'English for Quote Processor:', on_file_email:'email on file', on_file_phone:'phone on file',
  saved_offline:'No signal. Saved on this phone — it will send by itself when signal comes back.', queued:'Waiting for signal',
  offline:'No signal — your requests are saved and will send when signal returns.', offline_n:'No signal — {n} waiting to send.',
  sending_n:'Sending {n} saved request(s)…', signed_out:'You were signed out. Sign in again — nothing saved on this phone is lost.',
  sign_in:'Sign in', s_needs_client:'Pick the client', s_sending:'Sending…', s_drafting:'Drafting', s_revising:'Updating', s_acting:'Working…',
  s_ready:'Ready for review', s_needs_info:'Question for you', s_sent:'Sent', s_waiting:'Waiting on client', s_approved:'Approved',
  s_draft_saved:'Draft for office', s_failed:'Problem', s_queued:'Waiting for signal',
  st_sent:'Sent to Quote Processor', st_drafting:'Quote Processor is drafting your quote…', st_revising:'Quote Processor is making your change…',
  st_sending:'Sending to Quote Processor…', act_send_to_client:'Sending the quote to the client…', act_approve:'Marking it approved and making the job…',
  st_ready:'Ready to review', usually:'This usually takes 1–3 minutes. You can leave this screen — it keeps working.',
  delayed:'Delayed: the office has been notified.', loading_quote:'Loading the quote from Jobber…', refresh:'Refresh',
  quote:'Quote', item:'Item', qty:'Qty', price:'Price', subtotal:'Subtotal', tax:'Tax', total:'Total',
  estimate:'Estimate', needs_pricing:'Parts – needs pricing', optional:'Optional', price_tbc:'Price to be confirmed',
  legend_est:'Yellow = estimate', legend_np:'Red = needs pricing by the office',
  np_block:'{n} item(s) still need pricing. Save the draft so the office can price them before it goes to the client.',
  from_qp:'Shown as Quote Processor reported it — not yet read from Jobber.', ask_change:'Ask for a change',
  change_hint:'Hold and say it, e.g. “make it 8 pop-ups, not 6”', send_change:'Send change', cancel:'Cancel', or_type:'…or type the change',
  send_client:'Send to client', show_client:'Show client', client_approved:'Client approved', waiting_client:'Waiting on client',
  save_draft:'Save draft for office', locked:'🔒 The office has to turn this on for you', open_jobber:'Open in Jobber',
  question:'Quote Processor asks:', answer_voice:'Answer', try_again:'Try again', notes_qp:'Note from Quote Processor:',
  job:'Job', visit_on:'Visit on {d}', office_sched:'In the office scheduling queue', follow_up:'Follow up on {d}', follow_due:'Follow up today',
  confirm_send:'Send quote #{n} to {c}?', by_email:'Email on file', by_sms:'Text message (SMS) on file', send_now:'Send now',
  sched_title:'Client approved! When do we do the work?', sched_date:'Schedule this date', sched_office:'Send to office to schedule',
  sched_note:'Note for the office (optional)', pick_date:'Pick a date first', wait_title:'Waiting on the client', remind:'Remind me to follow up',
  r_none:'No reminder', r_2:'In 2 days', r_7:'In 1 week', r_pick:'Pick a date', save:'Save', history:'History', changes:'Changes asked',
  prepared_for:'Prepared for', property:'Property', close:'Close', cv_footer:'Questions? Ask your technician.', apps:'Apps',
  done_sent:'Sent to the client', done_saved:'Saved for the office', done_waiting:'Marked waiting on client', changed_sent:'Change sent to Quote Processor',
  rec_err:'Could not use the microphone. Allow the microphone for this site, or type instead.', voice_off:'Voice is not set up yet — type the request.',
  stt_err:'Could not write down the recording. It is kept — try again, or type it.', retry:'Try again', back:'← Back',
  audit:'Audit log', tech:'Tech', quote_no:'Quote #', translating:'Translating…', ago_m:'{n} min ago', ago_h:'{n} h ago', just_now:'just now',
  qp_off:'Quote Processor is not connected yet — requests wait here and send once the office sets it up.'},
 es: {title:'Cotizaciones', big1:'Necesito una cotización', big2:'I need a quote', hold:'Mantenga presionado para hablar · o toque para empezar y para terminar',
  tap_stop:'Grabando… toque para terminar', release:'Grabando… suelte para terminar', type_it:'Escribir', photos:'Fotos', add_photo:'Agregar foto',
  my_quotes:'Mis cotizaciones', mine:'Mías', everyone:'Todas', none_yet:'Todavía no hay cotizaciones. Mantenga presionado el botón grande y diga lo que necesita el trabajo.',
  what_you_said:'Revise lo que dijo', writing:'Escribiendo lo que dijo…', add_voice:'Agregar más', redo_voice:'Decirlo otra vez',
  hold_hint:'Mantenga presionado para hablar, o toque para empezar y para terminar. Corrija palabras escribiendo.', type_here:'Diga o escriba: cliente, dirección, piezas, mano de obra…',
  next_client:'Siguiente: elegir cliente →', which_client:'¿Qué cliente?', searching:'Buscando en Jobber…', no_match:'No se encontró en Jobber. Pruebe con el apellido o la calle.',
  pick_later:'Guardar y elegir el cliente después', check_send:'Revisar y enviar', client:'Cliente', request:'Pedido', change_client:'Cambiar cliente',
  edit:'Editar pedido', send_qp:'Enviar a Quote Processor', english:'Inglés para Quote Processor:', on_file_email:'correo registrado', on_file_phone:'teléfono registrado',
  saved_offline:'Sin señal. Guardado en este teléfono — se enviará solo cuando vuelva la señal.', queued:'Esperando señal',
  offline:'Sin señal — sus pedidos están guardados y se enviarán cuando vuelva la señal.', offline_n:'Sin señal — {n} esperando para enviar.',
  sending_n:'Enviando {n} pedido(s) guardado(s)…', signed_out:'Se cerró su sesión. Inicie sesión otra vez — no se pierde nada guardado en el teléfono.',
  sign_in:'Iniciar sesión', s_needs_client:'Elegir cliente', s_sending:'Enviando…', s_drafting:'Preparando', s_revising:'Actualizando', s_acting:'Procesando…',
  s_ready:'Lista para revisar', s_needs_info:'Pregunta para usted', s_sent:'Enviada', s_waiting:'Esperando al cliente', s_approved:'Aprobada',
  s_draft_saved:'Borrador para la oficina', s_failed:'Problema', s_queued:'Esperando señal',
  st_sent:'Enviado a Quote Processor', st_drafting:'Quote Processor está preparando su cotización…', st_revising:'Quote Processor está haciendo su cambio…',
  st_sending:'Enviando a Quote Processor…', act_send_to_client:'Enviando la cotización al cliente…', act_approve:'Marcándola aprobada y creando el trabajo…',
  st_ready:'Lista para revisar', usually:'Normalmente tarda de 1 a 3 minutos. Puede salir de esta pantalla — sigue trabajando.',
  delayed:'Retrasada: se avisó a la oficina.', loading_quote:'Cargando la cotización de Jobber…', refresh:'Actualizar',
  quote:'Cotización', item:'Concepto', qty:'Cant.', price:'Precio', subtotal:'Subtotal', tax:'Impuesto', total:'Total',
  estimate:'Estimado', needs_pricing:'Piezas – falta precio', optional:'Opcional', price_tbc:'Precio por confirmar',
  legend_est:'Amarillo = estimado', legend_np:'Rojo = la oficina debe poner precio',
  np_block:'{n} concepto(s) todavía no tienen precio. Guarde el borrador para que la oficina les ponga precio antes de enviarla al cliente.',
  from_qp:'Mostrado como lo reportó Quote Processor — todavía no leído de Jobber.', ask_change:'Pedir un cambio',
  change_hint:'Mantenga presionado y dígalo, ej. “que sean 8 pop-ups, no 6”', send_change:'Enviar cambio', cancel:'Cancelar', or_type:'…o escriba el cambio',
  send_client:'Enviar al cliente', show_client:'Mostrar al cliente', client_approved:'Cliente aprobó', waiting_client:'Esperando al cliente',
  save_draft:'Guardar borrador para la oficina', locked:'🔒 La oficina tiene que activarle esto', open_jobber:'Abrir en Jobber',
  question:'Quote Processor pregunta:', answer_voice:'Responder', try_again:'Intentar otra vez', notes_qp:'Nota de Quote Processor:',
  job:'Trabajo', visit_on:'Visita el {d}', office_sched:'En la lista de la oficina para programar', follow_up:'Seguimiento el {d}', follow_due:'Hacer seguimiento hoy',
  confirm_send:'¿Enviar la cotización #{n} a {c}?', by_email:'Correo registrado', by_sms:'Mensaje de texto (SMS) registrado', send_now:'Enviar ahora',
  sched_title:'¡El cliente aprobó! ¿Cuándo hacemos el trabajo?', sched_date:'Programar esta fecha', sched_office:'Enviar a la oficina para programar',
  sched_note:'Nota para la oficina (opcional)', pick_date:'Primero elija una fecha', wait_title:'Esperando al cliente', remind:'Recordarme hacer seguimiento',
  r_none:'Sin recordatorio', r_2:'En 2 días', r_7:'En 1 semana', r_pick:'Elegir fecha', save:'Guardar', history:'Historial', changes:'Cambios pedidos',
  prepared_for:'Preparada para', property:'Propiedad', close:'Cerrar', cv_footer:'¿Preguntas? Pregúntele a su técnico.', apps:'Apps',
  done_sent:'Enviada al cliente', done_saved:'Guardada para la oficina', done_waiting:'Marcada esperando al cliente', changed_sent:'Cambio enviado a Quote Processor',
  rec_err:'No se pudo usar el micrófono. Permita el micrófono para este sitio, o escriba.', voice_off:'La voz no está configurada todavía — escriba el pedido.',
  stt_err:'No se pudo escribir la grabación. Está guardada — intente otra vez, o escríbala.', retry:'Intentar otra vez', back:'← Atrás',
  audit:'Registro', tech:'Técnico', quote_no:'Cotización #', translating:'Traduciendo…', ago_m:'hace {n} min', ago_h:'hace {n} h', just_now:'ahora',
  qp_off:'Quote Processor todavía no está conectado — los pedidos esperan aquí y se envían cuando la oficina lo configure.'}
};
let lang = BOOT.lang === 'es' ? 'es' : 'en';
const ACTIVE = ['sending','drafting','revising','acting'];
function t(k, vars){ let s = (T[lang][k] ?? T.en[k] ?? k); if (vars) for (const v in vars) s = s.replace('{'+v+'}', vars[v]); return s; }
function tl(l, k, vars){ const o = lang; lang = l; const s = t(k, vars); lang = o; return s; }
function esc(s){ return String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
function $(id){ return document.getElementById(id); }
function money(v, l){ if (v === null || v === undefined || v === '') return ''; return new Intl.NumberFormat((l||lang)==='es'?'es-US':'en-US',{style:'currency',currency:'USD'}).format(v); }
function qty(v){ if (v === null || v === undefined) return ''; return Number.isInteger(v) ? String(v) : String(+v.toFixed(2)); }
function uid(){ return (crypto.randomUUID ? crypto.randomUUID() : (Date.now().toString(36)+Math.random().toString(36).slice(2))); }
function ago(iso){ const d = (Date.now() - new Date(iso).getTime())/60000; if (!(d >= 0)) return ''; if (d < 1) return t('just_now'); if (d < 60) return t('ago_m',{n:Math.round(d)}); if (d < 48*60) return t('ago_h',{n:Math.round(d/60)}); return new Date(iso).toLocaleDateString(lang==='es'?'es-US':'en-US',{month:'short',day:'numeric'}); }
function toast(msg, ms){ const el = $('toast'); el.textContent = msg; el.classList.remove('hidden'); clearTimeout(toast._t); toast._t = setTimeout(()=>el.classList.add('hidden'), ms||3500); }
function vibrate(p){ try { navigator.vibrate && navigator.vibrate(p); } catch(e){} }
function today(n){ const d = new Date(); d.setDate(d.getDate()+(n||0)); return d.toISOString().slice(0,10); }

// ── server calls (with CSRF refresh, sign-out and no-signal handling) ──
class NetError extends Error { constructor(kind, msg, status, body){ super(msg||kind); this.kind=kind; this.status=status; this.body=body; } }
async function api(path, opts, retried){
  opts = opts || {};
  let r;
  try { r = await fetch(path, opts); } catch(e) { throw new NetError('offline'); }
  if (r.status === 401) { showSignedOut(); throw new NetError('signed_out', t('signed_out'), 401); }
  if (r.status === 503 && r.headers.get('content-type')?.includes('json')) {
    const b = await r.json().catch(()=>({})); if (b.offline) throw new NetError('offline'); throw new NetError('error', b.error || 'HTTP 503', 503, b);
  }
  if (r.status === 400 && !retried) {
    const txt = await r.clone().text();
    if (/csrf/i.test(txt)) { await fetch('/quotes/api/csrf').catch(()=>{}); return api(path, opts, true); }
  }
  if (r.redirected && /login/.test(r.url)) { showSignedOut(); throw new NetError('signed_out', t('signed_out'), 401); }
  let body = {};
  try { body = await r.json(); } catch(e) { if (!r.ok) throw new NetError('error', 'HTTP ' + r.status, r.status); }
  if (!r.ok || body.ok === false) throw new NetError('error', body.message || body.error || ('HTTP ' + r.status), r.status, body);
  return body;
}
function postJSON(path, data){ return api(path, {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(data)}); }
function showSignedOut(){ const b = $('authBanner'); b.innerHTML = esc(t('signed_out')) + ' <a class="link" href="/login">' + esc(t('sign_in')) + '</a>'; b.classList.remove('hidden'); }

// ── offline queue (IndexedDB): recordings, photos and requests wait here until there is signal ──
const IDB = {
  db: null,
  open(){ if (this.db) return Promise.resolve(this.db); return new Promise((res, rej) => { const q = indexedDB.open('quotes-offline', 1);
    q.onupgradeneeded = () => q.result.createObjectStore('outbox', {keyPath:'id'}); q.onsuccess = () => { this.db = q.result; res(this.db); }; q.onerror = () => rej(q.error); }); },
  async tx(mode, fn){ const db = await this.open(); return new Promise((res, rej) => { const tr = db.transaction('outbox', mode); const st = tr.objectStore('outbox'); const out = fn(st); tr.oncomplete = () => res(out && out.result !== undefined ? out.result : out); tr.onerror = () => rej(tr.error); }); },
  put(item){ return this.tx('readwrite', st => st.put(item)); },
  del(id){ return this.tx('readwrite', st => st.delete(id)); },
  async all(){ const db = await this.open(); return new Promise((res, rej) => { const q = db.transaction('outbox').objectStore('outbox').getAll(); q.onsuccess = () => res((q.result||[]).sort((a,b)=>a.created-b.created)); q.onerror = () => rej(q.error); }); }
};
async function queueItem(item){ item.created = item.created || Date.now(); await IDB.put(item); updateBanner(); }
let flushing = false;
async function flushQueue(){
  if (flushing || !navigator.onLine) return;
  flushing = true;
  let items = [];
  try { items = await IDB.all(); } catch(e) { flushing = false; return; }
  if (items.length) { const b = $('offBanner'); b.textContent = t('sending_n', {n: items.length}); b.classList.remove('hidden'); }
  let sentAny = false;
  for (const it of items) {
    try { await processItem(it); await IDB.del(it.id); sentAny = true; }
    catch(e) {
      if (e.kind === 'offline' || e.kind === 'signed_out') break;
      if (e.status === 409 || e.status >= 500) continue;          // try again later
      it.error = e.message; it.tries = (it.tries||0) + 1;
      if (it.tries >= 5) { await IDB.del(it.id); toast((it.data?.client_name||'') + ': ' + e.message, 6000); } else { await IDB.put(it); }
    }
  }
  flushing = false;
  updateBanner();
  if (sentAny && currentView === 'home') loadList();
}
async function processItem(it){
  const d = it.data;
  if (it.audio && !d.text_done) {
    const r = await transcribeBlob(it.audio);
    if (it.kind === 'change') d.text = [d.text, r.text].filter(Boolean).join(' '); else { d.transcript = [d.transcript, r.text].filter(Boolean).join(' '); d.language = d.language || r.language; }
    d.text_done = true; it.audio = null; await IDB.put(it);
  }
  if (it.photos && it.photos.length) {
    d.photo_ids = d.photo_ids || [];
    while (it.photos.length) { d.photo_ids.push(await uploadPhoto(it.photos[0])); it.photos.shift(); await IDB.put(it); }
  }
  if (it.kind === 'new') {
    const payload = Object.assign({client_ref: it.id, offline: true, ui_language: lang}, d);
    if (d.request_id) return postJSON('/quotes/api/requests/' + d.request_id + '/submit', payload);
    payload.submit = !!d.client_id;
    if (!payload.transcript) throw new NetError('error', 'empty', 400);
    return postJSON('/quotes/api/requests', payload);
  }
  if (it.kind === 'change') return postJSON('/quotes/api/requests/' + d.request_id + '/changes', {client_ref: it.id, text: d.text});
  if (it.kind === 'action') return postJSON('/quotes/api/requests/' + d.request_id + '/actions', Object.assign({client_ref: it.id}, d.body));
}
async function updateBanner(){
  let n = 0; try { n = (await IDB.all()).length; } catch(e) {}
  const b = $('offBanner');
  if (!navigator.onLine) { b.textContent = n ? t('offline_n', {n}) : t('offline'); b.classList.remove('hidden'); }
  else if (!flushing) b.classList.add('hidden');
  if (currentView === 'home') renderQueued();
}

// ── recording: hold to talk, or tap to start / tap to stop ──
const MIMES = ['audio/webm;codecs=opus','audio/webm','audio/mp4','audio/aac','audio/ogg;codecs=opus'];
let rec = null;
async function startRec(){
  const stream = await navigator.mediaDevices.getUserMedia({audio: {echoCancellation:true, noiseSuppression:true, autoGainControl:true}});
  const mime = (window.MediaRecorder && MIMES.find(m => MediaRecorder.isTypeSupported(m))) || '';
  const mr = new MediaRecorder(stream, mime ? {mimeType: mime, audioBitsPerSecond: 32000} : undefined);
  const chunks = [];
  mr.ondataavailable = e => { if (e.data && e.data.size) chunks.push(e.data); };
  mr.start(1000);
  return {mr, stream, chunks, mime: mr.mimeType || mime || 'audio/webm', started: Date.now()};
}
function stopRec(r){
  return new Promise(res => { r.mr.onstop = () => { r.stream.getTracks().forEach(x => x.stop()); res(new Blob(r.chunks, {type: r.mime})); };
    try { r.mr.stop(); } catch(e) { res(new Blob(r.chunks, {type: r.mime})); } });
}
function bindTalk(btn, onBlob, labelEl, idleText){
  let state = 'idle', downAt = 0, toggle = false, timer = null, maxT = null, pending = null;
  const setLabel = txt => { if (labelEl) labelEl.textContent = txt; };
  async function begin(){
    if (!BOOT.voiceOk) { toast(t('voice_off'), 5000); return false; }
    state = 'starting';
    try { pending = startRec(); rec = await pending; }
    catch(e) { state = 'idle'; pending = null; toast(t('rec_err'), 6000); return false; }
    state = 'rec'; btn.classList.add('rec'); vibrate(40);
    const t0 = Date.now();
    timer = setInterval(() => { const s = Math.round((Date.now()-t0)/1000); setLabel((toggle ? t('tap_stop') : t('release')) + ' ' + Math.floor(s/60) + ':' + String(s%60).padStart(2,'0')); }, 250);
    maxT = setTimeout(finish, 180000);
    return true;
  }
  async function finish(){
    if (state !== 'rec') return;
    state = 'stopping'; clearInterval(timer); clearTimeout(maxT);
    const blob = await stopRec(rec); rec = null;
    btn.classList.remove('rec'); state = 'idle'; toggle = false; setLabel(idleText()); vibrate([30,40,30]);
    if (blob.size > 1500) onBlob(blob);
  }
  btn.addEventListener('contextmenu', e => e.preventDefault());
  btn.addEventListener('pointerdown', async e => {
    e.preventDefault();
    if (state === 'rec' && toggle) { finish(); return; }
    if (state !== 'idle') return;
    downAt = Date.now(); toggle = false;
    try { btn.setPointerCapture(e.pointerId); } catch(_) {}
    const ok = await begin();
    // The permission prompt took the finger away: keep recording until a tap.
    if (ok && btn._released) { toggle = true; }
  });
  const up = () => {
    btn._released = true; setTimeout(() => btn._released = false, 50);
    if (state === 'starting') { toggle = true; return; }
    if (state !== 'rec' || toggle) return;
    if (Date.now() - downAt < 450) { toggle = true; return; }   // a tap: hands-free until the next tap
    finish();
  };
  btn.addEventListener('pointerup', up);
  btn.addEventListener('pointercancel', up);
  btn.addEventListener('keydown', e => { if ((e.key === 'Enter' || e.key === ' ') && !e.repeat) { e.preventDefault(); if (state === 'rec') finish(); else { toggle = true; begin(); } } });
}
async function transcribeBlob(blob){
  const fd = new FormData();
  const ext = /mp4|aac/.test(blob.type) ? 'm4a' : /ogg/.test(blob.type) ? 'ogg' : 'webm';
  fd.append('audio', blob, 'speech.' + ext);
  return api('/quotes/api/transcribe', {method:'POST', body: fd});
}

// ── photos: shrunk on the phone before they use any signal ──
function shrink(file){
  return new Promise(res => {
    const img = new Image(); const url = URL.createObjectURL(file);
    img.onload = () => { const s = Math.min(1, 1600 / Math.max(img.width, img.height)); const c = document.createElement('canvas');
      c.width = Math.round(img.width*s); c.height = Math.round(img.height*s); c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
      URL.revokeObjectURL(url); c.toBlob(b => res(b || file), 'image/jpeg', 0.82); };
    img.onerror = () => { URL.revokeObjectURL(url); res(file); };
    img.src = url;
  });
}
async function uploadPhoto(blob){ const fd = new FormData(); fd.append('photo', blob, 'photo.jpg'); const r = await api('/quotes/api/photos', {method:'POST', body: fd}); return r.id; }
function renderPhotos(el, list, removable){
  el.innerHTML = '';
  list.forEach((p, i) => { const d = document.createElement('div'); d.className = 'ph';
    if (!p.url) p.url = URL.createObjectURL(p.blob);
    d.innerHTML = '<img alt="">' + (removable ? '<button class="x" type="button" aria-label="remove">×</button>' : '');
    d.querySelector('img').src = p.url;
    if (removable) d.querySelector('.x').onclick = () => { list.splice(i, 1); renderPhotos(el, list, true); };
    el.appendChild(d); });
}
async function addPhotos(input, list, el){ for (const f of Array.from(input.files || []).slice(0, 12 - list.length)) list.push({blob: await shrink(f)}); input.value = ''; renderPhotos(el, list, true); }

// ── the draft the tech is putting together ──
let draft = null;
const homePhotos = [];
function newDraft(){ draft = {ref: uid(), transcript:'', transcriptEn:'', language:'', understoodText:'', clientName:'', address:'', pick:null, photos: homePhotos.splice(0), requestId:null}; renderPhotos($('homePhotos'), homePhotos, true); return draft; }

let currentView = 'home';
function show(view){
  currentView = view;
  ['home','transcript','client','confirm','req'].forEach(v => $('v-' + v).classList.toggle('hidden', v !== view));
  $('appsLbl').textContent = view === 'home' ? t('apps') : '';
  $('appsBtn').setAttribute('href', view === 'home' ? '/dashboard' : '#');
  clearTimeout(pollTimer);
  bottom(view);
  window.scrollTo(0, 0);
  if (view === 'home') { history.replaceState(null, '', '/quotes/'); loadList(); }
}
$('appsBtn').addEventListener('click', e => { if (currentView !== 'home') { e.preventDefault(); goBack(); } });
function goBack(){ if (currentView === 'client') show('transcript'); else if (currentView === 'confirm') show('client'); else show('home'); }
window.addEventListener('popstate', () => { if (currentView !== 'home') show('home'); });
function bottom(view){
  const b = $('bottom'), inner = $('bottomInner'); inner.innerHTML = ''; b.classList.add('hidden');
  const add = (html, fn, cls) => { const x = document.createElement('button'); x.type = 'button'; x.className = 'btn ' + (cls||'primary'); x.innerHTML = html; x.onclick = fn; inner.appendChild(x); b.classList.remove('hidden'); return x; };
  if (view === 'transcript') add(esc(t('next_client')), toClient);
  if (view === 'confirm') add('🚀 ' + esc(t('send_qp')), sendDraft);
}

// HOME
function idleBig(){ return t('hold'); }
function renderHomeText(){ $('bigL1').textContent = t('big1'); $('bigL2').textContent = t('big2'); $('bigHint').textContent = idleBig(); }
bindTalk($('bigTalk'), handleNewRecording, $('bigHint'), idleBig);
$('typeBtn').onclick = () => { newDraft(); openTranscript(); setTimeout(() => $('trText').focus(), 50); };
$('homePhoto').onchange = () => addPhotos($('homePhoto'), homePhotos, $('homePhotos'));
async function handleNewRecording(blob){
  newDraft();
  if (!navigator.onLine) { await queueRecorded(blob); return; }
  openTranscript(true);
  try { const r = await transcribeBlob(blob); draft.transcript = r.text; draft.language = r.language || ''; $('trText').value = r.text; trBusy(false); understandDraft(); }
  catch(e) {
    if (e.kind === 'offline') { await queueRecorded(blob); return; }
    trBusy(false); draft.failedAudio = blob;
    $('trErr').innerHTML = esc(e.message && e.kind === 'error' ? e.message : t('stt_err')) + '<br><button class="btn" type="button" id="trRetry" style="margin-top:8px">' + esc(t('retry')) + '</button>';
    $('trErr').classList.remove('hidden');
    $('trRetry').onclick = () => { $('trErr').classList.add('hidden'); const b = draft.failedAudio; draft.failedAudio = null; appendRecording(b, true); };
  }
}
async function queueRecorded(blob){
  await queueItem({id: draft.ref, kind:'new', data:{transcript:'', ui_language: lang}, audio: blob, photos: draft.photos.map(p => p.blob)});
  toast(t('saved_offline'), 6000); show('home');
}
async function loadList(){
  const scope = $('scopeSel') ? $('scopeSel').value : 'mine';
  try { const r = await api('/quotes/api/requests' + (scope === 'all' ? '?scope=all' : '')); BOOT.perms = r.perms || BOOT.perms; localStorage.setItem('quotes:list:' + scope, JSON.stringify(r.requests)); renderList(r.requests); }
  catch(e) { const c = localStorage.getItem('quotes:list:' + scope); renderList(c ? JSON.parse(c) : []); }
}
function pill(status){ return '<span class="pill st-' + esc(status) + '">' + esc(t('s_' + status)) + '</span>'; }
function renderList(items){
  const el = $('list');
  if (!items.length) { el.innerHTML = '<p class="muted" style="margin-top:10px">' + esc(t('none_yet')) + '</p>'; renderQueued(); return; }
  const showTech = $('scopeSel') && $('scopeSel').value === 'all';
  el.innerHTML = items.map(r => '<button class="qitem" type="button" data-id="' + esc(r.id) + '"><div class="top"><div><div class="n">' + esc(r.client_name || '—') + '</div><div class="a">' + esc(r.property_address) + '</div></div>' + pill(r.status) + '</div>'
    + '<div class="b">' + (r.quote_number ? '<span>#' + esc(r.quote_number) + '</span>' : '') + (r.total != null ? '<b>' + esc(money(r.total)) + '</b>' : '') + (showTech ? '<span>' + esc(r.tech_name) + '</span>' : '') + '<span>' + esc(ago(r.updated_at)) + '</span></div>'
    + (r.delayed ? '<span class="flag late">⚠ ' + esc(t('delayed')) + '</span>' : '') + (r.follow_up_due ? ' <span class="flag due">🔔 ' + esc(t('follow_due')) + '</span>' : '') + '</button>').join('');
  el.querySelectorAll('.qitem').forEach(b => b.onclick = () => openRequest(b.dataset.id));
  renderQueued();
}
async function renderQueued(){
  let items = []; try { items = await IDB.all(); } catch(e) {}
  let box = $('queuedBox'); if (box) box.remove();
  if (!items.length) return;
  box = document.createElement('div'); box.id = 'queuedBox';
  box.innerHTML = items.map(it => '<div class="qitem" style="cursor:default"><div class="top"><div><div class="n">' + esc(it.data.client_name || (it.kind === 'new' ? '🎤 ' + new Date(it.created).toLocaleTimeString(lang==='es'?'es-US':'en-US',{hour:'numeric',minute:'2-digit'}) : '')) + '</div><div class="a">' + esc((it.data.transcript || it.data.text || '').slice(0, 90)) + '</div></div>' + pill('queued') + '</div>' + (it.error ? '<div class="flag late">' + esc(it.error) + '</div>' : '') + '</div>').join('');
  $('list').prepend(box);
}
if ($('scopeSel')) { $('scopeSel').onchange = loadList; }

// TRANSCRIPT
function trBusy(on){ $('trBusy').classList.toggle('hidden', !on); }
function openTranscript(busy){
  show('transcript'); history.pushState(null, '', '/quotes/#new');
  $('trText').value = draft.transcript || ''; $('trErr').classList.add('hidden'); trBusy(!!busy); renderEn();
  renderPhotos($('trPhotos'), draft.photos, true);
}
function renderEn(){ const el = $('trEn'); if (draft.transcriptEn && draft.language !== 'en' && draft.transcriptEn !== draft.transcript) { el.innerHTML = '<b>' + esc(t('english')) + '</b><br>' + esc(draft.transcriptEn); el.classList.remove('hidden'); } else el.classList.add('hidden'); }
async function understandDraft(){
  const text = $('trText').value.trim(); if (!text || !navigator.onLine) return;
  try { const u = await postJSON('/quotes/api/understand', {text}); draft.understoodText = text; draft.transcriptEn = u.english || ''; draft.language = u.language || draft.language;
    if (u.client_name) draft.clientName = u.client_name; if (u.address) draft.address = u.address; renderEn(); } catch(e) {}
}
async function appendRecording(blob, replace){
  if (!navigator.onLine) { toast(t('offline')); return; }
  trBusy(true);
  try { const r = await transcribeBlob(blob); const cur = $('trText').value.trim(); $('trText').value = replace || !cur ? r.text : cur + ' ' + r.text; draft.language = draft.language || r.language; trBusy(false); understandDraft(); }
  catch(e) { trBusy(false); toast(e.kind === 'error' ? e.message : t('stt_err'), 6000); }
}
bindTalk($('addTalk'), b => appendRecording(b, false), $('addTalk').querySelector('span'), () => t('add_voice'));
bindTalk($('redoTalk'), b => appendRecording(b, true), $('redoTalk').querySelector('span'), () => t('redo_voice'));
$('trText').addEventListener('input', () => { draft.transcript = $('trText').value; });
$('trText').addEventListener('blur', () => { if ($('trText').value.trim() !== draft.understoodText) understandDraft(); });
$('trPhoto').onchange = () => addPhotos($('trPhoto'), draft.photos, $('trPhotos'));
async function toClient(){
  draft.transcript = $('trText').value.trim();
  if (!draft.transcript) { toast(t('type_here')); $('trText').focus(); return; }
  if (!navigator.onLine) {   // no signal: keep it all and pick the client once it sends
    await queueItem({id: draft.ref, kind:'new', data:{transcript: draft.transcript, language: draft.language, ui_language: lang, request_id: draft.requestId}, photos: draft.photos.map(p => p.blob)});
    toast(t('saved_offline'), 6000); show('home'); return;
  }
  if (draft.transcript !== draft.understoodText) await understandDraft();
  openClient();
}

// CLIENT PICK
function openClient(){
  show('client');
  $('cSearch').value = [draft.clientName, draft.address].filter(Boolean).join(', ');
  $('cSearch').placeholder = lang === 'es' ? 'Nombre o dirección' : 'Name or address';
  $('cResults').innerHTML = ''; $('cErr').classList.add('hidden');
  if (draft.clientName || draft.address) searchClients({name: draft.clientName, address: draft.address}); else $('cSearch').focus();
}
async function searchClients(params){
  $('cBusy').classList.remove('hidden'); $('cErr').classList.add('hidden'); $('cResults').innerHTML = '';
  try {
    const r = await api('/quotes/api/clients/search?' + new URLSearchParams(params));
    $('cBusy').classList.add('hidden');
    if (!r.results.length) { $('cErr').textContent = t('no_match'); $('cErr').classList.remove('hidden'); return; }
    $('cResults').innerHTML = r.results.map((c, i) => '<button class="pick' + (i === 0 && c.score >= 0.8 ? ' best' : '') + '" type="button" data-i="' + i + '"><div class="n">' + esc(c.client_name) + '</div><div class="a">📍 ' + esc(c.address || '—') + '</div><div class="m">' + (c.has_email ? '📧 ' + esc(t('on_file_email')) + ' ' : '') + (c.has_phone ? '📱 ' + esc(t('on_file_phone')) : '') + '</div></button>').join('');
    $('cResults').querySelectorAll('.pick').forEach(b => b.onclick = () => { draft.pick = r.results[+b.dataset.i]; openConfirm(); });
  } catch(e) { $('cBusy').classList.add('hidden'); $('cErr').textContent = e.kind === 'offline' ? t('offline') : e.message; $('cErr').classList.remove('hidden'); }
}
$('cGo').onclick = () => { const q = $('cSearch').value.trim(); if (q) searchClients({q}); };
$('cSearch').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); $('cGo').click(); } });
$('cLater').onclick = async () => {
  const item = {id: draft.ref, kind:'new', data:{transcript: draft.transcript, transcript_en: draft.transcriptEn, language: draft.language, ui_language: lang}, photos: draft.photos.map(p => p.blob)};
  if (draft.requestId) { show('home'); return; }
  try { await processItem(item); toast(t('done_saved')); show('home'); } catch(e) { if (e.kind === 'offline') { await queueItem(item); toast(t('saved_offline'), 6000); show('home'); } else toast(e.message, 6000); }
};

// CONFIRM + SEND
function openConfirm(){
  show('confirm');
  $('cfClient').textContent = draft.pick.client_name; $('cfAddr').textContent = draft.pick.address || '';
  $('cfText').textContent = draft.transcript;
  const en = $('cfEn'); if (draft.transcriptEn && draft.language !== 'en' && draft.transcriptEn !== draft.transcript) { en.innerHTML = '<b>' + esc(t('english')) + '</b><br>' + esc(draft.transcriptEn); en.classList.remove('hidden'); } else en.classList.add('hidden');
  renderPhotos($('cfPhotos'), draft.photos, false);
}
$('cfChange').onclick = () => openClient();
$('cfEdit').onclick = () => openTranscript();
let sendingDraft = false;
async function sendDraft(){
  if (sendingDraft) return; sendingDraft = true;
  const d = {transcript: draft.transcript, transcript_en: draft.transcript === draft.understoodText ? draft.transcriptEn : '', language: draft.language, ui_language: lang,
             client_id: draft.pick.client_id, client_name: draft.pick.client_name, property_id: draft.pick.property_id, property_address: draft.pick.address, request_id: draft.requestId};
  const item = {id: draft.ref, kind:'new', data: d, photos: draft.photos.map(p => p.blob)};
  try { const r = await processItem(item); sendingDraft = false; vibrate(60); openRequest(r.id || draft.requestId); }
  catch(e) {
    sendingDraft = false;
    if (e.kind === 'offline') { await queueItem(item); toast(t('saved_offline'), 6000); show('home'); }
    else if (e.kind !== 'signed_out') toast(e.message, 6000);
    else await queueItem(item);
  }
}

// ONE REQUEST
let cur = null, pollTimer = null, trCache = {};
async function openRequest(id, refresh){
  if (currentView !== 'req') { show('req'); history.pushState(null, '', '/quotes/#q=' + id); }
  clearTimeout(pollTimer);
  try { const r = await api('/quotes/api/requests/' + encodeURIComponent(id) + (refresh ? '?refresh=1' : '')); cur = r.request; BOOT.perms = r.perms || BOOT.perms; localStorage.setItem('quotes:req:' + id, JSON.stringify(cur)); }
  catch(e) { const c = localStorage.getItem('quotes:req:' + id); if (c) cur = JSON.parse(c); else { $('reqBody').innerHTML = '<p class="note">' + esc(e.kind === 'offline' ? t('offline') : e.message) + '</p>'; } }
  if (!cur || cur.id !== id) { pollTimer = setTimeout(() => openRequest(id), 8000); return; }
  renderRequest();
  const waitingSnap = !cur.snapshot && cur.quote_number && !ACTIVE.includes(cur.status);
  if (ACTIVE.includes(cur.status) || waitingSnap) pollTimer = setTimeout(() => { if (currentView === 'req' && cur && cur.id === id) openRequest(id); }, waitingSnap ? 6000 : 4000);
  if (cur.snapshot && lang === 'es') loadTranslation(cur);
}
function elapsed(iso){ if (!iso) return ''; const s = Math.max(0, Math.round((Date.now() - new Date(iso).getTime())/1000)); return Math.floor(s/60) + ':' + String(s%60).padStart(2,'0'); }
function renderRequest(){
  const r = cur, perms = BOOT.perms, el = $('reqBody');
  let h = '<div style="display:flex;justify-content:space-between;gap:10px;align-items:flex-start"><div><div style="font-size:24px;font-weight:700;line-height:1.15">' + esc(r.client_name || '—') + '</div><div>' + esc(r.property_address) + '</div>' + (r.quote_number ? '<div class="muted small">' + esc(t('quote_no')) + esc(r.quote_number) + '</div>' : '') + '</div>' + pill(r.status) + '</div>';
  if (r.status_note) h += '<div class="note">' + esc(r.status_note) + '</div>';
  if (r.status === 'needs_client') {
    h += '<div class="card"><div style="white-space:pre-wrap">' + esc(r.transcript) + '</div></div><button class="btn primary" type="button" id="rqPick">👤 ' + esc(t('s_needs_client')) + '</button>';
  } else if (ACTIVE.includes(r.status)) {
    const msg = r.status === 'acting' ? t('act_' + r.pending_action) : t('st_' + r.status);
    h += '<div class="card"><div class="steps"><div class="step ' + (r.status === 'sending' ? 'now' : 'done') + '"><span class="dot">' + (r.status === 'sending' ? '…' : '✓') + '</span>' + esc(r.status === 'sending' ? t('st_sending') : t('st_sent')) + '</div>'
      + (r.status !== 'sending' ? '<div class="step now"><span class="dot">•</span>' + esc(msg) + '</div>' : '') + '<div class="step todo"><span class="dot"></span>' + esc(t('st_ready')) + '</div></div>'
      + '<div style="font-size:30px;font-weight:700;margin-top:8px" id="elapsed">' + elapsed(r.stage_started_at) + '</div><p class="muted small">' + esc(t('usually')) + '</p>'
      + (!BOOT.qpOk ? '<div class="note">' + esc(t('qp_off')) + '</div>' : '') + (r.delayed ? '<div class="delayed">⚠ ' + esc(t('delayed')) + '</div>' : '') + '</div>';
  } else {
    if (r.status === 'needs_info') h += '<div class="note" style="font-size:19px"><b>' + esc(t('question')) + '</b><br>' + esc(r.qp_notes) + '</div>';
    else if (r.qp_notes && r.status !== 'failed') h += '<p class="small muted"><b>' + esc(t('notes_qp')) + '</b> ' + esc(r.qp_notes) + '</p>';
    if (r.status === 'failed' && !r.quote_number) h += '<div class="card"><div style="white-space:pre-wrap">' + esc(r.transcript) + '</div></div><button class="btn primary" type="button" id="rqRetry">🔁 ' + esc(t('try_again')) + '</button>';
    if (r.status === 'approved') h += '<div class="card" style="border-color:var(--ok)"><b>✅ ' + esc(t('s_approved')) + '</b>' + (r.job_number ? '<div>' + esc(t('job')) + ' #' + esc(r.job_number) + '</div>' : '') + '<div>' + esc(r.visit_date ? t('visit_on', {d: r.visit_date}) : t('office_sched')) + '</div></div>';
    if (r.status === 'waiting' && r.follow_up_on) h += '<div class="card">🔔 ' + esc(t('follow_up', {d: r.follow_up_on})) + '</div>';
    if (r.snapshot) h += quoteHTML(r.snapshot, lang, trCache[r.id + r.snapshot.fetched_at], false);
    else if (r.quote_number || r.status !== 'failed') h += '<div class="card"><span class="spin"></span> <b>' + esc(t('loading_quote')) + '</b><button class="btn" id="rqRefresh" type="button" style="margin-top:10px;min-height:50px">' + esc(t('refresh')) + '</button></div>';
    if (r.snapshot && r.snapshot.needs_pricing && r.status !== 'approved') h += '<div class="note">' + esc(t('np_block', {n: r.snapshot.needs_pricing})) + '</div>';
    if (r.status !== 'approved' && (r.quote_number || r.snapshot)) h += changeBoxHTML(r.status === 'needs_info');
    if (r.snapshot || r.quote_number) h += actionsHTML(r, perms);
    if (perms.staff && r.jobber_quote_url) h += '<p style="margin-top:12px"><a class="link" target="_blank" rel="noopener" href="' + esc(r.jobber_quote_url) + '">' + esc(t('open_jobber')) + ' ↗</a></p>';
  }
  if (r.changes && r.changes.length) h += '<h3>' + esc(t('changes')) + '</h3>' + r.changes.map(c => '<div class="hist">' + esc(c.text) + ' <span class="muted">· ' + esc(ago(c.created_at)) + (c.completed_at ? ' ✓' : '') + '</span></div>').join('');
  if (r.status !== 'needs_client') h += '<details style="margin-top:16px"><summary class="small" style="font-weight:600">' + esc(t('request')) + '</summary><div class="small" style="white-space:pre-wrap;margin-top:6px">' + esc(r.transcript) + '</div>' + (r.transcript_en && r.transcript_en !== r.transcript ? '<div class="en">' + esc(r.transcript_en) + '</div>' : '') + '<div class="photos">' + (r.photo_ids||[]).map(p => '<div class="ph"><img alt="" src="/quotes/api/photos/' + esc(p) + '"></div>').join('') + '</div></details>';
  h += '<details style="margin-top:8px" id="auditBox"><summary class="small" style="font-weight:600">' + esc(t('history')) + '</summary><div id="auditList" class="small"></div></details>';
  el.innerHTML = h;
  wireRequest();
}
function lineText(l, i, tr){ const x = tr && tr.lines && tr.lines[i]; return {name: (x && x.name) || l.name, desc: (x && x.description) || l.description, translated: !!(x && x.name && x.name !== l.name)}; }
function quoteHTML(s, L, tr, forClient){
  const title = (tr && L === 'es' && tr.title) || s.title;
  let h = '<div class="' + (forClient ? '' : 'card') + '">' + (!forClient && title ? '<div class="qtitle">' + esc(title) + '</div>' : '');
  if (!forClient && s.source === 'quote_processor') h += '<div class="flag due" style="margin-top:6px">' + esc(tl(L,'from_qp')) + '</div>';
  h += '<div class="lines">' + s.lines.map((l, i) => { const x = L === 'es' ? lineText(l, i, tr) : {name: l.name, desc: l.description};
    const np = l.flag === 'needs_pricing';
    return '<div class="line ' + (l.flag || '') + '"><div><div class="nm">' + esc(x.name) + '</div>' + (!forClient && x.translated ? '<div class="orig">' + esc(l.name) + '</div>' : '') + (x.desc ? '<div class="ds">' + esc(x.desc) + '</div>' : '')
      + '<div class="q">' + (l.qty != null ? esc(qty(l.qty)) + ' × ' : '') + (np ? '' : esc(money(l.unit_price, L))) + '</div>'
      + (l.flag ? '<span class="tag ' + l.flag + '">' + esc(tl(L, forClient && np ? 'price_tbc' : l.flag)) + '</span> ' : '') + (l.optional ? '<span class="tag optional">' + esc(tl(L,'optional')) + '</span>' : '') + '</div>'
      + '<div class="tot">' + (np ? (forClient ? '' : '—') : esc(money(l.total, L))) + '</div></div>'; }).join('') + '</div>';
  h += '<div class="totals">' + (s.subtotal != null && s.subtotal !== s.total ? '<div class="r"><span>' + esc(tl(L,'subtotal')) + '</span><b>' + esc(money(s.subtotal, L)) + '</b></div>' : '') + (s.tax ? '<div class="r"><span>' + esc(tl(L,'tax')) + '</span><b>' + esc(money(s.tax, L)) + '</b></div>' : '')
    + (s.total != null ? '<div class="r grand"><span>' + esc(tl(L,'total')) + '</span><span>' + esc(money(s.total, L)) + '</span></div>' : '') + '</div>';
  if (!forClient && (s.estimates || s.needs_pricing)) h += '<div class="legend">' + (s.estimates ? '<span class="tag estimate">' + esc(tl(L,'legend_est')) + '</span>' : '') + (s.needs_pricing ? '<span class="tag needs_pricing">' + esc(tl(L,'legend_np')) + '</span>' : '') + '</div>';
  return h + '</div>';
}
async function loadTranslation(r, L){
  L = L || 'es'; const key = r.id + r.snapshot.fetched_at + (L === 'es' ? '' : L);
  if (trCache[key] || !navigator.onLine) return trCache[key];
  try { const x = await api('/quotes/api/requests/' + r.id + '/translate?lang=' + L); trCache[key] = x; if (currentView === 'req' && cur && cur.id === r.id && L === lang) renderRequest(); if (!$('clientView').classList.contains('hidden')) renderClientView(); return x; } catch(e) { return null; }
}
function changeBoxHTML(answer){
  return '<div class="card" id="chBox"><h3 style="margin-top:0">✏️ ' + esc(answer ? t('answer_voice') : t('ask_change')) + '</h3>'
    + '<button class="btn primary talk" type="button" id="chTalk"><svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v4"/></svg> <span>' + esc(t('change_hint')) + '</span></button>'
    + '<input class="big" id="chText" style="margin-top:10px" placeholder="' + esc(t('or_type')) + '">'
    + '<div id="chBusy" class="hidden" style="margin-top:8px"><span class="spin"></span> ' + esc(t('writing')) + '</div>'
    + '<div class="row hidden" id="chBtns" style="margin-top:10px"><button class="btn" type="button" id="chCancel">' + esc(t('cancel')) + '</button><button class="btn ok" type="button" id="chSend">' + esc(t('send_change')) + '</button></div></div>';
}
function actionsHTML(r, p){
  const np = r.snapshot && r.snapshot.needs_pricing;
  const b = (id, icon, label, cls, locked, extraLock) => '<button class="btn ' + cls + (locked ? ' locked' : '') + '" type="button" id="' + id + '"' + (locked ? ' aria-disabled="true"' : '') + '>' + icon + ' ' + esc(label) + '</button>' + (locked && extraLock ? '<div class="lock">' + esc(extraLock) + '</div>' : '');
  let h = '<div class="stack" style="margin-top:14px">';
  if (['ready','needs_info','draft_saved','failed'].includes(r.status)) h += b('acSend', '📤', t('send_client'), 'primary', !p.can_send || np, !p.can_send ? t('locked') : '');
  h += b('acShow', '📱', t('show_client'), '', false);
  if (r.status !== 'approved') h += b('acApprove', '✅', t('client_approved'), 'ok', !p.can_approve || np, !p.can_approve ? t('locked') : '');
  if (r.status !== 'approved' && r.status !== 'waiting') h += b('acWait', '⏳', t('waiting_client'), 'warn', false);
  if (!['approved','draft_saved'].includes(r.status)) h += b('acDraft', '💾', t('save_draft'), '', false);
  return h + '</div>';
}
function wireRequest(){
  const r = cur;
  const on = (id, fn) => { const x = $(id); if (x) x.onclick = fn; };
  if (ACTIVE.includes(r.status)) { const tick = () => { const e = $('elapsed'); if (e && cur === r) { e.textContent = elapsed(r.stage_started_at); setTimeout(tick, 1000); } }; tick(); }
  on('rqPick', () => { draft = {ref: uid(), transcript: r.transcript, transcriptEn: r.transcript_en, understoodText: '', language: r.language, clientName: '', address: '', pick: null, photos: [], requestId: r.id}; openTranscript(); });
  on('rqRetry', async () => { try { await postJSON('/quotes/api/requests/' + r.id + '/submit', {}); openRequest(r.id); } catch(e) { toast(e.message, 5000); } });
  on('rqRefresh', () => openRequest(r.id, true));
  on('acShow', () => openClientView());
  on('acSend', () => { if (!BOOT.perms.can_send) return toast(t('locked'), 4000); if (r.snapshot && r.snapshot.needs_pricing) return toast(t('np_block', {n: r.snapshot.needs_pricing}), 6000); sendModal(); });
  on('acApprove', () => { if (!BOOT.perms.can_approve) return toast(t('locked'), 4000); if (r.snapshot && r.snapshot.needs_pricing) return toast(t('np_block', {n: r.snapshot.needs_pricing}), 6000); approveModal(); });
  on('acWait', () => waitModal());
  on('acDraft', () => doAction({action: 'save_draft'}, t('done_saved')));
  const box = $('auditBox'); if (box) box.addEventListener('toggle', async () => { if (!box.open) return; try { const a = await api('/quotes/api/requests/' + r.id + '/audit'); $('auditList').innerHTML = a.audit.map(x => '<div class="hist">' + esc(new Date(x.at).toLocaleString(lang==='es'?'es-US':'en-US',{month:'short',day:'numeric',hour:'numeric',minute:'2-digit'})) + ' · <b>' + esc(x.actor) + '</b> · ' + esc(x.action) + (x.detail ? ' — ' + esc(x.detail) : '') + '</div>').join(''); } catch(e) {} });
  if ($('chTalk')) {
    const showBtns = () => $('chBtns').classList.toggle('hidden', !$('chText').value.trim());
    bindTalk($('chTalk'), async blob => {
      if (!navigator.onLine) { await queueItem({id: uid(), kind:'change', data:{request_id: r.id, text: $('chText').value.trim(), client_name: r.client_name}, audio: blob}); toast(t('saved_offline'), 6000); return; }
      $('chBusy').classList.remove('hidden');
      try { const x = await transcribeBlob(blob); const c = $('chText').value.trim(); $('chText').value = c ? c + ' ' + x.text : x.text; } catch(e) { toast(e.kind === 'error' ? e.message : t('stt_err'), 6000); }
      $('chBusy').classList.add('hidden'); showBtns();
    }, $('chTalk').querySelector('span'), () => t('change_hint'));
    $('chText').addEventListener('input', showBtns);
    on('chCancel', () => { $('chText').value = ''; showBtns(); });
    on('chSend', async () => {
      const text = $('chText').value.trim(); if (!text) return;
      const item = {id: uid(), kind: 'change', data: {request_id: r.id, text, client_name: r.client_name}};
      try { await processItem(item); toast(t('changed_sent')); openRequest(r.id); }
      catch(e) { if (e.kind === 'offline') { await queueItem(item); toast(t('saved_offline'), 6000); } else toast(e.message, 6000); }
    });
  }
}
async function doAction(body, okMsg){
  closeModal();
  const item = {id: uid(), kind: 'action', data: {request_id: cur.id, body, client_name: cur.client_name}};
  try { await processItem(item); if (okMsg) toast(okMsg); openRequest(cur.id); }
  catch(e) { if (e.kind === 'offline') { await queueItem(item); toast(t('saved_offline'), 6000); } else if (e.kind !== 'signed_out') toast(e.body && e.body.message ? e.body.message : e.message, 6000); }
}

// MODALS
function openModal(html){ $('sheet').innerHTML = html; $('modal').classList.remove('hidden'); }
function closeModal(){ $('modal').classList.add('hidden'); $('sheet').innerHTML = ''; }
$('modal').addEventListener('click', e => { if (e.target.id === 'modal') closeModal(); });
function sendModal(){
  const s = cur.snapshot || {};
  openModal('<h2>' + esc(t('confirm_send', {n: cur.quote_number || '', c: cur.client_name})) + '</h2>'
    + '<label class="opt"><input type="checkbox" id="chEmail" checked> 📧 ' + esc(t('by_email')) + '</label>'
    + '<label class="opt"><input type="checkbox" id="chSms" checked> 📱 ' + esc(t('by_sms')) + '</label>'
    + (s.total != null ? '<div style="font-size:26px;font-weight:700;margin:10px 0">' + esc(t('total')) + ': ' + esc(money(s.total)) + '</div>' : '')
    + '<div class="stack"><button class="btn primary" type="button" id="mSend">📤 ' + esc(t('send_now')) + '</button><button class="btn" type="button" id="mCancel">' + esc(t('cancel')) + '</button></div>');
  $('mCancel').onclick = closeModal;
  $('mSend').onclick = () => { const ch = []; if ($('chEmail').checked) ch.push('email'); if ($('chSms').checked) ch.push('sms'); if (!ch.length) return; doAction({action: 'send_to_client', channels: ch}, ''); };
}
function approveModal(){
  openModal('<h2>' + esc(t('sched_title')) + '</h2><input class="big" type="date" id="mDate" min="' + today() + '" value="' + today(1) + '">'
    + '<button class="btn ok" type="button" id="mSched" style="margin-top:10px">📅 ' + esc(t('sched_date')) + '</button>'
    + '<button class="btn" type="button" id="mOffice" style="margin-top:10px">🏢 ' + esc(t('sched_office')) + '</button>'
    + '<input class="big" id="mNote" style="margin-top:10px" placeholder="' + esc(t('sched_note')) + '">'
    + '<button class="btn" type="button" id="mCancel" style="margin-top:10px">' + esc(t('cancel')) + '</button>');
  $('mCancel').onclick = closeModal;
  $('mSched').onclick = () => { const d = $('mDate').value; if (!d) return toast(t('pick_date')); doAction({action: 'approve', schedule: {mode: 'date', date: d, note: $('mNote').value}}, ''); };
  $('mOffice').onclick = () => doAction({action: 'approve', schedule: {mode: 'office', note: $('mNote').value}}, '');
}
function waitModal(){
  openModal('<h2>' + esc(t('wait_title')) + '</h2><p style="font-weight:600">' + esc(t('remind')) + '</p>'
    + [['none', t('r_none'), ''], ['2', t('r_2'), today(2)], ['7', t('r_7'), today(7)], ['pick', t('r_pick'), '']].map((o, i) => '<label class="opt"><input type="radio" name="rem" value="' + o[0] + '" data-d="' + o[2] + '"' + (i === 1 ? ' checked' : '') + '> ' + esc(o[1]) + '</label>').join('')
    + '<input class="big hidden" type="date" id="mDate" min="' + today() + '">'
    + '<div class="stack" style="margin-top:10px"><button class="btn warn" type="button" id="mSave">⏳ ' + esc(t('save')) + '</button><button class="btn" type="button" id="mCancel">' + esc(t('cancel')) + '</button></div>');
  document.querySelectorAll('input[name=rem]').forEach(x => x.onchange = () => $('mDate').classList.toggle('hidden', x.value !== 'pick' || !x.checked));
  $('mCancel').onclick = closeModal;
  $('mSave').onclick = () => { const o = document.querySelector('input[name=rem]:checked'); const d = o.value === 'pick' ? $('mDate').value : o.dataset.d; if (o.value === 'pick' && !d) return toast(t('pick_date')); doAction({action: 'waiting', follow_up_on: d || ''}, t('done_waiting')); };
}

// CLIENT VIEW (hand the phone to the client)
let cvLang = null;
async function openClientView(){ cvLang = cvLang || lang; $('clientView').classList.remove('hidden'); document.body.style.overflow = 'hidden'; renderClientView(); if (cvLang === 'es') loadTranslation(cur, 'es'); try { await document.documentElement.requestFullscreen?.(); } catch(e) {} }
function closeClientView(){ $('clientView').classList.add('hidden'); document.body.style.overflow = ''; try { document.fullscreenElement && document.exitFullscreen(); } catch(e) {} }
function renderClientView(){
  const r = cur, s = r.snapshot; if (!s) return;
  const L = cvLang, tr = trCache[r.id + s.fetched_at];
  const date = new Date().toLocaleDateString(L === 'es' ? 'es-US' : 'en-US', {year:'numeric', month:'long', day:'numeric'});
  const title = (L === 'es' && tr && tr.title) || s.title;
  $('clientView').innerHTML = '<div class="cv"><div class="cvhead"><div class="cvco">Stahlman-England<small>Irrigation, Inc.</small></div><div class="cvtools"><button class="navbtn ' + (L === 'es' ? '' : 'es') + '" type="button" id="cvLang">' + (L === 'es' ? 'English' : 'Español') + '</button><button class="navbtn" type="button" id="cvClose" aria-label="' + esc(tl(L,'close')) + '">✕</button></div></div>'
    + '<div class="cvtitle">' + esc(tl(L,'quote')) + (s.number ? ' #' + esc(s.number) : '') + '</div><div class="cvmeta muted">' + esc(date) + '</div>'
    + (title ? '<div style="font-size:22px;font-weight:600;margin-top:8px">' + esc(title) + '</div>' : '')
    + '<div class="cvmeta" style="margin-top:10px"><span class="muted">' + esc(tl(L,'prepared_for')) + ':</span> <b>' + esc(s.client_name || r.client_name) + '</b></div>'
    + '<div class="cvmeta"><span class="muted">' + esc(tl(L,'property')) + ':</span> ' + esc(s.address || r.property_address) + '</div>'
    + (L === 'es' && !tr && navigator.onLine ? '<p class="muted small" style="margin-top:8px">' + esc(tl(L,'translating')) + '</p>' : '')
    + quoteHTML(s, L, L === 'es' ? tr : null, true)
    + '<p class="muted" style="margin-top:18px;font-size:17px">' + esc(tl(L,'cv_footer')) + '</p></div>';
  $('cvClose').onclick = closeClientView;
  $('cvLang').onclick = () => { cvLang = cvLang === 'es' ? 'en' : 'es'; renderClientView(); if (cvLang === 'es') loadTranslation(cur, 'es'); };
}

// LANGUAGE
function applyLang(){
  document.documentElement.lang = lang;
  document.querySelectorAll('[data-t]').forEach(el => el.textContent = t(el.dataset.t));
  $('navTitle').textContent = t('title'); $('langBtn').textContent = lang === 'es' ? 'EN' : 'ES'; $('langBtn').classList.toggle('es', lang === 'es');
  $('trText').placeholder = t('type_here');
  if ($('scopeSel')) { $('scopeSel').options[0].text = t('mine'); $('scopeSel').options[1].text = t('everyone'); }
  renderHomeText(); bottom(currentView); updateBanner();
  if (currentView === 'home') loadList(); if (currentView === 'req' && cur) { renderRequest(); if (lang === 'es' && cur.snapshot) loadTranslation(cur); }
}
$('langBtn').onclick = () => { lang = lang === 'es' ? 'en' : 'es'; cvLang = null; applyLang(); fetch('/set_user_language', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({lang})}).catch(()=>{}); };

// START
window.addEventListener('online', () => { updateBanner(); flushQueue(); });
window.addEventListener('offline', updateBanner);
document.addEventListener('visibilitychange', () => { if (!document.hidden) { flushQueue(); if (currentView === 'req' && cur) openRequest(cur.id); else if (currentView === 'home') loadList(); } });
setInterval(flushQueue, 30000);
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/quotes/sw.js', {scope: '/quotes/'}).catch(()=>{});
applyLang();
const m = location.hash.match(/^#q=(.+)$/);
if (m) openRequest(decodeURIComponent(m[1])); else show('home');
flushQueue();
</script>
{% endraw %}
</body>
</html>
'''

ADMIN_TEMPLATE = r'''<!DOCTYPE html>
<html lang="en">
<head>
<title>Quotes settings — The Office App</title>
''' + _HEAD + r'''
<style>
.wrap{max-width:1100px;padding-bottom:60px}
table{width:100%;border-collapse:collapse;font-size:16px}
th,td{border-bottom:1px solid #CBD5E1;padding:10px 8px;text-align:left;vertical-align:middle}
th{font-size:13px;text-transform:uppercase;letter-spacing:.5px;color:var(--muted)}
.sw{width:28px;height:28px}
.chip{display:inline-block;padding:4px 10px;border-radius:999px;border:1.5px solid #667085;font-weight:600;font-size:14px;margin:3px}
.chip.on{background:var(--ok-bg);color:var(--ok);border-color:var(--ok)}
.chip.off{background:var(--bad-bg);color:var(--bad);border-color:var(--bad)}
.sbtn{min-height:40px;padding:6px 14px;border:1.5px solid #667085;border-radius:10px;background:#fff;font-weight:600;cursor:pointer}
.sbtn.p{background:var(--brand-dk);color:#fff;border-color:var(--brand-dk)}
input.s{border:1.5px solid #667085;border-radius:8px;padding:8px;font-size:16px;width:100%}
code{background:var(--soft);padding:2px 6px;border-radius:4px;font-size:14px;word-break:break-all}
</style>
</head>
<body>
<nav class="topnav">
  <div class="nav-left"><a class="navback" href="/quotes/"><svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M19 12H5M11 18l-6-6 6-6"/></svg>Quotes</a><img src="/ui/logo.png" alt="Stahlman-England" width="50" height="27"><div class="nav-app">Quotes settings</div></div>
  <div class="nav-right"><a class="navbtn" href="/dashboard">Apps</a></div>
</nav>
<main class="wrap">
  <h2>Quotes settings</h2>
  <p class="muted">Technicians request quotes by voice; Quote Processor drafts them in Jobber. New technicians can only save drafts until you turn on <b>Send to client</b> and <b>Client approved</b> for them here.</p>

  <div class="card"><h3 style="margin-top:0">Connections</h3><div id="integ"></div>
    <p class="small" style="margin-top:8px">Callback URL to give Quote Processor: <code id="cbUrl"></code></p>
    <button class="sbtn" id="pingBtn" type="button" style="margin-top:8px">Send a test ping to Quote Processor</button> <span id="pingOut" class="small"></span>
  </div>

  <div class="card"><h3 style="margin-top:0">Office notifications</h3>
    <p class="small muted">Delays (no answer from Quote Processor in time), drafts saved for review, approvals to schedule and follow-up reminders go to this address.</p>
    <div class="row" style="margin-top:8px"><input class="s" id="offEmail" type="email" placeholder="office@stahlman-england.com"><button class="sbtn p" id="offSave" type="button" style="flex:0 0 auto">Save</button></div>
  </div>

  <div class="card"><h3 style="margin-top:0">Technicians</h3>
    <div style="overflow-x:auto"><table><thead><tr><th>Technician</th><th>Send to client</th><th>Client approved</th><th>Phone (sent to Quote Processor)</th><th></th></tr></thead><tbody id="techs"></tbody></table></div>
  </div>

  <div class="card"><h3 style="margin-top:0">Scheduling queue</h3><div id="queue"></div></div>

  <div class="card"><h3 style="margin-top:0">Quote requests</h3>
    <div style="overflow-x:auto"><table><thead><tr><th>Updated</th><th>Tech</th><th>Client</th><th>Status</th><th>Quote</th><th>Total</th><th></th></tr></thead><tbody id="reqs"></tbody></table></div>
  </div>

  <div class="card"><h3 style="margin-top:0">Webhook deliveries not yet accepted</h3><div id="outbox"></div></div>
</main>
<div class="modal hidden" id="modal"><div class="sheet" id="sheet"></div></div>
<div class="toast hidden" id="toast"></div>
{% raw %}
<script>
function esc(s){ return String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
function $(id){ return document.getElementById(id); }
function toast(m){ const el = $('toast'); el.textContent = m; el.classList.remove('hidden'); setTimeout(() => el.classList.add('hidden'), 3500); }
function money(v){ return v == null ? '' : new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'}).format(v); }
function when(iso){ return iso ? new Date(iso).toLocaleString('en-US',{month:'short',day:'numeric',hour:'numeric',minute:'2-digit'}) : ''; }
async function api(path, data){ const r = await fetch(path, data ? {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(data)} : {}); const b = await r.json().catch(() => ({ok:false, error:'HTTP ' + r.status})); if (!r.ok || b.ok === false) throw new Error(b.error || ('HTTP ' + r.status)); return b; }
const LABEL = {needs_client:'Pick the client', sending:'Sending', drafting:'Drafting', revising:'Updating', acting:'Working', ready:'Ready for review', needs_info:'Question for tech', sent:'Sent', waiting:'Waiting on client', approved:'Approved', draft_saved:'Draft for office', failed:'Problem'};
async function load(){
  const s = await api('/quotes/api/admin/state');
  const i = s.integration, chip = (ok, label) => '<span class="chip ' + (ok ? 'on' : 'off') + '">' + (ok ? '✓ ' : '✗ ') + esc(label) + '</span>';
  $('integ').innerHTML = chip(i.webhook_url, 'QUOTE_PROCESSOR_WEBHOOK_URL') + chip(i.webhook_secret, 'QUOTE_PROCESSOR_WEBHOOK_SECRET') + (i.webhook_key ? chip(true, 'QUOTE_PROCESSOR_WEBHOOK_KEY') : '') + chip(i.callback_url_set, 'CALLBACK_URL') + chip(i.jobber, 'Jobber connected') + chip(i.voice, 'Voice' + (i.voice_model ? ' (' + i.voice_model + ')' : '')) + chip(i.translation, 'Translation (Claude)')
    + '<div class="small muted" style="margin-top:6px">Send/approve go through: ' + esc(i.actions_via) + ' · delay alert after ' + i.delay_minutes + ' min</div>';
  $('cbUrl').textContent = i.callback_url || '(set CALLBACK_URL)';
  $('offEmail').value = s.settings.office_email || '';
  $('techs').innerHTML = s.techs.length ? s.techs.map(t => '<tr data-u="' + esc(t.username) + '"><td><b>' + esc(t.full_name) + '</b><div class="small muted">' + esc(t.username) + (t.tech_type ? ' · ' + esc(t.tech_type) : '') + '</div></td>'
    + '<td><input type="checkbox" class="sw" data-k="can_send"' + (t.can_send ? ' checked' : '') + '></td><td><input type="checkbox" class="sw" data-k="can_approve"' + (t.can_approve ? ' checked' : '') + '></td>'
    + '<td><input class="s" data-k="phone" value="' + esc(t.phone) + '" placeholder="239-..."></td><td class="small muted">' + (t.updated_by ? esc(t.updated_by) + '<br>' + esc(when(t.updated_at)) : 'Drafts only') + '</td></tr>').join('') : '<tr><td colspan="5" class="muted">No technician accounts.</td></tr>';
  document.querySelectorAll('#techs tr[data-u]').forEach(tr => {
    const save = async () => { const d = {username: tr.dataset.u}; tr.querySelectorAll('[data-k]').forEach(x => d[x.dataset.k] = x.type === 'checkbox' ? x.checked : x.value); try { await api('/quotes/api/admin/tech', d); toast('Saved for ' + tr.dataset.u); } catch(e) { toast(e.message); load(); } };
    tr.querySelectorAll('input[type=checkbox]').forEach(x => x.onchange = save);
    tr.querySelector('input[data-k=phone]').onchange = save;
  });
  $('queue').innerHTML = s.queue.length ? '<table><thead><tr><th>Client</th><th>Job</th><th>Preferred</th><th>Note</th><th>By</th><th></th></tr></thead><tbody>' + s.queue.map(q => '<tr><td><b>' + esc(q.client_name) + '</b><div class="small">' + esc(q.property_address) + '</div></td><td>' + esc(q.job_number ? '#' + q.job_number : '') + '</td><td>' + esc(q.preferred_date || 'Any') + '</td><td>' + esc(q.note) + '</td><td>' + esc(q.requested_by) + '<div class="small muted">' + esc(when(q.created_at)) + '</div></td><td><button class="sbtn" data-q="' + q.id + '">Scheduled ✓</button></td></tr>').join('') + '</tbody></table>' : '<p class="muted">Nothing waiting to be scheduled.</p>';
  document.querySelectorAll('[data-q]').forEach(b => b.onclick = async () => { await api('/quotes/api/admin/queue/' + b.dataset.q + '/done', {}); load(); });
  $('reqs').innerHTML = s.requests.map(r => '<tr><td class="small">' + esc(when(r.updated_at)) + '</td><td>' + esc(r.tech_name) + '</td><td><b>' + esc(r.client_name || '—') + '</b><div class="small">' + esc(r.property_address) + '</div></td><td><span class="pill st-' + esc(r.status) + '">' + esc(LABEL[r.status] || r.status) + '</span>' + (r.delayed ? ' <span class="flag late">Delayed</span>' : '') + (r.needs_pricing ? ' <span class="flag late">Needs pricing</span>' : '') + '</td><td>' + esc(r.quote_number ? '#' + r.quote_number : '') + '</td><td>' + esc(money(r.total)) + '</td><td><button class="sbtn" data-a="' + esc(r.id) + '">Audit</button></td></tr>').join('') || '<tr><td colspan="7" class="muted">No requests yet.</td></tr>';
  document.querySelectorAll('[data-a]').forEach(b => b.onclick = async () => { const a = await api('/quotes/api/requests/' + b.dataset.a + '/audit'); $('sheet').innerHTML = '<h2>Audit log</h2>' + a.audit.map(x => '<div class="hist">' + esc(when(x.at)) + ' · <b>' + esc(x.actor) + '</b> · ' + esc(x.action) + (x.detail ? ' — ' + esc(x.detail) : '') + ' <span class="muted">(' + esc(x.source) + ')</span></div>').join('') + '<button class="btn" type="button" style="margin-top:12px" onclick="document.getElementById(\'modal\').classList.add(\'hidden\')">Close</button>'; $('modal').classList.remove('hidden'); });
  $('outbox').innerHTML = s.outbox.length ? '<table><thead><tr><th>Created</th><th>Kind</th><th>Tries</th><th>Last error</th><th></th></tr></thead><tbody>' + s.outbox.map(o => '<tr><td class="small">' + esc(when(o.created_at)) + '</td><td>' + esc(o.kind) + '<div class="small muted">' + esc(o.request_id) + '</div></td><td>' + o.attempts + (o.gave_up_at ? ' <span class="flag late">gave up</span>' : '') + '</td><td class="small">' + esc(o.last_error) + '</td><td><button class="sbtn" data-o="' + o.id + '">Retry now</button></td></tr>').join('') + '</tbody></table>' : '<p class="muted">All delivered.</p>';
  document.querySelectorAll('[data-o]').forEach(b => b.onclick = async () => { await api('/quotes/api/admin/outbox/' + b.dataset.o + '/retry', {}); toast('Retrying'); setTimeout(load, 1500); });
}
$('offSave').onclick = async () => { try { await api('/quotes/api/admin/settings', {office_email: $('offEmail').value.trim()}); toast('Saved'); } catch(e) { toast(e.message); } };
$('pingBtn').onclick = async () => { $('pingOut').textContent = '…'; try { const r = await api('/quotes/api/admin/ping', {}); $('pingOut').textContent = 'Quote Processor answered HTTP ' + r.status; } catch(e) { $('pingOut').textContent = e.message; } };
$('modal').addEventListener('click', e => { if (e.target.id === 'modal') $('modal').classList.add('hidden'); });
load().catch(e => toast(e.message));
setInterval(() => load().catch(() => {}), 30000);
</script>
{% endraw %}
</body>
</html>
'''

# Network first; the last good copy of the page and of the quote lists/details when there is no signal.
SERVICE_WORKER = r'''
const CACHE = 'quotes-v1';
self.addEventListener('install', e => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', e => {
  const u = new URL(e.request.url);
  if (e.request.method !== 'GET' || u.origin !== location.origin) return;
  const page = u.pathname === '/quotes/' || u.pathname === '/quotes/manifest.json';
  const data = u.pathname.startsWith('/quotes/api/requests') && !u.pathname.endsWith('/audit');
  if (!page && !data && !u.pathname.startsWith('/quotes/api/photos/')) return;
  const key = page ? new Request(u.origin + u.pathname) : e.request;
  e.respondWith(fetch(e.request).then(r => {
    if (r.ok && !r.redirected) { const copy = r.clone(); caches.open(CACHE).then(c => c.put(key, copy)); }
    return r;
  }).catch(() => caches.match(key).then(r => r || (page
    ? new Response('<h1>No signal</h1><p>Open Quotes again when you have signal.</p>', {status: 503, headers: {'Content-Type': 'text/html'}})
    : new Response(JSON.stringify({ok: false, offline: true}), {status: 503, headers: {'Content-Type': 'application/json'}})))));
});
'''
