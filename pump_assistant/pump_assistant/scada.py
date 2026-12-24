"""Read-only station SCADA.

PumpsAgentScadaProvider calls GET /pumps/api/agent/scada and returns live
readings only when that payload actually has them. The Office App's response is
the renewal list (client, due date, quote). Stations Pump Manager has posted an
Argos snapshot for also carry `live`, `captured_at` and `source`. A snapshot is
a cached copy, not a feed: every reading comes back with its time, its age, and
`stale` once it is older than SCADA_SNAPSHOT_STALE_MINUTES (90 by default).

NetbiterArgosProvider is a stub. It does not log in and does not open a socket.
A later version can call HMS's REST API through assert_read_only, which refuses
every write, start, stop, setpoint, and command.
"""

from __future__ import annotations

import asyncio
import difflib
import logging
import re
from datetime import datetime, timezone
from typing import Any, Callable, Protocol
from urllib.parse import parse_qsl, urlsplit

import httpx

from pump_assistant.pumps_api import PumpsClient

log = logging.getLogger(__name__)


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

# What a future direct Argos connection would need. No login is implemented.
NETBITER_CREDENTIALS_NOTE = (
    "A direct HMS Netbiter Argos provider is not connected and this service does not log in. "
    "When it is added it needs an Argos API access key (Account → External data access → Add) "
    "scoped to the WetTech project or specific systems, with Read data on and Write data, "
    "Remote access, and Ack alarms off. The key is about 32 characters, sent as accesskey, "
    "and must not be a person's password. Also required: each station's Argos system id "
    "(Management → All systems) mapped to the property name. "
    "Base URL https://api.netbiter.net, prefix /operation/v1/rest/json, HTTPS port 443. "
    "Reads only: system info, live values, log history, and alarms. "
    "Reserved env names, left unset: NETBITER_ACCESS_KEY and NETBITER_SYSTEM_MAP."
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
                        if isinstance(inner_value, list):
                            # alarms / faults: an empty list is a reading too (none active).
                            found[str(inner_key)] = inner_value[:10]
                        else:
                            take(str(inner_key), inner_value)
                    continue
                if low in _LIVE_KEYS:
                    if isinstance(value, list):
                        found[str(key)] = value[:10]
                    else:
                        take(str(key), value)
                    continue
                if low in {"years", "quote", "renewal_refs", "suggestion", "renewal_quote", "duplicates",
                           "captured_at", "source"}:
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


# Words that differ between how Jobber and Argos name the same place ("Sim Lakes HOA" vs "Sim Lakes Pump Station").
_NAME_FILLER = {"the", "hoa", "poa", "cdd", "coa", "association", "assn", "community", "inc", "llc", "co", "of",
                "and", "pump", "pumps", "station", "lift", "booster", "irrigation", "well", "site", "property",
                "condo", "condominium", "condominiums", "club", "master"}


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) > 2]


def match_stations_how(rows: list[dict], station: str) -> tuple[list[dict], str]:
    """Rows for a station, and how they matched: "name", "words", "alternate" (filler words dropped or a close
    spelling), or "" when nothing matched."""
    query = (station or "").strip().lower()
    if not query:
        return [], ""
    hits = [row for row in rows if query in _blob(row) or (_blob(row) and _blob(row) in query)]
    if hits:
        return hits, "name"
    words = _words(query)
    if not words:
        return [], ""
    hits = [row for row in rows if all(word in _blob(row) for word in words)]
    if hits:
        return hits, "words"
    core = [w for w in words if w not in _NAME_FILLER] or words

    def close(word: str, blob_words: list[str]) -> bool:
        return word in blob_words or bool(difflib.get_close_matches(word, blob_words, n=1, cutoff=0.85))

    hits = [row for row in rows if all(close(w, _words(_blob(row))) for w in core)]
    return (hits[:3], "alternate") if hits else ([], "")


def match_stations(rows: list[dict], station: str) -> list[dict]:
    return match_stations_how(rows, station)[0]


