"""What the tech hears while the local model is down (Dec 2026, round 2).

Rule-based, from the tech's own facts on this visit: name the cause when a plain field pattern shows it (low lake
level, drawn-down well, pump wear, a lost phase, a leaking check valve) and give one next step, lockout first if
it's hands-on. Otherwise say what's been checked and the next item that hasn't been. "I'm having trouble" is said
once per outage, "I couldn't reach the office" once. Never echoes the tech's words back and never suggests a check
that's already done.
"""
from __future__ import annotations

import re

from pump_assistant.checklog import (checked_topics, find_cause, has_no_vfd, is_submersible, read,
                                     ruled_out_phrase)
from pump_assistant.reply_guard import LOCKOUT_LINE, MAX_CHARS, _TECH_LOCKED

TROUBLE = "I'm having trouble thinking right now, so I'm going on what you've told me."
TOLD = "Your question is on the job for the office."
UNREACHED = "I couldn't reach the office either, so call them if it's urgent."
FIRST_SAFETY = "Shut it off and lock out if anything looks unsafe."

# Next checks in order: (topic it covers, what to say, needs a VFD, fine on a submersible).
_NEXT = (
    ("the water level", "check the water level against the intake", False, False),
    ("the water level", "ask about the well level, or check it if there's a sounder", False, True),
    ("the intake and screen", "look at the intake screen for debris", False, False),
    ("pressure", "read the discharge pressure and compare it to the setpoint", False, True),
    ("amps", "clamp the running amps with the panel closed and compare them to the nameplate", False, True),
    ("the breaker", "look at the breaker and the overloads for a trip, without resetting anything", False, True),
    ("the drive", "read the drive keypad for a fault code", True, True),
    ("the check valve", "watch whether pressure holds after the pump stops", False, True),
    ("leaks", "walk the piping for leaks", False, True),
)


def _next_unchecked(lines: list[str], equipment: str) -> str:
    done = checked_topics(lines)
    sub = is_submersible(equipment)
    no_vfd = has_no_vfd(equipment, " ".join(lines))
    for topic, say, needs_vfd, ok_sub in _NEXT:
        if topic in done or (needs_vfd and no_vfd) or (sub and not ok_sub):
            continue
        if not sub and say.startswith("ask about the well"):
            continue
        return say
    return ""


def reply(state: dict, told: bool, question: str, tech_lines: list[str], equipment: str = "") -> str:
    """One spoken fallback answer. state is this job's outage record (kept by the caller, cleared when the model
    answers again)."""
    lines = [" ".join(str(x or "").split()) for x in tech_lines if str(x or "").strip()]
    q = " ".join(str(question or "").split())
    if q and (not lines or lines[-1] != q):
        lines.append(q)
    said: set = state.setdefault("said", set())
    parts: list[str] = []
    if "trouble" not in said:
        parts.append(TROUBLE)
        said.add("trouble")
    if told:
        if "told" not in said:
            parts.append(TOLD)
            said.add("told")
    elif "unreached" not in said:
        parts.append(UNREACHED)
        said.add("unreached")
    finding = find_cause(lines, equipment)
    locked = bool(_TECH_LOCKED.search(" ".join(lines)))
    if finding and state.get("cause") != finding.cause:
        state["cause"] = finding.cause
        parts.append(finding.cause)
        if finding.hands_on and not locked:
            parts.append(LOCKOUT_LINE)
        parts.append(finding.next_step)
    else:
        log = read(lines[:-1], q)
        nxt = _next_unchecked(lines, equipment)
        if finding:  # named last time: say it in a few words and keep to its next step
            parts.append(f"It still looks like {finding.short}.")
            parts.append(finding.next_step)
        elif log.nothing_abnormal:
            ruled = ruled_out_phrase(log)
            parts.append("Nothing abnormal has turned up so far" + (f"; ruled out: {ruled}." if ruled else "."))
            parts.append(("Next, " + nxt + ".") if nxt else "Call the office with what you've found.")
        else:
            ruled = ruled_out_phrase(log)
            if ruled:
                parts.append(f"Checked and normal so far: {ruled}.")
            if "safety" not in said:
                parts.append(FIRST_SAFETY)
                said.add("safety")
            parts.append(("Next, " + nxt + ", and tell me what you see.") if nxt else
                         "Call the office with what you've found so far.")
    state["count"] = int(state.get("count") or 0) + 1
    text = " ".join(p for p in parts if p)
    text = re.sub(r"\s{2,}", " ", text).strip()
    if text == state.get("last"):
        text = "Still going on what you've told me: " + text[:1].lower() + text[1:]
    state["last"] = text
    if len(text) > MAX_CHARS:  # drop the lead lines first, never the cause or the step
        keep = [p for p in parts if p not in (TROUBLE, TOLD, FIRST_SAFETY)]
        text = " ".join(keep)[:MAX_CHARS].rsplit(" ", 1)[0].rstrip(",;: ")
        if not text.endswith("."):
            text += "."
    return text


def with_lead(lead: str, text: str) -> str:
    """lead, then as much of text as fits in a spoken reply (whole sentences)."""
    out = lead
    for sentence in re.split(r"(?<=[.!?])\s+", text or ""):
        if sentence and len(out) + 1 + len(sentence) <= MAX_CHARS:
            out += " " + sentence
    return out
