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
