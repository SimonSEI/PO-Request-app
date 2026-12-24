import asyncio
import dataclasses

from fastapi.testclient import TestClient

from pump_assistant.app import create_app
from pump_assistant.speech import VOICES, Speech, SpeechError, clean


def _app(settings, synth):
    application = create_app(settings, speech_synth=synth)
    token = application.state.auth.mint("Tech phone")
    return application, {"Authorization": "Bearer " + token}


def test_pump_managers_answer_is_read_by_andrew(settings):
    calls = []

    async def synth(text, neural):
        calls.append((text, neural))
        return b"ID3-fake-mp3"

    application, auth = _app(settings, synth)
    with TestClient(application) as client:
        cfg = client.get("/api/config").json()["tts"]
        assert cfg["enabled"] is True and cfg["default"] == "andrew"
        assert [v["id"] for v in cfg["voices"]] == ["andrew"]  # one voice for every answer
        assert client.post("/api/speech", json={"text": "Hi"}).status_code == 401
        assert client.post("/api/speech", json={"text": "  "}, headers=auth).status_code == 400
        r = client.post("/api/speech", json={"text": "Check the **intake** screen."}, headers=auth)
        assert r.status_code == 200 and r.headers["content-type"] == "audio/mpeg" and r.content == b"ID3-fake-mp3"
        # Any other voice name, old or made up, is still read by Andrew.
        client.post("/api/speech", json={"text": "Second", "voice": "ava"}, headers=auth)
        client.post("/api/speech", json={"text": "Third", "voice": "en-US-Robot; rm"}, headers=auth)
        # The same words again come from the cache.
        client.post("/api/speech", json={"text": "Check the **intake** screen."}, headers=auth)
    andrew = VOICES["andrew"][0]
    assert calls == [("Check the intake screen.", andrew), ("Second", andrew), ("Third", andrew)]


def test_the_phone_falls_back_to_its_own_voice_when_the_natural_one_fails(settings):
    async def broken(_text, _neural):
        raise OSError("no route to the voice service")

    application, auth = _app(settings, broken)
    with TestClient(application) as client:
        r = client.post("/api/speech", json={"text": "Hello"}, headers=auth)
    assert r.status_code == 503 and "unavailable" in r.json()["error"]


def test_natural_voice_can_be_turned_off(settings):
    async def never(_text, _neural):
        raise AssertionError("must not be called")

    application, auth = _app(dataclasses.replace(settings, tts_enabled=False), never)
    with TestClient(application) as client:
        assert client.get("/api/config").json()["tts"]["enabled"] is False
        assert client.post("/api/speech", json={"text": "Hello"}, headers=auth).status_code == 503


def test_clean_reads_words_not_markup():
    assert clean("See **this**: https://x.test/a?b=1 _now_") == "See this : link now"
    assert len(clean("a" * 9000)) == 2500
    speech = Speech(synth=None, enabled=True)
    try:
        asyncio.run(speech.mp3("", "andrew"))
    except SpeechError as exc:
        assert "Nothing" in str(exc)
    else:
        raise AssertionError("empty text must be refused")


def test_phone_plays_the_natural_voice_and_falls_back():
    js = open(__file__.replace("tests/test_speech.py", "static/app.js")).read()
    assert '"/api/speech/stream?voice="' in js and "phoneSay(words, finish);" in js and "SILENT_CLIP" in js


def test_mic_stays_off_while_the_voice_plays():
    """Dec 2026: the voice sounded raspy with AirPods in - an open mic drops them into call-quality audio. Long
    answers play in parts, and in the gap between parts the mic could listen again. The mic stays off from the first
    word until 300 ms after the last (no echo), then listening resumes; tapping the mic still interrupts at once."""
    js = open(__file__.replace("tests/test_speech.py", "static/app.js")).read()
    listen = js[js.index("function listen() {"):]
    assert 'if (speaking) { trace("mic-wait", "voice playing"); return; }' in listen[:400]
    say = js[js.index("async function say(text, onDone) {"):js.index("function speechParts(")]
    assert "speakingStart();" in say and "speakingEnd(onDone)" in say
    assert "onDone()" not in say  # listening resumes only through speakingEnd, after the tail
    assert "const SPEAK_TAIL_MS = 300;" in js
    tracks = js[js.index("function micTracks(on) {"):js.index("function speakingStart()")]
    assert "track.enabled = on" in tracks and "ctx.suspend()" in tracks and "ctx.resume()" in tracks
    stop = js[js.index("function stopSpeech() {"):js.index("let speaking = false;")]
    assert "speaking = false; micTracks(true);" in stop  # interrupting gives the mic back at once


