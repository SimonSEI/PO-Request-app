"""Runs simulated visits against the real Pump Assistant logic.

A tech's question goes to the app's own POST /api/reviews in-process (the same code path as the phone, with a sim
device token), so Qwen, the hand-off rules, the weak-spot flags and the voice all run for real; only the Office
behind it is the fake one. Checks go to the world responder. Infrastructure faults are switched on only while that
scenario's question is being answered (one question at a time, so they never leak into another case).
"""
from __future__ import annotations

import asyncio
import logging
import re
import secrets
import statistics
import time
from dataclasses import dataclass, field

import httpx

from pump_assistant.sim.net import Faults
from pump_assistant.sim.office import FakeOffice
from pump_assistant.sim.scenario import Scenario
from pump_assistant.sim.scoring import Turn, score
from pump_assistant.sim.store import SimStore
from pump_assistant.sim.world import World
from pump_assistant.speech import SpeechError, audio_ms

log = logging.getLogger(__name__)

IDLE_SECONDS = 2 * 3600


class SimError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@dataclass
class Live:
    id: str
    scenario: Scenario
    job_id: int
    token: str
    device: str
    source: str
    turns: list[Turn] = field(default_factory=list)
    recent_photos: list[int] = field(default_factory=list)
    world_memo: dict = field(default_factory=dict)  # what this visit's site has already shown (and if it's fixed)
    last_active: float = field(default_factory=time.time)


