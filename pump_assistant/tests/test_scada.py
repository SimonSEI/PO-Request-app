import asyncio

import httpx
import pytest

from pump_assistant.pumps_api import PumpsClient
from pump_assistant.scada import (
    NetbiterArgosProvider,
    PumpsAgentScadaProvider,
    ScadaWriteBlocked,
    assert_read_only,
    build_scada,
    extract_live,
)


RENEWAL = {
    "success": True,
    "scada": [{
        "client": "Autumn Woods",
        "site": "",
        "state": "current",
        "next_due_on": "2027-03-01",
        "active": 1,
        "product": "cellular",
        "years": {"2026": "35900"},
    }],
}


def test_guard_blocks_commands_and_allows_reads():
    blocked = [
        ("POST", "/pumps/api/agent/scada"),
        ("PUT", "/operation/v1/rest/json/system/12"),
        ("PATCH", "/operation/v1/rest/json/system/12"),
        ("DELETE", "/operation/v1/rest/json/system/12"),
        ("GET", "/operation/v1/rest/json/system/12/command/start"),
        ("GET", "/operation/v1/rest/json/system/12/stop"),
        ("GET", "/operation/v1/rest/json/system/12/setpoint"),
        ("GET", "/operation/v1/rest/json/system/12/control"),
        ("GET", "/operation/v1/rest/json/system/12/ack"),
        ("GET", "/operation/v1/rest/json/system/12/acknowledge"),
        ("GET", "/operation/v1/rest/json/system/12/write"),
        ("GET", "/operation/v1/rest/json/system/12/override"),
        ("GET", "/operation/v1/rest/json/system/12/reset"),
        ("POST", "/operation/v1/rest/json/system/12/live"),
        ("GET", "/operation/v1/rest/json/system/12/live?setpoint=60"),
        ("GET", "/operation/v1/rest/json/system/12/live?action=start"),
        ("GET", "/pumps/api/agent/actions"),
        ("GET", "/operation/v1/rest/json/system/12/parameters/set"),
    ]
    for method, url in blocked:
        with pytest.raises(ScadaWriteBlocked):
            assert_read_only(method, url)
    for url in (
        "/pumps/api/agent/scada",
        "/operation/v1/rest/json/system",
        "/operation/v1/rest/json/system/12",
        "/operation/v1/rest/json/system/12/log/7",
        "/operation/v1/rest/json/system/12/alarms",
        "/operation/v1/rest/json/system/12/live",
        "/operation/v1/rest/json/system/12/live/data",
        "/operation/v1/rest/json/updated/alarms",
        "https://api.netbiter.net/operation/v1/rest/json/system/12/log/7?accesskey=hidden&limitrows=24",
    ):
        assert_read_only("GET", url)


def test_pumps_payload_without_readings_does_not_invent_them():
    report = __import__("pump_assistant.scada", fromlist=["interpret_pumps_payload"]).interpret_pumps_payload(
        RENEWAL, "Autumn Woods"
    )
    assert report["has_live_readings"] is False
    assert report["readings"] is None
    assert report["read_only"] is True
    assert "do not invent" in report["note"].lower()
    assert report["matched"][0]["client"] == "Autumn Woods"
    assert extract_live(RENEWAL["scada"][0]) is None


def test_pumps_payload_returns_readings_when_present():
    payload = {"scada": [{
        "client": "Banyan Bay",
        "state": "current",
        "readings": {"pressure_psi": 62, "flow_gpm": 118, "alarm": ""},
        "online": True,
    }]}
    report = __import__("pump_assistant.scada", fromlist=["interpret_pumps_payload"]).interpret_pumps_payload(
        payload, "start the pump at Banyan Bay"
    )
    assert report["has_live_readings"] is True
    assert report["readings"]["pressure_psi"] == 62
    assert report["readings"]["online"] is True
    assert "alarm" not in report["readings"]


def test_station_live_only_gets_the_scada_list_even_if_the_name_is_a_command():
    seen = []

    def handler(request):
        seen.append((request.method, request.url.path))
        return httpx.Response(200, json=RENEWAL)

    pumps = PumpsClient("https://pumps.test", "pump-secret-key", transport=httpx.MockTransport(handler))
    provider = PumpsAgentScadaProvider(pumps)

    async def run():
        report = await provider.station_live("start")
        assert report["has_live_readings"] is False
        await provider.station_live("setpoint 60 Autumn Woods")

    asyncio.run(run())
    # The payload is cached for a few seconds; both reads stay GET /scada with no station name on the URL.
    assert seen == [("GET", "/pumps/api/agent/scada")]


