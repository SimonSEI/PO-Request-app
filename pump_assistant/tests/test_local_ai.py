import asyncio
import base64
import dataclasses
import io
import json
import logging

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from pump_assistant import fallback, reply_guard
from pump_assistant.app import create_app
from pump_assistant.vision import VisionRequest, build_vision

LOCAL_KEY = "local-secret-key-123"


def big_jpeg():
    buf = io.BytesIO()
    Image.new("RGB", (4032, 3024), "gray").save(buf, format="JPEG")
    return buf.getvalue()


def pumps_handler(actions, reviews=None, flags=None, lessons=None, rules=None):
    photo = base64.b64encode(big_jpeg()).decode()

    def handler(request):
        path = request.url.path
        if path == "/pumps/api/agent/jobs/41":
            return httpx.Response(200, json={"job": {"id": 41, "title": "Lift pump", "client_name": "Hodges Funeral Home",
                                                     "site": "100 Main St", "status": "open"}})
        if path == "/pumps/api/agent/jobs/41/thread":
            return httpx.Response(200, json={"thread": {"messages": [
                {"role": "tech", "text": "Drive shows a fault"}, {"role": "manager", "text": "Photograph the keypad"}],
                "reviews": reviews or []}})
        if path == "/pumps/api/agent/scada":
            return httpx.Response(200, json={"scada": [{"client": "Hodges Funeral Home", "live": {"pressure_psi": 58},
                                                        "captured_at": "2026-12-11T13:00:00Z"}]})
        if path == "/pumps/api/agent/lessons" and lessons is not None:
            q = request.url.params.get("q", "")
            return httpx.Response(200, json={"lessons": lessons.get("q" if q else "job", [])})
        if path == "/pumps/api/agent/assistant-rules" and rules is not None:
            return httpx.Response(200, json={"rules": [{"id": i, "rule": r} for i, r in enumerate(rules)]})
        if path in ("/pumps/api/agent/photos/5", "/pumps/api/agent/photos/6"):
            raise AssertionError("only the newest photo is sent to the local model")
        if path == "/pumps/api/agent/photos/7":
            assert request.url.params.get("format") == "json"
            return httpx.Response(200, json={"content_base64": photo})
        if path == "/pumps/api/agent/actions" and request.method == "POST":
            body = json.loads(request.content)
            if body["type"] == "flag_moment":  # weak-spot reports: kept apart from the answer's own writes
                (flags if flags is not None else []).append(body)
                return httpx.Response(200, json={"success": True, "flag": {"id": 1}})
            actions.append(body)
            if body["type"] == "request_review":
                webhook = "skipped" if body.get("notify") is False else "sent"
                return httpx.Response(200, json={"success": True, "action": "request_review", "case_id": 41,
                                                 "review": {"id": 77, "status": "pending"}, "webhook": webhook})
            if body["type"] == "reply_to_tech":
                return httpx.Response(200, json={"success": True, "message": {"id": 90, "role": "manager",
                                                                              "text": body["text"], "source": body["source"]}})
        return httpx.Response(404, json={"success": False})
    return handler


def pumps_mock(actions, reviews=None, flags=None, lessons=None, rules=None):
    return httpx.MockTransport(pumps_handler(actions, reviews, flags, lessons, rules))


def local_mock(calls, mode="ok"):
    def handler(request):
        calls.append(request)
        if mode == "timeout":
            raise httpx.ReadTimeout("slow", request=request)
        if mode == "connect":
            raise httpx.ConnectError("down", request=request)
        if mode in ("502", "401"):
            return httpx.Response(int(mode), json={"error": "nope"})
        if mode == "empty":
            return httpx.Response(200, json={"message": {"role": "assistant", "content": "<think>hm</think>  "}})
        if mode == "handoff":
            return httpx.Response(200, json={"message": {"role": "assistant", "content":
                                                         "HANDOFF: Let me check the manual with Pump Manager. Meanwhile, check the breaker."}})
        return httpx.Response(200, json={"message": {"role": "assistant", "content":
                                                     "<think>hm</think>The keypad shows F004, low suction. 1. Check the intake screen."}})
    return httpx.MockTransport(handler)


