"""Office App Pump Manager agent API. Read list is fixed. The only write is add_note.

The webhook key can also ok_to_pay, untrack, link records, set steps, renew SCADA,
attach documents, and more. Those are rejected here, before any HTTP call.
"""

from __future__ import annotations

import base64
import re
import time
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx


class PumpsError(Exception):
    pass


class PumpsNoAnswer(PumpsError):
    """The request went out but no answer came back, so a write may or may not have landed."""


class DisallowedAction(PumpsError):
    """A write the field assistant is not allowed to perform."""


class UpstreamAuthError(PumpsError):
    """The Pumps key was rejected. The key itself is not included."""


# Every write the upstream key can do, except add_note. Tests walk this tuple.
UPSTREAM_WRITE_ACTIONS = (
    "track",
    "link",
    "unlink_invoice",
    "status",
    "urgent",
    "follow_up_tomorrow",
    "done",
    "new_item",
    "set_step",
    "link_quote",
    "link_invoice",
    "visit_done",
    "our_invoice",
    "told",
    "scada_renewal",
    "ok_to_pay",
    "dismiss_todo",
    "create_todo",
    "untrack",
    "no_track_account",
    "attach_doc",
    "bill_fields",
    "undo",
    "delete",
    "mark_paid",
    "send_email",
    "email",
    "paid",
    "hold",
    "vendor_paid",
    "invoiceSend",
    "quoteSend",
)

ALLOWED_WRITE_ACTIONS = frozenset({
    "add_note",
    "upload_photo",
    "request_review",
    "tick_steps",
    "confirm_pump_location",
    "reply_to_tech",  # only as source local_ollama: the office's own fast model, never as Pump Manager
    "flag_moment",  # a moment that went badly, for the weekly weak-spot report (Dec 2026)
    # Files a request only: Pump Manager acts on Argos after Simon approves that one request (Dec 2026).
    "request_argos_action",
})
ARGOS_ACTIONS = frozenset({"acknowledge_alarm", "reset", "start", "stop"})
FLAG_KINDS = frozenset({"repeat", "correction", "handoff", "slow", "local_ai_failed", "error", "mic", "voice", "other"})
CACHE_SECONDS = 300
# Questions and answers go on the thread, which is always read fresh; any other write changes the job card itself.
_CHAT_WRITES = frozenset({"request_review", "reply_to_tech", "flag_moment", "tick_steps"})
JOB_CACHE_SECONDS = 60  # job card for this visit: short enough that a status change still shows
SCADA_CACHE_SECONDS = 5  # whole SCADA payload; age is still computed from each snapshot's own timestamp
LOCAL_AI_SOURCE = "local_ollama"

_JOBS = re.compile(r"^/pumps/api/agent/jobs$")
_JOB = re.compile(r"^/pumps/api/agent/jobs/\d+$")
_JOB_PHOTOS = re.compile(r"^/pumps/api/agent/jobs/\d+/photos$")
_JOB_THREAD = re.compile(r"^/pumps/api/agent/jobs/\d+/thread$")
_LOCATE = re.compile(r"^/pumps/api/agent/locate$")
_SITES = re.compile(r"^/pumps/api/agent/sites$")
_MAINT = re.compile(r"^/pumps/api/agent/maintenance$")
_SCADA = re.compile(r"^/pumps/api/agent/scada$")
_PHOTO = re.compile(r"^/pumps/api/agent/photos/\d+$")
_ACTIONS = re.compile(r"^/pumps/api/agent/actions$")
_LESSONS = re.compile(r"^/pumps/api/agent/lessons$")
_RULES = re.compile(r"^/pumps/api/agent/assistant-rules$")


def _path_of(url: str) -> str:
    parts = urlsplit(url)
    path = parts.path or url
    if not path.startswith("/"):
        path = "/" + path
    return path.rstrip("/") or "/"


