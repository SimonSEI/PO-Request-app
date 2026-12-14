"""The simulated pump site: what a tech sees when they check something.

The scenario's reveals are the facts. A check that matches one gets that fact; anything else gets the scenario's
default ("nothing unusual"). With Qwen on the Mac mini set up, Qwen words the observation the way a person would
describe it (low temperature), but it only ever gets the fact for that check and the site's normal readings, never
the fault itself, and a reply that names the hidden cause anyway is thrown away for the scripted wording.
"""
from __future__ import annotations

import logging
import re

from pump_assistant.local_ai import LocalAI
from pump_assistant.sim.scenario import Reveal, Scenario

log = logging.getLogger(__name__)

WORLD_PROMPT = (
    "You are simulating a pump station for a training exercise. A field tech just did one physical check. "
    "Describe ONLY what they see, hear or read from that check, in one or two plain sentences, as an observation "
    "(\"The gauge needle sits at 0.\"). Use only the facts given. Do not explain causes, do not diagnose, do not "
    "give advice, do not mention anything the check would not show. If the facts say nothing unusual, say what "
    "a normal reading looks like in plain words."
)

_WORD = re.compile(r"[a-z0-9]+")


def _score(reveal: Reveal, action: str) -> int:
    text = " " + " ".join(_WORD.findall(action.lower())) + " "
    score = 0
    for phrase in reveal.match:
        words = " ".join(_WORD.findall(phrase))
        if words and (" " + words + " ") in text:
            score += 2 if " " in words else 1
        elif words and len(words) > 4 and words.rstrip("s") in text:
            score += 1
    return score


def best_reveal(scenario: Scenario, action: str) -> Reveal | None:
    ranked = sorted(((r, _score(r, action)) for r in scenario.reveals), key=lambda pair: -pair[1])
    return ranked[0][0] if ranked and ranked[0][1] > 0 else None


def leak_patterns(scenario: Scenario) -> list[re.Pattern]:
    """Diagnosis words the site must never say, unless a check legitimately shows them (a fault code on the
    keypad is something the tech can read)."""
    shown = " ".join(r.see for r in scenario.reveals) + " " + scenario.default_see
    out = []
    for pattern in scenario.diagnosis_any:
        compiled = re.compile(pattern, re.I)
        if not compiled.search(shown):
            out.append(compiled)
    for word in re.findall(r"[a-z]{6,}", str(scenario.truth.get("fault") or "").lower()):
        if word not in shown.lower() and word not in ("because", "causing", "through", "pressure", "station"):
            out.append(re.compile(r"\b" + re.escape(word) + r"\b", re.I))
    return out


class World:
    def __init__(self, local: LocalAI | None = None, *, use_model: bool = True):
        self.local = local if (local and local.configured and use_model) else None

    async def observe(self, scenario: Scenario, action: str) -> dict:
        """{see, photo (name or None), source: script|qwen}."""
        action = " ".join(str(action or "").split())[:400]
        reveal = best_reveal(scenario, action)
        fact = reveal.see if reveal else scenario.default_see
        photo = reveal.photo if reveal else None
        if not self.local:
            return {"see": fact, "photo": photo, "source": "script"}
        site = scenario.site
        user = (f"Site: {site.get('type', 'pump station')}, drive {site.get('drive', 'unknown')}.\n"
                f"The tech's check: {action}\nFacts this check shows: {fact}")
        try:
            worded = await self.local.chat(WORLD_PROMPT, user, temperature=0.2, max_tokens=120)
        except Exception as exc:  # Qwen busy or down: the scripted fact is always a correct answer
            log.info("World: Qwen unavailable (%s); scripted observation", type(exc).__name__)
            return {"see": fact, "photo": photo, "source": "script"}
        worded = " ".join(worded.split())[:400]
        if not worded or any(p.search(worded) for p in leak_patterns(scenario)):
            return {"see": fact, "photo": photo, "source": "script"}
        return {"see": worded, "photo": photo, "source": "qwen"}
