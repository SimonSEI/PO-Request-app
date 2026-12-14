"""SIM_AUTORUN=1: Qwen on the Mac mini plays a field tech, case after case, for overnight volume.

The tech only knows what a real tech would: who they are, what they see on arrival, the assistant's replies and
what their own checks show. Never the hidden fault. Each turn it either says something to the assistant (SAY:),
does a physical check (DO:), or finishes with what it thinks the problem was (DONE:).
"""
from __future__ import annotations

import asyncio
import logging
import random
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from pump_assistant.local_ai import LocalAI

log = logging.getLogger(__name__)

TECH_PROMPT = (
    "You are role-playing a field tech for an irrigation pump company, standing at a pump station, talking to a "
    "voice assistant on your phone. You do not know what is wrong; find out by talking to the assistant and doing "
    "the checks it suggests. Each reply is exactly ONE line, one of:\n"
    "SAY: <what you say to the assistant, short and plain, like a real tech on site>\n"
    "DO: <one physical check you do right now, e.g. 'look at the drive keypad', 'read the discharge gauge'>\n"
    "DONE: <what you now think the problem is, in a few words>\n"
    "Rules: when the assistant asks you to check something, DO it, then SAY what you found. Report only what your "
    "checks actually showed; never make up a reading. Point the camera rather than talking about photos. "
    "If the assistant repeats a check you already did, SAY: I just said that, <what you found>. "
    "Say DONE once the assistant has named a clear cause and you agree, or when you're out of ideas."
)

_LINE = re.compile(r"^\s*(SAY|DO|DONE)\s*:\s*(.+)$", re.I | re.M)


def parse_hours(spec: str) -> tuple[int, int] | None:
    m = re.fullmatch(r"\s*(\d{1,2})\s*-\s*(\d{1,2})\s*", spec or "")
    if not m:
        return None
    start, end = int(m.group(1)) % 24, int(m.group(2)) % 24
    return None if start == end else (start, end)


def parse_move(text: str) -> tuple[str, str]:
    m = _LINE.search(text or "")
    if not m:
        line = " ".join((text or "").split())[:300]
        return ("SAY", line) if line else ("DONE", "not sure")
    return m.group(1).upper(), " ".join(m.group(2).split())[:400]


class AutoRunner:
    def __init__(self, engine, tech: LocalAI, *, pause_s: float = 20.0, rest_s: float = 60.0, hours: str = "",
                 tz: str = "America/New_York"):
        self.engine = engine
        self.hours = parse_hours(hours)
        self.tz = ZoneInfo(tz)
        self.tech = tech
        self.pause_s = pause_s
        self.rest_s = rest_s
        self.running = False
        self.played = 0
        self.task: asyncio.Task | None = None

    def start(self) -> None:
        if not self.tech.configured:
            log.warning("SIM_AUTORUN is on but Qwen (LOCAL_AI_URL/KEY) is not set up; the auto-runner is idle")
            return
        self.running = True
        self.task = asyncio.ensure_future(self._loop())

    async def stop(self) -> None:
        self.running = False
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except (asyncio.CancelledError, Exception):
                pass

    def next_case(self) -> str:
        """The least-played scenario (ties at random), so every case gets covered before any repeats."""
        plays = self.engine.store.plays()
        counts = {sid: plays.get(sid, {}).get("played", 0) for sid in self.engine.scenarios}
        low = min(counts.values())
        return random.choice([sid for sid, n in counts.items() if n == low])

    def allowed_now(self, now: datetime | None = None) -> bool:
        """The Mac mini has one Qwen: real techs come first. With SIM_AUTORUN_HOURS=18-7 the auto-runner plays only
        18:00 to 07:00 on weekdays (and all weekend); empty means any time."""
        if not self.hours:
            return True
        now = now or datetime.now(self.tz)
        if now.weekday() >= 5:
            return True
        start, end = self.hours
        return start <= now.hour < end if start < end else (now.hour >= start or now.hour < end)

    async def _loop(self) -> None:
        while self.running:
            if not self.allowed_now():
                await asyncio.sleep(300)
                continue
            try:
                await self.play(self.next_case())
                self.played += 1
                await asyncio.sleep(self.pause_s)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # Qwen down, Mac asleep: rest and try again, never stop for good
                log.warning("Sim auto-run: case failed (%s); resting %ds", type(exc).__name__, self.rest_s)
                await asyncio.sleep(self.rest_s)

    async def play(self, case_id: str) -> dict:
        started = await self.engine.start(case_id, source="autorun")
        session_id = started["session_id"]
        max_moves = started["max_turns"] * 2 + 2
        lines = [f"You are {started['persona'].get('name', 'the tech')} "
                 f"({started['persona'].get('experience', 'experienced')}). Site: {started['site'].get('type', '')}, "
                 f"drive {started['site'].get('drive', 'unknown')}.",
                 f"On arrival: {started['arrival']}"]
        if started.get("tech_notes"):
            lines.append(f"How you behave: {started['tech_notes']}")
        transcript: list[str] = []
        move, words = "SAY", started["opening"]
        verdict = "not sure"
        try:
            for _ in range(max_moves):
                if move == "DONE":
                    verdict = words
                    break
                if move == "DO":
                    seen = await self.engine.act(session_id, words)
                    transcript.append(f"You checked: {words}\nYou saw: {seen['see']}")
                else:
                    answer = await self.engine.ask(session_id, words)
                    heard = answer["reply"] or f"(nothing spoken; the screen says: {answer['screen']})"
                    transcript.append(f"You said: {words}\nAssistant: {heard}")
                prompt = "\n".join(lines) + "\n\nSo far:\n" + "\n".join(transcript[-10:]) + "\n\nYour next line:"
                async with self.engine.lock:  # the tech's Qwen shares the Mac with the assistant's
                    reply = await self.tech.chat(TECH_PROMPT, prompt, temperature=0.4, max_tokens=80)
                move, words = parse_move(reply)
            else:
                verdict = "ran out of turns"
        except Exception:
            await self.engine.end(session_id, {"text": "auto-run stopped: error", "auto": True})
            raise
        return await self.engine.end(session_id, {"text": verdict, "auto": True})