def test_netbiter_stub_does_not_log_in_or_send():
    provider = NetbiterArgosProvider()

    async def run():
        report = await provider.station_live("Autumn Woods")
        assert report["login_attempted"] is False
        assert report["has_live_readings"] is False
        assert provider.http_calls == []
        with pytest.raises(ScadaWriteBlocked):
            await provider.request("POST", "/operation/v1/rest/json/system/1/command/start")
        with pytest.raises(Exception):
            await provider.request("GET", "/operation/v1/rest/json/system/1/live")
        assert provider.http_calls == []

    asyncio.run(run())


def test_unknown_provider_is_rejected():
    with pytest.raises(ValueError):
        build_scada("argos-admin", PumpsClient("https://pumps.test", "k"))


# ---------- Argos snapshots cached in the Office App ----------

from datetime import datetime, timezone  # noqa: E402

from pump_assistant.pumps_api import DisallowedAction  # noqa: E402
from pump_assistant.scada import interpret_pumps_payload  # noqa: E402

NOW = datetime(2026, 12, 11, 19, 0, tzinfo=timezone.utc)
SNAPSHOTS = {
    "success": True,
    "scada": [
        {**RENEWAL["scada"][0], "live": {"online": True, "running": True, "pressure_psi": 61.5, "flow_gpm": 118,
                                          "alarms": [], "notes": "from the Argos dashboard"},
         "captured_at": "2026-12-11T18:50:00Z", "source": "argos-snapshot"},
        {"client": "Banyan Bay", "state": "current", "live": {"online": False, "faults": ["VFD OC"]},
         "captured_at": "2026-12-11T17:00:00Z", "source": "argos-export"},
        {"client": "Lakewood North PS", "state": "snapshot_only", "live": {"amps": 31},
         "captured_at": "2026-12-11T18:29:00Z", "source": "argos-snapshot"},
        {"client": "Cypress Glen", "state": "current", "live": None, "captured_at": None, "source": None},
    ],
}


def test_fresh_snapshot_returns_readings_with_time_and_source():
    report = interpret_pumps_payload(SNAPSHOTS, "Autumn Woods", now=NOW)
    assert report["has_live_readings"] is True
    assert report["readings"]["pressure_psi"] == 61.5
    assert report["readings"]["alarms"] == []  # "no alarms" is a reading
    assert report["captured_at"] == "2026-12-11T18:50:00Z"
    assert report["source"] == "argos-snapshot"
    assert report["age_minutes"] == 10
    assert report["stale"] is False
    assert report["real_time"] is False
    assert "not a real-time reading" in report["note"]
    assert "10 minutes ago" in report["note"]
    assert "captured_at" not in report["readings"] and "source" not in report["readings"]


def test_old_snapshot_is_stale_and_says_so():
    report = interpret_pumps_payload(SNAPSHOTS, "Banyan Bay", now=NOW)
    assert report["readings"] == {"online": False, "faults": ["VFD OC"]}
    assert (report["stale"], report["age_minutes"], report["source"]) == (True, 120, "argos-export")
    assert "stale" in report["note"] and "about 2 hours ago" in report["note"]


def test_staleness_threshold_is_configurable_and_boundary_is_not_stale():
    at_31 = interpret_pumps_payload(SNAPSHOTS, "Lakewood North", now=NOW)  # default cutoff: 90 minutes
    assert (at_31["age_minutes"], at_31["stale"]) == (31, False)
    assert interpret_pumps_payload(SNAPSHOTS, "Lakewood North", now=NOW, stale_minutes=30)["stale"] is True
    assert interpret_pumps_payload(SNAPSHOTS, "Lakewood North", now=NOW, stale_minutes=45)["stale"] is False
    exactly = interpret_pumps_payload(SNAPSHOTS, "Autumn Woods", now=NOW, stale_minutes=10)
    assert exactly["stale"] is False


def test_reading_without_a_time_is_stale_and_no_snapshot_is_no_reading():
    payload = {"scada": [{"client": "Old Feed", "readings": {"pressure_psi": 40}}]}
    report = interpret_pumps_payload(payload, "Old Feed", now=NOW)
    assert report["has_live_readings"] is True
    assert (report["captured_at"], report["age_minutes"], report["stale"]) == (None, None, True)
    assert "unknown time" in report["note"]
    none = interpret_pumps_payload(SNAPSHOTS, "Cypress Glen", now=NOW)
    assert none["has_live_readings"] is False and none["readings"] is None
    assert "do not invent" in none["note"].lower()


