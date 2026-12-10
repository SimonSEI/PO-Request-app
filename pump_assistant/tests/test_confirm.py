import pytest

from pump_assistant.confirm import Confirmation


def propose(now=100.0, text="Replaced the pressure switch."):
    box = Confirmation(timeout_s=45)
    pending = box.propose(kind="note", case_id=26, text=text, now=now)
    return box, pending


@pytest.mark.parametrize("words", [
    "yes", "YES.", "yeah", "yep", "yes please", "yes, please",
    "confirm", "confirmed", "correct", "go ahead", "do it",
    "save it", "save that", "that's right", "that is right",
    "ok save it", "okay save it",
])
def test_explicit_yes(words):
    box, pending = propose()
    assert box.decide(words, 110) == "yes"
    assert box.pending.key == pending.key
    assert box.take_for_commit().text == "Replaced the pressure switch."


@pytest.mark.parametrize("words", ["no", "nope", "cancel", "don't", "do not", "stop", "wait", "hold on", "never mind"])
def test_no_cancels(words):
    box, pending = propose()
    assert box.decide(words, 110) == "no"
    assert box.pending is None
    assert box.dropped.key == pending.key


@pytest.mark.parametrize("words", ["", "maybe", "yes but make it 60", "ok", "okay", "save it tomorrow", "sounds good"])
def test_ambiguous_cancels(words):
    box, pending = propose()
    assert box.decide(words, 110) == "ambiguous"
    assert box.pending is None
    assert box.dropped.key == pending.key


def test_timeout_and_screen_confirm():
    box, pending = propose(now=100)
    assert box.decide("yes", 145) == "timeout"
    assert box.pending is None
    assert box.dropped.key == pending.key

    box, pending = propose(now=100)
    assert box.tick(144) == "none"
    assert box.tick(145) == "timeout"
    assert box.dropped.key == pending.key

    box, pending = propose(now=100)
    assert box.screen_confirm(110) == "yes"
    assert box.pending.key == pending.key
    box, pending = propose(now=100)
    assert box.screen_confirm(145) == "timeout"
    assert box.readback(pending) == (
        "Note for job 26. I will save these exact words: Replaced the pressure switch. Say yes to save it."
    )


def test_bad_proposal_is_rejected():
    box = Confirmation()
    with pytest.raises(ValueError):
        box.propose(kind="note", case_id=0, text="x", now=1)
    with pytest.raises(ValueError):
        box.propose(kind="note", case_id=1, text="  ", now=1)
    with pytest.raises(ValueError):
        box.propose(kind="delete", case_id=1, text="x", now=1)
