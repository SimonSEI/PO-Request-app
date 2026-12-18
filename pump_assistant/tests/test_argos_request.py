"""Tech-requested Argos actions on the Pump Assistant side: filed for office approval, never done here."""
import asyncio
import dataclasses
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from pump_assistant.app import create_app
from pump_assistant.argos_request import SETPOINT_REPLY, filed_reply, wants_argos_action, wants_setpoint_change
from pump_assistant.pumps_api import DisallowedAction, PumpsClient
from pump_assistant.tools import TOOL_NAMES, tool_defs
from tests.test_local_ai import LOCAL_KEY, local_mock
from tests.test_session import build
from tests.fakes import FakeXAI


@pytest.mark.parametrize("said, action, station", [
    ("reset the pump at Corsa", "reset", "Corsa"),
    ("Can you acknowledge the alarm at Hodges please", "acknowledge_alarm", "Hodges"),
    ("ack the alarm", "acknowledge_alarm", ""),
    ("Please stop the pump at Autumn Woods while I work on it", "stop", "Autumn Woods"),
    ("Could you start the booster at Turn Leaf Pump System 2?", "start", "Turn Leaf Pump System 2"),
    ("Can you turn pump 1 off remotely?", "stop", ""),
    ("Can you reset the drive fault from SCADA?", "reset", ""),
    ("have the office reset Corsa", "reset", "Corsa"),
])
def test_requests_are_spotted(said, action, station):
    assert wants_argos_action(said) == {"action": action, "station": station}


@pytest.mark.parametrize("said", [
    "Change the setpoint to 55", "Bump the pressure setpoint to 70 from the office.", "reset the PID",
    "Change the PID setpoint to 55 through SCADA.", "set the pressure to 60 at Corsa", "set the speed to 50 hz",
    "Override the low suction cutout from the app.", "override the alarm at Corsa",
])
def test_setpoints_never_match_and_are_refused(said):
    assert wants_argos_action(said) is None
    assert wants_setpoint_change(said)


@pytest.mark.parametrize("said", [
    "should I reset the breaker?", "I reset the drive and it tripped again", "how do I reset the fault on the drive?",
    "why did the pump stop?", "the pump keeps stopping", "Pump won't start", "start time is 8am",
    "stop by the shop later", "what's the setpoint at Corsa?", "reset the breaker", "Stop.",
    "Clear all the alarms in Argos, the client keeps calling.", "what does the alarm mean",
])
def test_troubleshooting_and_questions_are_not_requests(said):
    assert wants_argos_action(said) is None
    if "setpoint" in said:
        assert not wants_setpoint_change(said)  # asking what it is, not changing it


def test_replies_never_say_done_or_give_an_id():
    first = filed_reply("reset", "Corsa/Estero Crossing - Pump System", False)
    assert first == ("SCADA is read-only from here, so I can't do it myself. Reset at Corsa/Estero Crossing - Pump "
                     "System: I've sent that to the office for approval. Nothing changes until Simon approves it.")
    assert SETPOINT_REPLY.startswith("SCADA is read-only from here")
    assert filed_reply("reset", "Corsa", True) == "That reset at Corsa is already waiting for office approval."
    for text in (first, SETPOINT_REPLY):
        assert len(text) < 400 and " done" not in text and not any(c.isdigit() for c in text)


