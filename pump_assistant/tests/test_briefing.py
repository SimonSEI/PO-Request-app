"""Pre-arrival briefing: picking a job asks Pump Manager to look it over before the tech gets there, and the fast
local model then answers with that briefing in hand."""
import dataclasses
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from pump_assistant.app import create_app
from pump_assistant.local_ai import briefing_text
from pump_assistant.pumps_api import DisallowedAction, PumpsClient

BRIEFING = "Two 15 hp Goulds on a VFD. It tripped on low suction twice last summer; bring a spare contactor."


def office(actions, *, fail=False, briefing=None):
    def handler(request):
        path = request.url.path
        if path == "/pumps/api/agent/jobs/41":
            return httpx.Response(200, json={"job": {"id": 41, "title": "Lift pump", "client_name": "Hodges Funeral Home",
                                                     "site": "100 Main St", "status": "open"}})
        if path == "/pumps/api/agent/jobs/41/thread":
            messages = [{"role": "tech", "text": "Asked Pump Manager for a pre-arrival briefing", "request_type": "brief"},
                        {"role": "manager", "text": BRIEFING, "request_type": "briefing"},
                        {"role": "tech", "text": "Drive shows a fault", "request_type": "ask"}]
            return httpx.Response(200, json={"thread": {"messages": messages, "waiting": False, "briefing": briefing}})
        if path == "/pumps/api/agent/scada":
            return httpx.Response(200, json={"scada": []})
        if path == "/pumps/api/agent/actions" and request.method == "POST":
            body = json.loads(request.content)
            actions.append(body)
            if fail:
                return httpx.Response(503, json={"success": False})
            if body["type"] == "request_review":
                existing = body["request_type"] == "brief" and sum(
                    1 for a in actions if a.get("request_type") == "brief") > 1
                return httpx.Response(200, json={"success": True, "action": "request_review", "case_id": 41,
                                                 "review": {"id": 77, "status": "pending", "request_type": body["request_type"],
                                                            "existing": existing},
                                                 "webhook": "already" if existing else "sent"})
            if body["type"] == "reply_to_tech":
                return httpx.Response(200, json={"success": True, "message": {"id": 90, "role": "manager",
                                                                              "text": body["text"], "source": body["source"]}})
        return httpx.Response(404, json={"success": False})
    return httpx.MockTransport(handler)


def make(settings, name="Tech phone", **kw):
    actions, calls = [], []
    local = kw.pop("local", False)
    if local:
        settings = dataclasses.replace(settings, local_ai_url="https://mac-mini.test", local_ai_key="local-key-123")

    def mac(request):
        calls.append(json.loads(request.content))
        return httpx.Response(200, json={"message": {"role": "assistant", "content": "Check the spare contactor first."}})

    app = create_app(settings, pumps_transport=office(actions, **kw), local_ai_transport=httpx.MockTransport(mac))
    return app, {"Authorization": "Bearer " + app.state.auth.mint(name)}, actions, calls


def test_picking_a_job_asks_pump_manager_for_a_briefing_once(settings):
    app, auth, actions, _ = make(settings)
    with TestClient(app) as client:
        first = client.post("/api/briefing", json={"case_id": 41}, headers=auth).json()
        again = client.post("/api/briefing", json={"case_id": 41}, headers=auth).json()
    assert first == {"briefing": "requested", "review_id": 77, "webhook": "sent"}
    assert again == {"briefing": "already"}
    # Pump Manager is called (no notify=false), with no photos and the Office's own briefing instructions.
    assert actions == [{"type": "request_review", "case_id": 41, "request_type": "brief", "question": "",
                        "photo_ids": [], "device_name": "Tech phone"}]


def test_the_office_keeps_one_briefing_per_job(settings):
    """A second server (or a restart) asks again; the Office answers that it already has this job's briefing."""
    actions = []
    transport = office(actions)
    answers = []
    for n in range(2):
        app = create_app(settings, pumps_transport=transport)
        with TestClient(app) as client:
            auth = {"Authorization": "Bearer " + app.state.auth.mint(f"Tech phone {n}")}
            answers.append(client.post("/api/briefing", json={"case_id": 41}, headers=auth).json())
    assert [a["briefing"] for a in answers] == ["requested", "already"]
    assert answers[1]["webhook"] == "already" and len(actions) == 2


def test_briefing_needs_a_device_and_a_job_and_can_be_turned_off(settings):
    app, auth, actions, _ = make(settings)
    with TestClient(app) as client:
        assert client.post("/api/briefing", json={"case_id": 41}).status_code == 401
        assert client.post("/api/briefing", json={}, headers=auth).status_code == 400
    off, auth, off_actions, _ = make(dataclasses.replace(settings, pre_arrival_briefing=False), name="Second phone")
    with TestClient(off) as client:
        assert client.post("/api/briefing", json={"case_id": 41}, headers=auth).json() == {"briefing": "off"}
    assert actions == [] and off_actions == []


def test_an_office_outage_is_reported_and_tried_again_next_time(settings):
    app, auth, actions, _ = make(settings, fail=True)
    with TestClient(app) as client:
        assert client.post("/api/briefing", json={"case_id": 41}, headers=auth).status_code == 502
        assert client.post("/api/briefing", json={"case_id": 41}, headers=auth).status_code == 502
    assert len(actions) == 2


def test_the_fast_model_answers_with_the_briefing_in_hand(settings):
    briefing = {"review_id": 77, "status": "answered", "text": BRIEFING}
    app, auth, actions, calls = make(settings, local=True, briefing=briefing)
    with TestClient(app) as client:
        r = client.post("/api/reviews", json={"case_id": 41, "request_type": "ask", "question": "What should I check?"},
                        headers=auth)
    assert r.status_code == 200 and r.json()["answered"] is True
    (payload,) = calls
    system, user = payload["messages"][0]["content"], payload["messages"][-1]["content"]
    assert "pre-arrival briefing for this job" in system and "spare contactor" in system
    # Given once, in the steady part, not again among the earlier messages.
    assert "spare contactor" not in user and "Drive shows a fault" in user
    assert "Asked Pump Manager for a pre-arrival briefing" not in user


def test_an_unanswered_briefing_adds_nothing():
    assert briefing_text({"thread": {"briefing": {"status": "pending", "text": ""}}}) == ""
    assert briefing_text({"thread": {"briefing": None}}) == ""
    assert briefing_text(None) == ""
    assert briefing_text({"briefing": {"status": "answered", "text": " a\n b "}}) == "a b"


def test_the_allowlist_takes_a_briefing_but_nothing_new_with_it():
    client = PumpsClient("https://pumps.test", "k")
    client._check_request_review({"type": "request_review", "case_id": 41, "request_type": "brief", "question": "",
                                  "photo_ids": []})
    for bad in ({"request_type": "delete"}, {"request_type": "brief", "priority": "high"}):
        with pytest.raises(DisallowedAction):
            client._check_request_review({"type": "request_review", "case_id": 41, "question": "", **bad})