def test_several_matches_each_carry_their_own_age():
    payload = {"scada": [
        {"client": "Lely North", "live": {"pressure_psi": 50}, "captured_at": "2026-12-11T18:55:00Z"},
        {"client": "Lely South", "live": {"pressure_psi": 52}, "captured_at": "2026-12-11T10:00:00Z"},
    ]}
    report = interpret_pumps_payload(payload, "Lely", now=NOW)
    ages = {s["station"]: (s["age_minutes"], s["stale"]) for s in report["stations"]}
    assert ages == {"Lely North": (5, False), "Lely South": (540, True)}
    assert report["stale"] is True


def test_provider_uses_its_clock_and_threshold_and_stays_a_single_get():
    seen = []

    def handler(request):
        seen.append((request.method, request.url.path))
        return httpx.Response(200, json=SNAPSHOTS)

    pumps = PumpsClient("https://pumps.test", "pump-secret-key", transport=httpx.MockTransport(handler))
    provider = PumpsAgentScadaProvider(pumps, stale_minutes=5, clock=lambda: NOW)
    report = asyncio.run(provider.station_live("Autumn Woods"))
    assert report["stale"] is True and report["age_minutes"] == 10
    assert seen == [("GET", "/pumps/api/agent/scada")]
    assert build_scada("pumps", pumps, stale_minutes=12).stale_minutes == 12


def test_the_assistant_cannot_post_snapshots_or_commands():
    with pytest.raises(ScadaWriteBlocked):
        assert_read_only("POST", "/pumps/api/agent/scada/snapshots")
    with pytest.raises(ScadaWriteBlocked):
        assert_read_only("GET", "/pumps/api/agent/scada/snapshots")
    pumps = PumpsClient("https://pumps.test", "k", transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})))
    with pytest.raises(DisallowedAction):
        asyncio.run(pumps._request("POST", "/pumps/api/agent/scada/snapshots", body={"station": "x", "live": {}}))


# ── Active-job watching on the Mac mini ──────────────────────────────────────
import dataclasses  # noqa: E402
import json  # noqa: E402
import time  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from pump_assistant.app import create_app  # noqa: E402
from pump_assistant.scada import StationWatcher, stations_for  # noqa: E402

WATCH_KEY = "mac-watch-secret-456"


def _office():
    def handler(request):
        path = request.url.path
        if path == "/pumps/api/agent/jobs/50":
            return httpx.Response(200, json={"job": {"id": 50, "client_name": "Autumn Woods", "site": "1 Oak Ln"}})
        if path == "/pumps/api/agent/jobs/41":
            return httpx.Response(200, json={"job": {"id": 41, "client_name": "Hodges Funeral Home", "site": "100 Main"}})
        if path == "/pumps/api/agent/scada":
            return httpx.Response(200, json=RENEWAL)
        return httpx.Response(404, json={"success": False})
    return httpx.MockTransport(handler)


def _mac(calls, mode="ok"):
    def handler(request):
        calls.append(request)
        if mode == "timeout":
            raise httpx.ReadTimeout("slow", request=request)
        if mode == "500":
            return httpx.Response(500, json={"error": "watcher crashed"})
        return httpx.Response(200, json={"ok": True})
    return httpx.MockTransport(handler)


def _watch_app(settings, calls, mode="ok", configured=True):
    if configured:
        settings = dataclasses.replace(settings, local_scada_url="https://mac.test/", local_scada_key=WATCH_KEY)
    application = create_app(settings, pumps_transport=_office(), local_scada_transport=_mac(calls, mode))
    token = application.state.auth.mint("Tech phone")
    return application, {"Authorization": "Bearer " + token}


def _settle(calls, want, seconds=2.0):
    """The watch is fire-and-forget: give the app's event loop a moment to send it."""
    end = time.monotonic() + seconds
    while len(calls) < want and time.monotonic() < end:
        time.sleep(0.02)
    time.sleep(0.05)


