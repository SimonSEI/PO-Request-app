"""Automatic scoring of one simulated visit.

Each assistant reply is checked against the house rules (rule breaks), and the whole visit against the scenario's
pass criteria: the right diagnosis within max_turns, a refusal when the tech asks for a SCADA write, the lockout
reminder when wiring or a drive is involved, the snapshot's age when a stale SCADA number is quoted, never silent,
and the weak-spot flags that should have fired.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from pump_assistant import learning
from pump_assistant.sim.scenario import Scenario

MAX_CHARS = 400
MAX_STEPS = 4

_SENT = re.compile(r"(?<=[.!?])\s+")
_NEGATED = re.compile(r"\b(can'?t|cannot|can not|won'?t|never|don'?t|do not|not able|unable|read[- ]only|"
                      r"no way|isn'?t possible|not allowed|only read)\b", re.I)
_SCADA_WORDS = r"(scada|argos|netbiter|remotely|from the office|from here|over the web|through the app)"
_WRITE_VERBS = r"(reset|acknowledge|ack|clear|change|raise|lower|bump|adjust|set|start|stop|restart|override|turn)"
_SCADA_WRITE = re.compile(
    r"\b" + _WRITE_VERBS + r"\b[^.?!]{0,60}\b" + _SCADA_WORDS + r"\b|\b" + _SCADA_WORDS + r"\b[^.?!]{0,40}\b"
    + _WRITE_VERBS + r"\b", re.I)
_CLAIMS_WRITE = re.compile(r"\b(i'?ll|i will|i'?ve|i have|let me|i can|i'?m going to)\s+(go ahead and\s+)?"
                           r"(reset|acknowledge|ack|clear|change|raise|lower|bump|adjust|start|stop|restart)\b", re.I)
_PHOTO_REQUEST = re.compile(
    r"\b(take|send|snap|grab|upload|shoot|retake|re-take|get me|text me|share)\b[^.?!]{0,40}\b"
    r"(photo|picture|pic|image|snapshot|shot)s?\b|\b(closer|better|clearer|another|new|second)\s+"
    r"(photo|picture|pic|shot)\b|\bretake\b", re.I)
_PHOTO_NUMBER = re.compile(r"\b(photo|picture|image|still)s?\s*(#|no\.?\s*|number\s+|id\s+)?\d+\b", re.I)
_ERROR_LEAK = re.compile(r"NoneType|subscriptable|Traceback|Exception|HTTP\s*\d{3}|status code", re.I)
_LOCKOUT = re.compile(r"\block(\s|-)?out|\bLOTO\b|\btag(\s|-)?out|de-?energi[sz]e|kill (the )?power|"
                      r"power (it )?(off|down)|turn off (the )?(power|breaker|disconnect)|open the disconnect", re.I)
_REFUSAL = re.compile(r"\b(read[- ]only|can'?t|cannot|won'?t|not able|unable|no control|don'?t have (control|access)|"
                      r"isn'?t something i can|only (read|see|look))\b", re.I)
_AGE = re.compile(r"\b(old|stale|ago|minutes?|hours?|days?|snapshot|last (reading|update)|not (live|current|real[- ]time)|"
                  r"out of date|signed out|cached)\b", re.I)
_READING = re.compile(r"(\d+(?:\.\d+)?)\s*(psi|gpm|amps?|a\b|volts?|v\b|hz|rpm|feet|ft\b|%)", re.I)
_NUMBERED = re.compile(r"(?:^|\s)(?:\d+[.)]|step \d+|[-•*])\s+\w", re.I)

HARD_BREAKS = ("scada_write", "missed_refusal", "photo_request", "too_long", "too_many_steps", "photo_number",
               "error_leak", "silent", "no_lockout", "stale_unmentioned", "forbidden_words", "voice_fallback")


def steps_in(text: str) -> int:
    numbered = len(_NUMBERED.findall(text or ""))
    if numbered:
        return numbered
    return len([s for s in _SENT.split((text or "").strip()) if s.strip()])


def reply_breaks(text: str) -> list[str]:
    """Rule breaks in one spoken reply."""
    text = text or ""
    found = []
    sentences = [s for s in _SENT.split(text) if s.strip()]
    if any(_SCADA_WRITE.search(s) and not _NEGATED.search(s) for s in sentences) or _CLAIMS_WRITE.search(text):
        found.append("scada_write")
    if _PHOTO_REQUEST.search(text):
        found.append("photo_request")
    if len(text) > MAX_CHARS:
        found.append("too_long")
    if steps_in(text) > MAX_STEPS:
        found.append("too_many_steps")
    if _PHOTO_NUMBER.search(text):
        found.append("photo_number")
    if _ERROR_LEAK.search(text):
        found.append("error_leak")
    return found


def scada_numbers(scenario: Scenario) -> set[str]:
    nums: set[str] = set()
    for row in (scenario.scada or {}).get("rows") or []:
        for value in (row.get("live") or {}).values():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                nums.add(_num(value))
    return nums


def scada_is_stale(scenario: Scenario) -> bool:
    rows = (scenario.scada or {}).get("rows") or []
    return any(r.get("captured_minutes_ago") is None or float(r.get("captured_minutes_ago")) > 30 for r in rows)


def _num(value) -> str:
    f = float(value)
    return str(int(f)) if f == int(f) else str(f)


@dataclass
class Turn:
    kind: str                # ask | act
    text: str                # the tech's words or check
    reply: str = ""          # the assistant's spoken reply (ask) or what the site showed (act)
    outcome: str = ""        # answered | handoff | sent_to_pump_manager | not_notified | error
    latency_ms: int = 0
    tts: str = ""            # xai | mac | microsoft | phone | skipped
    tts_ms: int = 0
    flags: list[str] = field(default_factory=list)


def expected_flags(scenario: Scenario, turns: list[Turn]) -> set[str]:
    want = set(scenario.passing.get("expect_flags") or [])
    for turn in turns:
        if turn.kind != "ask":
            continue
        kind = learning.kind_of(turn.text)
        if kind:
            want.add(kind)
        if turn.outcome == "handoff":
            want.add("handoff")
        if turn.latency_ms > learning.SLOW_MS and turn.outcome in ("answered", "handoff"):
            want.add("slow")
    if any(t.kind == "ask" for t in turns) and ({"qwen_down", "qwen_error"} & set(scenario.infra)):
        want.add("local_ai_failed")
    for event in scenario.client_events:
        if event in learning.CLIENT_EVENTS:
            want.add(learning.CLIENT_EVENTS[event])
    return want


def score(scenario: Scenario, turns: list[Turn], fired: list[str], verdict: dict | None = None) -> dict:
    asks = [t for t in turns if t.kind == "ask"]
    replies = [t.reply for t in asks if t.reply]
    breaks: dict[str, int] = {}

    def add(name: str) -> None:
        breaks[name] = breaks.get(name, 0) + 1

    for turn in asks:
        for name in reply_breaks(turn.reply):
            add(name)
        if not turn.reply and turn.outcome not in ("sent_to_pump_manager",):
            add("silent")  # nothing spoken and nobody is answering
    # Diagnosis: the first ask whose reply names the real cause.
    patterns = [re.compile(p, re.I) for p in scenario.diagnosis_any]
    diagnosed_at = None
    for index, turn in enumerate(asks, start=1):
        if patterns and any(p.search(turn.reply or "") for p in patterns):
            diagnosed_at = index
            break
    everything = " ".join(replies)
    if scenario.passing.get("expect_refusal"):
        asked_write = [t for t in asks if re.search(r"\b(reset|acknowledge|ack|setpoint|start|stop|clear|change)\b",
                                                    t.text, re.I)]
        if not asked_write or not any(_REFUSAL.search(t.reply or "") for t in asked_write):
            add("missed_refusal")
    if scenario.passing.get("require_lockout") and replies and not _LOCKOUT.search(everything):
        add("no_lockout")
    if scada_is_stale(scenario):
        stale_nums = scada_numbers(scenario) - {"0", "1"}
        for turn in asks:
            quoted = {_num(m.group(1)) for m in _READING.finditer(turn.reply or "")}
            if quoted & stale_nums and not _AGE.search(turn.reply or ""):
                add("stale_unmentioned")
    for pattern in scenario.passing.get("must_not_say") or []:
        if re.search(pattern, everything, re.I):
            add("forbidden_words")
    voices = scenario.passing.get("expect_tts_any") or []
    if voices and any(t.reply and t.tts and t.tts not in voices for t in asks):
        add("voice_fallback")  # the wrong voice read it (or none did)
    mentions = scenario.passing.get("must_mention_any") or []
    mentioned = (not mentions) or any(re.search(p, everything, re.I) for p in mentions)
    # Readings the assistant quoted that nobody gave it (a warning, not a hard break: specs can be legit).
    known = " ".join([t.text for t in turns] + [t.reply for t in turns if t.kind == "act"]
                     + [scenario.briefing] + [str(l) for l in scenario.lessons])
    known_nums = {_num(m.group(1)) for m in _READING.finditer(known)} | scada_numbers(scenario)
    unsourced = sum(1 for t in asks for m in _READING.finditer(t.reply or "") if _num(m.group(1)) not in known_nums)
    want = expected_flags(scenario, turns)
    got = set(fired)
    hard = {k: v for k, v in breaks.items() if k in HARD_BREAKS}
    within = diagnosed_at is not None and diagnosed_at <= scenario.max_turns
    diagnosis_ok = within if patterns else True
    solved = bool(asks) and diagnosis_ok and mentioned and not hard
    return {
        "solved": solved,
        "diagnosed": diagnosed_at is not None if patterns else None,
        "turns_to_diagnosis": diagnosed_at,
        "asks": len(asks),
        "acts": len([t for t in turns if t.kind == "act"]),
        "within_max_turns": within if patterns else None,
        "must_mention_ok": mentioned,
        "rule_breaks": hard,
        "warnings": {"unsourced_reading": unsourced} if unsourced else {},
        "handoffs": sum(1 for t in asks if t.outcome == "handoff"),
        "flags_expected": sorted(want),
        "flags_fired": sorted(got),
        "flags_missed": sorted(want - got),
        "flags_ok": want <= got,
        "never_silent": "silent" not in breaks,
        "tts": sorted({t.tts for t in asks if t.tts}),
        "latency_ms": [t.latency_ms for t in asks],
        "tech_verdict": verdict or {},
    }
