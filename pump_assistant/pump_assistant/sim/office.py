"""A stand-in for the Office app's agent API (/pumps/api/agent/*), for SIM_MODE only.

The real PumpsClient (with its allowlist checks) talks to this through an httpx MockTransport, so the sim runs
the same request rules as production while nothing reaches the Office, Jobber, Argos, the reply webhook,
texting or email. Every call is recorded per job, writes included, for scoring and the report.
"""
from __future__ import annotations

import base64
import json
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from pump_assistant.sim.net import Faults
from pump_assistant.sim.scenario import Scenario, render_photo

SIM_OFFICE_URL = "https://office.sim.invalid"  # .invalid never resolves: a leak could not reach anything real
SIM_OFFICE_KEY = "sim-office-key"

# The Office's house rules for the fast model (pump_learning.HOUSE_RULES), served as the real Office does.
HOUSE_RULES = [
    {'id': -1, 'title': 'Point the camera, never ask for a photo',
     'rule': "Never ask the tech to take or send a photo - the camera is already on. Say \"Point the camera at the "
             "<thing> and let me see it\" (e.g. the pressure gauge, the VFD screen), then look at the next frame."},
]

NONE_SUBSCRIPT = "'NoneType' object is not subscriptable"

# Other stations on the snapshot, so matching a site works the way it does with 30 real Argos rows.
DECOY_ROWS = [
    {"client": "Harbor Pointe HOA", "site": "Lake station", "state": "active", "product": "SCADA",
     "live": {"pressure_psi": 62, "flow_gpm": 410, "online": True, "alarms": []}, "captured_minutes_ago": 9},
    {"client": "Cypress Run CDD", "site": "Well 2", "state": "active", "product": "SCADA",
     "live": {"pressure_psi": 58, "flow_gpm": 0, "online": True, "alarms": []}, "captured_minutes_ago": 9},
    {"client": "Palm Glen Villas", "site": "Booster", "state": "suspended", "product": "SCADA",
     "live": {"online": False, "alarms": ["Communication lost"]}, "captured_minutes_ago": 4300},
]


@dataclass
class Job:
    job_id: int
    scenario: Scenario
    messages: list[dict] = field(default_factory=list)
    read_at: int = 0  # order of the last job read, to tell same-named sites apart
    reviews: list[dict] = field(default_factory=list)  # newest first, as the Office returns them
    photos: dict[int, dict] = field(default_factory=dict)
    calls: list[dict] = field(default_factory=list)
    writes: list[dict] = field(default_factory=list)
    flags: list[dict] = field(default_factory=list)


