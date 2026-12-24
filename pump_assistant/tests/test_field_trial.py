"""Before the supervised field trial (Dec 2026): what the fast-answer and free-voice changes must not break.

Saves run behind the reply, the voice is streamed while it is made, and the job card is cached; each of those is
a way to lose an answer, cut one short or work from old facts."""
import asyncio
import json
import time

import httpx
import pytest

from pump_assistant import speech as speech_mod
from pump_assistant.pumps_api import PumpsClient
from pump_assistant.speech import Speech, SpeechError
from tests.test_local_ai import ASK, make, pumps_handler

CHUNK = b"\xff\xf3\x64\xc4" + b"\x00" * 1500  # an MP3 frame header and enough data to count as playable


def office(actions, flags, *, delay=0.0, refuse=(), thread=None):
    """The Office with a memory: what is saved shows on the thread, as the real one does."""
    base = pumps_handler(actions, flags=flags)
    messages = thread if thread is not None else []

    async def handler(request):
        path = request.url.path
        if path.endswith("/thread"):
            return httpx.Response(200, json={"thread": {"messages": list(messages), "reviews": []}})
        if request.method == "POST":
            body = json.loads(request.content)
            if body["type"] in refuse:
                raise refuse[body["type"]]("office", request=request)
            if body["type"] in ("request_review", "reply_to_tech"):
                await asyncio.sleep(delay)
                tech = body["type"] == "request_review"
                messages.append({"id": len(messages) + 1, "role": "tech" if tech else "manager",
                                 "text": body["question"] if tech else body["text"]})
        return base(request)
    return httpx.MockTransport(handler)


def drive(app, run):
    async def go():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                return await run(client)
    return asyncio.run(go())


def with_office(settings, **kw):
    actions, flags = [], []
    app, auth, _, calls = make(settings)
    app.state.pumps._client = httpx.AsyncClient(base_url="http://office.test", transport=office(actions, flags, **kw))
    return app, auth, actions, flags, calls


async def settled(app):
    for _ in range(300):
        if not app.state.save_tasks and not app.state.flag_tasks:
            return
        await asyncio.sleep(0.01)


# ── Saving behind the reply ──────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ReadTimeout])
def test_an_office_that_cant_be_reached_is_flagged_and_the_answer_kept(settings, error):
    """A network error isn't an Office error message: it must not end the background save without a trace."""
    app, auth, actions, flags, _ = with_office(settings, refuse={"request_review": error})

    async def run(client):
        body = (await client.post("/api/reviews", json=ASK, headers=auth)).json()
        await settled(app)
        return body, (await client.get("/api/thread?case_id=41", headers=auth)).json()

    body, thread = drive(app, run)
    assert body["answered"] and body["message"]["text"]
    assert any(f["kind"] == "error" and "answer not saved" in f["detail"] for f in flags)
    kept = thread["thread"]["messages"][-1]
    assert kept["text"] == body["message"]["text"] and kept["saved"] is False and kept["id"]


def test_a_save_that_may_have_landed_is_not_sent_twice(settings):
    tries = []

    class Slow(httpx.ReadTimeout):
        def __init__(self, *a, **k):
            tries.append(1)
            super().__init__(*a, **k)

    app, auth, *_ = with_office(settings, refuse={"request_review": Slow})

    async def run(client):
        await client.post("/api/reviews", json=ASK, headers=auth)
        await settled(app)

    drive(app, run)
    assert len(tries) == 1


def test_the_next_question_sees_the_answer_still_being_saved(settings):
    """A quick follow-up waits for the last exchange to land: without it the model repeats itself."""
    app, auth, actions, _, calls = with_office(settings, delay=0.25)

    async def run(client):
        first = (await client.post("/api/reviews", json=ASK, headers=auth)).json()
        await client.post("/api/reviews", json={**ASK, "request_type": "followup", "question": "Fuses are good."},
                          headers=auth)
        await settled(app)
        return first["message"]["text"]

    said = drive(app, run)
    assert said[:40] in calls[-1].content.decode()
    assert [a["type"] for a in actions] == ["request_review", "reply_to_tech"] * 2  # in order, never interleaved


def test_a_restart_waits_for_saves_in_flight(settings):
    app, auth, actions, *_ = with_office(settings, delay=0.2)
    drive(app, lambda client: client.post("/api/reviews", json=ASK, headers=auth))
    assert [a["type"] for a in actions] == ["request_review", "reply_to_tech"]


def test_an_office_outage_never_shrinks_the_thread_to_the_held_answer(settings):
    """The phone would show one message, then read the whole history aloud when the Office came back."""
    app, auth, *_ = with_office(settings)
    app.state.unsaved_answers[41] = {"id": "unsaved-1", "role": "manager", "text": "Check the fuses.", "saved": False}

    async def down(*_a, **_k):
        from pump_assistant.pumps_api import PumpsError
        raise PumpsError("down")

    app.state.pumps.job_thread = down
    assert drive(app, lambda c: c.get("/api/thread?case_id=41", headers=auth)).status_code == 400


# ── Cached job card ──────────────────────────────────────────────────────────────────────────────────

def test_a_write_to_a_job_drops_its_cached_card():
    reads = []

    def handler(request):
        if request.method == "GET":
            reads.append(1)
            return httpx.Response(200, json={"job": {"id": 41}})
        return httpx.Response(200, json={"success": True})

    async def run():
        pumps = PumpsClient("http://office.test", "k", transport=httpx.MockTransport(handler))
        await pumps.get_job(41)
        await pumps.get_job(41)
        assert len(reads) == 1
        await pumps.add_note(41, "Pump 2 breaker found tripped.")
        await pumps.get_job(41)
        assert len(reads) == 2
        await pumps.aclose()

    asyncio.run(run())