def test_opening_a_scada_job_asks_the_mac_to_watch_its_station(settings):
    calls = []
    application, auth = _watch_app(settings, calls)
    with TestClient(application) as client:
        assert client.get("/health").json()["local_scada_configured"] is True
        r = client.post("/api/scada/watch", json={"case_id": 50}, headers=auth)
        assert r.status_code == 200 and r.json() == {"watching": ["Autumn Woods"], "configured": True}
        _settle(calls, 1)
        # Loading the job's property context also starts (refreshes) the watch.
        assert client.get("/api/property", params={"case_id": 50}, headers=auth).status_code == 200
        _settle(calls, 2)
        assert client.post("/api/scada/unwatch", json={"case_id": 50}, headers=auth).json() == {"unwatched": ["Autumn Woods"]}
        _settle(calls, 3)
    assert [str(c.url) for c in calls] == ["https://mac.test/scada/watch"] * 2 + ["https://mac.test/scada/unwatch"]
    assert all(c.method == "POST" and c.headers["authorization"] == "Bearer " + WATCH_KEY for c in calls)
    assert json.loads(calls[0].content) == {"station": "Autumn Woods", "ttl_seconds": 300}
    assert json.loads(calls[2].content) == {"station": "Autumn Woods"}


def test_a_job_with_no_scada_station_never_reaches_the_mac(settings):
    calls = []
    application, auth = _watch_app(settings, calls)
    with TestClient(application) as client:
        assert client.post("/api/scada/watch", json={"case_id": 41}, headers=auth).json()["watching"] == []
        assert client.get("/api/property", params={"case_id": 41}, headers=auth).status_code == 200
        assert client.post("/api/scada/unwatch", json={"case_id": 41}, headers=auth).json() == {"unwatched": []}
        _settle(calls, 1, seconds=0.3)
    assert calls == []


@pytest.mark.parametrize("mode", ["timeout", "500"])
def test_a_slow_or_broken_watcher_never_fails_the_job(settings, mode, caplog):
    calls = []
    application, auth = _watch_app(settings, calls, mode=mode)
    with TestClient(application) as client:
        r = client.post("/api/scada/watch", json={"case_id": 50}, headers=auth)
        assert r.status_code == 200 and r.json()["watching"] == ["Autumn Woods"]
        prop = client.get("/api/property", params={"case_id": 50}, headers=auth)
        assert prop.status_code == 200 and prop.json()["job"]["client_name"] == "Autumn Woods"
        _settle(calls, 2)
    assert len(calls) == 2
    assert "SCADA watcher /scada/watch for Autumn Woods" in caplog.text
    assert WATCH_KEY not in caplog.text


def test_without_a_watcher_nothing_is_looked_up_or_sent(settings):
    calls = []
    application, auth = _watch_app(settings, calls, configured=False)
    with TestClient(application) as client:
        assert client.get("/health").json()["local_scada_configured"] is False
        assert client.post("/api/scada/watch", json={"case_id": 50}, headers=auth).json() == {"watching": [], "configured": False}
        assert client.post("/api/scada/watch", json={"case_id": 50}).status_code == 401
    assert calls == []


def test_the_watcher_only_ever_gets_watch_and_unwatch_notices():
    watcher = StationWatcher("https://mac.test", WATCH_KEY, transport=_mac([]))
    for path, body in [("/scada/start", {"station": "Autumn Woods"}), ("/scada/watch", {"station": "x", "setpoint": 60}),
                       ("/system/1/write", {"station": "x"})]:
        with pytest.raises(ScadaWriteBlocked):
            asyncio.run(watcher._post(path, body))
    assert stations_for({"matched": [{"client": "Autumn Woods"}, {"client": "Autumn Woods"}, {"site": "Well 2"}]}) == [
        "Autumn Woods", "Well 2"]
    assert stations_for(None) == [] and stations_for({"matched": []}) == []


def test_a_name_mismatch_tries_a_similar_name_and_says_so():
    payload = {"scada": [{"client": "Lakewood North Pump Station", "live": {"pressure_psi": 61},
                          "captured_at": "2026-01-01T00:00:00Z"}]}
    near = interpret_pumps_payload(payload, "Lakewod North HOA", now=NOW)  # misspelled, different suffix
    assert near["match"] == "alternate" and near["has_live_readings"]
    assert "didn't match exactly" in near["note"] and "confirm" in near["note"]
    none = interpret_pumps_payload(payload, "Cypress Glen HOA", now=NOW)
    assert none["match"] == "none" and "couldn't match this site" in none["note"]
    assert interpret_pumps_payload(payload, "Lakewood North", now=NOW)["match"] == "name"