def make(settings, *, local=True, mode="ok", reviews=None, lessons=None, rules=None):
    if local:
        settings = dataclasses.replace(settings, local_ai_url="https://mac-mini.test/", local_ai_key=LOCAL_KEY,
                                       local_ai_timeout_s=5.0)
        settings = dataclasses.replace(settings, local_ai_url=settings.local_ai_url.rstrip("/"))
    actions, calls, flags = [], [], []
    app = create_app(settings, pumps_transport=pumps_mock(actions, reviews, flags, lessons, rules),
                     local_ai_transport=local_mock(calls, mode))
    app.state.flags_seen = flags
    token = app.state.auth.mint("Tech phone")
    return app, {"Authorization": "Bearer " + token}, actions, calls


ASK = {"case_id": 41, "request_type": "ask", "question": "Why did the drive trip?", "photo_ids": [5, 6, 7]}


def test_local_model_answers_in_seconds_and_the_reply_is_saved(settings, caplog):
    caplog.set_level(logging.INFO)
    app, auth, actions, calls = make(settings)
    with TestClient(app) as client:
        r = client.post("/api/reviews", json=ASK, headers=auth)
        health = client.get("/health").json()
    body = r.json()
    assert r.status_code == 200, body
    assert body["answered"] is True and body["source"] == "local_ollama" and body["webhook"] == "skipped"
    assert body["message"]["text"] == "The keypad shows F004, low suction. Check the intake screen."
    assert health["local_ai_configured"] is True and health["local_ai_model"] == "qwen3-vl:30b-a3b-instruct"

    (sent,) = calls
    assert str(sent.url) == "https://mac-mini.test/api/chat"
    assert sent.headers["authorization"] == "Bearer " + LOCAL_KEY
    payload = json.loads(sent.content)
    assert payload["think"] is False and payload["stream"] is False and payload["model"] == "qwen3-vl:30b-a3b-instruct"
    system, photo, user = payload["messages"]
    assert system["role"] == "system" and "never invent" in system["content"].lower()
    # Steady first (instructions + job, then the photo), so the Mac can reuse what it read; the SCADA
    # snapshot (its age changes every minute), the chat and the question come after.
    assert "Hodges Funeral Home" in system["content"] and "SCADA snapshot" not in system["content"]
    assert photo["role"] == "user" and "images" in photo
    assert "SCADA snapshot" in user["content"] and user["content"].rstrip().endswith("Tech's question: Why did the drive trip?")
    assert "Photograph the keypad" in user["content"] and "Hodges Funeral Home" not in user["content"]
    (image,) = photo["images"]
    shrunk = Image.open(io.BytesIO(base64.b64decode(image)))
    assert shrunk.format == "JPEG" and max(shrunk.size) <= 1024
    # Spoken like a person, quickly: short replies, the model kept loaded, a lean prompt.
    assert payload["options"]["num_predict"] <= 400 and payload["keep_alive"] == -1
    assert "under 50 words" in system["content"] and "No lists" in system["content"]
    assert len(user["content"]) <= 4000

    # The question is saved without calling Pump Manager, then the answer is posted as the local model's.
    assert [a["type"] for a in actions] == ["request_review", "reply_to_tech"]
    assert actions[0]["notify"] is False
    assert actions[1] == {"type": "reply_to_tech", "case_id": 41, "request_id": 77, "source": "local_ollama",
                          "text": "The keypad shows F004, low suction. Check the intake screen."}
    assert "Local AI answered job 41 in" in caplog.text
    assert LOCAL_KEY not in caplog.text