def test_andrew_streams_with_the_sign_in_cookie(settings):
    async def synth(text, neural):
        return b"ID3-" + text.encode()

    application, auth = _app(settings, synth)
    with TestClient(application) as client:
        assert client.get("/api/speech/stream?text=Hi").status_code == 401
        me = client.get("/api/me", headers=auth)  # a phone signed in before cookies gets one here
        assert "pa_device" in me.cookies or "pa_device" in client.cookies
        r = client.get("/api/speech/stream", params={"text": "Check the screen.", "voice": "andrew"})
        assert r.status_code == 200 and r.headers["content-type"] == "audio/mpeg"
        assert r.content == b"ID3-Check the screen."
        assert client.get("/api/speech/stream", params={"text": "  "}).status_code == 400


def test_the_page_always_loads_this_builds_script(settings):
    application, _auth = _app(settings, None)
    with TestClient(application) as client:
        page = client.get("/")
    assert page.headers["cache-control"] == "no-cache"
    assert '/static/app.js?v=' in page.text and '/static/app.css?v=' in page.text


def _mac_settings(settings):
    return dataclasses.replace(settings, local_tts_url="https://mac.test", local_tts_key="mac-secret",
                               local_tts_voice="en-US-AndrewMultilingualNeural", tts_order="mac,microsoft")


def test_andrew_comes_from_the_mac_mini_when_it_is_set_up(settings, caplog):
    import httpx

    seen = []

    def mac(request):
        seen.append(request)
        return httpx.Response(200, content=b"ID3-mac-mp3")

    async def edge(_text, _neural):
        raise AssertionError("Microsoft must not be asked when the Mac answers")

    application = create_app(_mac_settings(settings), speech_synth=edge, local_tts_transport=httpx.MockTransport(mac))
    token = application.state.auth.mint("Tech phone")
    with TestClient(application) as client:
        assert client.get("/health").json().get("local_voice_configured") is True
        assert client.get("/api/config").json()["tts"]["voices"][0]["name"] == "Andrew"
        client.get("/api/me", headers={"Authorization": "Bearer " + token})
        r = client.get("/api/speech/stream", params={"text": "Check the intake.", "voice": "andrew"})
        assert r.status_code == 200 and r.content == b"ID3-mac-mp3"
        assert r.headers["content-length"] == str(len(b"ID3-mac-mp3"))  # whole clip: iPhone plays it at once
    request = seen[0]
    assert request.url == "https://mac.test/v1/audio/speech"
    assert request.headers["authorization"] == "Bearer mac-secret"
    body = __import__("json").loads(request.content)
    assert body["input"] == "Check the intake." and body["voice"] == "en-US-AndrewMultilingualNeural"
    assert body["response_format"] == "wav"  # default: skip MP3 hiss unless LOCAL_TTS_FORMAT is set
    assert "mac-secret" not in caplog.text


def test_microsoft_reads_it_when_the_mac_mini_voice_is_down(settings, caplog):
    import httpx

    def mac(_request):
        raise httpx.ConnectError("Mac asleep")

    async def edge(text, _neural):
        return b"ID3-edge-" + text.encode()

    application = create_app(_mac_settings(settings), speech_synth=edge, local_tts_transport=httpx.MockTransport(mac))
    token = application.state.auth.mint("Tech phone")
    with TestClient(application) as client:
        r = client.post("/api/speech", json={"text": "Hello"}, headers={"Authorization": "Bearer " + token})
    assert r.status_code == 200 and r.content == b"ID3-edge-Hello"
    assert "Local voice failed" in caplog.text and "mac-secret" not in caplog.text