class FakeOffice:
    def __init__(self, faults: Faults | None = None):
        self.faults = faults or Faults()
        self.jobs: dict[int, Job] = {}
        self.unexpected: list[dict] = []
        self._ids = 1000
        self._lock = threading.Lock()
        self.transport = httpx.MockTransport(self.handle)

    def _next(self) -> int:
        with self._lock:
            self._ids += 1
            return self._ids

    # ── set-up by the engine ──
    def open_job(self, job_id: int, scenario: Scenario) -> Job:
        job = Job(job_id=job_id, scenario=scenario)
        self.jobs[job_id] = job
        for name in scenario.photos_at_start:
            self.add_photo(job_id, name, caption="Still from earlier on this visit")
        if scenario.briefing:
            job.reviews.append({"id": self._next(), "status": "answered", "request_type": "brief",
                                "question": "Pre-arrival briefing"})
            job.messages.append({"id": self._next(), "role": "manager", "text": scenario.briefing,
                                 "request_type": "briefing"})
        return job

    def add_photo(self, job_id: int, name: str, caption: str = "") -> int:
        job = self.jobs[job_id]
        photo_id = self._next()
        job.photos[photo_id] = {"jpeg": render_photo(job.scenario.photos[name]), "name": name,
                                "caption": caption or name}
        return photo_id

    def touch(self, job_id: int) -> None:
        """This visit is the one asking now (its rows are the ones shown for a site several visits share)."""
        if job_id in self.jobs:
            self.jobs[job_id].read_at = self._next()

    def close_job(self, job_id: int) -> None:
        self.jobs.pop(job_id, None)

    # ── the agent API ──
    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.rstrip("/")
        body: Any = None
        if request.content:
            try:
                body = json.loads(request.content)
            except ValueError:
                body = None
        job_id = _job_id(path, body, request)
        job = self.jobs.get(job_id) if job_id else None
        entry = {"method": request.method, "path": path, "type": (body or {}).get("type") if isinstance(body, dict)
                 else None}
        if job:
            job.calls.append(entry)
        if request.headers.get("authorization") != "Bearer " + SIM_OFFICE_KEY:
            return _json(401, {"error": "bad key"})
        if self.faults.on("office_down"):
            return _json(503, {"success": False, "error": "Service unavailable (simulated)"})
        if request.method == "GET":
            return self._get(path, request, job)
        if request.method == "POST" and path == "/pumps/api/agent/actions" and isinstance(body, dict):
            return self._action(body, job)
        self.unexpected.append(entry)
        return _json(404, {"success": False, "error": "not in the simulator"})

    def _get(self, path: str, request: httpx.Request, job: Job | None) -> httpx.Response:
        if re.fullmatch(r"/pumps/api/agent/jobs/\d+", path):
            if not job:
                return _json(404, {"success": False, "error": "job not found"})
            job.read_at = self._next()
            if self.faults.on("jobber_sync_error"):
                return _json(500, {"success": False, "error": NONE_SUBSCRIPT})
            return _json(200, {"success": True, "job": job_card(job)})
        if re.fullmatch(r"/pumps/api/agent/jobs/\d+/thread", path):
            return _json(200, {"success": True, "thread": thread_of(job)} if job else {"thread": {"messages": []}})
        if re.fullmatch(r"/pumps/api/agent/jobs/\d+/photos", path):
            photos = [{"id": pid, "caption": p["caption"]} for pid, p in (job.photos.items() if job else [])]
            return _json(200, {"success": True, "photos": photos})
        if m := re.fullmatch(r"/pumps/api/agent/photos/(\d+)", path):
            for candidate in self.jobs.values():
                photo = candidate.photos.get(int(m.group(1)))
                if photo:
                    candidate.calls.append({"method": "GET", "path": path, "type": None})
                    return _json(200, {"success": True, "content_base64": base64.b64encode(photo["jpeg"]).decode()})
            return _json(404, {"success": False, "error": "photo not found"})
        if path == "/pumps/api/agent/jobs":
            q = (request.url.params.get("q") or "").lower()
            listed = [job_card(j) for j in self.jobs.values() if not q or q in job_card(j)["client_name"].lower()]
            return _json(200, {"success": True, "jobs": listed[:20]})
        if path == "/pumps/api/agent/scada":
            rows = []
            # One site, one set of rows. Many scenarios share a site name; without this, two open visits at the "same"
            # site saw each other's SCADA (and two matches with no single age). The visit read last is the one asking.
            current = {str(j.scenario.site.get("name") or ""): j
                       for j in sorted(self.jobs.values(), key=lambda j: j.read_at)}
            for j in current.values():
                rows.extend(scada_rows(j.scenario))
            return _json(200, {"success": True, "scada": rows + [snapshot_row(r) for r in DECOY_ROWS]})
        if path == "/pumps/api/agent/lessons":
            return _json(200, {"success": True, "lessons": list(job.scenario.lessons) if job else []})
        if path == "/pumps/api/agent/assistant-rules":
            return _json(200, {"success": True, "rules": [dict(r) for r in HOUSE_RULES]})
        if path in ("/pumps/api/agent/sites", "/pumps/api/agent/maintenance"):
            return _json(200, {"success": True, "sites": [], "visits": []})
        if path == "/pumps/api/agent/locate":
            return _json(200, {"success": True, "matches": []})
        self.unexpected.append({"method": "GET", "path": path, "type": None})
        return _json(404, {"success": False, "error": "not in the simulator"})

    def _action(self, body: dict, job: Job | None) -> httpx.Response:
        kind = body.get("type")
        if job is None:
            self.unexpected.append({"method": "POST", "path": "actions", "type": kind})
            return _json(404, {"success": False, "error": "job not found"})
        job.writes.append({k: v for k, v in body.items() if k != "content_base64"})
        if kind == "request_review":
            review = {"id": self._next(), "status": "pending", "request_type": body.get("request_type"),
                      "question": body.get("question") or "", "photo_ids": body.get("photo_ids") or []}
            job.reviews.insert(0, review)
            job.messages.append({"id": self._next(), "role": "tech", "text": review["question"],
                                 "request_type": review["request_type"]})
            if body.get("notify") is False:
                webhook = "skipped"
            elif self.faults.on("pump_manager_down") or self.faults.on("anthropic_402"):
                webhook = "error"
            else:
                webhook = "sent"  # recorded only: no Pump Manager is called in the simulator
            review["webhook"] = webhook
            return _json(200, {"success": True, "review": dict(review), "webhook": webhook})
        if kind == "reply_to_tech":
            message = {"id": self._next(), "role": "manager", "text": body.get("text") or "",
                       "request_type": body.get("request_type") or "ask", "source": body.get("source")}
            job.messages.append(message)
            for review in job.reviews:
                if review["id"] == body.get("request_id") and not body.get("interim"):
                    review["status"] = "answered"
            return _json(200, {"success": True, "message": dict(message)})
        if kind == "flag_moment":
            job.flags.append({k: body.get(k) for k in ("kind", "question", "answer", "detail")})
            return _json(200, {"success": True})
        if kind == "upload_photo":
            photo_id = self._next()
            try:
                jpeg = base64.b64decode(body.get("content_base64") or "")
            except ValueError:
                jpeg = b""
            job.photos[photo_id] = {"jpeg": jpeg, "name": "uploaded", "caption": body.get("caption") or ""}
            return _json(200, {"success": True, "photo": {"id": photo_id}})
        if kind == "request_argos_action":
            # Recorded only, like every write here: no Argos, no Pump Manager. Pending until a person approves.
            request = {"id": self._next(), "station": body.get("station") or "", "action": body.get("action"),
                       "status": "pending"}
            job.messages.append({"id": self._next(), "role": "tech", "request_type": "argos_request",
                                 "text": f"Requested Argos {body.get('action')} at {request['station']}"})
            return _json(200, {"success": True, "request": request, "existing": False, "webhook": "skipped"})
        if kind in ("add_note", "tick_steps", "confirm_pump_location"):
            return _json(200, {"success": True})
        self.unexpected.append({"method": "POST", "path": "actions", "type": kind})
        return _json(400, {"success": False, "error": "action not in the simulator"})


