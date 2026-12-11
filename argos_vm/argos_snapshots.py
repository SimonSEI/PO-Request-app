#!/usr/bin/env python3
"""Argos -> Office App, read only. Runs on Grok Bot's VM.

Reads every station's live values and alarms from HMS Netbiter Argos and posts
them to the Office App as SCADA snapshots, so the Pump Assistant can tell a tech
what a station read and how old that reading is.

It only ever reads Argos: every Argos request is a GET to /system, /system/{id}/live
or /system/{id}/alarm, and anything else is refused before it is sent. It never
starts, stops, resets, acknowledges or changes a setpoint. Use an Argos access key
with "Read data" only (Write data, Remote access and Ack alarms off).

Standard library only (Python 3.9+). Settings come from the environment:

  NETBITER_ACCESS_KEY   Argos API access key (read only)
  OFFICE_APP_URL        e.g. https://web-production-01609.up.railway.app
  SCADA_SNAPSHOT_KEY    the same value as SCADA_SNAPSHOT_KEY on the Office App
  NETBITER_BASE_URL     optional, default https://api.netbiter.net
  ARGOS_STATION_NAMES   optional "Argos name=Office name;..." when the names differ

  python3 argos_snapshots.py --dry-run     # read Argos, print what would be sent
  python3 argos_snapshots.py               # read and post once (run from cron)
  python3 argos_snapshots.py --every 10    # keep going, every 10 minutes
  python3 argos_snapshots.py --stdin       # post snapshots JSON from stdin, no Argos
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

PREFIX = "/operation/v1/rest/json"
READ_PATHS = (re.compile(r"^/system$"), re.compile(r"^/system/[\w.-]+/(live|alarm)$"))
BATCH = 100


class Refused(Exception):
    pass


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _first(row: dict, *keys):
    for k in keys:
        if isinstance(row, dict) and row.get(k) not in (None, ""):
            return row[k]
    return None


def _items(data) -> list:
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict):
        for k in ("items", "data", "result", "results", "systems", "values", "alarms", "list"):
            if isinstance(data.get(k), list):
                return [x for x in data[k] if isinstance(x, dict)]
    return []


def _iso(v) -> str | None:
    """Argos times: epoch ms/s or ISO. Returns UTC ISO, or None."""
    if v in (None, ""):
        return None
    try:
        n = float(v)
        return datetime.fromtimestamp(n / 1000 if n > 1e11 else n, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError):
        pass
    try:
        t = datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    t = t.replace(tzinfo=timezone.utc) if t.tzinfo is None else t.astimezone(timezone.utc)
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


class Argos:
    """Read-only Argos client. GET only, to the three read paths."""

    def __init__(self, key: str, base: str = "https://api.netbiter.net", timeout: float = 15):
        self.key = key.strip()
        self.base = base.rstrip("/")
        self.timeout = timeout

    def get(self, path: str, params: dict | None = None, method: str = "GET"):
        if method != "GET" or not any(p.match(path) for p in READ_PATHS):
            raise Refused(f"Read only: refused {method} {path}")
        if not self.key:
            raise Refused("NETBITER_ACCESS_KEY is not set")
        q = urllib.parse.urlencode({**(params or {}), "accesskey": self.key})
        req = urllib.request.Request(f"{self.base}{PREFIX}{path}?{q}", headers={"Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                body = r.read()
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"Argos answered {e.code} for {path}") from None
        except urllib.error.URLError as e:
            raise RuntimeError(f"Argos could not be reached ({type(e.reason).__name__})") from None
        return json.loads(body) if body else None


# Live value name -> snapshot field. Order matters: setpoint before pressure.
FIELDS = (
    ("setpoint_psi", re.compile(r"set ?point|\bsp\b", re.I)),
    ("pressure_psi", re.compile(r"press|psi", re.I)),
    ("flow_gpm", re.compile(r"flow|gpm", re.I)),
    ("amps", re.compile(r"\bamps?\b|current|ampere", re.I)),
    ("hz", re.compile(r"\bhz\b|freq|speed", re.I)),
)
RUNNING = re.compile(r"\brun(ning)?\b|motor on|pump on", re.I)
FAULT = re.compile(r"fault|trip|fail", re.I)
TRUE = {"1", "true", "on", "yes", "running", "run"}
FALSE = {"0", "false", "off", "no", "stopped", "stop"}


def _number(v):
    try:
        if isinstance(v, bool):
            return None
        n = float(v)
        return n if n == n else None
    except (TypeError, ValueError):
        return None


def to_snapshot(system: dict, live_raw, alarm_raw, names: dict) -> dict:
    name = str(_first(system, "name", "systemName", "displayName") or _first(system, "id", "systemId"))
    status = str(_first(system, "status", "systemStatus", "connectionStatus", "communicationStatus") or "").lower()
    live: dict = {}
    if "offline" in status or "lost" in status or "disconnect" in status:
        live["online"] = False
    elif status:
        live["online"] = True
    times, other = [], []
    for row in _items(live_raw):
        label = str(_first(row, "name", "parameterName", "displayName", "label", "description") or "")
        value = _first(row, "value", "currentValue", "lastValue")
        if isinstance(value, dict):
            value = _first(value, "value", "val")
        if value is None or isinstance(value, (dict, list)) or not label:
            continue
        t = _iso(_first(row, "timestamp", "time", "updated", "lastUpdated"))
        if t:
            times.append(t)
        if RUNNING.search(label) and "running" not in live and str(value).strip().lower() in TRUE | FALSE:
            live["running"] = str(value).strip().lower() in TRUE
            continue
        for field, rx in FIELDS:
            n = _number(value)
            if field not in live and n is not None and rx.search(label):
                live[field] = round(n, 3)
                break
        else:
            unit = _first(row, "unit", "units")
            other.append(f"{label[:40]}: {value}{(' ' + str(unit)) if unit else ''}")
    alarms, faults = [], []
    for row in _items(alarm_raw):
        active = _first(row, "active", "isActive")
        if active is None:
            st = str(_first(row, "state", "status") or "").lower()
            active = "active" in st and "inactive" not in st and "cleared" not in st
        if active is not True:
            continue
        text = str(_first(row, "parameterName", "name", "alarmName", "message", "text", "description") or "alarm")[:120]
        (faults if FAULT.search(text) else alarms).append(text)
    live["alarms"] = alarms
    live["faults"] = faults
    if other:
        live["notes"] = "; ".join(other)[:400]
    office_name = names.get(name.strip().lower(), name)
    return {"station": office_name, "captured_at": max(times) if times else now_iso(),
            "source": "argos-vm", "live": live}


def parse_names(raw: str) -> dict:
    out = {}
    for chunk in re.split(r"[;\n]", raw or ""):
        a, sep, b = chunk.partition("=")
        if sep and a.strip() and b.strip():
            out[a.strip().lower()] = b.strip()
    return out


def read_argos(argos: Argos, names: dict) -> tuple[list, list]:
    snaps, problems = [], []
    for system in _items(argos.get("/system")):
        sid = _first(system, "id", "systemId", "systemID", "system_id")
        if sid is None:
            continue
        sid = str(sid)
        try:
            live = argos.get(f"/system/{sid}/live")
        except RuntimeError as e:
            live, _ = None, problems.append(str(e))
        try:
            alarm = argos.get(f"/system/{sid}/alarm", {"limitrows": 20})
        except RuntimeError as e:
            alarm, _ = None, problems.append(str(e))
        snaps.append(to_snapshot(system, live, alarm, names))
    return snaps, problems


def post(office_url: str, key: str, snaps: list) -> list:
    url = office_url.rstrip("/") + "/pumps/api/agent/scada/snapshots"
    out = []
    for i in range(0, len(snaps), BATCH):
        body = json.dumps({"snapshots": snaps[i:i + BATCH]}).encode()
        req = urllib.request.Request(url, data=body, method="POST", headers={
            "Authorization": f"Bearer {key}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                out.append(json.loads(r.read() or b"{}"))
        except urllib.error.HTTPError as e:
            detail = e.read()[:300].decode(errors="replace")
            raise RuntimeError(f"Office App answered {e.code}: {detail}") from None
    return out


def run_once(args) -> int:
    office, key = os.environ.get("OFFICE_APP_URL", ""), os.environ.get("SCADA_SNAPSHOT_KEY", "")
    if args.stdin:
        data = json.load(sys.stdin)
        snaps = data.get("snapshots", [data]) if isinstance(data, dict) else data
        problems = []
    else:
        argos = Argos(os.environ.get("NETBITER_ACCESS_KEY", ""),
                      os.environ.get("NETBITER_BASE_URL") or "https://api.netbiter.net")
        snaps, problems = read_argos(argos, parse_names(os.environ.get("ARGOS_STATION_NAMES", "")))
    for p in problems:
        print("warning:", p, file=sys.stderr)
    if args.dry_run:
        print(json.dumps({"snapshots": snaps}, indent=2))
        return 0
    if not office or not key:
        print("Set OFFICE_APP_URL and SCADA_SNAPSHOT_KEY (or use --dry-run).", file=sys.stderr)
        return 2
    for r in post(office, key, snaps):
        print(f"{now_iso()} saved {r.get('saved')} skipped_older {r.get('skipped_older')}"
              + (f" ignored {r['ignored_fields']}" if r.get("ignored_fields") else ""))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="print the snapshots, post nothing")
    ap.add_argument("--every", type=float, default=0, help="repeat every N minutes (at least 2)")
    ap.add_argument("--stdin", action="store_true", help="post snapshots JSON read from stdin instead of Argos")
    args = ap.parse_args(argv)
    if not args.every:
        try:
            return run_once(args)
        except (Refused, RuntimeError, ValueError) as e:
            print("error:", e, file=sys.stderr)
            return 1
    while True:
        try:
            run_once(args)
        except (Refused, RuntimeError, ValueError) as e:
            print(f"{now_iso()} error: {e}", file=sys.stderr)
        time.sleep(max(args.every, 2) * 60)


if __name__ == "__main__":
    sys.exit(main())