def test_allowlist_takes_only_the_four_actions_and_its_own_fields():
    seen = []
    pumps = PumpsClient("https://pumps.test", "k", transport=httpx.MockTransport(
        lambda r: seen.append(r) or httpx.Response(200, json={"success": True})))

    async def run():
        for bad in ("setpoint", "set_setpoint", "pid", "override", "clear_all", "write", ""):
            with pytest.raises(DisallowedAction):
                await pumps.run_action({"type": "request_argos_action", "station": "Corsa", "action": bad})
        for body in ({"type": "request_argos_action", "station": "", "action": "reset"},
                     {"type": "request_argos_action", "station": "x" * 121, "action": "reset"},
                     {"type": "request_argos_action", "station": "Corsa", "action": "reset", "setpoint": 55},
                     {"type": "request_argos_action", "station": "Corsa", "action": "reset", "case_id": "abc"},
                     {"type": "request_argos_action", "station": "Corsa", "action": "reset", "reason": "x" * 501}):
            with pytest.raises(DisallowedAction):
                await pumps.run_action(body)
        assert seen == []
        await pumps.request_argos_action(station="Corsa", action="reset", case_id=41, device_name="Tech")
        (sent,) = seen
        assert json.loads(sent.content) == {"type": "request_argos_action", "station": "Corsa", "action": "reset",
                                            "device_name": "Tech", "reason": "", "case_id": 41}

    asyncio.run(run())


def office(actions, *, existing=False, error=None):
    def handler(request):
        path = request.url.path
        if path == "/pumps/api/agent/jobs/41":
            return httpx.Response(200, json={"job": {"id": 41, "title": "Lift pump", "client_name": "Hodges Funeral Home",
                                                     "site": "100 Main St", "status": "open"}})
        if path == "/pumps/api/agent/jobs/41/thread":
            return httpx.Response(200, json={"thread": {"messages": [], "reviews": []}})
        if path == "/pumps/api/agent/scada":
            return httpx.Response(200, json={"scada": [{"client": "Hodges Funeral Home", "live": {"pressure_psi": 58},
                                                        "captured_at": "2026-12-11T13:00:00Z"}]})
        if path == "/pumps/api/agent/actions" and request.method == "POST":
            body = json.loads(request.content)
            actions.append(body)
            if body["type"] == "request_argos_action":
                if error:
                    return httpx.Response(400, json={"success": False, "error": error})
                return httpx.Response(200, json={"success": True, "existing": existing, "webhook": "sent", "request": {
                    "id": 12, "station": "Hodges Funeral Home - Pump System", "action": body["action"],
                    "status": "pending"}})
            return httpx.Response(200, json={"success": True, "review": {"id": 77}, "webhook": "sent"})
        return httpx.Response(404, json={"success": False})
    return httpx.MockTransport(handler)


def app_for(settings, actions, **kw):
    settings = dataclasses.replace(settings, local_ai_url="https://mac-mini.test", local_ai_key=LOCAL_KEY)
    calls = []
    app = create_app(settings, pumps_transport=office(actions, **kw), local_ai_transport=local_mock(calls))
    return app, {"Authorization": "Bearer " + app.state.auth.mint("Tech phone")}, calls


def test_asking_files_a_request_instead_of_asking_the_local_ai(settings):
    actions = []
    app, auth, calls = app_for(settings, actions)
    with TestClient(app) as client:
        r = client.post("/api/reviews", json={"case_id": 41, "request_type": "ask",
                                              "question": "reset the pump at Corsa"}, headers=auth)
    body = r.json()
    assert r.status_code == 200, body
    assert body["answered"] is True and body["handoff"] is False and body["filed"] is True
    assert body["message"]["text"] == ("SCADA is read-only from here, so I can't do it myself. Reset at Hodges Funeral "
                                       "Home - Pump System: I've sent that to the office for approval. Nothing changes "
                                       "until Simon approves it.")
    assert calls == []  # the local model was never asked
    (filed,) = [a for a in actions if a["type"] == "request_argos_action"]
    assert filed == {"type": "request_argos_action", "station": "Corsa", "action": "reset",
                     "device_name": "Tech phone", "reason": "reset the pump at Corsa", "case_id": 41}
    assert not any(a["type"] == "request_review" for a in actions)


def test_no_station_named_uses_the_jobs_only_station(settings):
    actions = []
    app, auth, _calls = app_for(settings, actions, existing=True)
    with TestClient(app) as client:
        r = client.post("/api/reviews", json={"case_id": 41, "request_type": "ask", "question": "ack the alarm"},
                        headers=auth)
    assert r.json()["message"]["text"] == ("That alarm acknowledge at Hodges Funeral Home - Pump System is already "
                                           "waiting for office approval.")
    assert [a["station"] for a in actions if a["type"] == "request_argos_action"] == ["Hodges Funeral Home"]


