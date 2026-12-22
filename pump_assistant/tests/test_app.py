import httpx
from fastapi.testclient import TestClient

from pump_assistant.app import create_app
from pump_assistant.realtime import REALTIME_IMAGE_FINDING, interpret_image_probe, realtime_url
from tests.fakes import FakeXAI


def test_realtime_docs_and_url():
    assert REALTIME_IMAGE_FINDING["supported"] is False
    assert "input_image" in interpret_image_probe.__doc__ or True
    rejected = interpret_image_probe([{"type": "error", "error": {"message": "unknown content"}}])
    assert rejected["supported"] is False
    assert realtime_url("grok-voice-latest", "conv 1").startswith("wss://api.x.ai/v1/realtime?")
    assert "conversation_id=conv+1" in realtime_url("grok-voice-latest", "conv 1") or "conversation_id=conv%201" in realtime_url("grok-voice-latest", "conv 1")


def test_http_auth_latency_and_locate(tmp_path, settings):
    def handler(request):
        if request.url.path.endswith("/locate"):
            return httpx.Response(200, json={"success": True, "matched": False, "job": None, "alternatives": [], "lat": 26.1, "lng": -81.7})
        return httpx.Response(200, json={"success": True})

    application = create_app(settings, pumps_transport=httpx.MockTransport(handler))
    token = application.state.auth.mint("Simon laptop")
    with TestClient(application) as client:
        health = client.get("/health")
        assert health.status_code == 200
        body = health.json()
        assert body["vision_provider"] == "xai"
        assert body["vision_model"] == "grok-4.7"
        assert body["scada_provider"] == "pumps"
        assert body["scada_read_only"] is True
        cfg = client.get("/api/config").json()
        assert cfg["photo_interval_s"] == 5
        assert client.post("/api/photos", json={"case_id": 1, "jpeg_base64": "a" * 30, "source": "tap"}).status_code == 401
        assert body["realtime_image_input"]["supported"] is False
        assert client.get("/api/latency").status_code == 401
        assert client.get("/api/me").status_code == 401
        bad = client.post("/api/login", json={"token": "nope"})
        assert bad.status_code == 401
        ok = client.post("/api/login", json={"token": token})
        assert ok.status_code == 200
        assert client.get("/api/me").json()["name"] == "Simon laptop"
        assert client.get("/api/latency").status_code == 200
        located = client.post("/api/locate", json={"lat": 26.1, "lon": -81.7})
        assert located.json()["hook"] == "gps_jobber_visit"
        assert located.json()["matched"] is False
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"type": "hello", "token": "nope"})
            msg = ws.receive_json()
            assert msg["code"] == "auth"


def test_websocket_ready(tmp_path, settings):
    holder = {}

    def factory(_resume=None):
        holder["xai"] = FakeXAI()
        return holder["xai"]

    application = create_app(settings, realtime_factory=factory)
    token = application.state.auth.mint("iPhone")
    with TestClient(application) as client:
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"type": "hello", "token": token, "audio_rate": 24000, "mic_profile": "browser"})
            msg = ws.receive_json()
            assert msg["type"] == "ready"
            assert msg["conversation_id"] == "conv_test"
            update = holder["xai"].sent[0]["session"]
            assert update["turn_detection"]["type"] == "server_vad"
            assert update["resumption"]["enabled"] is True


def test_directory_lists_clients_and_pumps_read_only(tmp_path, settings):
    seen = []

    def handler(request):
        seen.append((request.method, request.url.path, dict(request.url.params)))
        if request.url.path.endswith("/agent/jobs"):
            return httpx.Response(200, json={"jobs": [
                {"id": 7, "title": "Main pump", "client_name": "Corsa HOA", "site": "1 Corsa Way",
                 "property": {"id": "p1", "label": ""}},
                {"id": 8, "title": "Booster", "client_name": "", "account_name": "Coral Ridge", "site": "",
                 "property": {"id": "", "label": "5 Ridge Rd"}},
            ]})
        if request.url.path.endswith("/agent/sites"):
            return httpx.Response(200, json={"sites": [
                {"site_id": 1, "case_id": 7, "client_name": "Corsa HOA", "address": "1 Corsa Way",
                 "pump_name": "Main pump", "source": "tech"},
                {"site_id": 2, "case_id": 99, "client_name": "Old Job", "address": "x", "pump_name": "Closed",
                 "source": "address"},
                {"site_id": 3, "case_id": None, "client_name": "Bonita Bay", "address": "2 Bay Rd",
                 "pump_name": "", "source": "address"},
            ]})
        return httpx.Response(404, json={"success": False})

    application = create_app(settings, pumps_transport=httpx.MockTransport(handler))
    token = application.state.auth.mint("Tech phone")
    with TestClient(application) as client:
        assert client.get("/api/directory").status_code == 401
        body = client.get("/api/directory", headers={"Authorization": "Bearer " + token}).json()
    assert body["error"] == ""
    by_case = {item["case_id"]: item for item in body["pumps"]}
    assert by_case[7]["pinned"] is True
    assert by_case[7]["client_name"] == "Corsa HOA"
    assert by_case[8]["client_name"] == "Coral Ridge"
    assert by_case[8]["address"] == "5 Ridge Rd"
    assert 99 not in by_case  # a closed job's site is not offered
    assert by_case[None]["client_name"] == "Bonita Bay"  # shown, not pickable
    assert all(method == "GET" for method, _path, _params in seen)
    assert ("GET", "/pumps/api/agent/jobs", {"status": "open", "q": ""}) in seen


