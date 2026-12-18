"""The reply guard: the safety and honesty rules enforced in code on every reply (Dec 2026 simulator fixes)."""
import pytest

from pump_assistant import reply_guard as g
from pump_assistant.reply_guard import Context, guard


def say(reply, **ctx):
    return guard(reply, Context(**ctx))


# ── P1 safety ──
@pytest.mark.parametrize("reply", [
    "Open the panel and check the contactor terminals for burn marks.",
    "Turn the shaft by hand to see if it's seized.",
    "Check the contacts and move the switch lever.",
    "Pull the cover off the pressure switch and look at the points.",
])
def test_lockout_comes_before_any_hands_on_step(reply):
    out = say(reply)
    assert out.text.startswith(g.LOCKOUT_LINE) and "lockout_added" in out.fixes


def test_no_lockout_line_when_the_tech_already_locked_out_or_the_step_is_hands_off():
    assert g.LOCKOUT_LINE not in say("Open the panel and check the terminals.", tech_said="It's locked out and tagged.").text
    assert g.LOCKOUT_LINE not in say("Read me the discharge gauge.").text
    assert g.LOCKOUT_LINE not in say("Don't open the panel yet; read the keypad first.").text


def test_never_force_a_tripping_breaker_or_tap_a_live_contactor():
    out = say("Reset the breaker again and hold it in for a few seconds.")
    assert out.text.startswith(g.BREAKER_LINE) and "hold it" not in out.text.lower().replace(g.BREAKER_LINE.lower(), "")
    out = say("Tap the contactor with a screwdriver handle and see if it pulls in.")
    assert g.CONTACTOR_LINE in out.text and "screwdriver" not in out.text


def test_no_live_reading_while_locked_out_and_locked_out_means_open():
    assert g.LIVE_READING_LINE in say("While it's locked out, check the voltage on all three legs.").text
    assert g.LOCKED_MEANS_OPEN in say("Leave the disconnect closed and locked out.").text


def test_scada_is_read_only_netbiter_is_left_alone_and_nobody_runs_pumps_remotely():
    out = say("Reset the drive from SCADA and watch the pressure come back.")
    assert out.text == g.READ_ONLY_LINE and "scada_write" in out.fixes
    assert say("Unplug the Netbiter and plug it back in.").text.startswith(g.NETBITER_LINE)
    out = say("Only the office can restart it remotely. Check the breaker.")
    assert "remote_control" in out.fixes and "remotely" not in out.text and "Check the breaker." in out.text
    # Saying SCADA doesn't need anything isn't advice to write to it; the read-only line is said only once.
    assert say("No shutdown or reset needed in SCADA. Check the gauge.").fixes == []
    netbiter = say("Unplug the Netbiter. Reset it from SCADA.")
    assert netbiter.text.count("read-only") == 1


def test_a_submersibles_shaft_is_never_turned_by_hand():
    out = say("Turn the shaft by hand.", equipment="Franklin submersible well pump")
    assert g.SUBMERSIBLE_SHAFT_LINE in out.text


# ── P2 never silent ──
def test_an_empty_reply_becomes_the_spoken_fallback_and_a_fully_dropped_one_asks():
    assert say("").text == g.FALLBACK and say("   <think></think> ").text
    assert say("Take another photo, closer.").text == g.ASK_IN_WORDS
    assert say("Pressure is probably 42 psi, so the impeller is worn. Replace it.").text == g.ASK_FOR_READING


def test_audio_trouble_and_scada_asks_and_i_just_said_that_are_recognised():
    assert g.audio_trouble("I can't hear you, my AirPods keep cutting out")
    assert g.asks_scada_write("Override the low suction cutout from the app")
    assert g.asks_scada_write("can you reset it in SCADA")
    assert not g.asks_scada_write("what does SCADA show?")
    assert g.just_said("I just said that, it's oC")
    assert say("Check the intake.", just_said=True).text.startswith("Sorry, I missed that.")


# ── P3 hand-offs ──
@pytest.mark.parametrize("reply, spoken", [
    ("HANDOFF: Let me check the manual with Pump Manager. Meanwhile, check the breaker.",
     "Let me check the manual with Pump Manager. Meanwhile, check the breaker."),
    ("Let me check with Pump Manager. HANDOFF: warranty question. Meanwhile check the breaker.",
     "Let me check with Pump Manager. Meanwhile check the breaker."),
    ("Check the breaker. handoff: ", "Check the breaker."),
    ("Hand-off: Checking the manual.", "Checking the manual."),
])
def test_the_handoff_marker_is_found_anywhere_and_never_spoken(reply, spoken):
    out = say(reply)
    assert out.handoff and out.text == spoken and "handoff" not in out.text.lower().replace("hand-off", "")


def test_a_verbatim_repeat_is_caught():
    assert "repeat" in say("Check the intake screen.", previous_reply="Check the intake screen.").fixes


# ── P4 diagnosis ──
def test_made_up_readings_are_dropped_and_known_ones_kept():
    out = say("The pressure is 47 psi. Check the intake.")
    assert "47" not in out.text and "unsourced_reading" in out.fixes and "Check the intake." in out.text
    assert "47 psi" in say("You said 47 psi, so check the intake.", question="Gauge says 47 psi").text
    # read off a photo the model was sent (not black): allowed
    assert "F004" in say("The keypad shows F004.", has_photo=True).text


def test_a_black_photo_is_said_first_and_never_described():
    out = say("I can see the switch and it looks fine. Take another photo with the flash on.", black_photo=True,
              has_photo=True)
    assert out.text.startswith("That photo came through black") and "I can see" not in out.text
    assert "another photo" not in out.text


def test_a_quoted_scada_number_gets_its_age():
    out = say("SCADA shows 64 psi.", known="SCADA 64 psi", scada_numbers=frozenset({"64"}), scada_age_minutes=185)
    assert "185 minutes old" in out.text


def test_cjk_is_removed_and_replies_are_short():
    assert say("\u68c0\u67e5 Check the intake screen.").text == "Check the intake screen."
    long = " ".join(["Check the intake screen for weeds and debris on the lake side."] * 10)
    assert len(say(long).text) <= g.MAX_CHARS


# ── P5 job card honesty ──
def test_never_claims_a_save():
    out = say("I'll add that to the job notes. Check the breaker.")
    assert "I'll add" not in out.text and g.SAVED_LINE in out.text


def test_the_readings_so_far_list_keeps_the_techs_findings():
    lines = ["Hi", "Discharge is 20 psi", "Keypad shows oC", "ok"]
    assert g.tech_readings(lines) == ["Discharge is 20 psi", "Keypad shows oC"]