def test_the_answers_voice_is_made_once_and_started_before_the_phone_asks():
    calls = []

    async def synth(text, _neural):
        calls.append(text)
        await asyncio.sleep(0.05)
        return b"ID3-" + text.encode()

    async def run():
        speech = Speech(synth=synth)
        speech.prepare("Check the intake screen.")       # the moment the answer is ready
        await asyncio.sleep(0.01)
        got = await asyncio.gather(speech.mp3("Check the intake screen."), speech.mp3("Check the intake screen."))
        return got

    got = asyncio.run(run())
    assert got == [b"ID3-Check the intake screen."] * 2 and calls == ["Check the intake screen."]


def test_the_macs_wav_voice_is_sent_as_wav():
    from pump_assistant.speech import media_type
    assert media_type(b"RIFF\x00\x00\x00\x00WAVEfmt ") == "audio/wav"
    assert media_type(b"ID3\x04\x00\x00\x00\x00\x00\x00") == "audio/mpeg"


def test_photo_numbers_are_never_read_out():
    from pump_assistant.speech import clean
    assert clean("I don't see burn marks in these 8 photos, and photo 272 came through black.") == \
        "I don't see burn marks in these photos, and one photo came through black."
    assert clean("Thanks. Photos 282 to 285 show the trash can.") == "Thanks. The latest photos show the trash can."
    assert clean("The gauge reads 58 psi (photo #276).") == "The gauge reads 58 psi."
    assert clean("Step 2. Take one photo of the nameplate at 3 feet.") == "Step 2. Take one photo of the nameplate at 3 feet."


def _xai_settings(settings, **extra):
    return dataclasses.replace(_mac_settings(settings), premium_tts="xai", xai_tts_voice="rex", **extra)


def test_the_clear_xai_voice_reads_first_and_the_mac_is_not_asked(settings, caplog):
    import json
    import logging

    import httpx

    seen = []

    def xai(request):
        seen.append(request)
        return httpx.Response(200, content=b"ID3-xai", headers={"content-type": "audio/mpeg"})

    def mac(_request):
        raise AssertionError("The Mac must not be asked when xAI answers")

    caplog.set_level(logging.INFO)
    application = create_app(_xai_settings(settings), local_tts_transport=httpx.MockTransport(mac),
                             premium_tts_transport=httpx.MockTransport(xai))
    token = application.state.auth.mint("Tech phone")
    with TestClient(application) as client:
        assert client.get("/health").json().get("premium_voice_configured") is True
        assert client.get("/api/config").json()["tts"]["voices"][0]["name"] == "Rex"
        client.get("/api/me", headers={"Authorization": "Bearer " + token})
        r = client.get("/api/speech/stream", params={"text": "Check the **intake**.", "voice": "andrew"})
        assert r.status_code == 200 and r.content == b"ID3-xai"
    request = seen[0]
    assert str(request.url) == "https://api.x.ai/v1/tts"
    assert request.headers["authorization"] == "Bearer xai-test-key"
    body = json.loads(request.content)
    assert body["voice_id"] == "rex" and body["language"] == "en"
    assert "intake" in body["text"] and "*" not in body["text"]
    assert "xai-test-key" not in caplog.text and "provider=xai" in caplog.text


def test_an_unknown_xai_voice_switches_to_eve_once(settings, caplog):
    import json

    import httpx

    voices = []

    def xai(request):
        voice = json.loads(request.content)["voice_id"]
        voices.append(voice)
        return httpx.Response(400 if voice == "rex" else 200, content=b"ID3-" + voice.encode())

    application = create_app(_xai_settings(settings), premium_tts_transport=httpx.MockTransport(xai))
    token = application.state.auth.mint("Tech phone")
    auth = {"Authorization": "Bearer " + token}
    with TestClient(application) as client:
        assert client.post("/api/speech", json={"text": "One"}, headers=auth).content == b"ID3-eve"
        assert client.post("/api/speech", json={"text": "Two"}, headers=auth).content == b"ID3-eve"
    assert voices == ["rex", "eve", "eve"]