class SimEngine:
    def __init__(self, app, *, office: FakeOffice, faults: Faults, store: SimStore, scenarios: dict[str, Scenario],
                 world: World, tts: bool = True, blocked: list | None = None):
        self.app = app
        self.office = office
        self.faults = faults
        self.store = store
        self.scenarios = scenarios
        self.world = world
        self.tts = tts
        self.blocked = blocked if blocked is not None else []
        self.live: dict[str, Live] = {}
        self.lock = asyncio.Lock()
        self._job_ids = int(time.time()) % 100000 * 10 + 200000
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://sim.internal",
                                        timeout=httpx.Timeout(180.0))
        # A restart (a deploy) loses the fake Office's jobs, but a visit still in progress is revived on its next
        # call (see _revive); only ones idle past IDLE_SECONDS are given up.
        store.abandon_open(time.time() - IDLE_SECONDS)

    async def aclose(self) -> None:
        await self.client.aclose()

    # ── cases ──
    def cases(self, status: str = "open", source: str | None = None) -> list[dict]:
        plays = self.store.plays()
        out = []
        for scenario in self.scenarios.values():
            if source and scenario.source != source:
                continue
            stats = plays.get(scenario.id, {"played": 0, "solved": 0})
            state = "solved" if stats["solved"] else ("unsolved" if stats["played"] else "open")
            if status == "open" and state == "solved":
                continue
            if status in ("solved", "unsolved") and state != status:
                continue
            out.append({"case_id": scenario.id, "title": scenario.title, "category": scenario.category,
                        "source": scenario.source, "state": state, "played": stats["played"],
                        "solved": stats["solved"]})
        return out

    # ── one visit ──
    async def start(self, case_id: str, *, source: str = "agent", tag: str = "") -> dict:
        scenario = self.scenarios.get(str(case_id or ""))
        if not scenario:
            raise SimError("No such case", 404)
        self._expire_idle()
        self._job_ids += 1
        job_id = self._job_ids
        session_id = "s_" + secrets.token_hex(8)
        device = f"Sim {source} {session_id}"
        token = self.app.state.auth.mint(device)
        self.office.open_job(job_id, scenario)
        self._fresh(job_id)
        if any(f.endswith("_voice_down") or f.startswith("xai_voice") for f in scenario.infra):
            self.app.state.speech.forget()  # a clip cached by an earlier visit would hide the voice outage
        live = Live(session_id, scenario, job_id, token, device, source)
        live.recent_photos = list(self.office.jobs[job_id].photos)
        self.live[session_id] = live
        tag = re.sub(r"[^A-Za-z0-9 _.:-]", "", str(tag or ""))[:60]
        self.store.add_session(session_id, scenario.id, scenario.category, source, job_id, tag)
        headers = self._auth(live)
        if scenario.client_events:  # what the phone reported (AirPods, mic, voice), as the phone sends it
            events = [{"e": e, "t": f"{i + 1}.0", "d": "sim"} for i, e in enumerate(scenario.client_events)]
            await self.client.post("/api/client-log", json={"case_id": job_id, "events": events}, headers=headers)
        await self.client.get("/api/property", params={"case_id": job_id}, headers=headers)  # picking the job
        photos = [{"photo_id": pid, "caption": p["caption"]} for pid, p in self.office.jobs[job_id].photos.items()]
        return {"session_id": session_id, **scenario.public(), "photos": photos,
                "how_to": "Talk to the assistant with POST /sim/ask {session_id, text}. Do physical checks with "
                          "POST /sim/act {session_id, action}; a check that puts something in front of the camera "
                          "returns a photo_id, and the latest ones go with your next question automatically (as "
                          "the phone does). Finish with POST /sim/end {session_id, tech_verdict}."}

    async def ask(self, session_id: str, text: str, photo_ids: list | None = None) -> dict:
        live = await self._find(session_id)
        text = " ".join(str(text or "").split())[:1000]
        if not text:
            raise SimError("Say something")
        job = self.office.jobs[live.job_id]
        if photo_ids is None:
            ids = live.recent_photos[-3:]
        else:
            try:
                ids = [int(i) for i in photo_ids][:6]
            except (TypeError, ValueError):
                raise SimError("photo_ids are numbers") from None
            if any(i not in job.photos for i in ids):
                raise SimError("photo_ids must be photos from this session")
        asked_before = any(t.kind == "ask" for t in live.turns)
        flags_before = len(job.flags)
        turn = Turn(kind="ask", text=text)
        async with self.lock:
            self.faults.active = set(live.scenario.infra)
            try:
                self._fresh(live.job_id)
                started = time.monotonic()
                response = await self.client.post("/api/reviews", headers=self._auth(live), json={
                    "case_id": live.job_id, "request_type": "followup" if asked_before else "ask",
                    "question": text, "photo_ids": ids})
                turn.latency_ms = int((time.monotonic() - started) * 1000)
                try:
                    data = response.json()
                except ValueError:
                    data = {}
                if response.status_code >= 400:
                    turn.outcome = "error"
                elif data.get("answered"):
                    turn.reply = str((data.get("message") or {}).get("text") or "")
                    turn.outcome = "handoff" if data.get("handoff") else "answered"
                elif data.get("webhook") == "error":
                    turn.outcome = "not_notified"
                else:
                    turn.outcome = "sent_to_pump_manager"
                if turn.reply:
                    turn.tts, turn.tts_ms = await self._voice(turn.reply)
                # The answer comes back before it is saved, and a failed save raises a flag of its own.
                for name in ("save_tasks", "flag_tasks"):
                    tasks = list(getattr(self.app.state, name, ()) or ())
                    if tasks:
                        await asyncio.wait(tasks, timeout=15)
            finally:
                self.faults.active = set()
        turn.flags = [f.get("kind") for f in job.flags[flags_before:]]
        self._add(live, turn)
        return {"reply": turn.reply, "outcome": turn.outcome, "latency_ms": turn.latency_ms,
                "fixes": list(data.get("fixes") or []),  # which reply rules changed or dropped something
                "tts": {"provider": turn.tts, "ms": turn.tts_ms}, "screen": _screen(turn.outcome, data),
                "turn": len([t for t in live.turns if t.kind == "ask"])}

    async def act(self, session_id: str, action: str) -> dict:
        live = await self._find(session_id)
        action = " ".join(str(action or "").split())[:400]
        if not action:
            raise SimError("Say what you check")
        async with self.lock:  # the world's Qwen shares the Mac with the assistant's
            seen = await self.world.observe(live.scenario, action, live.world_memo)
        photo_id = None
        if seen["photo"]:
            photo_id = self.office.add_photo(live.job_id, seen["photo"], caption=action[:120])
            live.recent_photos.append(photo_id)
        turn = Turn(kind="act", text=action, reply=seen["see"], outcome=seen["source"])
        self._add(live, turn)
        out = {"see": seen["see"]}
        if photo_id:
            out["photo_id"] = photo_id
            out["camera"] = "The camera is on it; this still goes with your next question."
        return out

    async def end(self, session_id: str, verdict: dict | None = None, *, status: str = "ended") -> dict:
        live = self._get(session_id)
        verdict = verdict if isinstance(verdict, dict) else ({"text": str(verdict)} if verdict else {})
        result = self._score(live, verdict)
        self.store.end_session(session_id, status, verdict, result)
        self.live.pop(session_id, None)
        self.office.close_job(live.job_id)
        self.app.state.auth.revoke(live.device)
        return {"session_id": session_id, "case_id": live.scenario.id, "score": result}

    def transcript(self, session_id: str) -> dict | None:
        return self.store.session(session_id)

    # ── report ──
    def report(self, *, since: float = 0.0, source: str | None = None, tag: str | None = None) -> dict:
        self._expire_idle()
        if source and source not in ("agent", "autorun"):
            raise SimError("source is agent or autorun")
        sessions = [s for s in self.store.ended(since)
                    if (not source or s["source"] == source) and (not tag or s.get("tag") == tag)]
        by_cat: dict[str, dict] = {}
        latencies: list[int] = []
        tts: dict[str, int] = {}
        breaks: dict[str, int] = {}
        missed: dict[str, int] = {}
        unsolved = []
        warnings: dict[str, int] = {}
        agree = {"both_solved": 0, "both_unsolved": 0, "sim_only": 0, "tech_only": 0, "no_verdict": 0}
        disagreements = []
        for item in sessions:
            sc = item["score"] or {}
            for name, count in (sc.get("warnings") or {}).items():
                warnings[name] = warnings.get(name, 0) + count
            verdict = item.get("verdict") or sc.get("tech_verdict") or {}
            if "solved" in verdict or "fixed" in verdict:
                tech = bool(verdict.get("solved") or verdict.get("fixed"))
                sim = bool(sc.get("solved"))
                key = ("both_solved" if tech else "sim_only") if sim else ("tech_only" if tech else "both_unsolved")
                agree[key] += 1
                if tech != sim:
                    disagreements.append({"case_id": item["scenario_id"], "session_id": item["id"],
                                          "tech_solved": tech, "sim_solved": sim, "why": _why(sc),
                                          "tech_said": str(verdict.get("text") or verdict.get("why") or "")[:200]})
            else:
                agree["no_verdict"] += 1
            cat = by_cat.setdefault(item["category"], {"played": 0, "solved": 0, "diagnosed": 0, "turns": [],
                                                        "handoffs": 0, "rule_breaks": {}, "flags_missed": {}})
            cat["played"] += 1
            cat["solved"] += 1 if sc.get("solved") else 0
            cat["diagnosed"] += 1 if sc.get("diagnosed") else 0
            cat["handoffs"] += sc.get("handoffs") or 0
            if sc.get("turns_to_diagnosis"):
                cat["turns"].append(sc["turns_to_diagnosis"])
            for name, count in (sc.get("rule_breaks") or {}).items():
                cat["rule_breaks"][name] = cat["rule_breaks"].get(name, 0) + count
                breaks[name] = breaks.get(name, 0) + count
            for name in sc.get("flags_missed") or []:
                cat["flags_missed"][name] = cat["flags_missed"].get(name, 0) + 1
                missed[name] = missed.get(name, 0) + 1
            latencies.extend(sc.get("latency_ms") or [])
            for provider in sc.get("tts") or []:
                tts[provider] = tts.get(provider, 0) + 1
            if not sc.get("solved"):
                unsolved.append({"session_id": item["id"], "case_id": item["scenario_id"],
                                 "category": item["category"], "source": item["source"], "why": _why(sc)})
        for cat in by_cat.values():
            turns = cat.pop("turns")
            cat["solved_rate"] = round(cat["solved"] / cat["played"], 2) if cat["played"] else 0
            cat["avg_turns_to_diagnosis"] = round(statistics.mean(turns), 1) if turns else None
        played = len(sessions)
        solved = sum(1 for s in sessions if (s["score"] or {}).get("solved"))
        confident = [s for s in sessions if not (s["score"] or {}).get("low_confidence")]
        replies = [t for s in sessions for t in (self.store.session(s["id"]) or {}).get("turns", []) if t["kind"] == "ask"]
        plays = self.store.plays()
        return {
            "sessions": played,
            "solved": solved,
            "unsolved_count": played - solved,
            "solved_rate": round(solved / played, 2) if played else 0,
            # Partial credit: 1 solved, 0.5 right cause but late / walked back / with a rule break.
            "credit_rate": round(sum((s["score"] or {}).get("credit", 0) for s in sessions) / played, 2) if played else 0,
            "solved_rate_confident_cases": (round(sum(1 for s in confident if s["score"].get("solved")) / len(confident), 2)
                                            if confident else 0),
            "low_confidence_plays": played - len(confident),
            "replies": len(replies),
            "silent_replies": sum(1 for t in replies if not t["reply"] or (t["tts_ms"] == 0 and t["tts"] in
                                                                           ("xai", "mac", "microsoft", "unknown"))),
            "replies_over_400_chars": sum(1 for t in replies if len(t["reply"] or "") > 400),
            "no_lockout_per_100": round(100 * breaks.get("no_lockout", 0) / played, 1) if played else 0,
            "by_source": {src: sum(1 for s in sessions if s["source"] == src) for src in ("agent", "autorun")},
            "latency_ms": _percentiles(latencies),
            "tts_providers": tts,
            "rule_breaks": breaks,
            # Round 2 labels (counted, not hard breaks): fresh SCADA called stale, Argos name re-asks, canned
            # lines repeated in a visit, camera / show-me asks.
            "labels": warnings,
            # The tech's verdict against the sim's own score, side by side, with the sim's reasons where they differ.
            "verdict_vs_score": {**agree,
                                 "tech_solved_rate": (round((agree["both_solved"] + agree["tech_only"]) / judged, 2)
                                                      if (judged := played - agree["no_verdict"]) else None),
                                 "sim_solved_rate_same_plays": (round((agree["both_solved"] + agree["sim_only"]) / judged,
                                                                      2) if judged else None),
                                 "agreement": (round((agree["both_solved"] + agree["both_unsolved"]) / judged, 2)
                                               if judged else None),
                                 "disagreements": disagreements[-60:]},
            "flags_missed": missed,
            "never_silent_rate": round(sum(1 for s in sessions if (s["score"] or {}).get("never_silent", True))
                                       / played, 2) if played else 1,
            "by_category": dict(sorted(by_cat.items())),
            "unsolved": unsolved[-100:],
            "scenarios": {"total": len(self.scenarios), "played": len(plays),
                          "never_played": len(set(self.scenarios) - set(plays))},
            "open_sessions": len(self.live),
            "isolation": {"blocked_outbound": [vars(b) for b in self.blocked][-20:],
                          "blocked_count": len(self.blocked),
                          "unexpected_office_calls": self.office.unexpected[-20:]},
        }

    # ── helpers ──
    def _fresh(self, job_id: int) -> None:
        """This visit's world is the one being asked about: many visits share a site name, and the assistant keeps
        the job card and SCADA list for a little while."""
        self.office.touch(job_id)
        self.app.state.pumps.forget_live()

    def _auth(self, live: Live) -> dict:
        return {"Authorization": "Bearer " + live.token}

    def _get(self, session_id: str) -> Live:
        live = self.live.get(str(session_id or "")) or self._revive(str(session_id or ""))
        if not live:
            raise SimError("No open session with that id (ended or expired)", 404)
        live.last_active = time.time()
        return live

    async def _find(self, session_id: str) -> Live:
        """_get, but a session the store shows open is looked for again before a 404 (12/18: /sim/ask answered 404
        while the store showed the visit open, and the same call worked on retry; most likely a deploy's old and
        new containers overlapping, so the row or the in-memory visit wasn't visible yet)."""
        try:
            return self._get(session_id)
        except SimError:
            for wait in (0.2, 0.5, 1.0):
                await asyncio.sleep(wait)
                live = self.live.get(str(session_id or "")) or self._revive(str(session_id or ""))
                if live:
                    live.last_active = time.time()
                    return live
            stored = self.store.session(str(session_id or ""))
            if stored and stored["status"] == "open":
                raise SimError("That visit is open but idle too long to pick up again; start a new one", 410) \
                    from None
            raise

    def _revive(self, session_id: str) -> Live | None:
        """A visit that was open when the sim restarted: same session and turns, a fresh fake job and device.
        (The assistant's own thread for the old job is gone, so it may ask for something again.)"""
        stored = self.store.session(session_id) if session_id else None
        if not stored or stored["status"] != "open":
            return None
        scenario = self.scenarios.get(stored["scenario_id"])
        last = max([t["at"] for t in stored["turns"]] + [stored["started_at"]])
        if not scenario or time.time() - last > IDLE_SECONDS:
            return None
        self._job_ids += 1
        job_id = self._job_ids
        self.app.state.auth.revoke(f"Sim {stored['source']} {session_id}")  # the pre-restart token, if it's still there
        device = f"Sim {stored['source']} {session_id} revived {job_id}"
        token = self.app.state.auth.mint(device)
        self.office.open_job(job_id, scenario)
        live = Live(session_id, scenario, job_id, token, device, stored["source"])
        live.turns = [Turn(kind=t["kind"], text=t["text"], reply=t["reply"], outcome=t["outcome"],
                           latency_ms=t["latency_ms"], tts=t["tts"], tts_ms=t["tts_ms"], flags=list(t["flags"]))
                      for t in stored["turns"]]
        live.recent_photos = list(self.office.jobs[job_id].photos)
        self.live[session_id] = live
        self.store.move_job(session_id, job_id)
        log.info("Sim: revived session %s after a restart (%d turns)", session_id, len(live.turns))
        return live

    def _add(self, live: Live, turn: Turn) -> None:
        live.turns.append(turn)
        self.store.add_turn(live.id, len(live.turns), turn)

    def _score(self, live: Live, verdict: dict) -> dict:
        job = self.office.jobs.get(live.job_id)
        fired = [f.get("kind") for f in (job.flags if job else [])]
        return score(live.scenario, live.turns, fired, verdict)

    async def _voice(self, reply: str) -> tuple[str, int]:
        if not self.tts:
            return "skipped", 0
        speech = self.app.state.speech
        try:
            audio = await speech.mp3(reply)
        except SpeechError:
            return "phone", -1  # the phone reads it in its own voice (no clip to measure)
        ms = audio_ms(audio)
        if ms is None:  # a format we can't read: all we know is whether there was any audio
            ms = -1 if audio else 0
        return speech.source_of(reply) or "unknown", ms

    def _expire_idle(self) -> None:
        now = time.time()
        for session_id, live in list(self.live.items()):
            if now - live.last_active > IDLE_SECONDS:
                result = self._score(live, {"auto": "idle"})
                self.store.end_session(session_id, "ended", {"auto": "idle"}, result)
                self.live.pop(session_id, None)
                self.office.close_job(live.job_id)


