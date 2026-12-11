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
    assert seen == [("GET", "/pumps/api/agent/scada"), ("GET", "/pumps/api/agent/scada")]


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


# ---------- Direct Argos (Netbiter) ----------

ARGOS_KEY = "A" * 32
SYSTEMS = [
    {"id": "1001", "name": "Corsa PS1", "status": "ONLINE", "lastContact": 1765400000000, "projectName": "WetTech"},
    {"id": "1002", "name": "Banyan Bay Pump Station", "status": "OFFLINE", "projectName": "WetTech"},
    {"id": "1003", "name": "Autumn Woods", "status": "ONLINE", "alarmStatus": "ACTIVE"},
    {"id": "1004", "name": "Autumn Woods North", "status": "ONLINE"},
]
LIVE = [
    {"id": "p1", "name": "Discharge pressure", "value": 61.5, "unit": "psi", "timestamp": 1765400000000},
    {"id": "p2", "name": "Flow", "value": 118, "unit": "gpm"},
    {"id": "p3", "name": "Motor amps", "value": None},
]
ALARMS = [
    {"id": "a1", "parameterName": "Low pressure", "active": True, "acked": False, "severity": "MAJOR",
     "activeTimestamp": 1765390000000},
    {"id": "a2", "parameterName": "VFD fault", "active": False, "acked": True,
     "activeTimestamp": 1765300000000, "inactiveTimestamp": 1765310000000},
]


def argos(seen, *, status=200, systems=SYSTEMS):
    def handler(request):
        seen.append((request.method, request.url.path, dict(request.url.params)))
        if status != 200:
            return httpx.Response(status, json={"error": "nope"})
        path = request.url.path.removeprefix("/operation/v1/rest/json")
        if path == "/system":
            return httpx.Response(200, json=systems)
        if path.endswith("/live"):
            return httpx.Response(200, json={"data": LIVE})
        if path.endswith("/alarm"):
            return httpx.Response(200, json=ALARMS)
        return httpx.Response(404)
    return httpx.MockTransport(handler)


def provider(seen, system_map="", **kw):
    return NetbiterArgosProvider(ARGOS_KEY, system_map=system_map, transport=argos(seen, **kw))


def test_argos_reads_live_values_and_alarms_for_one_station():
    seen = []
    p = provider(seen)
    report = asyncio.run(p.station_live("Corsa HOA"))
    assert report["system"]["name"] == "Corsa PS1"
    assert report["has_live_readings"] is True
    names = [r["name"] for r in report["readings"]]
    assert names == ["Discharge pressure", "Flow"]  # a null value is not a reading
    assert report["readings"][0]["unit"] == "psi" and report["readings"][0]["time"]
    assert [a["alarm"] for a in report["active_alarms"]] == ["Low pressure"]
    assert [a["alarm"] for a in report["recent_alarms"]] == ["VFD fault"]
    assert report["recent_alarms"][0]["cleared"]
    assert report["read_only"] is True
    assert all(method == "GET" for method, _path, _q in seen)
    assert all(q.get("accesskey") == ARGOS_KEY for *_rest, q in seen)
    assert ARGOS_KEY not in str(report)


def test_argos_ambiguous_name_asks_and_map_settles_it():
    seen = []
    report = asyncio.run(provider(seen).station_live("autumn"))
    assert report["has_live_readings"] is False
    assert sorted(report["candidates"]) == ["Autumn Woods", "Autumn Woods North"]
    assert not any(path.endswith("/live") for _m, path, _q in seen)

    seen = []
    report = asyncio.run(provider(seen, system_map="Autumn=1004;Other=9").station_live("Autumn"))
    assert report["system"]["id"] == "1004"


def test_argos_no_match_does_not_invent():
    report = asyncio.run(provider([]).station_live("Zzyzx Lakes"))
    assert report["has_live_readings"] is False
    assert "do not invent" in report["note"].lower()


def test_argos_rejected_key_is_reported_without_the_key():
    report = asyncio.run(provider([], status=401).station_live("Corsa"))
    assert report["error"] == "Argos rejected the access key"
    assert ARGOS_KEY not in str(report)


def test_argos_overview_puts_offline_and_alarming_first():
    report = asyncio.run(provider([]).overview())
    assert [s["name"] for s in report["stations"]][:2] == ["Banyan Bay Pump Station", "Autumn Woods"]
    assert report["offline"] == ["Banyan Bay Pump Station"]
    assert report["station_count"] == 4


def test_argos_station_names_that_look_like_commands_stay_reads():
    seen = []
    p = provider(seen, systems=[{"id": "ack", "name": "Reset Lakes"}, {"id": "7", "name": "Start Point"}])

    async def run():
        blocked = await p.station_live("Reset Lakes")  # id "ack" would be an acknowledge path
        assert blocked["has_live_readings"] is False
        await p.station_live("start point")
        with pytest.raises(ScadaWriteBlocked):
            await p.request("GET", "/system/7/alarm/ack")
        with pytest.raises(ScadaWriteBlocked):
            await p.request("POST", "/system/7/live")

    asyncio.run(run())
    assert all(method == "GET" for method, _p, _q in seen)
    assert not any("ack" in path.split("/") for _m, path, _q in seen)


def test_build_scada_picks_argos_when_a_key_is_set():
    pumps = PumpsClient("https://pumps.test", "k")
    assert build_scada("", pumps).name == "pumps"
    assert build_scada("", pumps, netbiter_key=ARGOS_KEY).name == "netbiter"
    assert build_scada("pumps", pumps, netbiter_key=ARGOS_KEY).name == "pumps"
