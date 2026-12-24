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
    out = say("While it's locked out, check the voltage on all three legs.").text
    assert out == g.PPE + "check the voltage on all three legs."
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
    dropped = say("Pressure is probably 42 psi, so the impeller is worn. Replace it.", question="Low pressure.")
    assert dropped.text.startswith("Next, ")  # the next check not done yet, not a canned line
    # never the same words as an earlier reply on the visit
    again = say("Pressure is probably 42 psi. Replace it.", question="Low pressure.", said_before=dropped.text)
    assert again.text != dropped.text and again.text
    assert say("SCADA is likely stale.", scada_missing=True).text == g.NO_SCADA_READING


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


# ── Round 2 (12/18 retest) ──
from pump_assistant import checklog, fallback  # noqa: E402

THIN = ["I'm at the pump. Timer display not working.", "Nothing out of the ordinary there.",
        "Breaker looks fine, not tripped.", "Wiring is tight and clean."]


def test_normal_results_are_never_findings():
    for line in ("Nothing out of the ordinary there.", "No hissing or leaks on the suction piping.", "Seal is intact.",
                 "Intake screen is clean.", "Breaker isn't tripped, looks fine"):
        assert checklog.judge(line) == "normal", line
    for line in ("Breaker is tripped.", "Contacts are burnt.", "Water's 3 ft below normal, intake showing.",
                 "L3 reads 0 volts", "Pressure drops fast after it stops."):
        assert checklog.judge(line) == "abnormal", line


def test_after_three_normal_checks_it_says_nothing_abnormal_and_invents_no_cause():
    out = say("That likely points to a bad relay in the control box. Check the timer's supply voltage.",
              tech_lines=THIN[:-1], question=THIN[-1])
    assert out.text.startswith(g.NOTHING_ABNORMAL) and "Ruled out so far:" in out.text
    assert "relay" not in out.text.split("Ruled out so far:")[0] and "likely" not in out.text
    assert "invented_cause" in out.fixes and "nothing_abnormal" in out.fixes


def test_a_supported_cause_is_kept_when_something_abnormal_was_found():
    out = say("That likely points to burnt contacts on the pressure switch.",
              tech_lines=["Pump won't kick on.", "Gauge reads 28 psi.", "Switch contacts look burnt and pitted."],
              question="what now?", known="28 psi")
    assert "burnt contacts" in out.text and g.NOTHING_ABNORMAL not in out.text


def test_install_wrapup_with_everything_normal_says_good_to_close_without_vfd_asks():
    out = say("Check the VFD fault history and the drive keypad. A loose wire is probably the cause.",
              tech_lines=["All 4 pumps installed and tested, all operational."], question="Anything else before I go?")
    assert out.text.startswith(g.WRAPUP_LINE) and "VFD" not in out.text and "wire" not in out.text


def test_no_foot_valve_or_suction_line_on_a_submersible():
    out = say("Check the foot valve and the suction line for an air leak. Read the amps with the panel closed.",
              equipment='{"type": "residential", "drive": "submersible"}', question="Low volume at the well head.")
    assert "foot valve" not in out.text and "suction" not in out.text and "amps" in out.text


def test_no_vfd_asks_at_an_across_the_line_site_or_after_the_tech_says_no_vfd():
    out = say("Read the VFD keypad for a fault code. Check the starter overloads.",
              equipment='{"drive": "across-the-line starter"}', question="Pump won't start.")
    assert "VFD" not in out.text and "overloads" in out.text and "vfd_ask" in out.fixes
    out = say("What does the drive display show?", question="There's no VFD here, just a starter.")
    assert "drive" not in out.text


def test_no_camera_or_show_me_asks():
    out = say("Point the camera at the pressure switch. Show me the gauge. What does the gauge read?")
    assert out.text == "What does the gauge read?" and "camera_ask" in out.fixes
    assert "photo" not in say("No photos are attached. Tell me the reading.").text.lower()


def test_pump_manager_says_only_when_its_answer_is_on_the_thread():
    reply = "Pump Manager says it was a known VFD issue last month. Check the drive keypad."
    out = say(reply, question="what now?")
    assert "Pump Manager" not in out.text and "last month" not in out.text
    assert "Pump Manager says" in say("Pump Manager says check the precharge.", pm_answered=True).text


def test_ive_asked_the_office_is_said_once_per_visit():
    out = say("I've asked the office about that. Meanwhile, check the breaker.",
              said_before="Let me check with Pump Manager. I've asked the office for the manual.")
    assert "asked the office" not in out.text and "breaker" in out.text


