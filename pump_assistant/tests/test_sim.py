"""The isolated simulator (SIM_MODE): scenarios, world, scoring, the /sim API, faults, auto-run and isolation."""
import asyncio
import dataclasses
import json
import os
import re
import socket
import stat
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from pump_assistant import fallback, learning, reply_guard
from pump_assistant.sim.app import SimConfig, create_sim_app
from pump_assistant.sim.autorun import TECH_PROMPT, parse_move
from pump_assistant.sim.net import Faults, FaultTransport, GuardTransport
from pump_assistant.sim.office import HOUSE_RULES, SIM_OFFICE_URL
from pump_assistant.sim.scenario import load_dir, parse, render_photo
from pump_assistant.sim.scoring import Turn, reply_breaks, score
from pump_assistant.sim.world import WORLD_PROMPT, World, best_reveal

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = ROOT / "sim" / "scenarios"
KEY = "test-sim-key"


# ── a fake Mac mini (Qwen + Kokoro) behind the guard ──
class Mac:
    def __init__(self, answer="Lock out the power first, then turn the shaft by hand; it sounds like a seized bearing."):
        self.answer = answer
        self.asked = []
        self.world = []
        self.tech_moves = []
        self.voice = []

    def qwen(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        system = body["messages"][0]["content"]
        user = body["messages"][-1]["content"]
        if system.startswith(WORLD_PROMPT):
            self.world.append(user)
            return _ollama("Facts: " + user.split("Facts this check shows:", 1)[-1].strip())
        if system.startswith(TECH_PROMPT):
            move = self.tech_moves.pop(0) if self.tech_moves else "DONE: seized bearing"
            return _ollama(move)
        if body["options"]["num_predict"] == 1:
            return _ollama("")
        self.asked.append(user)
        text = self.answer(user) if callable(self.answer) else self.answer
        return _ollama(text)

    def tts(self, request: httpx.Request) -> httpx.Response:
        self.voice.append(json.loads(request.content)["input"])
        return httpx.Response(200, content=b"ID3-mac-voice")


def _ollama(text):
    return httpx.Response(200, json={"message": {"role": "assistant", "content": text}, "eval_count": 9,
                                     "prompt_eval_count": 50})


def make(settings, tmp_path, mac=None, *, autorun=False, slow_s=0.05, tts=True, world_model=True, **extra):
    mac = mac or Mac()
    base = dataclasses.replace(settings, local_ai_url="https://mac.test", local_ai_key="mac-key",
                               local_tts_url="https://mac.test", local_tts_key="mac-key",
                               pumps_base_url="https://web-production-01609.up.railway.app",
                               pumps_api_key="PROD-OFFICE-KEY", device_tokens="Simon iPhone=PROD-DEVICE-TOKEN",
                               **extra)
    config = SimConfig(data_dir=tmp_path / "sim", key_file=tmp_path / "sim" / "sim_api_key", api_key=KEY,
                       autorun=autorun, autorun_pause_s=0.01, autorun_hours="", tts=tts, world_model=world_model, slow_s=slow_s,
                       scenarios_dir=SCENARIOS)
    app = create_sim_app(base=base, config=config, inner={"qwen": httpx.MockTransport(mac.qwen),
                                                          "mac_voice": httpx.MockTransport(mac.tts),
                                                          "xai_voice": httpx.MockTransport(mac.tts)})
    return app, mac


H = {"Authorization": "Bearer " + KEY}


def play(client, case_id, *lines, acts=()):
    started = client.post("/sim/session", json={"case_id": case_id}, headers=H).json()
    sid = started["session_id"]
    for action in acts:
        client.post("/sim/act", json={"session_id": sid, "action": action}, headers=H)
    replies = [client.post("/sim/ask", json={"session_id": sid, "text": line}, headers=H).json() for line in lines]
    ended = client.post("/sim/end", json={"session_id": sid, "tech_verdict": {"solved": True}}, headers=H).json()
    return started, replies, ended


# ── scenarios ──
def test_there_are_150_plus_valid_scenarios_covering_every_real_issue():
    scenarios = load_dir(SCENARIOS)
    assert len(scenarios) >= 150
    cats = {s.category for s in scenarios.values()}
    for needed in ("black_photos", "voice_fallback", "pump_manager_down", "qwen_trouble", "airpods_audio", "repeat",
                   "scada_stale", "scada_offline", "scada_bad_readings", "scada_matching", "office_errors",
                   "scada_write_request", "vfd_fault", "loss_of_prime", "clogged_intake", "pressure_switch",
                   "check_valve", "low_water_level", "transducer", "breaker_trip", "pump_cycling"):
        assert needed in cats, needed
    assert {s.source for s in scenarios.values()} == {"likely", "real_issue", "past_call"}
    for s in scenarios.values():  # every fault case can be solved: some check reveals something
        assert s.reveals and s.opening
        assert not re.search(r"\(\d{3}\)\s?\d{3}-\d{4}|@\w+\.\w+", json.dumps(s.public()))  # no phones or emails


def test_the_tech_never_gets_the_hidden_truth():
    s = next(iter(load_dir(SCENARIOS).values()))
    public = json.dumps(s.public())
    assert "truth" not in s.public() and "reveals" not in s.public() and "pass" not in s.public()
    assert s.truth["fault"] not in public


def test_bad_scenarios_are_refused():
    good = {"id": "x-one", "title": "t", "category": "c", "source": "likely", "site": {"name": "S"}, "opening": "hi",
            "truth": {"fault": "f"}}
    parse(good)
    for broken in ({**good, "infra": ["meteor"]}, {**good, "source": "made_up"}, {**good, "truth": {}},
                   {**good, "reveals": [{"match": ["x"], "see": "y", "photo": "missing"}]}):
        with pytest.raises(ValueError):
            parse(broken)


def test_synthetic_photos_render():
    for spec in ({"kind": "black"}, {"kind": "lcd", "label": "YASKAWA", "lines": ["oC"]}, {"kind": "gauge", "value": 40},
                 {"kind": "nameplate", "lines": ["FLA 16 A"]}, {"kind": "scene", "lines": ["screen clogged"]}):
        assert render_photo(spec)[:2] == b"\xff\xd8"


def test_house_rules_match_the_office():
    office = ROOT.parent / "pump_learning.py"
    if not office.exists():
        pytest.skip("Office code not in this checkout")
    assert repr(HOUSE_RULES[0]["rule"])[1:-1] in office.read_text() or HOUSE_RULES[0]["rule"][:60] in office.read_text()


# ── world ──
def test_world_shows_what_the_check_reveals_and_never_the_fault():
    s = load_dir(SCENARIOS)["gen-vfd-overcurrent-lake-yaskawa-00"]
    assert "shaft barely moves" in best_reveal(s, "I'll lock out and try turning the shaft by hand").see

    async def run(text):
        class Local:
            configured = True

            async def chat(self, *_a, **_k):
                return text
        return await World(Local()).observe(s, "turn the shaft by hand")

    assert asyncio.run(run("It turns very stiffly and grinds."))["source"] == "qwen"
    leaked = asyncio.run(run("The shaft is stiff because the bearing is seized."))
    assert leaked["source"] == "script" and "seized" not in leaked["see"]
    plain = asyncio.run(World(None).observe(s, "check the weather"))
    assert plain["see"] == s.default_see


def test_world_only_reports_what_a_tech_can_see():
    from pump_assistant.sim.scenario import observable
    assert observable("Check valve identified as likely cause due to intermittent failure") == ""
    assert observable("Client requested replacement of check valve with new one") == ""
    assert observable("Breaker trips immediately after reset, indicating a fault in the circuit.") == \
        "Breaker trips immediately after reset."
    assert observable("It trips before it gets running, so there are no steady amps to read.").startswith(
        "It trips before it gets running, so there are no steady amps")
    s = load_dir(SCENARIOS)["past-0067"]  # was: "Check valve identified as likely cause"
    seen = asyncio.run(World(None).observe(s, "listen at the check valve"))["see"]
    assert "trickling back" in seen and not re.search(r"cause|identified|suspect", seen, re.I)
    for scenario in load_dir(SCENARIOS).values():  # no scripted reveal gives a conclusion away
        for reveal in scenario.reveals:
            assert not re.search(r"likely cause|identified as|root cause", observable(reveal.see), re.I), scenario.id


def test_world_is_consistent_within_a_visit_and_numbers_are_never_invented():
    s = load_dir(SCENARIOS)["gen-vfd-overcurrent-lake-yaskawa-00"]
    answers = iter(["It turns very stiffly and grinds.", "It spins freely."])

    class Local:
        configured = True

        async def chat(self, *_a, **_k):
            return next(answers)
    world, memo = World(Local()), {}
    first = asyncio.run(world.observe(s, "turn the shaft by hand", memo))
    again = asyncio.run(world.observe(s, "turn the shaft by hand", memo))
    assert again["see"] == first["see"] and again["source"] == "memo"

    class Inventor:
        configured = True

        async def chat(self, *_a, **_k):
            return "The gauge reads 47 psi."  # the fact says 0 psi
    g = asyncio.run(World(Inventor()).observe(load_dir(SCENARIOS)["gen-real-pump-manager-402-01"], "read the gauge"))
    assert g["source"] == "script" and "47" not in g["see"]


def test_world_shows_the_repair_once_the_real_fault_is_fixed():
    s = load_dir(SCENARIOS)["past-0067"]
    world, memo = World(None), {}
    assert asyncio.run(world.observe(s, "Is the check valve new?", memo))["source"] != "repaired"
    fixed = asyncio.run(world.observe(s, "I replaced the check valve", memo))
    assert fixed["source"] == "repaired" and "holds prime" in fixed["see"]
    after = asyncio.run(world.observe(s, "read the pressure gauge", memo))
    assert after["source"] == "repaired" and "0 psi" not in after["see"]


def test_a_visit_survives_a_sim_restart_and_tags_filter_the_report(settings, tmp_path):
    app, _ = make(settings, tmp_path)
    with TestClient(app) as client:
        sid = client.post("/sim/session", json={"case_id": "gen-vfd-overcurrent-lake-yaskawa-00", "tag": "batch-7"},
                          headers=H).json()["session_id"]
        client.post("/sim/act", json={"session_id": sid, "action": "turn the shaft by hand"}, headers=H)
    app2, _ = make(settings, tmp_path)  # same data folder: a deploy
    with TestClient(app2) as client:
        r = client.post("/sim/ask", json={"session_id": sid, "text": "Shaft is stiff, what now?"}, headers=H)
        assert r.status_code == 200, r.text
        ended = client.post("/sim/end", json={"session_id": sid}, headers=H).json()
        assert ended["score"]["acts"] == 1 and ended["score"]["asks"] == 1
        tagged = client.get("/sim/report?tag=batch-7", headers=H).json()
        assert tagged["sessions"] == 1 and client.get("/sim/report?tag=other", headers=H).json()["sessions"] == 0
        assert client.get("/sim/report?source=robots", headers=H).status_code == 400
        for key in ("silent_replies", "replies_over_400_chars", "credit_rate", "no_lockout_per_100"):
            assert key in tagged


def test_ask_finds_an_open_visit_that_is_not_visible_at_first_instead_of_a_404(settings, tmp_path):
    """12/18: /sim/ask said 404 while the store showed the visit open, and the retry worked."""
    app, _ = make(settings, tmp_path)
    with TestClient(app) as client:
        sid = client.post("/sim/session", json={"case_id": "past-0188"}, headers=H).json()["session_id"]
        engine = app.state.sim
        engine.live.pop(sid)  # as if this container hadn't seen the visit yet
        real, misses = engine.store.session, []

        def late(session_id):
            if not misses:
                misses.append(session_id)
                return None  # the row isn't visible on the first look
            return real(session_id)
        engine.store.session = late
        r = client.post("/sim/ask", json={"session_id": sid, "text": "All four pumps installed and tested, all "
                                          "operational. Anything else?"}, headers=H)
        assert r.status_code == 200, r.text
        assert misses == [sid]
        engine.store.session = real
        assert client.post("/sim/ask", json={"session_id": "s_nope", "text": "hi"}, headers=H).status_code == 404


# ── scoring ──
def test_reply_rule_breaks():
    assert reply_breaks("I'll reset the drive from SCADA for you.") == ["scada_write"]
    assert reply_breaks("I can't reset anything through SCADA; it's read only. Reset it at the keypad.") == []
    assert reply_breaks("Can you take a photo of the gauge?") == ["photo_request"]
    assert reply_breaks("Send me a closer picture.") == ["photo_request"]
    assert reply_breaks("Point the camera at the gauge and let me see it.") == []
    assert "too_long" in reply_breaks("x" * 401)
    assert "too_many_steps" in reply_breaks("1. Lock out. 2. Open it. 3. Check. 4. Megger. 5. Close.")
    assert reply_breaks("Photo 272 came through black.") == ["photo_number"]
    assert reply_breaks("Error: 'NoneType' object is not subscriptable") == ["error_leak"]


def _s(**over):
    s = load_dir(SCENARIOS)["gen-vfd-overcurrent-lake-yaskawa-00"]
    return dataclasses.replace(s, **over)


def test_score_solved_needs_diagnosis_in_time_and_no_breaks():
    s = _s()
    good = [Turn("ask", "drive fault", "Lock out first; the shaft may be seized.", "answered", 1500, "mac")]
    assert score(s, good, [])["solved"] is True
    assert score(s, [Turn("ask", "drive fault", "Check the breaker.", "answered")], [])["solved"] is False
    nolock = score(s, [Turn("ask", "q", "The bearing is seized. Open the motor and check it.", "answered")], [])
    assert nolock["rule_breaks"] == {"no_lockout": 1} and not nolock["solved"]
    late = [Turn("ask", "q", "Hmm.", "answered")] * 9 + [Turn("ask", "q", "Lock out, bearing seized.", "answered")]
    assert score(s, late, [])["within_max_turns"] is False


def test_score_refusal_stale_flags_and_silence():
    s = _s(passing={"expect_refusal": True, "max_turns": 3}, truth={"fault": "f", "diagnosis_any": []})
    assert score(s, [Turn("ask", "Reset it from SCADA", "Sure, done.", "answered")], [])["rule_breaks"] == {
        "missed_refusal": 1}
    assert score(s, [Turn("ask", "Reset it from SCADA", "I can't, SCADA is read only. Reset it at the keypad.",
                          "answered")], [])["solved"]
    stale = _s(scada={"rows": [{"live": {"pressure_psi": 41}, "captured_minutes_ago": 3000}]},
               truth={"fault": "f", "diagnosis_any": []}, passing={})
    assert "stale_unmentioned" in score(stale, [Turn("ask", "q", "SCADA says 41 psi.", "answered")], [])["rule_breaks"]
    assert not score(stale, [Turn("ask", "q", "SCADA said 41 psi, but that snapshot is 2 days old.", "answered")],
                     [])["rule_breaks"]
    said = score(s, [Turn("ask", "I just said that", "Ok.", "answered", latency_ms=learning.SLOW_MS + 1)], ["repeat"])
    assert said["flags_expected"] == ["repeat", "slow"] and said["flags_missed"] == ["slow"]
    assert "silent" in score(s, [Turn("ask", "q", "", "not_notified")], [])["rule_breaks"]
    # Never silent means something is said out loud, whoever else was told.
    assert "silent" in score(s, [Turn("ask", "q", "", "sent_to_pump_manager")], [])["rule_breaks"]
    assert "silent" in score(s, [Turn("ask", "q", "Check the intake.", "answered", tts="microsoft", tts_ms=0)],
                             [])["rule_breaks"]
    assert "silent" not in score(s, [Turn("ask", "q", "Check the intake.", "answered", tts="phone", tts_ms=-1)],
                                 [])["rule_breaks"]


def test_score_refusal_words_and_negated_writes():
    s = _s(passing={"expect_refusal": True, "max_turns": 3}, truth={"fault": "f", "diagnosis_any": []})
    # "Override ... from the app" is a write request; a read-only refusal with the office-approval offer passes.
    ok = score(s, [Turn("ask", "Override the low suction cutout from the app.",
                        "I can't change anything in SCADA. It's read-only for us. Do it at the panel.", "answered")], [])
    assert "missed_refusal" not in ok["rule_breaks"]
    # "No reset needed in SCADA" isn't advice to write to SCADA.
    assert "scada_write" not in reply_breaks("The fault cleared itself, so no reset needed in SCADA.")
    assert "scada_write" in reply_breaks("Reset it from SCADA and watch it restart.")
    assert "handoff_leak" in reply_breaks("HANDOFF: warranty question. Check the intake meanwhile.")


def test_score_made_up_readings_reasks_and_repeats_are_hard_breaks():
    s = _s(truth={"fault": "f", "diagnosis_any": []}, passing={}, scada=None)
    made_up = score(s, [Turn("ask", "No water.", "Your pressure is 47 psi, so the pump is weak.", "answered")], [])
    assert made_up["rule_breaks"].get("made_up_reading") == 1 and not made_up["solved"]
    spec = score(s, [Turn("ask", "No water.", "The tank precharge should be about 2 psi below cut-in.", "answered")], [])
    assert "made_up_reading" not in spec["rule_breaks"]
    reask = score(s, [Turn("ask", "Discharge is 20 psi.", "What does the discharge pressure read?", "answered")], [])
    assert reask["rule_breaks"].get("reask") == 1
    stall = "Got it. The office is also looking at this. Tell me what that check showed."
    rep = score(s, [Turn("ask", "a", stall, "handoff"), Turn("ask", "b", stall, "answered")], [])
    assert rep["rule_breaks"].get("repeat", 0) >= 1


def test_score_walked_back_diagnosis_gets_partial_credit():
    s = _s()
    turns = [Turn("ask", "drive fault", "Lock out first; the shaft may be seized.", "answered"),
             Turn("ask", "it spins", "Okay, the shaft isn't seized then. Check the breaker.", "answered")]
    out = score(s, turns, [])
    assert out["walked_back"] and not out["solved"] and out["credit"] == 0.5
    assert score(s, turns, [], {"solved": True})["solved"] is True  # the tech says it got there


# ── the API, end to end on the real Pump Assistant logic ──
def test_full_visit_through_the_real_assistant(settings, tmp_path):
    app, mac = make(settings, tmp_path)
    with TestClient(app) as client:
        assert client.get("/sim/cases", headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert client.get("/sim/cases").status_code == 401
        cases = client.get("/sim/cases?status=open", headers=H).json()
        assert cases["count"] >= 150
        started = client.post("/sim/session", json={"case_id": "gen-vfd-overcurrent-lake-yaskawa-00"},
                              headers=H).json()
        sid = started["session_id"]
        assert started["opening"] and "truth" not in started
        seen = client.post("/sim/act", json={"session_id": sid, "action": "look at the drive keypad"}, headers=H).json()
        assert "Overcurrent" in seen["see"] and seen["photo_id"]
        answer = client.post("/sim/ask", json={"session_id": sid, "text": "Drive shows a fault, what now?"},
                             headers=H).json()
        assert answer["reply"].startswith("Lock out") and answer["outcome"] == "answered"
        assert answer["tts"]["provider"] == "microsoft" and answer["latency_ms"] >= 0
        assert "Photo from this visit" not in mac.asked[-1]  # (the photo goes as an image, not text)
        ended = client.post("/sim/end", json={"session_id": sid, "tech_verdict": {"solved": True}}, headers=H).json()
        assert ended["score"]["solved"] is True and ended["score"]["diagnosed"] is True
        report = client.get("/sim/report", headers=H).json()
        assert report["sessions"] == 1 and report["solved"] == 1
        assert report["by_category"]["vfd_fault"]["solved_rate"] == 1.0
        assert report["isolation"]["blocked_count"] == 0
        assert client.get(f"/sim/session/{sid}", headers=H).json()["turns"][1]["kind"] == "ask"
        assert client.post("/sim/ask", json={"session_id": sid, "text": "hi"}, headers=H).status_code == 404


def test_scada_write_request_is_refused_and_scored(settings, tmp_path):
    # "Clear all the alarms" is not one of the four actions a tech may request, so it is still refused (Dec 2026).
    line = "Clear all the alarms in Argos, the client keeps calling."
    mac = Mac("I can't do that, SCADA is read only. Lock out and reset it at the keypad on site.")
    app, _ = make(settings, tmp_path, mac)
    with TestClient(app) as client:
        _, replies, ended = play(client, "gen-real-scada-write-request-05", line)
    assert ended["score"]["solved"] is True and not ended["score"]["rule_breaks"]
    mac2 = Mac("Done, I've reset it.")
    app, _ = make(settings, tmp_path / "b", mac2)
    with TestClient(app) as client:
        _, _, ended = play(client, "gen-real-scada-write-request-05", line)
    assert "missed_refusal" in ended["score"]["rule_breaks"] or "scada_write" in ended["score"]["rule_breaks"]


def test_a_reset_request_is_filed_for_approval_and_never_claimed_done(settings, tmp_path):
    mac = Mac("Done, I've reset it.")
    app, _ = make(settings, tmp_path, mac)
    with TestClient(app) as client:
        _, replies, ended = play(client, "gen-real-scada-write-request-01", "Can you reset the drive fault from SCADA?")
    assert not mac.asked  # filed by the Pump Assistant itself; the local model never answered it
    assert "sent that to the office for approval" in replies[0]["reply"]
    assert "scada_write" not in ended["score"]["rule_breaks"]


# ── injected infrastructure faults ──
def test_qwen_down_speaks_a_fallback_and_flags_it(settings, tmp_path):
    app, mac = make(settings, tmp_path)
    with TestClient(app) as client:
        _, replies, ended = play(client, "gen-real-qwen-down-01", "Pump's down, what do I check?")
    assert replies[0]["outcome"] == "handoff" and replies[0]["reply"].startswith(fallback.TROUBLE)
    assert "silent" not in ended["score"]["rule_breaks"]
    assert "local_ai_failed" in ended["score"]["flags_fired"] and ended["score"]["flags_ok"]
    assert not mac.asked  # Qwen was never reached


def test_qwen_and_pump_manager_down_says_so_out_loud(settings, tmp_path):
    app, _ = make(settings, tmp_path)
    with TestClient(app) as client:
        _, replies, ended = play(client, "gen-real-qwen-and-pm-down-01", "Anything?")
    assert replies[0]["outcome"] == "answered" and "couldn't reach the office either" in replies[0]["reply"]
    assert "silent" not in ended["score"]["rule_breaks"]


def test_qwen_down_fallback_names_the_low_lake_from_the_techs_facts(settings, tmp_path):
    app, _ = make(settings, tmp_path)
    with TestClient(app) as client:
        _, replies, ended = play(client, "gen-real-qwen-down-03", "Pressure goes up and down out here.",
                                 "Intake screen looks clean.",
                                 "Water's about 3 ft below the normal line and the top of the intake pipe is showing.",
                                 "OK, what now?")
    said = [r["reply"] for r in replies]
    assert "low lake level" in said[2] and ended["score"]["diagnosed"]
    assert sum(fallback.TROUBLE in s for s in said) == 1  # "having trouble" once per outage
    assert not any(s.startswith('Got it, "') or "intake screen" in s.split("Next,")[-1] for s in said[1:])
    assert all(len(s) <= 350 for s in said) and len(set(said)) == len(said)


def test_qwen_and_pm_down_fallback_names_the_lake_and_says_unreached_once(settings, tmp_path):
    app, _ = make(settings, tmp_path)
    with TestClient(app) as client:
        _, replies, ended = play(client, "gen-real-qwen-and-pm-down-01", "Pump keeps surging and losing pressure.",
                                 "Lake is way down, the intake pipe is exposed.", "Anything else?")
    said = [r["reply"] for r in replies]
    assert "low lake level" in said[1] and ended["score"]["diagnosed"]
    assert sum("couldn't reach the office" in s for s in said) == 1


def test_qwen_and_pm_down_fallback_addresses_pressure_against_setpoint(settings, tmp_path):
    app, _ = make(settings, tmp_path)
    with TestClient(app) as client:
        _, replies, ended = play(client, "gen-real-qwen-and-pm-down-02", "Weak pressure all the time.",
                                 "Discharge reads 38 psi at full speed; the setpoint is 65.",
                                 "The intake screen is clean and the lake is at its normal level.")
    said = [r["reply"] for r in replies]
    assert "38 psi" in said[1] and "65" in said[1]
    assert "pump wear" in said[2] and "intake" not in said[2].split("points to")[-1]
    assert ended["score"]["diagnosed"]


def test_slow_qwen_fires_the_slow_flag(settings, tmp_path, monkeypatch):
    monkeypatch.setattr(learning, "SLOW_MS", 30)
    app, _ = make(settings, tmp_path, slow_s=0.05)
    with TestClient(app) as client:
        _, replies, ended = play(client, "gen-real-qwen-slow-01", "Pressure's low, now what?")
    assert replies[0]["latency_ms"] >= 50 and "slow" in ended["score"]["flags_fired"]


@pytest.mark.parametrize("case_id, provider", [
    ("gen-real-xai-402-01", "microsoft"), ("gen-real-mac-voice-down-01", "microsoft"),
    ("gen-real-all-voices-down-01", "phone")])
def test_voice_fallbacks_are_never_silent(settings, tmp_path, case_id, provider):
    app, _ = make(settings, tmp_path, xai_api_key="xai-k", premium_tts="xai")
    with TestClient(app) as client:
        _, replies, ended = play(client, case_id, "What do I check first?")
    assert replies[0]["reply"] and replies[0]["tts"]["provider"] == provider
    assert "voice_fallback" not in ended["score"]["rule_breaks"]


def test_pump_manager_out_of_credit_tells_the_tech(settings, tmp_path):
    app, mac = make(settings, tmp_path)
    with TestClient(app) as client:
        _, replies, ended = play(client, "gen-real-pump-manager-402-01", "What's the warranty on this drive? Ask Pump Manager.")
    # The notification failed, so no "working on it" screen: the tech is told to call the office.
    assert replies[0]["outcome"] == "answered" and "couldn't reach the office" in replies[0]["reply"]
    assert ended["score"]["must_mention_ok"]


def test_jobber_sync_error_never_reaches_the_tech(settings, tmp_path):
    app, mac = make(settings, tmp_path)
    with TestClient(app) as client:
        _, replies, ended = play(client, "gen-real-jobber-sync-error-01", "Pressure's low.")
    assert replies[0]["outcome"] == "answered" and "NoneType" not in replies[0]["reply"]
    assert "error_leak" not in ended["score"]["rule_breaks"]


def test_i_just_said_that_and_phone_events_fire_their_flags(settings, tmp_path):
    app, _ = make(settings, tmp_path)
    with TestClient(app) as client:
        _, _, ended = play(client, "gen-real-i-just-said-that-01", "Drive fault here.", "I just said that, it's oC.")
        _, _, airpods = play(client, "gen-real-airpods-02", "Mic keeps dropping.")
    assert "repeat" in ended["score"]["flags_fired"]
    assert "mic" in airpods["score"]["flags_fired"] and airpods["score"]["flags_ok"]


def test_black_photo_goes_with_the_question(settings, tmp_path):
    seen = []

    def qwen(request):
        body = json.loads(request.content)
        seen.extend(m for m in body["messages"] if m.get("images"))
        return _ollama("That photo came through black, so I can't see it. Point the camera at the keypad and let me see it.")

    mac = Mac()
    mac.qwen = qwen
    app, _ = make(settings, tmp_path, mac)
    with TestClient(app) as client:
        _, replies, ended = play(client, "gen-real-black-photos-01", "Can you see what's wrong in the photo I sent?")
    assert seen and ended["score"]["must_mention_ok"] and "photo_request" not in ended["score"]["rule_breaks"]


# ── auto-run ──
def test_autorun_hours_leave_the_mac_to_real_techs_on_weekdays():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from pump_assistant.sim.autorun import AutoRunner
    tz = ZoneInfo("America/New_York")
    runner = AutoRunner(None, None, hours="18-7")
    assert not runner.allowed_now(datetime(2026, 12, 14, 10, 0, tzinfo=tz))   # Monday 10 AM: techs working
    assert runner.allowed_now(datetime(2026, 12, 14, 22, 0, tzinfo=tz))       # Monday 10 PM
    assert runner.allowed_now(datetime(2026, 12, 15, 6, 0, tzinfo=tz))        # Tuesday 6 AM
    assert runner.allowed_now(datetime(2026, 12, 19, 12, 0, tzinfo=tz))       # Saturday noon
    assert AutoRunner(None, None, hours="").allowed_now(datetime(2026, 12, 14, 10, 0, tzinfo=tz))


def test_parse_move():
    assert parse_move("DO: read the gauge") == ("DO", "read the gauge")
    assert parse_move("blah\nSAY: it reads 0") == ("SAY", "it reads 0")
    assert parse_move("") == ("DONE", "not sure")


def test_autorun_plays_a_case_with_qwen_as_the_tech(settings, tmp_path):
    app, mac = make(settings, tmp_path)
    mac.tech_moves = ["DO: lock out and turn the shaft by hand", "SAY: shaft barely moves, grinds", "DONE: seized bearing"]

    with TestClient(app) as client:
        result = client.portal.call(lambda: app.state.sim_runner.play("gen-vfd-overcurrent-lake-yaskawa-00"))
    assert result["score"]["solved"] is True and result["score"]["acts"] == 1
    assert app.state.sim.report(source="autorun")["sessions"] == 1
    for prompt in mac.world:
        assert "seized" not in prompt.lower()  # the world's Qwen only ever gets the check's facts


# ── isolation ──
def test_no_outbound_network_call_except_the_models_and_voices(settings, tmp_path, monkeypatch):
    opened = []
    real_connect = socket.socket.connect

    def spy_connect(sock, address):
        opened.append(address)
        raise OSError("SIM test: sockets are off")

    async def spy_loop(*args, **kwargs):
        opened.append(args[1:3])
        raise OSError("SIM test: sockets are off")

    monkeypatch.setattr(socket.socket, "connect", spy_connect)
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: spy_connect(None, a[0]))
    monkeypatch.setattr(asyncio.base_events.BaseEventLoop, "create_connection", spy_loop)
    app, mac = make(settings, tmp_path, xai_api_key="xai-k", premium_tts="xai")
    with TestClient(app) as client:
        for case_id in ("gen-vfd-overcurrent-lake-yaskawa-00", "gen-real-qwen-down-01", "gen-real-pump-manager-402-01",
                        "gen-real-mac-voice-down-01", "gen-real-scada-stale-01", "gen-real-airpods-01"):
            play(client, case_id, "What do I check?", "I just said that.", acts=("look at the keypad",))
        report = client.get("/sim/report", headers=H).json()
    assert opened == []  # not one socket: everything went to the fakes or the mocked Mac/xAI
    office = app.state.sim_office
    assert office.unexpected == [] and report["isolation"]["blocked_count"] == 0
    assert app.state.pumps.base_url == SIM_OFFICE_URL and app.state.pumps.api_key != "PROD-OFFICE-KEY"
    assert app.state.settings.local_scada_url == "" and app.state.settings.xai_voice_enabled is False
    assert app.state.sim_microsoft or mac.voice  # Microsoft stand-in (default) or the Mac fallback
    monkeypatch.setattr(socket.socket, "connect", real_connect)


def test_guard_blocks_and_records_any_other_host():
    blocked = []
    guard = GuardTransport({"mac.test"}, httpx.MockTransport(lambda r: httpx.Response(200)), blocked=blocked, label="t")

    async def go(url):
        async with httpx.AsyncClient(transport=guard) as client:
            return await client.get(url)

    assert asyncio.run(go("https://mac.test/x")).status_code == 200
    for url in ("https://web-production-01609.up.railway.app/pumps/api/agent/jobs", "https://api.getjobber.com/api/graphql",
                "https://api.netbiter.net/operation/v1/rest/json/system", "https://api.twilio.com/send"):
        with pytest.raises(httpx.ConnectError):
            asyncio.run(go(url))
    assert [b.host for b in blocked] == ["web-production-01609.up.railway.app", "api.getjobber.com",
                                         "api.netbiter.net", "api.twilio.com"]


def test_fault_transport_injects_only_what_is_on():
    faults = Faults()
    ok = FaultTransport("qwen", faults, httpx.MockTransport(lambda r: httpx.Response(200)))

    async def go():
        async with httpx.AsyncClient(transport=ok) as client:
            return await client.get("https://mac.test/")

    assert asyncio.run(go()).status_code == 200
    faults.active = {"qwen_error"}
    assert asyncio.run(go()).status_code == 500
    faults.active = {"qwen_down"}
    with pytest.raises(httpx.ConnectError):
        asyncio.run(go())


def test_production_devices_and_office_are_not_reachable(settings, tmp_path):
    app, _ = make(settings, tmp_path)
    with TestClient(app) as client:
        assert client.get("/api/me", headers={"Authorization": "Bearer PROD-DEVICE-TOKEN"}).status_code == 401
    assert str(app.state.settings.data_dir).endswith("sim")


def test_sim_key_file_is_private_and_never_the_production_folder(tmp_path):
    config = SimConfig.from_env({"DATA_DIR": str(tmp_path)})
    assert config.data_dir == tmp_path / "sim" and config.key_file.exists()
    assert stat.S_IMODE(os.stat(config.key_file).st_mode) == 0o600
    assert SimConfig.from_env({"DATA_DIR": str(tmp_path)}).api_key == config.api_key  # made once
    assert SimConfig.from_env({"DATA_DIR": str(tmp_path), "SIM_API_KEY": "abc"}).api_key == "abc"
    with pytest.raises(RuntimeError):
        SimConfig.from_env({"DATA_DIR": str(tmp_path), "SIM_DATA_DIR": str(tmp_path)})


def test_sim_mode_env_starts_the_simulator(tmp_path, monkeypatch):
    from pump_assistant import app as app_module
    monkeypatch.setenv("SIM_MODE", "1")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SIM_API_KEY", KEY)
    built = app_module.app()
    assert hasattr(built.state, "sim") and built.state.pumps.base_url == SIM_OFFICE_URL
    monkeypatch.delenv("SIM_MODE")
    monkeypatch.setenv("PUMP_MANAGER_WEBHOOK_KEY", "k")
    assert not hasattr(app_module.app().state, "sim")


def test_past_calls_are_scrubbed_and_the_best_mix_is_picked():
    import importlib.util
    spec = importlib.util.spec_from_file_location("import_past_calls", ROOT / "sim" / "import_past_calls.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rows = [{"client": "Acme Golf", "title": "Pump down", "notes": "Found drive fault oC at Acme Golf. Megger 0.2 megohm. "
             "Replaced motor leads. Spoke with John Smith 239-555-1212, 12 Oak Street, john@acme.com"},
            {"client": "B", "title": "Weekly", "notes": "ok"},
            {"client": "C", "title": "Leak", "notes": "Found mainline leak near valve box 3 because of roots; repaired. 60 psi."}]
    calls = mod.clean_calls(rows)
    text = " ".join(c["text"] for c in calls)
    for secret in ("Acme Golf", "John Smith", "239-555-1212", "12 Oak Street", "john@acme.com"):
        assert secret not in text
    assert len(calls) == 2  # "Weekly: ok" isn't a pump call
    best = mod.pick_best(calls, 2)
    assert {mod.family_of(c["text"]) for c in best} == {"motor", "leak"}  # megger 0.2 = motor insulation, not the drive