# ── Voice ────────────────────────────────────────────────────────────────────────────────────────────

class Mac:
    voice = "am_michael"

    def __init__(self):
        self.said = []

    async def mp3(self, text):
        self.said.append(text)
        return b"RIFF" + b"\x00" * 24 + (48000).to_bytes(4, "little") + b"\x00" * 60000


def microsoft(monkeypatch, *, chunks=4, gap=0.05, fail_after=None, hang_after=None):
    made = []

    async def stream(text, _voice):
        made.append(text)
        for i in range(chunks):
            if i == fail_after:
                raise ConnectionError("dropped")
            if i == hang_after:
                await asyncio.sleep(30)
            yield CHUNK
            await asyncio.sleep(gap)

    monkeypatch.setattr(speech_mod, "edge_stream", stream)
    return made


def test_a_prepared_clip_is_streamed_while_it_is_still_being_made(monkeypatch):
    """The server starts the clip with the answer, so the phone nearly always asks while it's half made. It must get
    the first words then, not wait for the last."""
    made = microsoft(monkeypatch, chunks=6, gap=0.1)

    async def run():
        voice = Speech()
        voice.prepare("Check the fuses.")
        await asyncio.sleep(0.02)
        started = time.monotonic()
        stream = voice.stream("Check the fuses.")
        first = await stream.__anext__()
        first_s = time.monotonic() - started
        rest = [c async for c in stream]
        await asyncio.sleep(0.05)
        assert first_s < 0.25 and first == CHUNK and len(rest) == 5
        assert voice.cached("Check the fuses.") == CHUNK * 6

    asyncio.run(run())
    assert len(made) == 1


@pytest.mark.parametrize("trouble", ["fail_after", "hang_after"])
def test_a_clip_that_breaks_off_is_never_passed_off_as_whole(monkeypatch, trouble):
    """A cut-off safety line must not be cached, nor end as if it were finished: the phone reads it instead."""
    microsoft(monkeypatch, **{trouble: 2})
    monkeypatch.setattr(speech_mod, "CHUNK_GAP_S", 0.2, raising=False)

    async def run():
        mac = Mac()
        voice = Speech(local=mac)
        got = []
        with pytest.raises(SpeechError):
            async with asyncio.timeout(3):
                async for chunk in voice.stream("Lock out and tag the disconnect."):
                    got.append(chunk)
        assert len(got) == 2
        for _ in range(50):
            await asyncio.sleep(0.01)
        assert voice.source_of("Lock out and tag the disconnect.") in ("", "mac")
        assert (voice.cached("Lock out and tag the disconnect.") or b"RIFF")[:4] == b"RIFF"

    asyncio.run(run())


def test_two_listeners_share_one_clip(monkeypatch):
    """iPhone asks for the same audio more than once; Microsoft is only asked once."""
    made = microsoft(monkeypatch)

    async def run():
        voice = Speech()

        async def hear():
            return b"".join([c async for c in voice.stream("Check the fuses.")])

        assert set(await asyncio.gather(hear(), hear())) == {CHUNK * 4}

    asyncio.run(run())
    assert len(made) == 1


# ── The simulator ────────────────────────────────────────────────────────────────────────────────────

def test_two_visits_at_one_site_never_share_a_cached_scada_reading(settings, tmp_path):
    """The assistant keeps the job card and SCADA list for a while; in the sim each visit has its own world."""
    from tests import test_sim as ts

    app, mac = ts.make(settings, tmp_path)
    cases = app.state.sim.scenarios
    by_site = {}
    for case in cases.values():
        rows = (case.scada or {}).get("rows") if case.scada else None
        if rows and not case.infra:
            by_site.setdefault(str(case.site.get("name")), {}).setdefault(json.dumps(rows, sort_keys=True), case)
    pair = next(list(v.values())[:2] for v in by_site.values() if len(v) > 1)
    seen = []
    pumps = app.state.pumps
    real = pumps.scada

    async def scada():
        payload = await real()
        seen.append([row.get("live") for row in payload["scada"] if row.get("client") == pair[0].site["name"]])
        return payload

    pumps.scada = scada

    async def run():
        async with app.router.lifespan_context(app):
            sim = app.state.sim
            a = (await sim.start(pair[0].id))["session_id"]
            b = (await sim.start(pair[1].id))["session_id"]
            got = {}
            for sid in (a, b, a):
                seen.clear()
                await sim.ask(sid, "What does SCADA show?")
                got.setdefault(sid, []).append(seen[-1])
            return got[a], got[b]

    of_a, of_b = asyncio.run(run())
    assert of_a[0] == of_a[1] != of_b[0]


# ── The phone ────────────────────────────────────────────────────────────────────────────────────────

def test_the_phone_never_goes_quiet_or_deaf_after_an_answer():
    """Checked in a browser with a stand-in mic (Dec 2026); these are the lines that keep it that way."""
    from pathlib import Path

    js = (Path(__file__).resolve().parents[1] / "static" / "app.js").read_text()
    send = js[js.index("async function sendReview("):js.index("function primeSpeech(")]
    assert "spokenTexts" not in js  # an answer in the same words as an earlier one is still read out
    assert "else if (!speaking) keepTalking();" in send  # and when there's nothing to read, it listens again
    play = js[js.index("function playUrl("):js.index("async function say(")]
    assert "CLIP_STALL_MS" in play and 'fail(new Error("audio stalled"))' in play  # a hung clip falls back
    listen = js[js.index("function listen()"):js.index('$("dictate").addEventListener')]
    assert "r.onresult = null" in listen and "r.abort()" in listen  # no open mic behind the voice
    prime = js[js.index("async function primeNow("):js.index("async function sendReview(")]
    assert "before === askCount" in prime  # a late head start never brings old photos to the next question