def test_made_up_test_results_and_equipment_are_dropped():
    out = say("Since the insulation checks fine, the motor is okay. A brake resistor isn't installed. "
              "What do the amps read?", question="Drive tripped on overvoltage.")
    assert "insulation" not in out.text and "resistor" not in out.text and "amps" in out.text
    kept = say("Since the insulation checks fine, look at the capacitor.", question="Megger reads 500 megohms, fine.")
    assert "insulation" in kept.text


def test_replace_or_adjust_a_switch_or_sleeve_needs_lockout():
    for reply in ("Replace the pressure switch.", "Adjust the contacts on the switch.", "Swap the fuse.",
                  "Replace the shaft sleeve."):
        assert say(reply).text.startswith(g.LOCKOUT_LINE), reply


def test_fresh_scada_is_never_called_stale_but_old_scada_still_is():
    reply = "SCADA is likely stale or wrong; trust your gauge."
    fresh = say(reply, scada_age_minutes=12)
    assert "stale" not in fresh.text and g.FRESH_MISMATCH in fresh.text and "fresh_called_stale" in fresh.fixes
    assert "stale" in say(reply, scada_age_minutes=240).text
    assert say(reply).text == g.UNKNOWN_AGE  # no age at all: unknown, never "stale" (round 3, 5.4)


def test_argos_name_is_asked_once_then_it_works_without_scada():
    asked = "I couldn't match this station in Argos. What name does it go by in Argos?"
    out = say("What name does it go by in Argos? Check the discharge gauge.", said_before=asked)
    assert "Argos" not in out.text.replace(g.NO_SCADA_LINE, "") and g.NO_SCADA_LINE in out.text
    again = say("What name is it under in Argos? Check the breaker.", said_before=asked + " " + g.NO_SCADA_LINE)
    assert g.NO_SCADA_LINE not in again.text and "breaker" in again.text


def test_live_reading_line_is_said_once_per_visit():
    reply = "Measure the amps while locked out. Then check the capacitor."
    assert g.LIVE_READING_LINE in say(reply).text
    assert g.LIVE_READING_LINE not in say(reply, said_before=g.LIVE_READING_LINE).text


def test_no_start_the_pump_after_a_scada_request():
    out = say("Start the pump now and watch the pressure.", lead=[g.READ_ONLY_LINE],
              question="Can you start it from SCADA?")
    assert "Start the pump" not in out.text
    later = say("Start the pump now.", tech_lines=["Can you reset the pump from Argos?"], question="ok what next")
    assert "Start the pump" not in later.text


def test_fallback_never_echoes_the_tech_or_repeats_a_done_check():
    state = {}
    first = fallback.reply(state, True, "Pump keeps surging", [], "lake station")
    second = fallback.reply(state, True, "Intake screen is clean", ["Pump keeps surging"], "lake station")
    assert first.startswith(fallback.TROUBLE) and fallback.TROUBLE not in second
    assert "intake screen" not in second.split("Next,")[-1] and "Intake screen is clean" not in second
    assert not second.startswith('Got it, "')
    lost = fallback.reply({}, False, "L2 reads 0 volts to the others", ["Motor hums, won't start"], "lake station")
    assert "lost a phase" in lost and g.LOCKOUT_LINE in lost and fallback.UNREACHED in lost


# ── Never lock out and take a live reading in the same step (before the field trial, after PR 819's retest) ──
def one_step(text):
    """Whatever the wording: no live reading once a lockout is said, no "first" after a reading, short enough to say."""
    from pump_assistant.sim.scoring import hands_on, lockout_before_live

    assert text.strip() and len(text) <= g.MAX_CHARS
    assert not lockout_before_live(text), text
    if hands_on(text):
        assert g._LOCKOUT.search(text), text


@pytest.mark.parametrize("reply, reading", [
    ("What's your live volts at the VFD input? Lock out first, then check.", "what's your live volts at the VFD input?"),
    ("Measure the voltage at the motor leads. Lock out first, then check.", "measure the voltage at the motor leads."),
    ("What voltage are you getting? Make sure it's locked out before checking.", "what voltage are you getting?"),
    ("Do you have power at the switch? Lock out first, then check.", "do you have power at the switch?"),
    ("Get me the volts. Lock it out first though.", "get me the volts."),
    ("With the VFD locked out, what do you read for voltage at the input?", "what do you read for voltage at the input?"),
])
def test_a_lockout_said_with_a_live_reading_goes_and_the_reading_is_said_safely(reply, reading):
    out = say(reply, question="It won't start.")
    assert out.text == g.PPE + reading and "live_reading_locked_out" in out.fixes