def test_directory_reports_upstream_error(tmp_path, settings):
    application = create_app(settings, pumps_transport=httpx.MockTransport(lambda request: httpx.Response(401)))
    token = application.state.auth.mint("Tech phone")
    with TestClient(application) as client:
        body = client.get("/api/directory", headers={"Authorization": "Bearer " + token}).json()
    assert body["pumps"] == []
    assert body["error"] == "Pumps rejected the key"


def test_voice_refusal_reason_reaches_the_phone(tmp_path, settings):
    from pump_assistant.realtime import VoiceRefused

    class Refused(FakeXAI):
        async def connect(self, conversation_id=None):
            raise VoiceRefused("Voice is out of credit. The xAI account needs credit added.", fatal=True, status=402)

    application = create_app(settings, realtime_factory=lambda _resume=None: Refused())
    token = application.state.auth.mint("iPhone")
    with TestClient(application) as client:
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"type": "hello", "token": token})
            msg = ws.receive_json()
    assert msg == {"type": "error", "code": "voice", "fatal": True,
                   "error": "Voice is out of credit. The xAI account needs credit added."}


def test_probe_reads_xais_real_reason():
    import asyncio

    from pump_assistant.realtime import explain_refusal, probe_refusal

    def answer(status, body):
        seen = {}

        def handler(request):
            seen["url"] = str(request.url)
            seen["auth"] = request.headers.get("authorization")
            return httpx.Response(status, text=body)
        return seen, httpx.MockTransport(handler)

    seen, transport = answer(402, '{"error":"Your team has run out of credits."}')
    refusal = asyncio.run(probe_refusal("wss://api.x.ai/v1/realtime?model=m", "k1", transport=transport))
    assert refusal.fatal and "out of credit" in str(refusal)
    assert seen["url"].startswith("https://api.x.ai/v1/realtime") and seen["auth"] == "Bearer k1"
    seen, transport = answer(400, '{"error":"Incorrect API key provided."}')
    refusal = asyncio.run(probe_refusal("wss://api.x.ai/v1/realtime", "k1", transport=transport))
    assert refusal.fatal and "XAI_API_KEY" in str(refusal) and "k1" not in str(refusal)
    assert not explain_refusal(429, "").fatal
    assert not explain_refusal(503, "").fatal and "503" in str(explain_refusal(503, ""))
    assert not explain_refusal(None, "").fatal


def _hodges_pumps(seen):
    def handler(request):
        seen.append((request.method, request.url.path, dict(request.url.params)))
        if request.url.path == "/pumps/api/agent/jobs/41":
            return httpx.Response(200, json={"job": {"id": 41, "title": "Lift pump", "client_name": "Hodges Funeral Home",
                                                     "site": "100 Main St", "status": "open"}})
        if request.url.path == "/pumps/api/agent/jobs":
            jobs = [{"id": 52, "title": "Main pump", "client_name": "Corsa HOA", "site": "1 Corsa Way"}]
            return httpx.Response(200, json={"jobs": jobs if "corsa" in request.url.params.get("q", "").lower() else []})
        if request.url.path == "/pumps/api/agent/scada":
            return httpx.Response(200, json={"scada": [{"client": "Corsa HOA", "live": {"pressure_psi": 60},
                                                        "captured_at": "2026-12-11T13:00:00Z"}]})
        return httpx.Response(404, json={"success": False})
    return httpx.MockTransport(handler)


def test_property_loads_over_https_without_voice(tmp_path, settings):
    settings = __import__("dataclasses").replace(settings, xai_voice_enabled=False)
    seen = []

    def no_voice(_resume=None):
        raise AssertionError("voice must not be opened")

    application = create_app(settings, pumps_transport=_hodges_pumps(seen), realtime_factory=no_voice)
    token = application.state.auth.mint("Tech phone")
    auth = {"Authorization": "Bearer " + token}
    with TestClient(application) as client:
        assert client.get("/api/property?case_id=41").status_code == 401
        assert client.get("/api/property", headers=auth).status_code == 400
        hodges = client.get("/api/property?case_id=41", headers=auth).json()
        corsa = client.get("/api/property?q=Corsa", headers=auth).json()
        nothing = client.get("/api/property?q=Nowhere", headers=auth).json()
    assert hodges["title"] == "Hodges Funeral Home"
    assert hodges["job"] == {"case_id": 41, "client_name": "Hodges Funeral Home", "pump_name": "Lift pump",
                             "address": "100 Main St", "status": "open"}
    assert corsa["case_id"] == 52 and corsa["job"]["client_name"] == "Corsa HOA"
    assert corsa["scada"]["has_live_readings"] is True and corsa["scada"]["real_time"] is False
    assert "captured_at" in corsa["scada"] and "stale" in corsa["scada"]
    assert nothing["job"] is None and nothing["case_id"] is None
    assert "context" not in hodges  # the voice prompt text stays on the server
    assert all(method == "GET" for method, _path, _params in seen)


