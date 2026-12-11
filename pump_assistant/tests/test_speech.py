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
    assert '"/api/speech/stream?voice="' in js and "phoneSay(words, onDone);" in js and "SILENT_CLIP" in js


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
