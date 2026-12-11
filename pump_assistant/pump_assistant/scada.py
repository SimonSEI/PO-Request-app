"""Read-only station SCADA.

PumpsAgentScadaProvider calls GET /pumps/api/agent/scada and returns live
readings only when that payload actually has them. Today's Office App response
is the renewal list (client, due date, quote), not Argos pressure or alarms.

NetbiterArgosProvider reads HMS Netbiter Argos directly with a read-only API
access key (NETBITER_ACCESS_KEY): the station list with online/alarm status,
live values, and recent alarms. Every request goes through assert_read_only,
which refuses every write, start, stop, setpoint, reset, acknowledge and command.
Argos replies are parsed tolerantly (several field names, bare or wrapped lists)
so a renamed field degrades to "no reading" rather than a wrong number.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import datetime, timezone
from typing import Any, Callable, Protocol
from urllib.parse import parse_qsl, urlsplit

import httpx

from pump_assistant.pumps_api import PumpsClient


class ScadaWriteBlocked(Exception):
    pass


class ScadaNotConfigured(Exception):
    pass


# Path segments that are never reads, even on GET.
_FORBIDDEN_SEGMENT = re.compile(
    r"(?:^|/)(?:start|stop|setpoint|setpoints|setpointvalue|command|commands|"
    r"write|control|ack|acknowledge|override|reset|run|halt)(?:/|$)",
    re.IGNORECASE,
)
_FORBIDDEN_QUERY = re.compile(
    r"(?:^|&)(?:action|cmd|command|setpoint|write|start|stop)=",
    re.IGNORECASE,
)

# Default deny. Only these GET paths may ever be requested.
_ALLOWED_PATHS = (
    re.compile(r"^/pumps/api/agent/scada/?$"),
    re.compile(r"^/operation/v1/rest/json/system/?$"),
    re.compile(r"^/operation/v1/rest/json/system/[^/]+/?$"),
    re.compile(r"^/operation/v1/rest/json/system/[^/]+/log(?:/.*)?$"),
    re.compile(r"^/operation/v1/rest/json/system/[^/]+/alarms?/?$"),
    re.compile(r"^/operation/v1/rest/json/alarms?/?$"),
    re.compile(r"^/operation/v1/rest/json/system/[^/]+/live(?:/config|/data)?/?$"),
    re.compile(r"^/operation/v1/rest/json/updated/alarms?/?$"),
)

# Scalar fields that mean the payload actually carries a station reading.
_LIVE_KEYS = frozenset({
    "pressure", "pressure_psi", "psi", "flow", "flow_gpm", "gpm",
    "amps", "amperage", "amp", "voltage", "volts", "hz", "frequency",
    "alarm", "alarms", "fault", "faults", "online", "offline",
    "running", "feedback", "level",
})
_LIVE_OBJECTS = frozenset({"readings", "live", "points", "values"})

NETBITER_BASE_URL = "https://api.netbiter.net"
NETBITER_PREFIX = "/operation/v1/rest/json"

NETBITER_CREDENTIALS_NOTE = (
    "Direct HMS Netbiter Argos needs an Argos API access key (Account → External data access → Add) "
    "scoped to the WetTech project or specific systems, with Read data on and Write data, "
    "Remote access, and Ack alarms off. It must not be a person's password. Save it as "
    "NETBITER_ACCESS_KEY on the Pump Assistant service. Stations are matched to properties by name; "
    "NETBITER_SYSTEM_MAP (Property Name=systemId;Other=systemId) fixes any that do not match. "
    "Reads only: station list, live values, and alarms."
)


def assert_read_only(method: str, url: str) -> None:
    """Raise ScadaWriteBlocked unless this is a documented GET read."""
    method = (method or "").upper()
    raw = (url or "").strip()
    if "://" in raw:
        parts = urlsplit(raw)
        path, query = parts.path or "/", parts.query
    else:
        path, _, query = raw.partition("?")
    if not path.startswith("/"):
        path = "/" + path
    if method != "GET":
        raise ScadaWriteBlocked(f"{method or 'empty'} is not a read")
    if _FORBIDDEN_SEGMENT.search(path) or _FORBIDDEN_QUERY.search(query):
        raise ScadaWriteBlocked("SCADA command, setpoint, or write is refused")
    if not any(pattern.match(path) for pattern in _ALLOWED_PATHS):
        raise ScadaWriteBlocked("SCADA path is not on the read-only list")
    for key, _value in parse_qsl(query, keep_blank_values=True):
        if key.lower() in {"action", "cmd", "command", "setpoint", "write", "start", "stop"}:
            raise ScadaWriteBlocked("SCADA query is not a read")


def extract_live(row: dict) -> dict | None:
    """Pull live values out of a station object. Renewal bookkeeping is ignored."""
    found: dict[str, Any] = {}

    def take(key: str, value: Any) -> None:
        if isinstance(value, (dict, list)):
            return
        if value is None or value == "":
            return
        found[key] = value

    def walk(obj: Any) -> None:
        if isinstance(obj, dict):
            for key, value in obj.items():
                low = str(key).lower()
                if low in _LIVE_OBJECTS and isinstance(value, dict):
                    for inner_key, inner_value in value.items():
                        take(str(inner_key), inner_value)
                    continue
                if low in _LIVE_KEYS:
                    if isinstance(value, list):
                        found[str(key)] = value[:10]
                    else:
                        take(str(key), value)
                    continue
                if low in {"years", "quote", "renewal_refs", "suggestion", "renewal_quote", "duplicates"}:
                    continue
                if isinstance(value, dict):
                    walk(value)
        elif isinstance(obj, list):
            for item in obj[:20]:
                if isinstance(item, dict):
                    walk(item)

    if isinstance(row, dict):
        walk(row)
    return found or None


def _account_summary(row: dict) -> dict:
    return {
        "client": row.get("client") or row.get("client_name") or "",
        "site": row.get("site") or "",
        "state": row.get("state") or "",
        "next_due_on": row.get("next_due_on") or "",
        "active": row.get("active"),
        "product": row.get("product") or "",
    }


def _blob(row: dict) -> str:
    parts = [
        row.get("client"), row.get("client_name"), row.get("site"),
        row.get("product"), row.get("name"), row.get("system"),
    ]
    return " ".join(str(p) for p in parts if p).lower()


def match_stations(rows: list[dict], station: str) -> list[dict]:
    query = (station or "").strip().lower()
    if not query:
        return []
    hits = [row for row in rows if query in _blob(row) or (_blob(row) and _blob(row) in query)]
    if hits:
        return hits
    words = [w for w in re.findall(r"[a-z0-9]+", query) if len(w) > 2]
    if not words:
        return []
    return [row for row in rows if all(word in _blob(row) for word in words)]


def interpret_pumps_payload(payload: Any, station: str) -> dict:
    rows = []
    if isinstance(payload, dict):
        raw = payload.get("scada")
        if isinstance(raw, list):
            rows = [row for row in raw if isinstance(row, dict)]
    matched = match_stations(rows, station)
    live = []
    for row in matched:
        readings = extract_live(row)
        if readings:
            live.append({"account": _account_summary(row), "readings": readings})
    if not matched:
        note = (
            f"No SCADA row matched {station.strip() or 'that station'}. "
            "Do not invent a pressure, flow, or alarm."
        )
    elif live:
        note = (
            "Live values came from the Pumps agent SCADA payload. "
            "Read only. Do not start, stop, or change a setpoint."
        )
    else:
        note = (
            "GET /pumps/api/agent/scada returned the renewal list only "
            "(client, due date, renewal state). It has no live pressure, flow, amps, "
            "alarms, or online/offline for this station. Do not invent a reading. "
            "Direct Netbiter Argos is not connected."
        )
    return {
        "provider": "pumps",
        "station": station.strip(),
        "matched": [_account_summary(row) for row in matched[:5]],
        "has_live_readings": bool(live),
        "readings": live[0]["readings"] if len(live) == 1 else ([item["readings"] for item in live] or None),
        "direct_netbiter": "not_connected",
        "read_only": True,
        "note": note,
    }


class ScadaProvider(Protocol):
    name: str

    async def station_live(self, station: str) -> dict:
        """Read-only snapshot for one station. Never commands the site."""


class PumpsAgentScadaProvider:
    name = "pumps"

    def __init__(self, pumps: PumpsClient):
        self.pumps = pumps

    async def station_live(self, station: str) -> dict:
        # The station name is not put on the URL, so a name like "start" cannot
        # turn into a command. The only call is the renewal/read endpoint.
        assert_read_only("GET", "/pumps/api/agent/scada")
        payload = await self.pumps.scada()
        return interpret_pumps_payload(payload, station)


class ArgosError(Exception):
    pass


def _first(row: dict, *keys: str) -> Any:
    for key in keys:
        value = row.get(key)
        if value is not None and value != "":
            return value
    return None


def _items(payload: Any) -> list[dict]:
    """Argos lists come bare or wrapped. Return the dict rows either way."""
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        for key in ("data", "items", "result", "results", "systems", "alarms", "values", "parameters", "list"):
            inner = payload.get(key)
            if isinstance(inner, list):
                return [row for row in inner if isinstance(row, dict)]
    return []


try:
    from zoneinfo import ZoneInfo

    _LOCAL = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover - no tz database
    _LOCAL = timezone.utc


def _when(value: Any) -> str:
    """Epoch seconds or milliseconds become local time. Strings pass through."""
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.strip().isdigit()):
        number = float(value)
        if number > 1e11:
            number /= 1000.0
        try:
            return datetime.fromtimestamp(number, _LOCAL).strftime("%Y-%m-%d %H:%M %Z")
        except (OverflowError, OSError, ValueError):
            return ""
    return str(value)[:40]


def _norm(text: Any) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", str(text or "").lower()))


# Words that say nothing about which property a station is.
_GENERIC = frozenset({
    "the", "and", "of", "at", "hoa", "poa", "coa", "inc", "llc", "assn", "association",
    "pump", "pumps", "station", "stations", "irrigation", "ps", "lift", "well", "wells",
    "club", "country", "golf", "village", "villas", "condo", "condominium", "community",
    "master", "main", "north", "south", "east", "west", "phase", "system", "site",
})


def parse_system_map(raw: str) -> dict[str, str]:
    """'Corsa HOA=123;Banyan Bay=456' or a JSON object -> {normalized name: id}."""
    raw = (raw or "").strip()
    if not raw:
        return {}
    pairs: list[tuple[str, str]] = []
    if raw.startswith("{"):
        try:
            data = json.loads(raw)
        except ValueError:
            data = {}
        if isinstance(data, dict):
            pairs = [(str(k), str(v)) for k, v in data.items()]
    else:
        for chunk in re.split(r"[;\n]", raw):
            name, sep, system_id = chunk.partition("=")
            if sep:
                pairs.append((name, system_id))
    return {_norm(name): sid.strip() for name, sid in pairs if _norm(name) and sid.strip()}


def _system_row(row: dict) -> dict | None:
    system_id = _first(row, "id", "systemId", "systemID", "system_id")
    if system_id is None:
        return None
    status = _first(row, "status", "systemStatus", "connectionStatus", "communicationStatus", "state")
    online = _first(row, "online", "isOnline", "connected")
    if online is None and isinstance(status, str):
        low = status.lower()
        if "offline" in low or "lost" in low or "disconnect" in low:
            online = False
        elif "online" in low or low in {"ok", "connected", "normal"}:
            online = True
    alarm = _first(row, "alarmStatus", "alarmState", "activeAlarms", "activeAlarmCount", "alarmCount")
    project = row.get("project") if isinstance(row.get("project"), dict) else {}
    return {
        "id": str(system_id),
        "name": str(_first(row, "name", "systemName", "displayName", "description") or system_id),
        "status": status if isinstance(status, (str, int, float, bool)) else None,
        "online": online if isinstance(online, bool) else None,
        "alarm": alarm if isinstance(alarm, (str, int, float, bool)) else None,
        "last_contact": _when(_first(row, "lastContact", "lastContactTime", "lastSeen", "lastUpdated", "lastUpdate")),
        "project": _first(row, "projectName") or _first(project, "name") or "",
    }


def _reading_row(row: dict) -> dict | None:
    value = _first(row, "value", "currentValue", "lastValue", "val")
    if isinstance(value, dict):
        value = _first(value, "value", "val")
    if value is None or isinstance(value, (dict, list)):
        return None
    name = _first(row, "name", "parameterName", "displayName", "label", "description", "parameter", "id")
    out = {"name": str(name or "?")[:60], "value": value}
    unit = _first(row, "unit", "units", "engineeringUnit")
    if unit and not isinstance(unit, (dict, list)):
        out["unit"] = str(unit)[:16]
    when = _when(_first(row, "timestamp", "time", "updated", "lastUpdated", "date"))
    if when:
        out["time"] = when
    return out


def _alarm_row(row: dict) -> dict:
    active = _first(row, "active", "isActive")
    if active is None:
        state = str(_first(row, "state", "status") or "").lower()
        if state:
            active = "inactive" not in state and "cleared" not in state and "active" in state
    out = {
        "alarm": str(_first(row, "parameterName", "name", "alarmName", "description", "message", "text", "type") or "alarm")[:80],
        "active": active if isinstance(active, bool) else None,
        "acked": _first(row, "acked", "acknowledged", "isAcked", "isAcknowledged"),
        "severity": _first(row, "severity", "priority", "level", "alarmLevel"),
        "raised": _when(_first(row, "activeTimestamp", "activeTime", "startTime", "timestamp", "raised", "time")),
        "cleared": _when(_first(row, "inactiveTimestamp", "inactiveTime", "endTime", "cleared")),
    }
    message = _first(row, "message", "text", "alarmText")
    if message and str(message)[:80] != out["alarm"]:
        out["detail"] = str(message)[:160]
    value = _first(row, "value", "triggerValue", "activeValue")
    if value is not None and not isinstance(value, (dict, list)):
        out["value"] = value
    return {k: v for k, v in out.items() if v not in (None, "")}


class NetbiterArgosProvider:
    """Read-only HMS Netbiter Argos client.

    With no access key it sends nothing and says so. With a key, it reads the
    station list, live values and alarms. Every request passes assert_read_only
    first; the key is sent as the accesskey query parameter and never logged or
    returned.
    """

    name = "netbiter"

    def __init__(
        self,
        access_key: str = "",
        *,
        base_url: str = NETBITER_BASE_URL,
        system_map: str = "",
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
        timeout_s: float = 8.0,
    ):
        self._key = (access_key or "").strip()
        self.base_url = (base_url or NETBITER_BASE_URL).rstrip("/")
        self.system_map = parse_system_map(system_map)
        self.clock = clock
        self.http_calls: list[tuple[str, str]] = []
        self._transport = transport
        self._timeout = timeout_s
        self._client: httpx.AsyncClient | None = None
        self._systems: list[dict] | None = None
        self._systems_at = 0.0

    @property
    def configured(self) -> bool:
        return bool(self._key)

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _redact(self, text: str) -> str:
        return text.replace(self._key, "***") if self._key else text

    async def request(self, method: str, url: str, params: dict | None = None) -> Any:
        """The only HTTP exit. Refuses anything that is not a listed GET read."""
        path = url if url.startswith(NETBITER_PREFIX) else NETBITER_PREFIX + "/" + url.lstrip("/")
        query = "&".join(f"{k}={v}" for k, v in (params or {}).items())
        assert_read_only(method, path + ("?" + query if query else ""))
        if not self._key:
            raise ScadaNotConfigured("NETBITER_ACCESS_KEY is not set")
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self.base_url, timeout=self._timeout, transport=self._transport,
                headers={"Accept": "application/json"},
            )
        self.http_calls.append(("GET", path))
        try:
            response = await self._client.get(path, params={**(params or {}), "accesskey": self._key})
        except httpx.HTTPError as exc:
            raise ArgosError("Argos could not be reached: " + self._redact(type(exc).__name__)) from None
        if response.status_code in (401, 403):
            raise ArgosError("Argos rejected the access key")
        if response.status_code == 404:
            raise ArgosError("Argos has no such station or data")
        if response.status_code == 429:
            raise ArgosError("Argos is rate limiting. Try again in a minute")
        if response.status_code >= 400:
            raise ArgosError(f"Argos answered {response.status_code}")
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError:
            raise ArgosError("Argos sent something that is not JSON") from None

    async def systems(self) -> list[dict]:
        if self._systems is not None and self.clock() - self._systems_at < 300:
            return self._systems
        rows = [r for r in (_system_row(row) for row in _items(await self.request("GET", "/system"))) if r]
        self._systems, self._systems_at = rows, self.clock()
        return rows

    def resolve(self, systems: list[dict], station: str) -> list[dict]:
        query = _norm(station)
        if not query:
            return []
        by_id = {s["id"]: s for s in systems}
        mapped = self.system_map.get(query)
        if mapped is None:
            mapped = next((sid for name, sid in self.system_map.items() if name in query or query in name), None)
        if mapped is not None:
            if mapped in by_id:
                return [by_id[mapped]]
            return [{"id": mapped, "name": station.strip(), "status": None, "online": None, "alarm": None,
                     "last_contact": "", "project": ""}]
        named = [(s, _norm(s["name"])) for s in systems]
        tiers = [
            [s for s, n in named if n == query],
            [s for s, n in named if n and (query in n or n in query)],
        ]
        words = [w for w in query.split() if len(w) > 2]
        if words:
            tiers.append([s for s, n in named if all(w in n.split() for w in words)])
        key_words = [w for w in words if w not in _GENERIC]
        if key_words:
            tiers.append([s for s, n in named if any(w in n.split() for w in key_words)])
        for tier in tiers:
            if tier:
                return tier
        return []

    async def overview(self) -> dict:
        """Every station's status in one read. Offline and alarming ones first."""
        if not self._key:
            return self._not_configured("")
        try:
            systems = await self.systems()
        except (ArgosError, ScadaWriteBlocked) as exc:
            return self._failed("", str(exc))

        def trouble(s: dict) -> int:
            if s["online"] is False:
                return 0
            if s["alarm"] not in (None, 0, "0", False, "", "none", "None", "NONE", "ok", "OK"):
                return 1
            return 2

        ranked = sorted(systems, key=lambda s: (trouble(s), s["name"].lower()))
        return {
            "provider": "netbiter",
            "configured": True,
            "stations": [{k: v for k, v in s.items() if v not in (None, "")} for s in ranked[:60]],
            "station_count": len(systems),
            "offline": [s["name"] for s in systems if s["online"] is False][:20],
            "read_only": True,
            "note": "Argos station list read just now. Read only. Use station_live for one station's values and alarms.",
        }

    async def station_live(self, station: str) -> dict:
        station = (station or "").strip()
        if not self._key:
            return self._not_configured(station)
        try:
            systems = await self.systems()
        except (ArgosError, ScadaWriteBlocked) as exc:
            return self._failed(station, str(exc))
        hits = self.resolve(systems, station)
        if not hits:
            return {
                **self._base(station),
                "has_live_readings": False,
                "readings": None,
                "note": (
                    f"No Argos station matched {station or 'that name'}. Do not invent a reading. "
                    "Ask which station, or call scada_overview for the list."
                ),
            }
        if len(hits) > 1:
            return {
                **self._base(station),
                "has_live_readings": False,
                "readings": None,
                "candidates": [s["name"] for s in hits[:8]],
                "note": "Several Argos stations match. Ask the tech which one, then call station_live with that name.",
            }
        system = hits[0]
        sid = system["id"]
        live_raw, alarm_raw = await asyncio.gather(
            self.request("GET", f"/system/{sid}/live"),
            self.request("GET", f"/system/{sid}/alarm", {"limitrows": 20}),
            return_exceptions=True,
        )
        problems = []
        readings: list[dict] = []
        if isinstance(live_raw, BaseException):
            problems.append("live values: " + str(live_raw))
        else:
            readings = [r for r in (_reading_row(row) for row in _items(live_raw)) if r][:40]
        alarms: list[dict] = []
        if isinstance(alarm_raw, BaseException):
            problems.append("alarms: " + str(alarm_raw))
        else:
            alarms = [_alarm_row(row) for row in _items(alarm_raw)]
        active = [a for a in alarms if a.get("active") is True]
        recent = [a for a in alarms if a.get("active") is not True][:8]
        note = "Read from Argos just now. Read only: never start, stop, reset, acknowledge, or change a setpoint."
        if not readings:
            note += " Argos returned no live values for this station, so do not quote a number."
        if problems:
            note += " Could not read " + "; ".join(problems) + "."
        return {
            **self._base(station),
            "system": {k: v for k, v in system.items() if v not in (None, "")},
            "has_live_readings": bool(readings),
            "readings": readings or None,
            "active_alarms": active,
            "recent_alarms": recent,
            "note": note,
        }

    def _base(self, station: str) -> dict:
        return {"provider": "netbiter", "station": station, "configured": True, "read_only": True}

    def _failed(self, station: str, reason: str) -> dict:
        return {
            **self._base(station),
            "has_live_readings": False,
            "readings": None,
            "error": self._redact(reason)[:200],
            "note": "Argos could not be read. Tell the tech you do not have a live number. Do not invent one.",
        }

    def _not_configured(self, station: str) -> dict:
        return {
            "provider": "netbiter",
            "station": station,
            "configured": False,
            "login_attempted": False,
            "has_live_readings": False,
            "readings": None,
            "read_only": True,
            "direct_netbiter": "not_connected",
            "note": (
                "Argos is not connected (no access key is set), so no reading was fetched. "
                "Do not invent one. " + NETBITER_CREDENTIALS_NOTE
            ),
        }


def build_scada(
    provider_name: str,
    pumps: PumpsClient,
    *,
    netbiter_key: str = "",
    netbiter_base_url: str = NETBITER_BASE_URL,
    netbiter_system_map: str = "",
    transport: httpx.AsyncBaseTransport | None = None,
) -> ScadaProvider:
    """'' picks Argos when a key is set, else the Pumps list."""
    name = (provider_name or "").strip().lower() or ("netbiter" if netbiter_key else "pumps")
    if name == "pumps":
        return PumpsAgentScadaProvider(pumps)
    if name in ("netbiter", "argos"):
        return NetbiterArgosProvider(
            netbiter_key, base_url=netbiter_base_url, system_map=netbiter_system_map, transport=transport,
        )
    raise ValueError(f"Unknown SCADA_PROVIDER {provider_name!r}. Use 'netbiter' (Argos) or 'pumps'.")
