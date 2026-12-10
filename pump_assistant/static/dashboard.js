const token = localStorage.getItem("pa_token") || "";
const gate = document.getElementById("gate");
const stats = document.getElementById("stats");
const turns = document.getElementById("turns");

function cell(value) {
  const td = document.createElement("td");
  td.textContent = value == null || value === "" ? "—" : String(value);
  return td;
}

async function load() {
  if (!token) {
    gate.hidden = false;
    return;
  }
  const response = await fetch("/api/latency", { headers: { Authorization: "Bearer " + token } });
  if (response.status === 401) {
    gate.hidden = false;
    return;
  }
  const data = await response.json();
  const table = document.createElement("table");
  table.innerHTML = "<tr><th>Hop</th><th>n</th><th>p50 ms</th><th>p95 ms</th></tr>";
  Object.keys(data.stats || {}).forEach((hop) => {
    const row = data.stats[hop];
    if (!row.n) return;
    const tr = document.createElement("tr");
    tr.append(cell(hop), cell(row.n), cell(row.p50), cell(row.p95));
    table.append(tr);
  });
  stats.replaceChildren(table);

  const recent = document.createElement("table");
  recent.innerHTML = "<tr><th>When</th><th>Kind</th><th>Provider</th><th>Model</th><th>Hops</th></tr>";
  (data.turns || []).forEach((turn) => {
    const tr = document.createElement("tr");
    const hops = Object.entries(turn.hops || {}).map(([k, v]) => k + " " + v).join(", ");
    tr.append(cell(turn.created_at), cell(turn.kind), cell(turn.provider), cell(turn.model), cell(hops));
    recent.append(tr);
  });
  turns.replaceChildren(recent);
}

load();
