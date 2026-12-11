import asyncio
import base64
import json
import time
from pathlib import Path

import httpx

from pump_assistant.db import Database
from pump_assistant.latency import LatencyLog, percentile
from pump_assistant.library_index import Library
from pump_assistant.notes import NoteLedger
from pump_assistant.pumps_api import PumpsClient
from pump_assistant.session import VoiceSession
from tests.conftest import jpeg_b64, sine
from tests.fakes import Clock, FakeXAI, FlakyXAI, ScriptedVision

FIXTURE = Path(__file__).parent / "fixtures" / "library"


def build(tmp_path, settings, *, xai=None, vision=None, clock=None, mic_profile="browser", audio_rate=24000, resume=None, handler=None):
    def default(request):
        if request.url.path.endswith("/scada"):
            return httpx.Response(200, json={"success": True, "scada": [{"client": "Autumn Woods", "state": "current"}]})
        if request.url.path.endswith("/actions"):
            return httpx.Response(200, json={"success": True, "action": "Note", "case_id": 26, "undo_id": 3})
        return httpx.Response(200, json={"success": True, "jobs": [{"id": 26, "client_name": "Autumn Woods", "site": "PS1"}], "job": {"id": 26, "client_name": "Autumn Woods", "site": "PS1", "history": []}})

    db = Database(tmp_path / "pa.sqlite")
    pumps = PumpsClient(settings.pumps_base_url, settings.pumps_api_key, transport=httpx.MockTransport(handler or default))
    library = Library(str(FIXTURE), tmp_path / "library.sqlite")
    library.rebuild(force=True)
    settings = replace_library(settings, FIXTURE)
    vision = vision or ScriptedVision(clock)
    xai = xai or FakeXAI()
    session = VoiceSession(
        settings=settings,
        xai=xai,
        pumps=pumps,
        library=library,
        vision=vision,
        scada=__import__("pump_assistant.scada", fromlist=["build_scada"]).build_scada("pumps", pumps),
        ledger=NoteLedger(db, pumps, tmp_path / "photos"),
        latency=LatencyLog(db),
        audio_rate=audio_rate,
        mic_profile=mic_profile,
        resume_id=resume,
        clock=clock,
    )
    return session, xai, pumps


def replace_library(settings, path):
    from dataclasses import replace
    return replace(settings, pump_library_dir=str(path))