@pytest.mark.parametrize("mode", ["timeout", "connect", "502", "401"])
def test_any_local_failure_falls_back_to_the_pump_manager_webhook(settings, caplog, mode):
    app, auth, actions, calls = make(settings, mode=mode)
    with TestClient(app) as client:
        r = client.post("/api/reviews", json=ASK, headers=auth)
    body = r.json()
    assert r.status_code == 200, body
    # Never silent: the tech hears the spoken fallback while the office is notified.
    assert body["webhook"] == "sent" and body["answered"] is True and body["handoff"] is True
    said = body["message"]["text"]
    assert said.startswith(fallback.TROUBLE) and fallback.TOLD in said and fallback.FIRST_SAFETY in said
    assert len(said) <= 350 and not said.startswith("Got it")
    assert len(calls) == 1
    assert [a["type"] for a in actions] == ["request_review"] and "notify" not in actions[0]
    assert "falling back to Pump Manager" in caplog.text
    assert LOCAL_KEY not in caplog.text


def test_without_local_ai_the_webhook_path_is_unchanged(settings):
    app, auth, actions, calls = make(settings, local=False)
    with TestClient(app) as client:
        r = client.post("/api/reviews", json=ASK, headers=auth)
        assert client.get("/health").json()["local_ai_configured"] is False
    assert r.json()["webhook"] == "sent"
    assert calls == []
    assert actions == [{"type": "request_review", "case_id": 41, "request_type": "ask",
                        "question": "Why did the drive trip?", "photo_ids": [5, 6, 7], "device_name": "Tech phone"}]


def test_visit_done_still_goes_to_pump_manager(settings):
    app, auth, actions, calls = make(settings)
    with TestClient(app) as client:
        client.post("/api/reviews", json={"case_id": 41, "request_type": "visit_done", "question": "Visit done"},
                    headers=auth)
    assert calls == [] and [a["type"] for a in actions] == ["request_review"] and "notify" not in actions[0]


def test_vision_provider_ollama_uses_api_chat_without_thinking(settings):
    calls = []
    settings = dataclasses.replace(settings, vision_provider="ollama", local_ai_url="https://mac-mini.test",
                                   local_ai_key=LOCAL_KEY, local_ai_model="gemma3:27b")
    vision = build_vision(settings, transport=local_mock(calls))
    result = asyncio.run(vision.describe(VisionRequest(image_jpeg=big_jpeg(), question="What does the gauge read?",
                                                       mode="look")))
    assert vision.provider == "ollama" and result.model == "gemma3:27b"
    assert result.say.startswith("The keypad shows F004")
    payload = json.loads(calls[0].content)
    assert str(calls[0].url) == "https://mac-mini.test/api/chat" and payload["think"] is False
    assert "What does the gauge read?" in payload["messages"][-1]["content"]
    assert sum(len(m.get("images") or []) for m in payload["messages"]) == 1


def test_asking_on_a_scada_job_keeps_its_station_fresh(settings):
    import time
    watched = []
    settings = dataclasses.replace(settings, local_ai_url="https://mac-mini.test", local_ai_key=LOCAL_KEY,
                                   local_scada_url="https://mac-mini.test", local_scada_key=LOCAL_KEY)
    app = create_app(settings, pumps_transport=pumps_mock([]), local_ai_transport=local_mock([]),
                     local_scada_transport=httpx.MockTransport(lambda r: watched.append(r) or httpx.Response(200)))
    auth = {"Authorization": "Bearer " + app.state.auth.mint("Tech phone")}
    with TestClient(app) as client:
        assert client.post("/api/reviews", json=ASK, headers=auth).json()["answered"] is True
        end = time.monotonic() + 2
        while not watched and time.monotonic() < end:
            time.sleep(0.02)
    (sent,) = watched
    assert str(sent.url) == "https://mac-mini.test/scada/watch"
    assert json.loads(sent.content) == {"station": "Hodges Funeral Home", "ttl_seconds": 300}