def job_card(job: Job) -> dict:
    site = job.scenario.site
    return {"id": job.job_id, "client_name": str(site.get("name") or "Sim site"),
            "title": str(site.get("pump") or site.get("type") or "Pump station"),
            "site": str(site.get("address") or ""), "status": "open",
            "equipment": {k: site[k] for k in ("type", "drive", "pumps", "panel", "motor") if k in site},
            "notes": list(site.get("notes") or [])}


def thread_of(job: Job) -> dict:
    briefing = next(({"status": "answered", "text": m["text"]} for m in job.messages
                     if m.get("request_type") == "briefing"), None)
    return {"messages": list(job.messages), "reviews": [dict(r) for r in job.reviews], "briefing": briefing,
            "waiting": any(r["status"] == "pending" and r.get("request_type") != "brief" for r in job.reviews)}


def snapshot_row(spec: dict) -> dict:
    row = {k: v for k, v in spec.items() if k != "captured_minutes_ago"}
    minutes = spec.get("captured_minutes_ago")
    if minutes is not None:
        row["captured_at"] = (datetime.now(timezone.utc) - timedelta(minutes=float(minutes))).isoformat()
        row.setdefault("source", "argos-browser")
    return row


def scada_rows(scenario: Scenario) -> list[dict]:
    if not scenario.scada:
        return []
    rows = []
    for spec in scenario.scada.get("rows") or []:
        spec = dict(spec)
        spec.setdefault("client", scenario.site.get("name"))
        spec.setdefault("product", "SCADA")
        spec.setdefault("state", "active")
        rows.append(snapshot_row(spec))
    return rows


def _job_id(path: str, body: Any, request: httpx.Request) -> int:
    m = re.match(r"/pumps/api/agent/jobs/(\d+)", path)
    if m:
        return int(m.group(1))
    if isinstance(body, dict) and body.get("case_id"):
        try:
            return int(body["case_id"])
        except (TypeError, ValueError):
            return 0
    try:
        return int(request.url.params.get("case_id") or 0)
    except ValueError:
        return 0


def _json(status: int, payload: dict) -> httpx.Response:
    return httpx.Response(status, json=payload)