def test_session_config_resumption_and_glasses_rate(tmp_path, settings):
    async def run():
        xai = FakeXAI()
        session, xai, _pumps = build(tmp_path, settings, xai=xai, mic_profile="glasses", audio_rate=48000)
        await session.start()
        update = xai.sent[0]["session"]
        assert update["turn_detection"]["type"] == "server_vad"
        assert update["resumption"]["enabled"] is True
        assert "iQpump" in update["audio"]["input"]["transcription"]["keyterms"]
        assert update["audio"]["input"]["format"]["rate"] == 16000
        assert any(tool["name"] == "station_live" for tool in update["tools"])
        pcm = sine(48000, 440, 0.05)
        await session.on_client_message({"type": "audio", "pcm_b64": base64.b64encode(pcm).decode(), "rate": 48000})
        audio = base64.b64decode(xai.sent[-1]["audio"])
        assert abs(len(audio) // 2 - int(0.05 * 16000)) <= 1
        assert "input_image" not in xai.texts()

    asyncio.run(run())


def test_look_acks_before_vision_and_records_provider(tmp_path, settings):
    clock = Clock()

    async def run():
        xai = FakeXAI()
        vision = ScriptedVision(clock)
        session, xai, _pumps = build(tmp_path, settings, xai=xai, vision=vision, clock=clock)
        await session.start()
        await session.on_xai_event({
            "type": "response.function_call_arguments.done",
            "name": "look",
            "call_id": "c1",
            "arguments": json.dumps({"question": "What does the gauge read?"}),
        })
        assert any("Looking now." in json.dumps(item) for item in xai.sent)
        assert vision.calls == 0
        await session.on_xai_event({"type": "response.done"})
        await asyncio.wait_for(session.frame_requested.wait(), 1)
        assert vision.calls == 0
        need = [msg for msg in session.emitted if msg["type"] == "need_frame"][-1]
        await session.on_client_message({
            "type": "frame",
            "request_id": need["request_id"],
            "jpeg_b64": jpeg_b64("white"),
            "capture_ms": 12,
            "client_sent_ms": clock() * 1000 - 40,
        })
        await asyncio.wait_for(session.idle.wait(), 1)
        assert vision.calls == 1
        assert vision.modes == ["look"]
        blob = xai.texts()
        assert "input_image" not in blob
        assert "Gauge reads 50 psi." in blob
        assert any(item.get("type") == "response.create" for item in xai.sent)
        await session.on_xai_event({"type": "response.created", "response_id": "ack"})
        await session.on_xai_event({
            "type": "response.output_audio.delta",
            "response_id": "answer",
            "delta": base64.b64encode(b"\x01\x00").decode(),
        })
        rows = session.latency.recent()
        assert rows[0]["provider"] == "xai"
        assert rows[0]["model"] == "grok-4.7"
        assert rows[0]["hops"]["vision_ms"] == 200.0
        assert "ack_send_ms" in rows[0]["hops"]

    asyncio.run(run())


def test_watch_skips_duplicates_and_stays_quiet(tmp_path, settings):
    clock = Clock()

    async def run():
        xai = FakeXAI()
        vision = ScriptedVision(clock, relevant=False, text='{"relevant": false, "say": ""}')
        session, xai, _pumps = build(tmp_path, settings, xai=xai, vision=vision, clock=clock)
        await session.start()
        sent_before = len(xai.sent)
        session.watch_enabled = True
        frame = {"type": "frame", "purpose": "watch", "jpeg_b64": jpeg_b64("white"), "capture_ms": 5}
        await session.on_client_message(frame)
        await asyncio.wait_for(session.idle.wait(), 1)
        assert vision.calls == 1
        clock.advance(3)
        await session.on_client_message(frame)
        await asyncio.sleep(0.01)
        assert vision.calls == 1
        assert session.frame_gate.skipped >= 1
        assert not any(item.get("type") == "response.create" for item in xai.sent[sent_before:])
        rows = session.latency.recent()
        assert rows[0]["kind"] == "watch"
        assert rows[0]["provider"] == "xai"
        assert rows[0]["model"] == "grok-4.7"

    asyncio.run(run())


def test_note_yes_posts_once_and_replay_does_not(tmp_path, settings):
    clock = Clock()
    posts = []

    def handler(request):
        if request.url.path.endswith("/actions"):
            posts.append(json.loads(request.content))
            return httpx.Response(200, json={"success": True, "action": "Note", "case_id": 26})
        return httpx.Response(200, json={"success": True, "scada": [], "jobs": []})

    async def run():
        xai = FakeXAI()
        session, xai, _pumps = build(tmp_path, settings, xai=xai, clock=clock, handler=handler)
        await session.start()
        await session.on_xai_event({
            "type": "response.function_call_arguments.done",
            "name": "propose_note",
            "call_id": "n1",
            "arguments": json.dumps({"case_id": 26, "text": "Reset the drive once."}),
        })
        await session.on_xai_event({"type": "response.done"})
        await asyncio.wait_for(session.idle.wait(), 1)
        spoken = [item for item in xai.sent if item.get("item", {}).get("type") == "force_message"]
        assert "Reset the drive once." in json.dumps(spoken[-1])
        assert not any(item.get("type") == "response.create" for item in xai.sent)
        pending = [msg for msg in session.emitted if msg["type"] == "note_pending"][-1]
        await session.on_client_message({"type": "user_text", "text": "yes but change it"})
        assert posts == []
        await session.on_xai_event({
            "type": "response.function_call_arguments.done",
            "name": "propose_note",
            "call_id": "n2",
            "arguments": json.dumps({"case_id": 26, "text": "Reset the drive once."}),
        })
        await session.on_xai_event({"type": "response.done"})
        await asyncio.wait_for(session.idle.wait(), 1)
        pending = [msg for msg in session.emitted if msg["type"] == "note_pending"][-1]
        await session.on_xai_event({"type": "input_audio_buffer.speech_stopped"})
        await session.on_client_message({"type": "user_text", "text": "yes"})
        assert len(posts) == 1
        assert posts[0]["text"] == "Reset the drive once."
        await session.replay_keys([pending["idempotency_key"]])
        assert len(posts) == 1
        assert any(msg["status"] == "already_committed" for msg in session.emitted if msg["type"] == "note_result")

    asyncio.run(run())


def test_screen_confirm_and_unknown_tool(tmp_path, settings):
    async def run():
        xai = FakeXAI()
        session, _xai, pumps = build(tmp_path, settings, xai=xai)
        await session.start()
        await session.on_xai_event({
            "type": "response.function_call_arguments.done",
            "name": "ok_to_pay",
            "call_id": "bad",
            "arguments": "{}",
        })
        await session.on_xai_event({"type": "response.done"})
        await asyncio.wait_for(session.idle.wait(), 1)
        assert "not available" in xai.texts()
        assert not any(call[0] == "POST" for call in pumps.calls)
        await session.on_xai_event({
            "type": "response.function_call_arguments.done",
            "name": "station_live",
            "call_id": "s1",
            "arguments": json.dumps({"station": "Autumn Woods"}),
        })
        await session.on_xai_event({"type": "response.done"})
        await asyncio.wait_for(session.idle.wait(), 1)
        assert "has_live_readings" in xai.texts()
        assert "false" in xai.texts().lower() or '"has_live_readings": false' in xai.texts()

    asyncio.run(run())


def test_reconnect_resumes_and_bad_network(tmp_path, settings):
    async def run():
        xai = FakeXAI()
        session, xai, _pumps = build(tmp_path, settings, xai=xai)
        await session.start()
        cid = session.conversation_id
        await session.on_xai_down()
        lost = session.emitted[-1]
        assert lost["type"] == "connection_lost"
        assert lost["say"] == "Connection lost. Reconnecting."
        assert lost["conversation_id"] == cid

        inner = FakeXAI()
        flaky = FlakyXAI(inner, delay=0.05, drop_after=2)
        started = time.perf_counter()
        session2, _x, _p = build(tmp_path, settings, xai=flaky, resume=cid)
        await session2.start()
        assert time.perf_counter() - started >= 0.09
        assert inner.connected_resume == cid
        with pytest_raises():
            await session2.on_client_message({
                "type": "audio",
                "pcm_b64": base64.b64encode(b"\x00\x00").decode(),
                "rate": 24000,
            })

    asyncio.run(run())


def pytest_raises():
    import pytest
    return pytest.raises(ConnectionError)


def test_percentiles():
    assert percentile([1, 2, 3, 4, 5], 50) == 3
    assert percentile([1, 2, 3, 4, 5], 95) == 5
    assert percentile([], 50) is None


def test_client_has_source_interfaces_and_loss_copy():
    root = Path(__file__).resolve().parents[1] / "static" / "app.js"
    text = root.read_text()
    assert "class FrameSource" in text
    assert "class AudioSource" in text
    assert "class BrowserCameraFrameSource extends FrameSource" in text
    assert "class BrowserMicAudioSource extends AudioSource" in text
    assert "Connection lost. Reconnecting." in text
    assert "replay_commits" in text
    assert "getUserMedia" in text
    assert "speechSynthesis" in text
    assert "geolocation" in text
    assert "photo_dup_threshold" in text
    assert "source === \"interval\"" in text
    html = (root.parent / "index.html").read_text()
    assert "Pump Manager is looking" in html
    assert "photo-preview" in html


def test_typed_search_pick_never_saves_a_pin():
    root = Path(__file__).resolve().parents[1] / "static"
    text = (root / "app.js").read_text()
    # The pin is posted in one place, and only for a pick made from the phone's own GPS match.
    assert text.count("/api/sites/confirm") == 1
    assert "if (pin && lastFix)" in text
    assert "confirmJob(job, { pin: true })" in text
    assert "confirmJob(alt, { pin: true })" in text
    search = text[text.index("// ---------- Typed client search"):]
    assert "pin: true" not in search
    assert "{ pin: false }" in search
    assert "/api/directory" in search
    # Still no way to delete a photo from the phone.
    assert "DELETE" not in text and "delete_photo" not in text
    html = (root / "index.html").read_text()
    assert 'rel="manifest"' in html and "apple-touch-icon" in html
    assert 'apple-mobile-web-app-title" content="Pump Assistant"' in html
    assert "viewport-fit=cover" in html


def test_talking_over_the_assistant_stops_its_reply(tmp_path, settings):
    async def run():
        session, xai, _pumps = build(tmp_path, settings)
        await session.start()
        await session.on_xai_event({"type": "response.created", "response": {"id": "r1"}})
        await session.on_xai_event({"type": "response.output_audio.delta", "response_id": "r1", "delta": "AAAA"})
        assert any(m.get("type") == "audio" for m in session.emitted)
        before = len(session.emitted)
        await session.on_xai_event({"type": "input_audio_buffer.speech_started"})
        assert {"type": "interrupt"} in session.emitted[before:]
        assert {"type": "response.cancel"} in xai.sent
        # Late audio and captions from the reply that was talked over are dropped.
        after = len(session.emitted)
        await session.on_xai_event({"type": "response.output_audio.delta", "response_id": "r1", "delta": "AAAA"})
        await session.on_xai_event({"type": "response.output_audio_transcript.delta", "response_id": "r1", "delta": "late"})
        assert session.emitted[after:] == []
        # The next reply plays.
        mark = len(session.emitted)
        await session.on_xai_event({"type": "response.created", "response": {"id": "r2"}})
        await session.on_xai_event({"type": "response.output_audio.delta", "response_id": "r2", "delta": "AAAA"})
        assert any(m.get("type") == "audio" for m in session.emitted[mark:])

    asyncio.run(run())


def test_vision_out_of_credit_is_shown_once_and_watch_backs_off(tmp_path, settings):
    from pump_assistant.vision import VisionError

    clock = Clock()

    class Broke(ScriptedVision):
        async def describe(self, request):
            self.calls += 1
            raise VisionError("Vision is out of credit. The xAI account needs credit added before the camera can be read.")

    async def run():
        vision = Broke(clock)
        session, xai, _pumps = build(tmp_path, settings, vision=vision, clock=clock)
        await session.start()
        session.watch_enabled = True
        await session.on_client_message({"type": "frame", "purpose": "watch", "jpeg_b64": jpeg_b64("white")})
        await asyncio.wait_for(session.idle.wait(), 1)
        clock.advance(5)
        await session.on_client_message({"type": "frame", "purpose": "watch", "jpeg_b64": jpeg_b64("black")})
        await asyncio.sleep(0.01)
        assert vision.calls == 1  # paused after the failure, not retried every frame
        errors = [m for m in session.emitted if m.get("code") == "vision"]
        assert len(errors) == 1
        assert "out of credit" in errors[0]["error"]

    asyncio.run(run())


def test_phone_loads_properties_over_https_and_voice_off_means_no_socket():
    root = Path(__file__).resolve().parents[1] / "static"
    js = (root / "app.js").read_text()
    # No socket, no retry, no banner when voice is off.
    assert "if (!token() || !voiceEnabled) return;" in js
    assert "function showLost() {\n  if (!voiceEnabled) return;" in js
    assert 'msg.code === "voice_off"' in js
    # Voice off opens Photos.
    assert "if (voiceEnabled) connect();\n  else if (photoPane.hidden) openPhotos();" in js
    # One search for the whole app: the talk pane only opens the Find the job sheet; search picks never pin.
    assert 'id="property-form"' not in (root / "index.html").read_text()
    assert '$("find-job").addEventListener' in js
    assert "confirmJob({\n        case_id: entry.case_id" in js and "}, { pin: false });" in js
    # Voice off: picking the client greets and listens (the phone's speech recognition, no xAI).
    assert 'if (!voiceEnabled && !(options && options.quiet)) startConversation();' in js
    assert 'say("Hi, how can I help?", listen);' in js and "sendReview(kind, heard);" in js
    # Pump Manager replies are still read aloud with the phone's own speech.
    assert "window.speechSynthesis.speak(utter)" in js and "say(text);" in js
    html = (root / "index.html").read_text()
    assert 'id="voice-off-note"' in html and 'class="talk-hero voice-only"' in html


def test_waiting_on_pump_manager_never_spins_forever():
    js = (Path(__file__).resolve().parents[1] / "static" / "app.js").read_text()
    # A failed hand-off (the Office App says webhook: "error") is shown, not "looking".
    assert 'if (data.webhook === "error") {' in js
    assert "Pump Manager wasn't notified." in js
    # Any wait stops spinning after a few minutes with no answer.
    assert "const REVIEW_PATIENCE_MS = 10 * 60 * 1000;" in js  # Pump Manager may dig through manuals
    assert "lookingEl.hidden = !waiting || stalled;" in js
