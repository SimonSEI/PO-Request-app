"""Office App Pump Manager agent API. Read list is fixed. The only write is add_note.

The webhook key can also ok_to_pay, untrack, link records, set steps, renew SCADA,
attach documents, and more. Those are rejected here, before any HTTP call.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx


class PumpsError(Exception):
    pass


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

ALLOWED_WRITE_ACTIONS = frozenset({"add_note"})

_JOBS = re.compile(r"^/pumps/api/agent/jobs$")
_JOB = re.compile(r"^/pumps/api/agent/jobs/\d+$")
_MAINT = re.compile(r"^/pumps/api/agent/maintenance$")
_SCADA = re.compile(r"^/pumps/api/agent/scada$")
_ACTIONS = re.compile(r"^/pumps/api/agent/actions$")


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

    async def aclose(self) -> None:
        await self._client.aclose()

    def _check(self, method: str, path: str, body: dict | None) -> None:
        method = method.upper()
        path = _path_of(path)
        if method == "GET" and (
            _JOBS.match(path) or _JOB.match(path) or _MAINT.match(path) or _SCADA.match(path)
        ):
            return
        if method == "POST" and _ACTIONS.match(path):
            if not isinstance(body, dict):
                raise DisallowedAction("add_note needs a JSON body")
            action = str(body.get("type") or body.get("action") or "")
            if action != "add_note":
                raise DisallowedAction(f"{action or 'empty'} is not an allowed write")
            extra = set(body) - {"type", "case_id", "text"}
            if extra:
                raise DisallowedAction("add_note does not take " + ", ".join(sorted(extra)))
            if not str(body.get("case_id") or "").isdigit() or int(body["case_id"]) <= 0:
                raise DisallowedAction("add_note needs a case_id")
            text = body.get("text")
            if not isinstance(text, str) or not text.strip() or len(text) > 1000:
                raise DisallowedAction("add_note text must be 1 to 1000 characters")
            return
        raise DisallowedAction(f"{method} {path} is not allowed")

    async def _request(self, method: str, path: str, *, params: dict | None = None, body: dict | None = None) -> Any:
        self._check(method, path, body)
        if not self.api_key:
            raise UpstreamAuthError("Pumps key is not configured")
        self.calls.append((method.upper(), _path_of(path)))
        headers = {"Authorization": f"Bearer {self.api_key}", "Accept": "application/json"}
        response = await self._client.request(method, path, params=params, json=body, headers=headers)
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
        return payload

    async def search_jobs(self, q: str, status: str = "open") -> Any:
        if status not in ("open", "all"):
            raise PumpsError("status is open or all")
        return await self._request("GET", "/pumps/api/agent/jobs", params={"status": status, "q": q or ""})

    async def get_job(self, case_id: int) -> Any:
        if int(case_id) <= 0:
            raise PumpsError("job id is required")
        return await self._request("GET", f"/pumps/api/agent/jobs/{int(case_id)}")

    async def maintenance(self, month: str | None = None) -> Any:
        params = {}
        if month:
            if not re.fullmatch(r"20\d\d-\d\d", month):
                raise PumpsError("month is YYYY-MM")
            params["month"] = month
        return await self._request("GET", "/pumps/api/agent/maintenance", params=params)

    async def scada(self) -> Any:
        return await self._request("GET", "/pumps/api/agent/scada")

    async def add_note(self, case_id: int, text: str) -> Any:
        body = {"type": "add_note", "case_id": int(case_id), "text": text.strip()}
        return await self._request("POST", "/pumps/api/agent/actions", body=body)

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
