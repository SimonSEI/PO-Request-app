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
from pump_assistant.sim.scenario import Reveal, Scenario, observable

log = logging.getLogger(__name__)

WORLD_PROMPT = (
    "You are simulating a pump station for a training exercise. A field tech just did one physical check. "
    "Describe ONLY what they see, hear or read from that check, in one or two plain sentences, as an observation "
    "(\"The gauge needle sits at 0.\"). Use only the facts given. Do not explain causes, do not diagnose, do not "
    "give advice, do not mention anything the check would not show. If the facts say nothing unusual, say what "
    "a normal reading looks like in plain words."
)

_WORD = re.compile(r"[a-z0-9]+")
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
# The tech says they fixed something ("replaced the check valve", "cleaned the screen").
_REPAIR = re.compile(r"\b(replac\w*|swap\w*|install\w*|clean\w*|clear(ed|ing)? out|unclog\w*|re-?prim\w*|"
                     r"repair\w*|fix\w*|tighten\w*|re-?seat\w*|put in a new|fit a new)\b", re.I)
AFTER_FIX = "With that done, the pump starts and runs normally, and pressure comes up to its usual level."
NORMAL_NOW = "Everything there looks and reads normal now."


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


def repaired_by(scenario: Scenario, action: str) -> bool:
    """The tech's action is a repair of the real fault: a repair verb and the cause's own words."""
    if not _REPAIR.search(action or "") or (action or "").rstrip().endswith("?"):
        return False
    return any(re.search(p, action, re.I) for p in scenario.diagnosis_any)


class World:
    def __init__(self, local: LocalAI | None = None, *, use_model: bool = True):
        self.local = local if (local and local.configured and use_model) else None

    async def observe(self, scenario: Scenario, action: str, memo: dict | None = None) -> dict:
        """{see, photo (name or None), source: script|qwen|memo|repaired}.

        memo is the session's own record (the engine keeps one per visit): the same check gets the same words
        every time it is asked, and once the tech repairs the real fault the site shows it fixed."""
        memo = memo if memo is not None else {}
        action = " ".join(str(action or "").split())[:400]
        if repaired_by(scenario, action):
            memo["repaired"] = True
            return {"see": str(scenario.truth.get("after_fix") or AFTER_FIX), "photo": None, "source": "repaired"}
        reveal = best_reveal(scenario, action)
        if memo.get("repaired"):
            see = str(scenario.truth.get("after_fix") or NORMAL_NOW) if reveal else scenario.default_see
            return {"see": see, "photo": None, "source": "repaired"}
        key = reveal.see if reveal else "default"
        if key in memo.setdefault("seen", {}):
            return {**memo["seen"][key], "source": "memo"}
        fact = observable(reveal.see) if reveal else ""
        fact = fact or scenario.default_see  # all conclusion and no observation: the check shows nothing new
        photo = reveal.photo if reveal else None
        out = await self._word(scenario, action, fact, photo)
        memo["seen"][key] = {"see": out["see"], "photo": out["photo"]}
        return out

    async def _word(self, scenario: Scenario, action: str, fact: str, photo: str | None) -> dict:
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
        invented = set(_NUMBER.findall(worded)) - set(_NUMBER.findall(fact))
        if not worded or invented or any(p.search(worded) for p in leak_patterns(scenario)):
            return {"see": fact, "photo": photo, "source": "script"}  # a leak or a number the facts don't have
        return {"see": worded, "photo": photo, "source": "qwen"}
