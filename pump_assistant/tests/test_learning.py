from pump_assistant.learning import Throttle, kind_of


def test_repeats_and_corrections_are_spotted_and_ordinary_questions_are_not():
    for text in ("I just said it was locked out", "Say that again", "I already checked the breaker",
                 "What did you say?", "I told you it's a 3 hp"):
        assert kind_of(text) == "repeat", text
    for text in ("No, that's a space heater", "That's wrong", "No it's a computer", "Nope", "you're wrong about that",
                 "That's not a speaker"):
        assert kind_of(text) == "correction", text
    for text in ("No pressure on this pump", "There is no pressure", "What's wrong with the drive?",
                 "Nothing happens when I press start", "Is this the right breaker?", ""):
        assert kind_of(text) is None, text


def test_throttle():
    t = Throttle(600)
    assert t.ok(("phone", "mic")) and not t.ok(("phone", "mic")) and t.ok(("phone", "voice"))