def test_the_mac_reads_it_when_xai_is_down(settings, caplog):
    import httpx

    def xai(_request):
        return httpx.Response(503, json={"error": "busy"})

    def mac(_request):
        return httpx.Response(200, content=b"ID3-mac")

    application = create_app(_xai_settings(settings), local_tts_transport=httpx.MockTransport(mac),
                             premium_tts_transport=httpx.MockTransport(xai))
    token = application.state.auth.mint("Tech phone")
    with TestClient(application) as client:
        r = client.post("/api/speech", json={"text": "Hello"}, headers={"Authorization": "Bearer " + token})
    assert r.status_code == 200 and r.content == b"ID3-mac"
    assert "xAI voice failed" in caplog.text and "xai-test-key" not in caplog.text


def test_the_xai_voice_is_off_unless_premium_tts_is_explicitly_xai(monkeypatch):
    from pump_assistant.config import Settings
    monkeypatch.setenv("XAI_API_KEY", "k")
    monkeypatch.delenv("PREMIUM_TTS", raising=False)
    assert Settings.from_env().premium_tts == ""
    monkeypatch.setenv("PREMIUM_TTS", "off")
    assert Settings.from_env().premium_tts == ""
    monkeypatch.setenv("PREMIUM_TTS", "xai")
    assert Settings.from_env().premium_tts == "xai"
    monkeypatch.delenv("TTS_ORDER", raising=False)
    monkeypatch.delenv("LOCAL_TTS_FORMAT", raising=False)
    env = Settings.from_env()
    assert env.tts_order == "microsoft,mac" and env.local_tts_format == "wav"


def test_no_xai_credit_rests_the_xai_voice_and_the_mac_reads(settings, caplog):
    import httpx

    calls = []

    def xai(_request):
        calls.append(1)
        return httpx.Response(402, json={"error": "no credits"})

    def mac(_request):
        return httpx.Response(200, content=b"ID3-mac")

    application = create_app(_xai_settings(settings), local_tts_transport=httpx.MockTransport(mac),
                             premium_tts_transport=httpx.MockTransport(xai))
    token = application.state.auth.mint("Tech phone")
    auth = {"Authorization": "Bearer " + token}
    with TestClient(application) as client:
        assert client.post("/api/speech", json={"text": "One"}, headers=auth).content == b"ID3-mac"
        assert client.post("/api/speech", json={"text": "Two"}, headers=auth).content == b"ID3-mac"
    assert calls == [1]  # the second answer didn't wait on another refusal
    assert "no credit on the xAI account" in caplog.text and "xai-test-key" not in caplog.text


def _wav(ms=200, rate=24000):
    samples = int(rate * ms / 1000)
    data = b"\x00\x00" * samples
    byte_rate = rate * 2
    header = (b"RIFF" + (36 + len(data)).to_bytes(4, "little") + b"WAVEfmt " + (16).to_bytes(4, "little")
              + (1).to_bytes(2, "little") + (1).to_bytes(2, "little") + rate.to_bytes(4, "little")
              + byte_rate.to_bytes(4, "little") + (2).to_bytes(2, "little") + (16).to_bytes(2, "little")
              + b"data" + len(data).to_bytes(4, "little"))
    return header + data


def test_default_order_uses_microsoft_and_never_calls_xai_unless_premium_is_set(settings):
    import httpx

    microsoft = []

    async def edge(text, _neural):
        microsoft.append(text)
        return b"ID3-edge-" + text.encode()

    def xai(_request):
        raise AssertionError("xAI must not be asked unless PREMIUM_TTS=xai")

    def mac(_request):
        raise AssertionError("Mac must not be asked when Microsoft answers")

    application = create_app(dataclasses.replace(_mac_settings(settings), tts_order="microsoft,mac"),
                             speech_synth=edge, local_tts_transport=httpx.MockTransport(mac),
                             premium_tts_transport=httpx.MockTransport(xai))
    token = application.state.auth.mint("Tech phone")
    with TestClient(application) as client:
        assert client.get("/health").json()["tts_order"] == ["microsoft", "mac"]
        assert client.get("/health").json()["premium_voice_configured"] is False
        r = client.post("/api/speech", json={"text": "Hello"}, headers={"Authorization": "Bearer " + token})
    assert r.status_code == 200 and r.content == b"ID3-edge-Hello"
    assert microsoft == ["Hello"]