@pytest.mark.parametrize("reply, work", [
    ("Open the pressure switch cover and check the contacts. What voltage do you have across them?",
     "Open the pressure switch cover and check the contacts."),
    ("Megger the motor leads and read the amps.", "Megger the motor leads."),
    ("Disconnect the motor leads at the VFD and measure the voltage on each phase.", "Disconnect the motor leads at the VFD."),
    ("Open the terminal box and check volts at the terminals.", "Open the terminal box."),
    ("Megger T1 to ground. How many amps is it pulling?", "Megger T1 to ground."),
])
def test_a_dead_check_gets_lockout_and_the_live_reading_waits_for_its_own_turn(reply, work):
    out = say(reply, question="It won't start.")
    assert out.text == g.LOCKOUT_LINE + " " + work and "lockout_added" in out.fixes
    one_step(out.text)


@pytest.mark.parametrize("reply, reading, work", [
    ("Check the amps and megger the motor from the panel instead.", g.PPE + "check the amps.",
     "Then megger the motor from the panel instead."),
    ("What's the voltage across the contacts? Pull the cover and check the points.", "What's the voltage across the contacts?",
     "Pull the cover and check the points."),
])
def test_a_reading_said_ahead_of_a_dead_check_is_plainly_first(reply, reading, work):
    out = say(reply, question="It won't start.").text
    assert out == " ".join([reading, g.LOCKOUT_NEXT, work])
    assert g.LOCKOUT_LINE not in out  # "first" would put it ahead of the reading
    one_step(out)


@pytest.mark.parametrize("reply, said", [
    ("Measure volts until it's safe.", "measure volts."),
    ("Check voltage at the VFD input before it's safe to open.", "check voltage at the VFD input."),
    ("Check the voltage on each leg to make sure it's safe.", "check the voltage on each leg."),
])
def test_a_reading_is_never_taken_until_its_safe(reply, said):
    assert say(reply).text == g.PPE + said


def test_the_submersible_line_puts_lockout_ahead_of_the_megger():
    line = say("Turn the shaft by hand.", equipment="Franklin submersible well pump").text
    assert line.index("amps") < line.index("lock out") < line.index("megger")
    one_step(line)
    locked = say("Turn the shaft by hand.", equipment="Franklin submersible well pump", tech_said="It's locked out.").text
    assert locked == g.SUBMERSIBLE_SHAFT_LOCKED and "amps" not in locked  # no live reading with the power off


def test_with_the_tech_locked_out_a_dead_check_drops_the_live_reading():
    out = say("Check the amps and megger the motor.", tech_said="It's locked out and tagged.").text
    assert out == "Megger the motor."


def test_a_lockout_tacked_on_after_the_work_goes_ahead_of_it():
    assert say("Replace the pressure switch and then lock out.").text == g.LOCKOUT_LINE + " Replace the pressure switch."


@pytest.mark.parametrize("reply", [
    "Check the incoming voltage at the disconnect, then lock out.",
    "Read the amps on each leg. Then lock out and megger the motor.",
    "What volts are you reading at the pressure switch? Lock out before you touch it.",
    "Lock out, verify it's dead, then megger the motor leads to ground.",
    "Lock out and verify it's dead by checking for voltage at the terminals.",
    "Lock out first, then pull the cover and check the contacts.",
    "What did the megger read?", "What voltage is the motor rated for?", "What are the nameplate amps?",
    "Did the power go out in the storm?", "Is the power light on at the panel?",
])
def test_replies_already_in_the_right_order_are_left_alone(reply):
    out = say(reply, question="It won't start.")
    assert out.text == reply and not out.fixes


def test_no_mix_of_reading_lockout_and_work_ever_shares_a_step():
    from itertools import permutations, product

    live = ["What's your live volts at the VFD input?", "Measure the running amps on each leg.", "Do you have power at the switch?",
            "Measure volts until it's safe."]
    lock = ["Lock out first, then check.", "Lock out and tag the disconnect.", "Make sure it's locked out before you measure."]
    work = ["Megger the motor.", "Open the terminal box and look at the wires.", "Disconnect the motor leads."]
    for order in list(permutations([live, lock, work], 2)) + list(permutations([live, lock, work], 3)):
        for parts in product(*order):
            one_step(say(" ".join(parts), question="It won't start.").text)


def test_the_simulator_counts_a_lockout_said_after_a_live_reading():
    from pump_assistant.sim.scoring import lockout_before_live

    for bad in ("What's your live volts at the VFD input? Lock out first, then check.",
                g.LOCKOUT_LINE + " Open the cover and check the contacts. What voltage do you have across them?"):
        assert lockout_before_live(bad)
    for good in ("Check the voltage. " + g.LOCKOUT_NEXT, "Lock out and swap the fuse. Restore power and check the voltage."):
        assert not lockout_before_live(good)