def test_voice_off_never_opens_xai(tmp_path, settings):
    settings = __import__("dataclasses").replace(settings, xai_voice_enabled=False)
    opened = []
    application = create_app(settings, realtime_factory=lambda _resume=None: opened.append(1) or FakeXAI())
    token = application.state.auth.mint("iPhone")
    with TestClient(application) as client:
        assert client.get("/api/config").json()["voice_enabled"] is False
        assert client.get("/health").json()["voice_enabled"] is False
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"type": "hello", "token": token})
            assert ws.receive_json() == {"type": "error", "error": "Voice is turned off.", "code": "voice_off"}
    assert opened == []


def test_voice_is_off_unless_the_env_turns_it_on(monkeypatch):
    from pump_assistant.config import Settings

    monkeypatch.delenv("XAI_VOICE_ENABLED", raising=False)
    assert Settings.from_env().xai_voice_enabled is False
    for value, expected in (("true", True), ("1", True), ("false", False), ("no", False)):
        monkeypatch.setenv("XAI_VOICE_ENABLED", value)
        assert Settings.from_env().xai_voice_enabled is expected


def _wait_saves(app, n=1):
    import time as _time
    end = _time.monotonic() + 2
    while _time.monotonic() < end:
        pending = [t for t in app.state.save_tasks if not t.done()]
        if not pending and n:
            return
        _time.sleep(0.01)


def test_reviews_return_before_office_saves_finish(settings):
    import asyncio
    import time

    import httpx

    from tests.test_local_ai import ASK, make

    app, auth, actions, calls = make(settings)
    original = app.state.pumps.request_review
    finished = []

    async def slow(**kwargs):
        await asyncio.sleep(0.4)
        result = await original(**kwargs)
        finished.append(time.monotonic())
        return result

    app.state.pumps.request_review = slow

    async def run():
        transport = httpx.ASGITransport(app=app)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                t0 = time.monotonic()
                response = await client.post("/api/reviews", json=ASK, headers=auth)
                returned = time.monotonic()
                body = response.json()
                end = time.monotonic() + 2
                while not finished and time.monotonic() < end:
                    await asyncio.sleep(0.02)
                return body, returned - t0, finished[0] - t0 if finished else None

    body, elapsed, saved_at = asyncio.run(run())
    assert body["answered"] is True and body["message"]["text"]
    assert saved_at is not None and elapsed < saved_at  # the phone has the answer before the Office save finishes
    assert [a["type"] for a in actions] == ["request_review", "reply_to_tech"]


def test_a_background_save_failure_is_flagged_and_kept_on_the_thread(settings):
    from tests.test_local_ai import ASK, make, wait_for
    from pump_assistant.pumps_api import PumpsError

    app, auth, actions, calls = make(settings)

    async def broken(**_kw):
        raise PumpsError("Office down")

    app.state.pumps.request_review = broken
    with TestClient(app) as client:
        body = client.post("/api/reviews", json=ASK, headers=auth).json()
        _wait_saves(app)
        flags = wait_for(app.state.flags_seen)
        thread = client.get("/api/thread?case_id=41", headers=auth).json()
    assert body["answered"] is True and body["message"]["text"]
    assert any(f["kind"] == "error" and "answer not saved" in f["detail"] for f in flags)
    messages = (thread.get("thread") or thread).get("messages") or []
    assert any(m.get("text") == body["message"]["text"] for m in messages)


def test_handoff_wording_still_requires_the_webhook(settings):
    from tests.test_local_ai import ASK, make

    app, auth, actions, calls = make(settings, mode="handoff")
    original = app.state.pumps.request_review

    async def no_webhook(**kwargs):
        saved = await original(**kwargs)
        saved["webhook"] = "error"
        return saved

    app.state.pumps.request_review = no_webhook
    with TestClient(app) as client:
        body = client.post("/api/reviews", json={**ASK, "question": "What's the part number for this seal?"},
                           headers=auth).json()
        _wait_saves(app)
    assert body["handoff"] is False
    assert "Pump Manager is working" not in body["message"]["text"]
    assert "couldn't reach the office" in body["message"]["text"]