def test_microsoft_stall_falls_back_to_the_mac_then_the_phone(settings):
    import httpx

    async def slow(_text, _neural):
        await asyncio.sleep(1)
        return b"ID3-too-late"

    def mac(_request):
        return httpx.Response(200, content=_wav())

    application = create_app(dataclasses.replace(_mac_settings(settings), tts_order="microsoft,mac",
                                                 tts_first_audio_s=0.1),
                             speech_synth=slow, local_tts_transport=httpx.MockTransport(mac))
    token = application.state.auth.mint("Tech phone")
    with TestClient(application) as client:
        r = client.post("/api/speech", json={"text": "Hello"}, headers={"Authorization": "Bearer " + token})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav" and r.content[:4] == b"RIFF"

    def mac_down(_request):
        raise httpx.ConnectError("Mac asleep")

    application = create_app(dataclasses.replace(_mac_settings(settings), tts_order="microsoft,mac",
                                                 tts_first_audio_s=0.1),
                             speech_synth=slow, local_tts_transport=httpx.MockTransport(mac_down))
    token = application.state.auth.mint("Tech phone 2")
    with TestClient(application) as client:
        r = client.post("/api/speech", json={"text": "Hello"}, headers={"Authorization": "Bearer " + token})
    assert r.status_code == 503  # phone reads it; never silent


def test_streaming_works_when_the_mac_voice_is_configured(settings, monkeypatch):
    import pump_assistant.speech as speech_mod

    async def chunks(_text, _voice):
        yield b"ID3-stream-"
        yield b"more"

    monkeypatch.setattr(speech_mod, "edge_stream", chunks)
    application = create_app(dataclasses.replace(settings, local_tts_url="https://mac.test", local_tts_key="k",
                                                 tts_order="microsoft,mac"))
    token = application.state.auth.mint("Tech phone")
    with TestClient(application) as client:
        client.get("/api/me", headers={"Authorization": "Bearer " + token})
        r = client.get("/api/speech/stream", params={"text": "Check the screen.", "voice": "andrew"})
    assert r.status_code == 200 and r.content == b"ID3-stream-more"


def test_mac_wav_is_served_as_wav_and_length_is_read():
    from pump_assistant.speech import audio_ms, media_type, sample_rate
    clip = _wav(ms=250, rate=24000)
    assert media_type(clip) == "audio/wav" and sample_rate(clip) == 24000
    assert 240 <= audio_ms(clip) <= 260


def test_prepared_clip_is_reused_and_never_silent():
    calls = []

    async def synth(text, _neural):
        calls.append(text)
        return b"ID3-" + text.encode()

    async def run():
        speech = Speech(synth=synth, order="microsoft,mac")
        speech.prepare("Check the intake.")
        await asyncio.sleep(0.01)
        first = await speech.mp3("Check the intake.")
        second = b"".join([chunk async for chunk in speech.stream("Check the intake.")])
        return first, second

    first, second = asyncio.run(run())
    assert first == second == b"ID3-Check the intake." and calls == ["Check the intake."]


def test_end_of_speech_wait_is_shorter_and_mic_stays_off_across_parts():
    """Documented iPhone check: say a sentence with a pause under a second in the middle; the question
    must not send until about 1.3 s of quiet. With AirPods, the mic stays off between sayParts clips."""
    js = open(__file__.replace("tests/test_speech.py", "static/app.js")).read()
    assert "quiet > 1300" in js and "}, 200);" in js
    forced = js[js.index('trace("mic-watchdog", "no end after speech; sending")'):js.index('"stuck: nothing heard')]
    assert "r.onend();" in forced and "}, 350);" in forced and "r.abort()" in forced  # never left open behind the voice
    assert "setTimeout(done, 300)" in js  # priming wait capped
    send = js[js.index("async function sendReview("):js.index("function primeSpeech(")]
    assert "uploadStill(\"tap\", true)" not in send
    parts = js[js.index("async function sayParts("):js.index("configReady.then")]
    assert 'audioMode("playback")' in parts and "speakingStart();" in parts
    assert "function voiceScore(" in js and "chosenVoice()" in js
    assert "keepTalking" in js and "setTimeout(listen, 600)" in js  # iPhone still needs this pause