class PumpsClient:
    def __init__(self, base_url: str, api_key: str, transport: httpx.AsyncBaseTransport | None = None):
        self.base_url = (base_url or "").rstrip("/")
        self.api_key = api_key or ""
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            transport=transport,
            timeout=httpx.Timeout(20.0, connect=10.0),
        )
        self.calls: list[tuple[str, str]] = []
        self._cache: dict[tuple, tuple[float, Any]] = {}

    async def aclose(self) -> None:
        await self._client.aclose()

    def _check(self, method: str, path: str, body: dict | None) -> None:
        method = method.upper()
        path = _path_of(path)
        if method == "GET" and (
            _JOBS.match(path) or _JOB.match(path) or _JOB_PHOTOS.match(path) or _JOB_THREAD.match(path)
            or _LOCATE.match(path) or _SITES.match(path) or _MAINT.match(path) or _SCADA.match(path)
            or _PHOTO.match(path) or _LESSONS.match(path) or _RULES.match(path)
        ):
            return
        if method == "POST" and _ACTIONS.match(path):
            if not isinstance(body, dict):
                raise DisallowedAction("a write needs a JSON body")
            action = str(body.get("type") or body.get("action") or "")
            if action == "add_note":
                self._check_add_note(body)
                return
            if action == "upload_photo":
                self._check_upload_photo(body)
                return
            if action == "request_review":
                self._check_request_review(body)
                return
            if action == "tick_steps":
                self._check_tick_steps(body)
                return
            if action == "confirm_pump_location":
                self._check_confirm_location(body)
                return
            if action == "reply_to_tech":
                self._check_reply_to_tech(body)
                return
            if action == "flag_moment":
                self._check_flag_moment(body)
                return
            if action == "request_argos_action":
                self._check_request_argos_action(body)
                return
            raise DisallowedAction(f"{action or 'empty'} is not an allowed write")
        raise DisallowedAction(f"{method} {path} is not allowed")

    @staticmethod
    def _case_id(body, what):
        if not str(body.get("case_id") or "").isdigit() or int(body["case_id"]) <= 0:
            raise DisallowedAction(f"{what} needs a case_id")
        return int(body["case_id"])

    def _check_add_note(self, body):
        extra = set(body) - {"type", "case_id", "text"}
        if extra:
            raise DisallowedAction("add_note does not take " + ", ".join(sorted(extra)))
        self._case_id(body, "add_note")
        text = body.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > 1000:
            raise DisallowedAction("add_note text must be 1 to 1000 characters")

    def _check_upload_photo(self, body):
        extra = set(body) - {"type", "case_id", "content_base64", "caption", "device_name", "source", "lat", "lng"}
        if extra:
            raise DisallowedAction("upload_photo does not take " + ", ".join(sorted(extra)))
        self._case_id(body, "upload_photo")
        content = body.get("content_base64")
        if not isinstance(content, str) or len(content) < 20 or len(content) > 12_000_000:
            raise DisallowedAction("upload_photo needs a still photo")
        source = body.get("source") or "tap"
        if source not in ("interval", "tap", "upload"):
            raise DisallowedAction("source is interval, tap, or upload")
        caption = body.get("caption") or ""
        if not isinstance(caption, str) or len(caption) > 500:
            raise DisallowedAction("caption must be at most 500 characters")
        device = body.get("device_name") or ""
        if not isinstance(device, str) or len(device) > 80:
            raise DisallowedAction("device_name is too long")
        for key, lo, hi in (("lat", -90, 90), ("lng", -180, 180)):
            if body.get(key) in (None, ""):
                continue
            try:
                value = float(body[key])
            except (TypeError, ValueError):
                raise DisallowedAction(f"{key} must be a number")
            if value != value or not (lo <= value <= hi):
                raise DisallowedAction(f"{key} is out of range")

    def _check_request_review(self, body):
        extra = set(body) - {"type", "case_id", "request_type", "question", "photo_ids", "device_name", "notify"}
        if extra:
            raise DisallowedAction("request_review does not take " + ", ".join(sorted(extra)))
        self._case_id(body, "request_review")
        kind = body.get("request_type")
        if kind not in ("ask", "visit_done", "followup", "brief"):
            raise DisallowedAction("request_type is ask, visit_done, followup, or brief")
        question = body.get("question") or ""
        if not isinstance(question, str) or len(question) > 2000:
            raise DisallowedAction("question must be at most 2000 characters")
        if kind in ("ask", "followup") and not question.strip():
            raise DisallowedAction("question is required")
        ids = body.get("photo_ids") or []
        if not isinstance(ids, list) or len(ids) > 40:
            raise DisallowedAction("photo_ids is a short list")
        for item in ids:
            if isinstance(item, bool) or not isinstance(item, int) or item <= 0:
                raise DisallowedAction("photo_ids must be photo ids")
        device = body.get("device_name") or ""
        if not isinstance(device, str) or len(device) > 80:
            raise DisallowedAction("device_name is too long")
        if "notify" in body and body["notify"] is not False:
            raise DisallowedAction("notify is only ever false (the local model is answering)")

    def _check_reply_to_tech(self, body):
        """The local model's answer on the job thread. Always tagged local_ollama; never as Pump Manager."""
        extra = set(body) - {"type", "case_id", "text", "request_id", "source", "interim"}
        if extra:
            raise DisallowedAction("reply_to_tech does not take " + ", ".join(sorted(extra)))
        if "interim" in body and body["interim"] is not True:
            raise DisallowedAction("interim is only ever true (a holding reply while Pump Manager works)")
        self._case_id(body, "reply_to_tech")
        if body.get("source") != LOCAL_AI_SOURCE:
            raise DisallowedAction("reply_to_tech is only for the local model's answers")
        text = body.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > 4000:
            raise DisallowedAction("text is the answer, at most 4000 characters")
        rid = body.get("request_id")
        if isinstance(rid, bool) or not isinstance(rid, int) or rid <= 0:
            raise DisallowedAction("reply_to_tech needs the review id it answers")

    def _check_tick_steps(self, body):
        extra = set(body) - {"type", "case_id", "message_id", "done"}
        if extra:
            raise DisallowedAction("tick_steps does not take " + ", ".join(sorted(extra)))
        self._case_id(body, "tick_steps")
        if not str(body.get("message_id") or "").isdigit() or int(body["message_id"]) <= 0:
            raise DisallowedAction("tick_steps needs a message_id")
        done = body.get("done")
        if not isinstance(done, list) or not done or len(done) > 20:
            raise DisallowedAction("done is a list of step numbers")
        for item in done:
            if isinstance(item, bool) or not isinstance(item, int) or item <= 0:
                raise DisallowedAction("done must be step numbers")

    def _check_confirm_location(self, body):
        extra = set(body) - {"type", "case_id", "lat", "lng", "pump_name", "client_name", "address", "device_name"}
        if extra:
            raise DisallowedAction("confirm_pump_location does not take " + ", ".join(sorted(extra)))
        self._case_id(body, "confirm_pump_location")
        for key, lo, hi in (("lat", -90, 90), ("lng", -180, 180)):
            try:
                value = float(body.get(key))
            except (TypeError, ValueError):
                raise DisallowedAction(f"{key} is required")
            if value != value or not (lo <= value <= hi):
                raise DisallowedAction(f"{key} is out of range")
        for key, limit in (("pump_name", 160), ("client_name", 160), ("address", 300), ("device_name", 80)):
            value = body.get(key) or ""
            if not isinstance(value, str) or len(value) > limit:
                raise DisallowedAction(f"{key} is too long")

    def _check_flag_moment(self, body):
        extra = set(body) - {"type", "kind", "case_id", "question", "answer", "detail", "device_name"}
        if extra:
            raise DisallowedAction("flag_moment does not take " + ", ".join(sorted(extra)))
        if body.get("kind") not in FLAG_KINDS:
            raise DisallowedAction("flag_moment kind is not one of the known kinds")
        if body.get("case_id") not in (None, 0, "") and not str(body.get("case_id")).isdigit():
            raise DisallowedAction("case_id must be a job id")
        for key, limit in (("question", 400), ("answer", 600), ("detail", 300), ("device_name", 80)):
            value = body.get(key, "")
            if not isinstance(value, str) or len(value) > limit:
                raise DisallowedAction(f"{key} is too long")

    def _check_request_argos_action(self, body):
        extra = set(body) - {"type", "case_id", "station", "action", "device_name", "reason"}
        if extra:
            raise DisallowedAction("request_argos_action does not take " + ", ".join(sorted(extra)))
        if body.get("type") != "request_argos_action":
            raise DisallowedAction("request_argos_action needs its type")
        if body.get("action") not in ARGOS_ACTIONS:
            raise DisallowedAction("Only acknowledge_alarm, reset, start or stop can be requested. "
                                   "Setpoint changes are not allowed.")
        station = body.get("station")
        if not isinstance(station, str) or not station.strip() or len(station) > 120:
            raise DisallowedAction("station must be 1 to 120 characters")
        if body.get("case_id") not in (None, "") and not (
                str(body.get("case_id")).isdigit() and int(body["case_id"]) > 0):
            raise DisallowedAction("case_id must be a job id")
        for key, limit in (("device_name", 80), ("reason", 500)):
            value = body.get(key, "")
            if not isinstance(value, str) or len(value) > limit:
                raise DisallowedAction(f"{key} is too long")

    async def _cached(self, key: tuple, fetch, seconds: float = CACHE_SECONDS) -> Any:
        hit = self._cache.get(key)
        if hit and time.monotonic() - hit[0] < seconds:
            return hit[1]
        value = await fetch()
        self._cache[key] = (time.monotonic(), value)
        while len(self._cache) > 200:
            self._cache.pop(next(iter(self._cache)))
        return value

    async def lessons(self, case_id: int, q: str = "", limit: int = 3) -> list[dict]:
        """Lessons from past visits that match this job (cached a few minutes) or, with q, a symptom too."""
        params = {"case_id": int(case_id), "limit": max(1, min(int(limit), 10))}
        q = (q or "")[:300]
        if q:
            params["q"] = q
        data = await self._cached(("lessons", int(case_id), params["limit"], q), lambda: self._request(
            "GET", "/pumps/api/agent/lessons", params=params))
        found = (data or {}).get("lessons") if isinstance(data, dict) else None
        return [item for item in (found or []) if isinstance(item, dict)]

    async def assistant_rules(self) -> list[str]:
        """Rules a person approved for the fast model in the office (cached a few minutes)."""
        data = await self._cached(("rules",), lambda: self._request("GET", "/pumps/api/agent/assistant-rules"))
        rules = (data or {}).get("rules") if isinstance(data, dict) else None
        return [" ".join(str(r.get("rule") or "").split())[:300] for r in (rules or []) if isinstance(r, dict)
                and str(r.get("rule") or "").strip()][:12]

    async def flag(self, *, kind: str, case_id: int = 0, question: str = "", answer: str = "", detail: str = "",
                   device_name: str = "") -> Any:
        body = {"type": "flag_moment", "kind": kind, "case_id": int(case_id or 0),
                "question": " ".join((question or "").split())[:400], "answer": " ".join((answer or "").split())[:600],
                "detail": " ".join((detail or "").split())[:300], "device_name": (device_name or "")[:80]}
        return await self._request("POST", "/pumps/api/agent/actions", body=body)

    async def _request(self, method: str, path: str, *, params: dict | None = None, body: dict | None = None) -> Any:
        self._check(method, path, body)
        if not self.api_key:
            raise UpstreamAuthError("Pumps key is not configured")
        self.calls.append((method.upper(), _path_of(path)))
        headers = {"Authorization": f"Bearer {self.api_key}", "Accept": "application/json"}
        try:
            response = await self._client.request(method, path, params=params, json=body, headers=headers)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            raise PumpsError(f"Pumps can't be reached ({type(exc).__name__})") from exc
        except httpx.HTTPError as exc:  # sent, no answer: a write may still have landed
            raise PumpsNoAnswer(f"Pumps didn't answer ({type(exc).__name__})") from exc
        if response.status_code == 401:
            raise UpstreamAuthError("Pumps rejected the key")
        try:
            payload = response.json()
        except Exception as exc:
            raise PumpsError(f"Pumps returned {response.status_code}") from exc
        if response.status_code >= 400 or (isinstance(payload, dict) and payload.get("success") is False):
            detail = ""
            if isinstance(payload, dict):
                detail = str(payload.get("error") or "")[:200]
            # Never echo the key if a proxy stuck it in the body.
            detail = detail.replace(self.api_key, "")
            raise PumpsError(detail or f"Pumps returned {response.status_code}")
        if body and body.get("type") not in _CHAT_WRITES and str(body.get("case_id") or "").isdigit():
            self._cache.pop(("job", int(body["case_id"])), None)  # just changed: the next answer reads it fresh
        return payload

    def forget_live(self) -> None:
        """Drop the cached job cards and SCADA list (the simulator, where each visit has its own world)."""
        for key in [k for k in self._cache if k[0] in ("job", "scada")]:
            self._cache.pop(key, None)

    async def search_jobs(self, q: str, status: str = "open") -> Any:
        if status not in ("open", "all"):
            raise PumpsError("status is open or all")
        return await self._request("GET", "/pumps/api/agent/jobs", params={"status": status, "q": q or ""})

    async def get_job(self, case_id: int) -> Any:
        if int(case_id) <= 0:
            raise PumpsError("job id is required")
        case_id = int(case_id)
        return await self._cached(("job", case_id), lambda: self._request(
            "GET", f"/pumps/api/agent/jobs/{case_id}"), seconds=JOB_CACHE_SECONDS)

    async def maintenance(self, month: str | None = None) -> Any:
        params = {}
        if month:
            if not re.fullmatch(r"20\d\d-\d\d", month):
                raise PumpsError("month is YYYY-MM")
            params["month"] = month
        return await self._request("GET", "/pumps/api/agent/maintenance", params=params)

    async def scada(self) -> Any:
        return await self._cached(("scada",), lambda: self._request("GET", "/pumps/api/agent/scada"),
                                  seconds=SCADA_CACHE_SECONDS)

    async def add_note(self, case_id: int, text: str) -> Any:
        body = {"type": "add_note", "case_id": int(case_id), "text": text.strip()}
        return await self._request("POST", "/pumps/api/agent/actions", body=body)

    async def upload_photo(self, *, case_id: int, content_base64: str, caption: str = "", device_name: str = "",
                           source: str = "tap", lat: float | None = None, lng: float | None = None) -> Any:
        body = {
            "type": "upload_photo",
            "case_id": int(case_id),
            "content_base64": content_base64,
            "caption": caption or "",
            "device_name": device_name or "",
            "source": source or "tap",
        }
        if lat is not None:
            body["lat"] = lat
        if lng is not None:
            body["lng"] = lng
        return await self._request("POST", "/pumps/api/agent/actions", body=body)

    async def job_photos(self, case_id: int) -> Any:
        return await self._request("GET", f"/pumps/api/agent/jobs/{int(case_id)}/photos")

    async def job_thread(self, case_id: int) -> Any:
        return await self._request("GET", f"/pumps/api/agent/jobs/{int(case_id)}/thread")

    async def request_review(self, *, case_id: int, request_type: str, question: str, photo_ids: list[int],
                             device_name: str = "", notify: bool = True) -> Any:
        body = {
            "type": "request_review",
            "case_id": int(case_id),
            "request_type": request_type,
            "question": question or "",
            "photo_ids": [int(i) for i in photo_ids],
            "device_name": device_name or "",
        }
        if not notify:
            body["notify"] = False  # the local model answers it, so the Pump Manager webhook isn't fired
        return await self._request("POST", "/pumps/api/agent/actions", body=body)

    async def request_argos_action(self, *, station: str, action: str, case_id: int | None = None,
                                   device_name: str = "", reason: str = "") -> Any:
        """File one acknowledge/reset/start/stop request for office approval. Nothing is done to a pump here."""
        body = {"type": "request_argos_action", "station": (station or "").strip(), "action": action,
                "device_name": device_name or "", "reason": (reason or "").strip()[:500]}
        if case_id:
            body["case_id"] = int(case_id)
        return await self._request("POST", "/pumps/api/agent/actions", body=body)

    async def reply_as_local_ai(self, *, case_id: int, review_id: int, text: str, interim: bool = False) -> Any:
        """The local model's answer. interim=True: a holding reply that leaves the question open for Pump Manager."""
        body = {"type": "reply_to_tech", "case_id": int(case_id), "request_id": int(review_id),
                "text": (text or "").strip()[:4000], "source": LOCAL_AI_SOURCE}
        if interim:
            body["interim"] = True
        return await self._request("POST", "/pumps/api/agent/actions", body=body)

    async def photo_jpeg(self, photo_id: int) -> bytes:
        """One photo's JPEG bytes (read only)."""
        data = await self._request("GET", f"/pumps/api/agent/photos/{int(photo_id)}", params={"format": "json"})
        raw = (data or {}).get("content_base64") if isinstance(data, dict) else None
        if not raw:
            raise PumpsError("photo has no content")
        return base64.b64decode(raw)

    async def tick_steps(self, *, case_id: int, message_id: int, done: list[int]) -> Any:
        body = {"type": "tick_steps", "case_id": int(case_id), "message_id": int(message_id), "done": [int(n) for n in done]}
        return await self._request("POST", "/pumps/api/agent/actions", body=body)

    async def confirm_pump_location(self, *, case_id: int, lat: float, lng: float, pump_name: str = "",
                                    client_name: str = "", address: str = "", device_name: str = "") -> Any:
        body = {
            "type": "confirm_pump_location",
            "case_id": int(case_id),
            "lat": float(lat),
            "lng": float(lng),
            "pump_name": pump_name or "",
            "client_name": client_name or "",
            "address": address or "",
            "device_name": device_name or "",
        }
        return await self._request("POST", "/pumps/api/agent/actions", body=body)

    async def locate(self, lat: float, lng: float) -> Any:
        return await self._request("GET", "/pumps/api/agent/locate", params={"lat": str(lat), "lng": str(lng)})

    async def sites(self) -> Any:
        return await self._request("GET", "/pumps/api/agent/sites")

    async def run_action(self, body: dict) -> Any:
        """Normalize {action, params} and refuse anything except add_note."""
        flat = dict(body or {})
        nested = flat.pop("params", None)
        if isinstance(nested, dict):
            flat = {**nested, **flat}
        if not flat.get("type") and flat.get("action"):
            flat["type"] = flat.pop("action")
        flat.pop("action", None)
        return await self._request("POST", "/pumps/api/agent/actions", body=flat)

    def absolute(self, path: str) -> str:
        return urlunsplit(urlsplit(self.base_url)._replace(path=path, query="", fragment=""))