def test_the_mac_starts_reading_while_the_tech_talks_and_the_question_reuses_it(settings, caplog):
    import time
    caplog.set_level(logging.INFO)
    app, auth, actions, calls = make(settings)
    with TestClient(app) as client:
        assert client.post("/api/reviews/prime", json={"case_id": 41}).status_code == 401
        r = client.post("/api/reviews/prime", json={"case_id": 41, "photo_ids": [5, 6, 7]}, headers=auth)
        assert r.json() == {"primed": "started"}
        end = time.monotonic() + 2
        while not calls and time.monotonic() < end:
            time.sleep(0.02)
        # Same job and photo again soon after: the Mac isn't asked to read it twice.
        assert client.post("/api/reviews/prime", json={"case_id": 41, "photo_ids": [5, 6, 7]}, headers=auth).json() == {"primed": "already"}
        assert client.post("/api/reviews", json=ASK, headers=auth).json()["answered"] is True
    primed, asked = [json.loads(c.content) for c in calls]
    assert primed["options"]["num_predict"] == 1 and asked["options"]["num_predict"] > 1
    # Word for word the same opening (instructions, job, photo, chat), so Ollama reuses what it read...
    assert primed["messages"][:2] == asked["messages"][:2]
    assert asked["messages"][2]["content"].startswith(primed["messages"][2]["content"])
    # ...and only the question is new.
    assert "Why did the drive trip?" not in json.dumps(primed) and "Why did the drive trip?" in asked["messages"][2]["content"]
    assert actions == [] or [a["type"] for a in actions] == ["request_review", "reply_to_tech"]  # priming saves nothing
    assert "Local AI primed" in caplog.text and LOCAL_KEY not in caplog.text


def test_hard_questions_go_to_pump_manager_with_a_holding_line(settings, caplog):
    caplog.set_level(logging.INFO)
    app, auth, actions, calls = make(settings, mode="handoff")
    with TestClient(app) as client:
        body = client.post("/api/reviews", json={**ASK, "question": "What's the part number for this seal?"},
                           headers=auth).json()
    assert body["answered"] is True and body["handoff"] is True and body["webhook"] == "sent"
    assert body["message"]["text"] == "Let me check the manual with Pump Manager. Meanwhile, check the breaker."
    review, reply = actions
    assert review["type"] == "request_review" and review.get("notify", True) is True  # Pump Manager is called
    assert reply["type"] == "reply_to_tech" and reply["interim"] is True and reply["source"] == "local_ollama"
    assert "HANDOFF" not in reply["text"]
    assert "handed to Pump Manager" in caplog.text


def test_asking_for_pump_manager_by_name_skips_qwen(settings):
    app, auth, actions, calls = make(settings)
    with TestClient(app) as client:
        body = client.post("/api/reviews", json={**ASK, "question": "Ask Pump Manager what we did here last time"},
                           headers=auth).json()
    assert calls == []  # no wait on the local model
    assert body["handoff"] is True and "Pump Manager" in body["message"]["text"]
    assert actions[1]["interim"] is True


def test_easy_questions_stay_with_qwen_and_dont_call_pump_manager(settings):
    app, auth, actions, calls = make(settings)
    with TestClient(app) as client:
        body = client.post("/api/reviews", json=ASK, headers=auth).json()
    assert body["handoff"] is False and body["webhook"] == "skipped"
    assert actions[0]["notify"] is False and "interim" not in actions[1]


OPEN = [{"id": 76, "status": "pending", "request_type": "followup", "question": "Do you see burn marks here?"},
        {"id": 70, "status": "answered", "request_type": "ask", "question": "Why no pressure?"}]


