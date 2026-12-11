"""The office page for Pump Assistant learning: suggested fixes to approve, the fast model's approved rules, the
week's weak spots, and the lessons from finished jobs (Dec 2026). Only a signed-in person decides here."""

IMPROVEMENTS_PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="csrf-token" content="{{ csrf_token() }}">
<title>Pump Assistant improvements</title>
<style>
  :root { --bg:#f4f5f7; --card:#fff; --text:#15171a; --muted:#5d636b; --line:#dcdfe3; --accent:#0a60d0; --ok:#1b7f35; --warn:#8f5300; --bad:#c8231b; }
  * { box-sizing:border-box; }
  body { margin:0; font:15px/1.45 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background:var(--bg); color:var(--text); }
  header { display:flex; align-items:center; gap:12px; padding:14px 22px; background:var(--card); border-bottom:1px solid var(--line); position:sticky; top:0; z-index:2; }
  header h1 { font-size:18px; margin:0; flex:1; }
  main { max-width:1100px; margin:0 auto; padding:18px 22px 60px; }
  h2 { font-size:16px; margin:26px 0 8px; }
  .note { color:var(--muted); font-size:13px; }
  .btn { font:inherit; font-size:13px; padding:6px 12px; border-radius:7px; border:1px solid var(--line); background:var(--card); color:var(--text); cursor:pointer; text-decoration:none; display:inline-block; }
  .btn.p { background:var(--accent); border-color:var(--accent); color:#fff; }
  .btn.ok { border-color:var(--ok); color:var(--ok); }
  .btn:disabled { opacity:.5; cursor:default; }
  .card { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:14px 16px; margin:10px 0; }
  .row { display:flex; gap:8px; align-items:center; flex-wrap:wrap; }
  .tag { font-size:12px; padding:2px 8px; border-radius:20px; background:#eef1f5; color:var(--muted); }
  .tag.high { background:#fde8e7; color:var(--bad); } .tag.medium { background:#fff2df; color:var(--warn); }
  .tag.code { background:#e6efff; color:var(--accent); } .tag.qwen_rule { background:#e5f4e9; color:var(--ok); }
  .title { font-weight:600; flex:1; min-width:200px; }
  pre { white-space:pre-wrap; background:#f7f8fa; border:1px solid var(--line); border-radius:8px; padding:10px 12px; font:12.5px/1.45 ui-monospace, Menlo, monospace; max-height:320px; overflow:auto; margin:8px 0; }
  .stats { display:grid; grid-template-columns:repeat(auto-fill, minmax(170px, 1fr)); gap:10px; }
  .stat { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:10px 12px; }
  .stat b { font-size:22px; display:block; }
  table { width:100%; border-collapse:collapse; background:var(--card); border:1px solid var(--line); border-radius:10px; overflow:hidden; }
  td, th { text-align:left; padding:8px 10px; border-bottom:1px solid var(--line); vertical-align:top; font-size:13.5px; }
  th { font-size:12px; color:var(--muted); font-weight:600; background:#fafbfc; }
  .ex { color:var(--muted); font-size:13px; margin:2px 0 0 0; }
  .hidden-row { opacity:.45; }
  .empty { color:var(--muted); padding:14px 0; }
  #toast { position:fixed; bottom:18px; left:50%; transform:translateX(-50%); background:#222; color:#fff; padding:8px 14px; border-radius:8px; font-size:13px; display:none; }
</style></head>
<body>
<header>
  <h1>Pump Assistant improvements</h1>
  <button class="btn" id="weeklyBtn" onclick="sendWeekly()" title="Send this week's report to Pump Manager now, so it suggests fixes">Ask Pump Manager for fixes now</button>
  <a class="btn" href="/pumps">← Pumps</a>
</header>
<main>
  <p class="note">The Pump Assistant flags moments that went badly. Once a week Pump Manager reads them and suggests fixes:
    a rule for the fast model, or a coding prompt for Cursor. Nothing is used until someone here approves it.
    Lessons from finished visits are used on later jobs with the same client, equipment or symptom.</p>

  <h2>Suggested fixes</h2>
  <div class="row note"><label><input type="checkbox" id="showAll" onchange="load()"> Show approved, done and dismissed too</label></div>
  <div id="fixes"><div class="empty">Loading…</div></div>

  <h2>Rules the fast model follows</h2>
  <p class="note">Approved rules, given to Qwen with every question. They never override its safety rules (SCADA is read only, lock out first).</p>
  <div id="rules"></div>

  <h2>Weak spots, last 7 days</h2>
  <div id="stats" class="stats"></div>
  <div id="spots"></div>

  <h2>Lessons from finished jobs</h2>
  <div id="lessons"></div>
</main>
<div id="toast"></div>
<script>
function csrf() {
  var c = document.cookie.match(/(?:^|;\s*)csrf_token=([^;]+)/);
  return c ? decodeURIComponent(c[1]) : (document.querySelector('meta[name="csrf-token"]') || {}).content || '';
}
function api(path, body) {
  var o = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf() }, body: JSON.stringify(body) };
  return fetch(path, o).then(function (r) { return r.json().then(function (d) { if (!r.ok || d.success === false) throw new Error(d.error || ('HTTP ' + r.status)); return d; }); });
}
function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }
function toast(t) { var el = document.getElementById('toast'); el.textContent = t; el.style.display = 'block'; clearTimeout(toast.t); toast.t = setTimeout(function () { el.style.display = 'none'; }, 2500); }
var KIND = { qwen_rule: 'Rule for the fast model', code: 'Code change', other: 'Other' };
var data = null;

function fixCard(f) {
  var actions = [];
  if (f.status === 'new') {
    actions.push('<button class="btn p" onclick="decide(' + f.id + ',\'approved\')">' + (f.kind === 'qwen_rule' ? 'Approve - start using it' : 'Approve') + '</button>');
    actions.push('<button class="btn" onclick="decide(' + f.id + ',\'dismissed\')">Dismiss</button>');
  } else if (f.status === 'approved') {
    if (f.kind !== 'qwen_rule') actions.push('<button class="btn ok" onclick="decide(' + f.id + ',\'done\')">Mark done</button>');
    actions.push('<button class="btn" onclick="decide(' + f.id + ',\'dismissed\')">' + (f.kind === 'qwen_rule' ? 'Turn off' : 'Dismiss') + '</button>');
  } else {
    actions.push('<button class="btn" onclick="decide(' + f.id + ',\'new\')">Reopen</button>');
  }
  var label = f.kind === 'code' ? 'Prompt for Cursor (standing rules included)' : (f.kind === 'qwen_rule' ? 'The rule' : 'The change');
  return '<div class="card"><div class="row"><span class="title">' + esc(f.title) + '</span>' +
    '<span class="tag ' + esc(f.kind) + '">' + esc(KIND[f.kind] || f.kind) + '</span>' +
    '<span class="tag ' + esc(f.priority) + '">' + esc(f.priority) + ' priority</span>' +
    '<span class="tag">' + esc(f.size) + '</span>' +
    (f.status !== 'new' ? '<span class="tag">' + esc(f.status) + (f.decided_by ? ' by ' + esc(f.decided_by) : '') + '</span>' : '') + '</div>' +
    (f.problem ? '<p>' + esc(f.problem) + '</p>' : '') +
    (f.evidence ? '<details><summary class="note">Evidence</summary><pre>' + esc(f.evidence) + '</pre></details>' : '') +
    '<div class="note">' + label + '</div><pre id="prompt-' + f.id + '">' + esc(f.prompt) + '</pre>' +
    '<div class="row"><button class="btn" onclick="copyPrompt(' + f.id + ')">Copy</button>' + actions.join('') + '</div></div>';
}

function render() {
  var d = data;
  var fixes = d.fixes.filter(function (f) { return document.getElementById('showAll').checked || f.status === 'new' || (f.status === 'approved' && f.kind !== 'qwen_rule'); });
  document.getElementById('fixes').innerHTML = fixes.length ? fixes.map(fixCard).join('') :
    '<div class="empty">No suggested fixes waiting. Pump Manager suggests them once a week' + (d.weekly_sent_at ? ' (last asked ' + esc(d.weekly_sent_at) + ')' : '') + '.</div>';
  document.getElementById('rules').innerHTML = d.rules.length ? d.rules.map(function (r) {
    return '<div class="card row"><span class="title">' + esc(r.rule) + '</span><button class="btn" onclick="decide(' + r.id + ',\'dismissed\')">Turn off</button></div>';
  }).join('') : '<div class="empty">No extra rules yet.</div>';
  var w = d.report, a = w.answers;
  var stats = [['Quick answers', a.fast_model], ['Handed to Pump Manager', a.handed_off], ['Pump Manager answers', a.pump_manager],
               ['Briefings', a.briefings], ['Visits done', w.visits_done], ['Lessons added', w.lessons_added]];
  document.getElementById('stats').innerHTML = stats.map(function (s) { return '<div class="stat"><b>' + esc(s[1]) + '</b>' + esc(s[0]) + '</div>'; }).join('');
  var kinds = Object.keys(w.counts);
  document.getElementById('spots').innerHTML = kinds.length ? '<table><thead><tr><th>What went badly</th><th>Times</th><th>Latest examples</th></tr></thead><tbody>' +
    kinds.map(function (k) {
      return '<tr><td>' + esc(w.labels[k] || k) + '</td><td>' + esc(w.counts[k]) + '</td><td>' + (w.examples[k] || []).map(function (e) {
        return '<div class="ex">' + (e.case_id ? '#' + esc(e.case_id) + ' · ' : '') + (e.question ? '“' + esc(e.question) + '”' : '') +
          (e.answer ? ' → ' + esc(e.answer.slice(0, 160)) : '') + (e.detail ? ' (' + esc(e.detail) + ')' : '') + '</div>';
      }).join('') + '</td></tr>';
    }).join('') + '</tbody></table>' : '<div class="empty">Nothing flagged this week.</div>';
  document.getElementById('lessons').innerHTML = d.lessons.length ? '<table><thead><tr><th>Job</th><th>Symptom → cause</th><th>Fix / faster next time</th><th></th></tr></thead><tbody>' +
    d.lessons.map(function (l) {
      return '<tr class="' + (l.hidden ? 'hidden-row' : '') + '"><td>#' + esc(l.case_id) + '<div class="ex">' + esc(l.client_name) + '</div><div class="ex">' + esc(l.equipment) + '</div></td>' +
        '<td>' + esc(l.symptom) + ' → <b>' + esc(l.cause) + '</b>' + (l.first_check ? '<div class="ex">Checked first: ' + esc(l.first_check) + '</div>' : '') + '</td>' +
        '<td>' + esc(l.fix) + (l.faster ? '<div class="ex">Faster: ' + esc(l.faster) + '</div>' : '') + '</td>' +
        '<td><button class="btn" onclick="hideLesson(' + l.id + ',' + (!l.hidden) + ')">' + (l.hidden ? 'Use again' : "Don't use") + '</button></td></tr>';
    }).join('') + '</tbody></table>' : '<div class="empty">No lessons yet. Pump Manager saves one when a tech taps Visit done.</div>';
}

function load() { api('/pumps/api/learning/overview').then(function (d) { data = d; render(); }).catch(function (e) { toast(e.message); }); }
function decide(id, status) { api('/pumps/api/learning/fixes/' + id, { status: status }).then(function () { toast('Saved'); load(); }).catch(function (e) { toast(e.message); }); }
function hideLesson(id, hidden) { api('/pumps/api/learning/lessons/' + id, { hidden: hidden }).then(load).catch(function (e) { toast(e.message); }); }
function copyPrompt(id) {
  var text = document.getElementById('prompt-' + id).textContent;
  (navigator.clipboard ? navigator.clipboard.writeText(text) : Promise.reject()).then(function () { toast('Copied'); }, function () {
    var r = document.createRange(); r.selectNodeContents(document.getElementById('prompt-' + id)); var s = getSelection(); s.removeAllRanges(); s.addRange(r); toast('Selected: press Ctrl+C / ⌘C');
  });
}
function sendWeekly() {
  var b = document.getElementById('weeklyBtn'); b.disabled = true;
  api('/pumps/api/learning/weekly', {}).then(function (d) { toast(d.webhook === 'sent' ? 'Sent to Pump Manager' : 'Pump Manager could not be reached (' + d.webhook + ')'); load(); })
    .catch(function (e) { toast(e.message); }).then(function () { b.disabled = false; });
}
load();
</script>
</body></html>
"""
