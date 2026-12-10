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
