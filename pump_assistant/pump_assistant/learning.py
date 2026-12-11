"""Spotting the moments that went badly, for the office's weekly weak-spot report (Dec 2026).

The Pump Assistant only reports (flag_moment). Pump Manager reads the week's flags and suggests fixes; a person in
the office approves them. Nothing here changes how a question is answered, and a failed report is just logged.
"""
from __future__ import annotations

import re
import time

SLOW_MS = 6000

_REPEAT = re.compile(
    r"\b(i (just|already) (said|told you|did|checked|did that|answered)|i said (it|that)|say (that|it) again|"
    r"repeat (that|it)|what did you say|you (already|just) (said|told)|come again|"
    r"did(n'?t| not) (hear|catch)|i told you)\b", re.I)
_CORRECTION = re.compile(
    r"^\W*(nope|wrong|incorrect)\b|^\W*no\s*[,.!]|^\W*no\s+(it'?s|that'?s|it is|that is|it isn'?t)\b|"
    r"\b(that'?s|that is|you'?re|you are) (wrong|not right|incorrect|not it)\b|"
    r"\bnot what i (asked|said|meant)\b|\bit'?s not an?\b|\bthat'?s not an?\b", re.I)

# Phone trace events (app.js) that mean the mic or the voice let the tech down.
CLIENT_EVENTS = {"mic-gave-up": "mic", "mic-start-failed": "mic", "say-failed": "voice", "send-blocked": "other"}


def kind_of(question: str) -> str | None:
    """'repeat' when the tech had to say something again, 'correction' when they corrected the answer."""
    text = question or ""
    if _REPEAT.search(text):
        return "repeat"
    if _CORRECTION.search(text):
        return "correction"
    return None


class Throttle:
    """At most one report per key every `seconds` (so a stuck mic isn't reported fifty times)."""

    def __init__(self, seconds: float = 600):
        self.seconds = seconds
        self.seen: dict[tuple, float] = {}

    def ok(self, key: tuple) -> bool:
        now = time.monotonic()
        if now - self.seen.get(key, -1e9) < self.seconds:
            return False
        self.seen[key] = now
        while len(self.seen) > 500:
            self.seen.pop(next(iter(self.seen)))
        return True