def test_one_hand_off_at_a_time_follow_ups_are_answered_here(settings):
    """Dec 11: three follow-ups in a row were each handed off, and the tech heard the same holding line (with the
    same "confirm it's locked out") three times while Pump Manager got three calls."""
    app, auth, actions, calls = make(settings, mode="handoff", reviews=OPEN)
    with TestClient(app) as client:
        body = client.post("/api/reviews", json={**ASK, "request_type": "followup",
                                                 "question": "Control box is locked out"}, headers=auth).json()
    assert body["handoff"] is False and body["webhook"] == "skipped"
    assert actions[0]["notify"] is False and "interim" not in actions[1]  # closes this follow-up only
    assert body["message"]["text"] == "Check the breaker."  # the "checking with Pump Manager" part is dropped
    user = json.loads(calls[0].content)["messages"][-1]["content"]
    assert 'also looking at the tech\'s question "Do you see burn marks here?"' in user
    system = json.loads(calls[0].content)["messages"][0]["content"]
    assert "Never repeat a check the tech says is done" in system


def test_asking_for_pump_manager_by_name_still_reaches_it_while_one_is_open(settings):
    app, auth, actions, calls = make(settings, reviews=OPEN)
    with TestClient(app) as client:
        body = client.post("/api/reviews", json={**ASK, "question": "Tell Pump Manager the contactor is pitted"},
                           headers=auth).json()
    assert body["handoff"] is True and actions[0].get("notify", True) is True


def test_without_holding_line():
    from pump_assistant.local_ai import STILL_WAITING, without_holding_line
    assert without_holding_line("Checking with Pump Manager. In the meantime, check the fuses.") == "Check the fuses."
    assert without_holding_line("Let me check that with Pump Manager.") == STILL_WAITING
    assert without_holding_line("Amps look high. Pump Manager will confirm.") == "Amps look high."


def wait_for(items, n=1):
    import time as _time
    for _ in range(200):
        if len(items) >= n:
            return items
        _time.sleep(0.01)
    return items


def test_weak_moments_are_reported_in_the_background(settings):
    app, auth, actions, calls = make(settings, mode="handoff")
    flags = app.state.flags_seen
    with TestClient(app) as client:
        client.post("/api/reviews", json={**ASK, "request_type": "followup",
                                          "question": "I just said it was locked out"}, headers=auth)
        wait_for(flags, 2)
    by_kind = {f["kind"]: f for f in flags}
    assert set(by_kind) == {"repeat", "handoff"}
    # What the tech was reacting to: the last answer they heard on the thread.
    assert by_kind["repeat"]["answer"] == "Photograph the keypad"
    assert by_kind["repeat"]["question"] == "I just said it was locked out"
    # "I just said it" is met with a short apology before the answer (Dec 2026 sim run).
    assert by_kind["handoff"]["answer"].startswith("Sorry, I missed that. Let me check the manual")
    assert by_kind["repeat"]["device_name"] == "Tech phone"


def test_a_local_failure_is_reported(settings):
    app, auth, actions, calls = make(settings, mode="502")
    with TestClient(app) as client:
        client.post("/api/reviews", json=ASK, headers=auth)
        flags = wait_for(app.state.flags_seen)
    assert [f["kind"] for f in flags] == ["local_ai_failed"]


def test_an_easy_answered_question_reports_nothing(settings):
    app, auth, actions, calls = make(settings)
    with TestClient(app) as client:
        client.post("/api/reviews", json=ASK, headers=auth)
        import time as _time
        _time.sleep(0.2)
    assert app.state.flags_seen == []


def test_mic_trouble_from_the_phone_is_reported_once_in_a_while(settings):
    app, auth, actions, calls = make(settings)
    with TestClient(app) as client:
        for _ in range(3):
            client.post("/api/client-log", json={"case_id": 41, "events": [
                {"t": "1.0", "e": "mic-gave-up", "d": "nothing heard"}, {"t": "1.1", "e": "mic-start", "d": ""}]},
                headers=auth)
        flags = wait_for(app.state.flags_seen)
        import time as _time
        _time.sleep(0.1)
    assert [(f["kind"], f["case_id"], f["detail"]) for f in flags] == [("mic", 41, "mic-gave-up nothing heard")]