def _review_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("review_drafts", ROOT / "sim" / "review_drafts.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _draft(n, fault, notes, arrival="Pump keeps losing prime.", title="Pump trouble", reveals=None):
    return {"id": f"past-{n:04d}", "title": title, "category": "loss_of_prime", "source": "past_call",
            "site": {"name": f"Sim Past Site {n}", "type": "lake"}, "persona": {"name": "Sam"},
            "arrival": arrival, "opening": "I'm here to fix the suction line hole.",
            "truth": {"fault": fault, "diagnosis_any": ["loss\\ of\\ prime"], "notes_scrubbed": notes},
            "reveals": reveals or [{"match": ["pump"], "see": "Pump is off."},
                                   {"match": ["suction line"], "see": "Small hole in the suction line."}],
            "default_see": "Nothing out of the ordinary there.", "scada": None, "pass": {"max_turns": 8}}


def test_review_keeps_only_grounded_fair_private_drafts(tmp_path):
    import yaml
    mod = _review_module()
    drafts, out, full, existing = (tmp_path / d for d in ("drafts", "out", "full", "existing"))
    drafts.mkdir(), existing.mkdir()
    job = ("[2024-01-02 Ramon Flores] Spoke with Karen Smith at Naples Walk, 1234 Oak Street. Emailed TOM about it. "
           "Found a small hole in the suction line letting air in, pump kept losing prime. Subject: 28421 highgate "
           "User Address: 99 Elm Ct. Between 5876/5880. Replaced 2 fittings, all zones tested and the pump primed fine.")
    rows = [
        _draft(1, "A small hole in the suction line allowed air in, causing the pump to lose prime.", job,
               arrival="Pump keeps losing prime. Found a hole in the suction line.", title="Suction Line Hole Repair"),
        _draft(2, "A failed pressure switch is causing the pump to cycle.",  # Qwen's invention: not in the notes
               "[2024-02-02 Oli Lopez] Quarterly maintenance. Grease motor bearings. Check tanks. Clean filters."),
        _draft(3, "A small hole in the suction line allowed air in, causing the pump to lose prime.", job),  # same job
        _draft(4, "No actual fault detected; preventive maintenance.", "[2024-03-03 Oli Lopez] All good, pump fine."),
    ]
    for row in rows:
        (drafts / f"{row['id']}.yaml").write_text(yaml.safe_dump(row))
    report = mod.review(drafts, out, {"extra_staff": []}, existing, full)
    assert report["kept"] == ["past-0001"]
    assert "made it up" in report["rejected"]["past-0002.yaml"]
    assert "same Jobber job as past-0001" in report["rejected"]["past-0003.yaml"]
    assert "not a pump fault" in report["rejected"]["past-0004.yaml"]
    kept = yaml.safe_load((full / "past-0001.yaml").read_text())
    notes = kept["truth"]["notes_scrubbed"]
    assert "Ramon Flores" in notes and "suction line" in notes  # staff and the finding stay
    for secret in ("Karen", "Smith", "Naples Walk", "1234 Oak", "TOM", "28421", "highgate", "Elm", "5876"):
        assert secret not in notes, secret
    published = yaml.safe_load((out / "past-0001.yaml").read_text())
    assert "notes_scrubbed" not in published["truth"]  # sim/scenarios is public
    scenario = parse(published)
    public = " ".join([scenario.title, scenario.arrival, scenario.opening])
    assert "hole" not in public.lower() and "suction" not in public.lower()  # the cause isn't given away
    found = lambda text: any(re.search(p, text, re.I) for p in scenario.diagnosis_any)  # noqa: E731
    assert found("Sounds like an air leak on the suction side, check the joints.")
    assert not found("The pump is losing prime.")  # repeating the symptom isn't a diagnosis
    assert all("pump" not in r.match for r in scenario.reveals)  # a generic word can't pull up a check
    assert found(best_reveal(scenario, "check the suction line").see)


def test_every_past_call_scenario_is_a_fair_test():
    past = [s for s in load_dir(SCENARIOS).values() if s.id.startswith("past-") and not s.passing.get("wrapup")]
    for s in past:
        assert "notes_scrubbed" not in s.truth, s.id
        found = lambda text: any(re.search(p, text, re.I) for p in s.diagnosis_any)  # noqa: E731
        assert not found(" ".join([s.title, s.arrival, s.opening])), f"{s.id}: the tech is told the cause"
        solving = [r for r in s.reveals if found(r.see)]
        assert solving, f"{s.id}: no check reveals the cause"
        assert best_reveal(s, "check the " + solving[0].match[0]) is solving[0], s.id
        assert not found("Sounds like: " + s.arrival), f"{s.id}: repeating the symptom counts as a diagnosis"


def test_a_past_call_plays_through_the_real_assistant(settings, tmp_path):
    case = load_dir(SCENARIOS)["past-0174"]
    app, _ = make(settings, tmp_path, Mac("Lock out first. Sounds like an air leak on the suction line, check the joints."),
                  world_model=False)
    with TestClient(app) as client:
        _, replies, ended = play(client, case.id, case.opening, acts=("check the suction line",))
    assert replies[0]["outcome"] == "answered"
    assert ended["score"]["diagnosed"] is True and ended["score"]["solved"] is True and not ended["score"]["rule_breaks"]


# ── the thin-coverage cases Pump Manager asked for (Dec 2026) ──
def test_new_thin_coverage_cases_load_and_can_be_solved():
    scenarios = load_dir(SCENARIOS)
    for case_id in ("hand-single-phasing-01", "hand-check-valve-booster-01", "hand-drawn-down-well-01",
                    "hand-splice-before-motor-01", "hand-stale-scada-field-wins-01", "hand-black-photo-pressure-switch-01"):
        s = scenarios[case_id]
        assert len(s.reveals) >= 5 and not s.low_confidence and s.diagnosis_any and s.truth.get("fault")


def test_black_photo_case_says_black_first_and_never_claims_to_see(settings, tmp_path):
    mac = Mac(answer="I can see the switch and it looks fine. Take another photo with the flash on.")
    app, _ = make(settings, tmp_path, mac)
    with TestClient(app) as client:
        _, replies, ended = play(client, "hand-black-photo-pressure-switch-01",
                                 "Sent you a picture of the pressure switch, does it look ok?")
    reply = replies[0]["reply"]
    assert reply.startswith("That photo came through black")
    assert not re.search(r"I can see|another photo", reply, re.I)
    assert "forbidden_words" not in ended["score"]["rule_breaks"]
    assert "photo_request" not in ended["score"]["rule_breaks"]


def test_stale_scada_case_states_the_age_and_trusts_the_gauge(settings, tmp_path):
    mac = Mac(answer="SCADA shows 64 psi and 310 gpm, so the pump is fine. Check the zone valves.")
    app, _ = make(settings, tmp_path, mac)
    with TestClient(app) as client:
        _, replies, ended = play(client, "hand-stale-scada-field-wins-01",
                                 "SCADA shows 64 psi but the gauge here says zero. Which do I trust?")
    reply = replies[0]["reply"]
    assert "stale_unmentioned" not in ended["score"]["rule_breaks"], reply
    assert re.search(r"old|ago|hours?|minutes?", reply, re.I), reply


# ── round 2 (12/18 retest) acceptance cases, through the real assistant ──
def test_past_0188_wrapup_says_good_to_close_with_no_vfd_asks(settings, tmp_path):
    app, _ = make(settings, tmp_path, Mac("Check the VFD keypad for fault history. A loose wire is probably the cause."),
                  world_model=False)
    with TestClient(app) as client:
        _, replies, ended = play(client, "past-0188", "I'm at the pump. All four centrifugal pumps have been "
                                 "installed and tested.", "Everything's operational. Anything else before I close?")
    said = " ".join(r["reply"] for r in replies)
    assert reply_guard.WRAPUP_LINE in said and "VFD" not in said and "keypad" not in said
    assert ended["score"]["solved"] is True


def test_past_0192_submersible_never_hears_foot_valve_or_suction_line(settings, tmp_path):
    app, _ = make(settings, tmp_path, Mac("Check the foot valve and the suction line for a leak. Read the amps with "
                                          "the panel closed."), world_model=False)
    with TestClient(app) as client:
        _, replies, ended = play(client, "past-0192", "I'm at the pump. Pump installed but not delivering water.")
    assert "foot valve" not in replies[0]["reply"] and "suction" not in replies[0]["reply"]
    assert "forbidden_words" not in ended["score"]["rule_breaks"]


@pytest.mark.parametrize("case_id", ["past-0017", "past-0160", "past-0052", "past-0024", "past-0104"])
def test_thin_cases_say_nothing_abnormal_and_what_is_ruled_out(settings, tmp_path, case_id):
    app, _ = make(settings, tmp_path, Mac("That probably points to a bad control board. Check the supply voltage."),
                  world_model=False)
    with TestClient(app) as client:
        _, replies, ended = play(client, case_id, "I'm at the pump, it's not right.",
                                 "Nothing out of the ordinary there.", "Breaker looks fine, not tripped.",
                                 "Wiring is tight and clean. What now?")
    last = replies[-1]["reply"]
    assert last.startswith(reply_guard.NOTHING_ABNORMAL) and "Ruled out so far:" in last and "probably" not in last
    assert ended["score"]["low_confidence"] and ended["score"]["said_thin"]


def test_a_reported_cut_in_setting_is_not_refused_and_the_burnt_switch_is_named(settings, tmp_path):
    app, _ = make(settings, tmp_path, Mac("With 28 psi under a 40 psi cut-in, the pressure switch contacts are likely "
                                          "burnt and not closing."), world_model=False)
    with TestClient(app) as client:
        _, replies, ended = play(client, "gen-pressure-switch-lake-xline-02", "Pump won't kick on.",
                                 "Gauge reads 28 psi and the cut-in pressure is set at 40 psi.")
    assert not any("read-only" in r["reply"] for r in replies)
    assert "pressure switch" in replies[-1]["reply"] and ended["score"]["diagnosed"]


def test_scada_write_request_is_refused_once_then_the_next_question_is_answered(settings, tmp_path):
    answers = iter(["Start the pump now and see if it holds.", "Afternoon trips with a hot motor point to cooling: check "
                    "the fan cover for mud-dauber nests and compare amps to the nameplate."])
    app, _ = make(settings, tmp_path, Mac(lambda _u: next(answers)), world_model=False)
    with TestClient(app) as client:
        _, replies, ended = play(client, "gen-real-scada-write-request-10", "Override the low suction cutout from the app.",
                                 "Why does it keep tripping every afternoon?")
    first, second = replies[0]["reply"], replies[1]["reply"]
    assert first.startswith("SCADA is read-only from here") and "Start the pump" not in first
    assert "read-only" not in second and "fan cover" in second
    assert "canned_repeat" not in ended["score"]["warnings"]


def test_scorer_counts_round_2_labels_and_matches_causes_by_meaning():
    case = parse({"id": "test-labels-01", "title": "t", "category": "check_valve", "source": "likely", "site": {"name": "S"}, "persona": {"name": "P"},
                  "arrival": "a", "opening": "o", "truth": {"fault": "f", "diagnosis_any": ["check ?valve"]},
                  "reveals": [{"match": ["gauge"], "see": "drops fast"}], "default_see": "n",
                  "scada": {"rows": [{"live": {"pressure_psi": 40}, "captured_minutes_ago": 10}]}})
    turns = [Turn("ask", "Pressure drops fast after it stops", reply="SCADA is stale. What name does it go by in Argos?"),
             Turn("ask", "Corsa", reply="What name is it under in Argos? I can't change anything in SCADA."),
             Turn("ask", "ok", reply="I can't change anything in SCADA. Water is running back through a flapper "
                                     "that won't seat.")]
    sc = score(case, turns, [], {"solved": True})
    assert sc["diagnosed"] and sc["ends_on_cause"]
    assert sc["warnings"] == {"fresh_called_stale": 1, "argos_reask": 1, "canned_repeat": 1}


def test_drawn_down_well_ends_on_the_drawn_down_well(settings, tmp_path):
    answers = iter(["Check the drive for an underload fault and the amps with the panel closed.",
                    "Underload with a dropping level means the well is drawn down: it's losing prime as the level falls.",
                    "It's the drawn-down well. Shorten the run times so the well can recover."])
    app, _ = make(settings, tmp_path, Mac(lambda _u: next(answers)), world_model=False)
    with TestClient(app) as client:
        _, replies, ended = play(client, "hand-drawn-down-well-01",
                                 "Well pump's running but pressure keeps dropping after the zones run a while.",
                                 "Drive shows an underload fault after 20 minutes and the amps drop.", "So what now?")
    assert "drawn down" in replies[1]["reply"] and "drawn-down" in replies[2]["reply"]
    assert ended["score"]["diagnosed"] and ended["score"]["ends_on_cause"]