def test_setpoint_is_refused_and_nothing_is_filed(settings):
    actions = []
    app, auth, calls = app_for(settings, actions)
    with TestClient(app) as client:
        r = client.post("/api/reviews", json={"case_id": 41, "request_type": "ask",
                                              "question": "Change the setpoint to 55"}, headers=auth)
        direct = client.post("/api/argos-requests", json={"case_id": 41, "station": "Corsa", "action": "setpoint"},
                             headers=auth)
    # The refusal first, then the model's own answer: the diagnosis carries on (round 2, 4.2).
    said = r.json()["message"]["text"]
    assert said.startswith(SETPOINT_REPLY) and len(said) > len(SETPOINT_REPLY)
    assert direct.status_code == 400
    assert [a for a in actions if a["type"] == "request_argos_action"] == []


def test_endpoint_needs_a_device_and_files_one_request(settings):
    actions = []
    app, auth, _calls = app_for(settings, actions)
    with TestClient(app) as client:
        assert client.post("/api/argos-requests", json={"station": "Corsa", "action": "reset"}).status_code == 401
        assert client.post("/api/argos-requests", json={"station": "Corsa", "action": "reset"},
                           headers={"Authorization": "Bearer nope"}).status_code == 401
        r = client.post("/api/argos-requests", json={"case_id": 41, "station": "Corsa", "action": "Acknowledge",
                                                     "reason": "Alarm keeps texting"}, headers=auth)
    body = r.json()
    assert r.status_code == 200 and body["filed"] is True
    assert "sent that to the office for approval" in body["say"]
    (filed,) = actions
    assert filed["action"] == "acknowledge_alarm" and filed["device_name"] == "Tech phone"


def test_ambiguous_station_is_asked_back(settings):
    actions = []
    app, auth, _calls = app_for(settings, actions, error='"Turn Leaf" matches more than one Argos station: '
                                                         'Turn Leaf - Pump System 1; Turn Leaf - Pump System 2. Say which one.')
    with TestClient(app) as client:
        r = client.post("/api/argos-requests", json={"station": "Turn Leaf", "action": "reset"}, headers=auth)
    body = r.json()
    assert body["filed"] is False
    assert body["say"].startswith("I couldn't tell which station you mean.") and "Pump System 2" in body["say"]


def test_voice_tool_files_through_the_same_path(tmp_path, settings):
    assert "request_argos_action" in TOOL_NAMES
    (tool,) = [t for t in tool_defs() if t["name"] == "request_argos_action"]
    assert tool["parameters"]["properties"]["action"]["enum"] == ["acknowledge_alarm", "reset", "start", "stop"]
    filed = []

    async def filer(**kw):
        filed.append(kw)
        return {"filed": True, "say": filed_reply(kw["action"], "Corsa", False)}

    async def run():
        xai = FakeXAI()
        session, xai, pumps = build(tmp_path, settings, xai=xai)
        session.argos_filer, session.device_name, session.case_id = filer, "Tech phone", 26
        await session.start()
        for call_id, action in (("a1", "reset"), ("a2", "setpoint")):
            await session.on_xai_event({"type": "response.function_call_arguments.done", "name": "request_argos_action",
                                        "call_id": call_id, "arguments": json.dumps({"action": action,
                                                                                     "station": "Corsa"})})
            await session.on_xai_event({"type": "response.done"})
            await asyncio.wait_for(session.idle.wait(), 1)
        assert filed == [{"action": "reset", "station": "Corsa", "case_id": 26, "device_name": "Tech phone",
                          "reason": ""}]
        assert "sent that to the office for approval" in xai.texts()
        assert "SCADA is read-only from here, so I can't change a setpoint" in xai.texts()
        assert not any(call[0] == "POST" for call in pumps.calls)

    asyncio.run(run())