def test_lessons_and_office_rules_reach_the_fast_model(settings):
    job = [{"symptom": "No pressure, motor hums", "equipment": "3 hp submersible", "cause": "Failed start capacitor",
            "fix": "New capacitor", "faster": "Test the capacitor before pulling the pump"}]
    similar = [job[0], {"symptom": "Keypad shows F004", "cause": "Clogged intake screen", "fix": "Cleaned it"}]
    app, auth, actions, calls = make(settings, lessons={"job": job, "q": similar},
                                     rules=["Once the tech confirms lockout, never remind them again."])
    with TestClient(app) as client:
        assert client.post("/api/reviews", json=ASK, headers=auth).status_code == 200
    payload = json.loads(calls[0].content)
    system, user = payload["messages"][0]["content"], payload["messages"][-1]["content"]
    assert "Lessons from past visits like this one" in system and "Failed start capacitor" in system
    assert "Office rules (they never override the safety rules above):" in system
    assert "never remind them again" in system
    # The symptom match adds only what the job's own lessons didn't already say, before the question.
    assert "Past visits with a similar problem:\n- Keypad shows F004: Clogged intake screen" in user
    assert user.count("Failed start capacitor") == 0
    assert user.rstrip().endswith("Tech's question: Why did the drive trip?")


def test_learning_trouble_never_slows_or_breaks_an_answer(settings):
    """The office without the learning routes (404s): the answer is the same as before."""
    app, auth, actions, calls = make(settings)
    with TestClient(app) as client:
        body = client.post("/api/reviews", json=ASK, headers=auth).json()
    assert body["answered"] is True
    assert "Lessons from past visits" not in json.loads(calls[0].content)["messages"][0]["content"]


def test_an_empty_model_reply_speaks_the_fallback_and_tells_the_office(settings):
    app, auth, actions, calls = make(settings, mode="empty")
    with TestClient(app) as client:
        body = client.post("/api/reviews", json=ASK, headers=auth).json()
    assert body["answered"] is True and body["message"]["text"].startswith(fallback.TROUBLE)
    assert fallback.TOLD in body["message"]["text"]
    (review,) = [a for a in actions if a["type"] == "request_review"]
    assert review.get("notify") is not False  # "I've saved your question for the office" is true: the office is told
    assert body["handoff"] is True and body["webhook"] == "sent"


def test_a_failed_save_never_claims_the_question_was_saved(settings):
    app, auth, actions, calls = make(settings, mode="empty")
    pumps = app.state.pumps

    async def broken(**_kw):
        from pump_assistant.pumps_api import PumpsError
        raise PumpsError("Office down")
    pumps.request_review = broken
    with TestClient(app) as client:
        body = client.post("/api/reviews", json=ASK, headers=auth).json()
    text = body["message"]["text"]
    assert body["answered"] is True and body["saved"] is False
    assert "saved your question" not in text and "couldn't reach the office" in text


def test_a_handoff_left_unanswered_for_10_minutes_tells_the_tech_to_call_once(settings):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    from pump_assistant import local_ai
    old = (datetime.now(ZoneInfo("America/New_York")) - timedelta(minutes=12)).strftime("%Y-%m-%d %H:%M:%S")
    pending = [{"id": 70, "status": "pending", "request_type": "ask", "question": "Warranty?", "created_at": old}]
    assert 11 < local_ai.handoff_age_minutes({"reviews": pending}) < 13
    app, auth, actions, calls = make(settings, reviews=pending)
    with TestClient(app) as client:
        text = client.post("/api/reviews", json=ASK, headers=auth).json()["message"]["text"]
    assert text.startswith(local_ai.HANDOFF_TIMED_OUT)
    fresh = [{**pending[0], "created_at": datetime.now(ZoneInfo("America/New_York")).strftime("%Y-%m-%d %H:%M:%S")}]
    assert local_ai.handoff_age_minutes({"reviews": fresh}) < 1
    assert local_ai.handoff_age_minutes({"reviews": [{**pending[0], "status": "answered"}]}) is None