DEFAULT_STALE_MINUTES = 90.0


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        when = datetime.fromisoformat(value.strip().replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError:
        return None
    return when.replace(tzinfo=timezone.utc) if when.tzinfo is None else when.astimezone(timezone.utc)


def freshness(row: dict, *, stale_minutes: float, now: datetime) -> dict:
    """When a cached reading was taken. Unknown time counts as stale: it cannot be shown to be recent."""
    captured = row.get("captured_at") if isinstance(row, dict) else None
    when = _parse_time(captured)
    age = None if when is None else max(0.0, (now - when).total_seconds() / 60.0)
    return {
        "captured_at": captured if isinstance(captured, str) and captured else None,
        "source": (row.get("source") if isinstance(row, dict) else None) or ("argos-snapshot" if captured else None),
        "age_minutes": None if age is None else round(age),
        "stale": age is None or age > stale_minutes,
    }


def _age_text(item: dict) -> str:
    if item["age_minutes"] is None:
        return "at an unknown time"
    minutes = item["age_minutes"]
    if minutes < 90:
        ago = f"{minutes} minute{'s' if minutes != 1 else ''} ago"
    elif minutes < 48 * 60:
        ago = f"about {round(minutes / 60)} hours ago"
    else:
        ago = f"about {round(minutes / 1440)} days ago"
    return f"at {item['captured_at']} ({ago})"


def interpret_pumps_payload(
    payload: Any,
    station: str,
    *,
    stale_minutes: float = DEFAULT_STALE_MINUTES,
    now: datetime | None = None,
) -> dict:
    now = now or _utcnow()
    rows = []
    if isinstance(payload, dict):
        raw = payload.get("scada")
        if isinstance(raw, list):
            rows = [row for row in raw if isinstance(row, dict)]
    matched, how = match_stations_how(rows, station)
    live = []
    for row in matched:
        readings = extract_live(row)
        if readings:
            live.append({
                "account": _account_summary(row),
                "readings": readings,
                **freshness(row, stale_minutes=stale_minutes, now=now),
            })
    report = {
        "provider": "pumps",
        "station": station.strip(),
        "matched": [_account_summary(row) for row in matched[:5]],
        "has_live_readings": bool(live),
        "readings": live[0]["readings"] if len(live) == 1 else ([item["readings"] for item in live] or None),
        "real_time": False,
        "direct_netbiter": "not_connected",
        "read_only": True,
        "match": how or "none",
    }
    if len(live) == 1:
        report.update({k: live[0][k] for k in ("captured_at", "source", "age_minutes", "stale")})
    elif live:
        report["stations"] = [
            {"station": item["account"]["client"], "readings": item["readings"],
             **{k: item[k] for k in ("captured_at", "source", "age_minutes", "stale")}}
            for item in live
        ]
        report["stale"] = any(item["stale"] for item in live)
    if not matched:
        report["note"] = (
            f"No SCADA row matched {station.strip() or 'that station'}, even by a similar name. Tell the tech "
            "plainly you couldn't match this site in SCADA. Do not invent a pressure, flow, or alarm."
        )
    elif live:
        notes = []
        for item in live:
            line = f"{item['account']['client']}: Argos snapshot taken {_age_text(item)}"
            if item["age_minutes"] is None:
                line += ", so its age is unknown: say \"SCADA age unknown\" and go by what the tech sees; don't call it stale"
            elif item["stale"]:
                line += f", which is stale (older than {stale_minutes:g} minutes) and may have changed"
            else:
                line += (", which is recent: give its age, never call it stale, and if it disagrees with the tech "
                         "say SCADA doesn't match what they see")
            notes.append(line + ".")
        report["note"] = (
            " ".join(notes) + " This is a cached snapshot from Pump Manager, not a real-time reading. "
            "Always tell the tech how old it is. Read only. Do not start, stop, or change a setpoint."
        )
        if how == "alternate":
            names = ", ".join(sorted({item["account"]["client"] for item in live if item["account"]["client"]}))
            report["note"] += (f" The name didn't match exactly; this is the closest SCADA name ({names}). Say so "
                               "and ask the tech to confirm it's the same site.")
    else:
        report["note"] = (
            "GET /pumps/api/agent/scada returned the renewal list only "
            "(client, due date, renewal state). It has no live pressure, flow, amps, "
            "alarms, or online/offline for this station. Do not invent a reading. "
            "Direct Netbiter Argos is not connected."
        )
    return report


class ScadaProvider(Protocol):
    name: str

    async def station_live(self, station: str) -> dict:
        """Read-only snapshot for one station. Never commands the site."""


class PumpsAgentScadaProvider:
    name = "pumps"

    def __init__(
        self,
        pumps: PumpsClient,
        *,
        stale_minutes: float = DEFAULT_STALE_MINUTES,
        clock: Callable[[], datetime] = _utcnow,
    ):
        self.pumps = pumps
        self.stale_minutes = stale_minutes
        self.clock = clock

    async def prefetch(self) -> Any:
        """Fetch the SCADA list now (read only) so a job lookup can run beside it."""
        assert_read_only("GET", "/pumps/api/agent/scada")
        return await self.pumps.scada()

    async def station_live(self, station: str) -> dict:
        # The station name is not put on the URL, so a name like "start" cannot
        # turn into a command. The only call is the renewal/read endpoint.
        payload = await self.prefetch()
        return interpret_pumps_payload(payload, station, stale_minutes=self.stale_minutes, now=self.clock())


class NetbiterArgosProvider:
    """Stub. station_live does not log in and does not call request()."""

    name = "netbiter"
    configured = False

    def __init__(self):
        self.http_calls: list[tuple[str, str]] = []

    async def station_live(self, station: str) -> dict:
        return {
            "provider": "netbiter",
            "station": (station or "").strip(),
            "configured": False,
            "login_attempted": False,
            "has_live_readings": False,
            "readings": None,
            "read_only": True,
            "direct_netbiter": "not_connected",
            "note": (
                "Direct HMS Netbiter Argos is not connected. No access key, username, "
                "or password was sent, and no reading was fetched. Do not invent one. "
                + NETBITER_CREDENTIALS_NOTE
            ),
        }

    async def request(self, method: str, url: str) -> None:
        """Future HTTP exit. Refuses writes. This version still sends nothing."""
        assert_read_only(method, url)
        raise ScadaNotConfigured("Netbiter Argos login is not implemented")


def build_scada(
    provider_name: str,
    pumps: PumpsClient,
    *,
    stale_minutes: float = DEFAULT_STALE_MINUTES,
) -> ScadaProvider:
    name = (provider_name or "pumps").strip().lower()
    if name == "pumps":
        return PumpsAgentScadaProvider(pumps, stale_minutes=stale_minutes)
    if name == "netbiter":
        return NetbiterArgosProvider()
    raise ValueError(
        f"Unknown SCADA_PROVIDER {provider_name!r}. This version has 'pumps' and the 'netbiter' stub."
    )


# ── Active-job watching on our Mac mini (read only) ─────────────────────────
# While a tech is on a job that has a SCADA station, the Mac mini's watcher keeps that station's Argos snapshot
# fresh (about every 15 s) and posts it to the Office App, where answers already read it. Pump Assistant only
# ever tells the watcher which station to watch or stop watching. Nothing here can command a pump.
WATCH_PATHS = ("/scada/watch", "/scada/unwatch")


def stations_for(report: dict | None, limit: int = 3) -> list[str]:
    """The Office's names for the SCADA stations a job matched, or [] when it has none (most jobs)."""
    if not isinstance(report, dict):
        return []
    names: list[str] = []
    for row in report.get("matched") or []:
        name = " ".join(str((row or {}).get("client") or (row or {}).get("site") or "").split())[:120]
        if name and name not in names:
            names.append(name)
    return names[:limit]


class StationWatcher:
    """Tells the Mac mini's SCADA watcher to keep a station fresh. Never raises, never waits long: 3 s at most,
    and failures are logged (without the key) so job loading and answers carry on with the cached snapshot."""

    def __init__(self, url: str, key: str, *, timeout_s: float = 3.0, transport: httpx.AsyncBaseTransport | None = None):
        self.url = (url or "").strip().rstrip("/")
        self._key = (key or "").strip()
        self._client = httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(timeout_s, connect=timeout_s))
        self._tasks: set[asyncio.Task] = set()

    @property
    def configured(self) -> bool:
        return bool(self.url and self._key)

    async def aclose(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        await self._client.aclose()

    async def watch_station(self, station: str, ttl_seconds: int = 300) -> bool:
        ttl = max(30, min(int(ttl_seconds or 300), 900))
        return await self._post("/scada/watch", {"station": station, "ttl_seconds": ttl})

    async def unwatch_station(self, station: str) -> bool:
        return await self._post("/scada/unwatch", {"station": station})

    def fire(self, method: str, stations: list[str], **kwargs) -> None:
        """Run watch_station/unwatch_station for each station in the background (fire and forget)."""
        if not self.configured or not stations:
            return
        call = {"watch": self.watch_station, "unwatch": self.unwatch_station}[method]
        for station in stations:
            task = asyncio.ensure_future(call(station, **kwargs))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def _post(self, path: str, body: dict) -> bool:
        if path not in WATCH_PATHS or set(body) - {"station", "ttl_seconds"}:
            raise ScadaWriteBlocked("Only station watch/unwatch notices go to the SCADA watcher")
        station = " ".join(str(body.get("station") or "").split())[:120]
        if not self.configured or not station:
            return False
        try:
            response = await self._client.post(self.url + path, json={**body, "station": station},
                                               headers={"Authorization": f"Bearer {self._key}"})
        except Exception as exc:  # timeout, Mac asleep, Caddy down: the cached snapshot still answers
            log.warning("SCADA watcher %s for %s failed (%s); using the Office snapshot", path, station,
                        type(exc).__name__)
            return False
        if response.status_code >= 300:
            log.warning("SCADA watcher %s for %s answered %d; using the Office snapshot", path, station,
                        response.status_code)
            return False
        log.info("SCADA watcher %s %s", path.rsplit("/", 1)[-1], station)
        return True