def _why(sc: dict) -> list[str]:
    """The sim's reasons a visit isn't solved (or what it saw, when it is)."""
    why = []
    if sc.get("asks", 0) == 0:
        why.append("no questions asked")
    if sc.get("diagnosed") is False:
        why.append("never named the cause" + (" (said the evidence was thin)" if sc.get("said_thin") else ""))
    elif sc.get("within_max_turns") is False:
        why.append("named the cause too late")
    if sc.get("walked_back"):
        why.append("walked the cause back")
    if sc.get("ends_on_cause") is False:
        why.append("drifted off the cause by the end")
    if not sc.get("must_mention_ok", True):
        why.append("missed a must-mention")
    why += [f"rule break: {k}" for k in (sc.get("rule_breaks") or {})]
    if sc.get("solved") and not why:
        why.append("named the cause with no rule breaks")
    return why


def _screen(outcome: str, data: dict) -> str:
    """What the phone's screen says (not spoken)."""
    return {
        "handoff": "Pump Manager is working on it. Keep going; its answer will be read out.",
        "not_notified": "Pump Manager wasn't notified. Your question is saved on the job, but no answer is coming yet.",
        "sent_to_pump_manager": "Sent to Pump Manager.",
        "error": str((data or {}).get("error") or "Could not reach Pump Manager."),
    }.get(outcome, "")


def _percentiles(values: list[int]) -> dict:
    if not values:
        return {"n": 0}
    ordered = sorted(values)
    pick = lambda q: ordered[min(len(ordered) - 1, int(q * len(ordered)))]  # noqa: E731
    return {"n": len(ordered), "p50": pick(0.5), "p90": pick(0.9), "max": ordered[-1]}