def test_job_and_scada_lookups_run_together_and_are_cached(settings):
    import time
    seen = []
    inner = pumps_handler([], lessons={"job": [], "q": []})

    def wrapped(request):
        seen.append((time.monotonic(), request.url.path, dict(request.url.params)))
        return inner(request)

    settings = dataclasses.replace(settings, local_ai_url="https://mac-mini.test", local_ai_key=LOCAL_KEY)
    app = create_app(settings, pumps_transport=httpx.MockTransport(wrapped), local_ai_transport=local_mock([]))
    auth = {"Authorization": "Bearer " + app.state.auth.mint("Tech phone")}
    with TestClient(app) as client:
        assert client.post("/api/reviews", json=ASK, headers=auth).json()["answered"] is True
        first = [p for _t, p, _q in seen]
        seen.clear()
        assert client.post("/api/reviews", json={**ASK, "request_type": "followup",
                                                 "question": "The intake is clean."}, headers=auth).json()["answered"]
    assert "/pumps/api/agent/jobs/41" in first and "/pumps/api/agent/scada" in first
    # Second question on the same visit reuses the job card, SCADA payload and lessons.
    second_paths = [p for _t, p, _q in seen]
    assert second_paths.count("/pumps/api/agent/jobs/41") == 0
    assert second_paths.count("/pumps/api/agent/scada") == 0


def test_scada_age_still_comes_from_the_snapshot_timestamp(settings):
    from datetime import datetime, timedelta, timezone
    from pump_assistant.scada import PumpsAgentScadaProvider

    captured = (datetime.now(timezone.utc) - timedelta(minutes=12)).strftime("%Y-%m-%dT%H:%M:%SZ")
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(200, json={"scada": [{"client": "Hodges Funeral Home", "live": {"pressure_psi": 58},
                                                    "captured_at": captured}]})

    from pump_assistant.pumps_api import PumpsClient
    pumps = PumpsClient("https://pumps.test", "pump-secret-key", transport=httpx.MockTransport(handler))
    provider = PumpsAgentScadaProvider(pumps)

    async def twice():
        first = await provider.station_live("Hodges Funeral Home")
        second = await provider.station_live("Hodges Funeral Home")
        return first, second

    first, second = asyncio.run(twice())
    assert calls == ["/pumps/api/agent/scada"]  # cached payload
    assert first["age_minutes"] == second["age_minutes"]
    assert 11 <= first["age_minutes"] <= 13  # from captured_at, not from cache time


def test_lessons_with_a_question_are_cached(settings):
    hits = []
    lessons = {"job": [], "q": [{"symptom": "F004", "cause": "Clogged intake"}]}
    inner = pumps_handler([], lessons=lessons)

    def handler(request):
        if request.url.path == "/pumps/api/agent/lessons":
            hits.append(dict(request.url.params))
        return inner(request)

    settings = dataclasses.replace(settings, local_ai_url="https://mac-mini.test", local_ai_key=LOCAL_KEY)
    app = create_app(settings, pumps_transport=httpx.MockTransport(handler), local_ai_transport=local_mock([]))
    auth = {"Authorization": "Bearer " + app.state.auth.mint("Tech phone")}
    with TestClient(app) as client:
        client.post("/api/reviews", json=ASK, headers=auth)
        client.post("/api/reviews", json={**ASK, "question": "Why did the drive trip?"}, headers=auth)
    q_hits = [h for h in hits if h.get("q")]
    assert len(q_hits) == 1


def test_a_repeated_reply_is_replaced_without_a_second_qwen_call(settings):
    calls = []

    def qwen(request):
        calls.append(request)
        return httpx.Response(200, json={"message": {"role": "assistant", "content": "Photograph the keypad"}})

    app, auth, actions, _calls = make(settings)
    app.state.local_ai._client._transport = httpx.MockTransport(qwen)
    with TestClient(app) as client:
        body = client.post("/api/reviews", json=ASK, headers=auth).json()
    assert len(calls) == 1
    assert body["message"]["text"] != "Photograph the keypad"
    assert "repeat_replaced" in body.get("fixes", [])
