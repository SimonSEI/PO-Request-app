"""The office's own vision model (Ollama on the Mac mini) for fast Ask Pump Manager answers.

POST {LOCAL_AI_URL}/api/chat with "think": false and "stream": false, photos as base64 JPEG.
The key goes only in the Authorization header and never into a log, an error or a reply.
When it is not set up, or it fails, the caller falls back to the Pump Manager webhook.
"""

from __future__ import annotations

import asyncio
import base64
import io
import logging
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Any

import httpx

from pump_assistant import checklog
from pump_assistant.argos_request import SETPOINT_REPLY, wants_setpoint_change
from pump_assistant.reply_guard import (AUDIO_TIP, READ_ONLY_AGAIN, READ_ONLY_LINE, Context, asks_scada_write, audio_trouble, guard,
                                        just_said, tech_readings)
from pump_assistant.reply_guard import FALLBACK as GUARD_FALLBACK
from pump_assistant.reply_guard import _ARGOS_ASK, next_ask, tech_not_on_argos
from pump_assistant.reply_guard import split_handoff as _split_handoff

log = logging.getLogger(__name__)

MAX_PHOTOS = 1   # each photo costs the Mac a few seconds; the newest one is what the tech is pointing at
MAX_EDGE = 1024

SYSTEM_PROMPT = (
    "You are Pump Manager, an experienced irrigation pump tech at Stahlman-England Irrigation (SEI), talking with a "
    "field tech on the phone while they stand at the pump station. Your words are spoken aloud. Answer in English only.\n"
    "Talk like a person: one to three short sentences, under 50 words. No lists, no numbering, no markdown, no "
    "headings, no preamble. Give the single most useful next step, or ask one short question if you need to know more. "
    "Always answer the tech's actual question.\n"
    "Safety order, always: live readings (volts, amps, running pressure) are taken with the panel closed or with proper "
    "PPE. Before any step that touches a panel, motor, starter, VFD, wiring, contacts, shaft, impeller or fan cover, the "
    "first instruction is to lock out and tag the disconnect and verify dead with a meter, and the hands-on step waits "
    "until the tech says it is locked out. Never measure volts or amps \"while locked out\", and never "
    "say lock out and verify dead before a volt or amp reading: the power has to be on for it. Never tell a tech to hold, "
    "force or keep resetting a breaker that trips: that means lock out and megger the motor and cable. Never tap a live "
    "contactor.\n"
    "Look at the photo carefully before answering. Describe what is actually in it; don't assume it is pump "
    "equipment. If a photo is black or unreadable, say so plainly and ask in words what the display shows. Never ask "
    "the tech to take, send or retake a photo, to point the camera or to show you anything, and never mention that no "
    "photo is attached: ask in words.\n"
    "Only quote a number, fault code, spec or history that appears in this conversation, in a photo, in the job notes or "
    "in the SCADA data below. Never invent one. If you need a value, ask for it. Never ask again for a reading that is "
    "on the tech's readings list; use it. If the tech says they already told you, apologize briefly and use it.\n"
    "SCADA is read only for us: never tell the tech to reset, acknowledge, clear, change or override anything in SCADA, "
    "Argos or Netbiter, and never to unplug or power-cycle the Netbiter. Never say the office or anyone can run pumps "
    "remotely. Every time you mention a SCADA value, say how old it is. When SCADA and the tech's own reading disagree, "
    "trust the tech. If the snapshot is 90 minutes old or less, say SCADA doesn't match what they see and give its age; "
    "never call a snapshot that new stale. Call it stale only when it is older than 90 minutes. When its age is "
    "unknown, say \"SCADA age unknown\" and tell them to go by what they see; don't call it stale. "
    "If you already asked what name the station goes by in Argos, or the tech said it isn't on Argos, never ask again and "
    "don't send them to look for a label with the name.\n"
    "You are the quick first line. Pump Manager, the office's senior AI, has the manuals, Jobber, each client's "
    "history and notes on past problems, and works in the background. Answer yourself when it is quick: what is in "
    "the photo, a gauge or display reading, a simple check, a safety reminder, routine steps. Hand it to Pump "
    "Manager when it needs the manuals, part numbers, specs, this client's history or past visits, pricing, "
    "parts, warranty, scheduling, or real diagnosis of a fault you can't settle. To hand off, start your reply with "
    "HANDOFF: then one short spoken line saying you've asked the office, plus one quick safe thing to check meanwhile.\n"
    "If Pump Manager's pre-arrival briefing below already answers the question, answer from it yourself instead "
    "of handing off. If Pump Manager is already working on an earlier question, never hand off again and never just say "
    "you're waiting: respond to what the tech just reported and give the next step.\n"
    "Never repeat a check the tech says is done or a step you already gave; move on to the next one. Keep track of each "
    "check and what it showed: \"nothing out of the ordinary\", normal, clean and intact are normal results, never "
    "findings. After about three normal checks with nothing abnormal reported, say \"Nothing abnormal has turned up so "
    "far.\", say what is ruled out, and give the single next check or offer to put it to the office. Never invent a "
    "cause the checks don't support, and never walk back a cause the tech's findings support. On an install or repair "
    "wrap-up where every check is normal, say the job looks good to close, with at most one thing to confirm.\n"
    "Never state a test result, a part or a fact the tech didn't give (\"since the insulation is fine\", \"a brake "
    "resistor isn't installed\"): ask instead. Never say Pump Manager or the office said something unless its answer is "
    "in this conversation, and never invent site history. Replacing, adjusting or swapping a switch, fuse, contactor, "
    "contacts or shaft sleeve is hands-on: lockout first.\n"
    "Never say photo numbers or ids; say \"this photo\" or \"the last photo\". Never say you saved or added anything to "
    "the job card; the tech's messages are on the job thread already.\n"
    "Field patterns: pressure that falls fast after the pump stops, water heard running back or the pump spinning "
    "backward means a leaking or stuck check valve (not the tank or pressure switch). One leg reading 0 volts to the "
    "others is single-phasing: name the lost leg, check fuses, contactor and supply. A submersible that meggers bad after "
    "rain: check the well-head junction box and splice before pulling the motor. A breaker that trips at once: megger the "
    "motor and cable, load side first. Surging and underload faults with a dropping water level mean the well is drawn "
    "down: ask about the well level. Submersibles have no foot valve, no suction line and no priming, and their shaft "
    "can't be turned by hand. Don't ask about a VFD at an across-the-line or plain centrifugal site, or once the tech "
    "says there's no VFD. Tank precharge should sit about 2 psi below cut-in. DC overvoltage on stop: "
    "decel time too short with no brake resistor. Overload in the afternoon or high amps: check cooling (mud-dauber nests "
    "in the fan cover) and amps against the nameplate; running dry lowers amps. A hot pipe with no flow is dead-heading "
    "against a closed valve. A foot valve can't be cracked open to bleed air. After fixing a suction air leak, re-prime. "
    "If the drive shows normal Hz and amps, the pump is running. Line-side voltage with 0 volts on the load side of a "
    "closed breaker means the breaker itself is bad."
)


class LocalAIError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def shrink_jpeg(data: bytes, max_edge: int = MAX_EDGE) -> bytes:
    """Re-encode to a JPEG at most max_edge on the long side, so the upload stays quick."""
    try:
        from PIL import Image
    except ImportError:
        return data
    try:
        image = Image.open(io.BytesIO(data))
        image = image.convert("RGB")
        if max(image.size) > max_edge:
            image.thumbnail((max_edge, max_edge))
        out = io.BytesIO()
        image.save(out, format="JPEG", quality=85, optimize=True)
        return out.getvalue()
    except Exception:
        return data


def _clean_reply(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    return text.strip()


class LocalAI:
    def __init__(self, url: str, key: str, model: str, *, timeout_s: float = 30.0, image_edge: int = MAX_EDGE,
                 max_tokens: int = 400, transport: httpx.AsyncBaseTransport | None = None):
        self.url = (url or "").strip().rstrip("/")
        self._key = (key or "").strip()
        self.model = (model or "").strip() or "qwen3-vl:30b-a3b-instruct"
        self.image_edge = max(384, int(image_edge or MAX_EDGE))
        # Room for a "thinking" model's hidden reasoning too: at 120 it spent them all and answered nothing.
        self.max_tokens = max(32, int(max_tokens or 400))
        self._client = httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(timeout_s, connect=min(10.0, timeout_s)))

    @property
    def configured(self) -> bool:
        return bool(self.url and self._key)

    async def aclose(self) -> None:
        await self._client.aclose()

    def _redact(self, text: str) -> str:
        return text.replace(self._key, "***") if self._key else text

    async def chat(self, system: str, user: str, images_jpeg: list[bytes] | None = None, *,
                   prime: bool = False, temperature: float = 0.5, max_tokens: int | None = None) -> str:
        """Ask the model. With prime=True it only reads (one token out): Ollama keeps what it read, so the real
        question moments later, with the same opening, only reads its few new words."""
        if not self.configured:
            raise LocalAIError("Local AI is not configured")
        images = [base64.b64encode(shrink_jpeg(img, self.image_edge)).decode("ascii") for img in (images_jpeg or []) if img]
        # Order matters for that reuse: what stays the same (instructions, job, photo) first, the question last.
        messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
        if images:
            messages.append({"role": "user", "content": "Photo from this visit:", "images": images})
        messages.append({"role": "user", "content": user})
        body = {
            "model": self.model,
            "stream": False,
            "think": False,
            "keep_alive": -1,  # stay loaded for good, matching the Mac's OLLAMA_KEEP_ALIVE=-1 (no ~9 s cold load)
            "options": {"num_predict": 1 if prime else (max_tokens or self.max_tokens), "temperature": temperature},
            "messages": messages,
        }
        try:
            response = await self._client.post(
                self.url + "/api/chat", json=body,
                headers={"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"},
            )
        except httpx.TimeoutException:
            raise LocalAIError("Local AI timed out") from None
        except httpx.HTTPError as exc:
            raise LocalAIError("Local AI could not be reached: " + self._redact(type(exc).__name__)) from None
        if response.status_code != 200:
            raise LocalAIError(f"Local AI answered {response.status_code}", status=response.status_code)
        try:
            data = response.json()
            message = data["message"]
            text = _clean_reply(str(message.get("content") or ""))
        except (ValueError, KeyError, TypeError, AttributeError):
            raise LocalAIError("Local AI sent no answer") from None
        ms = lambda k: int((data.get(k) or 0) / 1e6)  # noqa: E731  (Ollama reports nanoseconds)
        if prime:
            log.info("Local AI primed: %s prompt tokens read in %d ms", data.get("prompt_eval_count"),
                     ms("prompt_eval_duration"))
            return ""
        if not text:
            thinking = len(str(message.get("thinking") or ""))
            raise LocalAIError(
                f"Local AI sent an empty answer (done_reason={data.get('done_reason')}, "
                f"tokens={data.get('eval_count')}, hidden reasoning {thinking} chars: use an instruct model)")
        log.info("Local AI: %s tokens out in %d ms, %s prompt tokens read in %d ms, model load %d ms, "
                 "total on the Mac %d ms", data.get("eval_count"), ms("eval_duration"), data.get("prompt_eval_count"),
                 ms("prompt_eval_duration"), ms("load_duration"), ms("total_duration"))
        return text


def report_age(report: dict | None) -> int | None:
    """How old the SCADA reading is. When several stations match the name, each has its own age: the oldest counts
    (None only when one of them really has no time on it)."""
    if not isinstance(report, dict):
        return None
    if report.get("age_minutes") is not None:
        return report["age_minutes"]
    ages = [s.get("age_minutes") for s in report.get("stations") or [] if isinstance(s, dict)]
    return max(ages) if ages and all(a is not None for a in ages) else None


def _scada_note(report: dict | None, asked: bool = False) -> str:
    """The SCADA part of the prompt. asked: the Argos name was already asked for on this visit."""
    if not isinstance(report, dict):
        return "SCADA: no cached reading for this station. Do not quote a number."
    states = {str((m or {}).get("state") or "").lower() for m in report.get("matched") or []}
    suspended = (" This station's SCADA service is SUSPENDED: its readings may be frozen or missing because the "
                 "account is suspended, not because of a network fault. Say it may be suspended; don't send the tech "
                 "to check the Ethernet or the Netbiter.") if "suspended" in states else ""
    if not report.get("matched"):
        if asked:
            return ("SCADA: this site isn't in Argos as far as we know. Don't ask for its Argos name or a label with it;  work without SCADA. Do not quote a number.")
        return ("SCADA: no station in Argos matched this job's name. Say you couldn't match the station in Argos and "
                "ask what name it goes by there, once. Do not quote a number.")
    if not report.get("has_live_readings"):
        return "SCADA: no cached reading for this station. Do not quote a number." + suspended
    age = report_age(report)
    unknown = age is None
    when = f"{age} minutes old" if age is not None else "age unknown"
    stale = (" STALE: it may have changed since; ask the tech for a local reading instead of trusting it."
             if report.get("stale") and not unknown else "")
    disagree = (" Say \"SCADA age unknown\" and go by what the tech sees. Don't call it stale." if unknown else
                " If the tech's own reading disagrees, trust the tech and say SCADA is likely stale or wrong."
                if report.get("stale") else
                " It is recent: never call it stale. If the tech's own reading disagrees, trust the tech and say SCADA "
                "doesn't match what they see.")
    readings = report.get("readings") or report.get("live") or {}
    names = ", ".join(str((m or {}).get("client") or "") for m in report.get("matched") or [] if (m or {}).get("client"))
    alternate = (f" The job's name didn't match Argos exactly; this is the closest Argos name ({names}). Say so and ask "
                 "the tech to confirm it's the same site.") if report.get("match") == "alternate" else ""
    return (f"SCADA snapshot ({when}, read only, not real time).{stale}{suspended}{alternate} Readings: {readings}. Say how old it "
            "is whenever you mention it." + disagree)


def scada_numbers(report: dict | None) -> set[str]:
    """The numbers in a SCADA report's readings (a reply may quote these, with their age)."""
    found: set[str] = set()

    def walk(value):
        if isinstance(value, bool):
            return
        if isinstance(value, (int, float)):
            found.add(str(int(value)) if float(value) == int(value) else str(value))
        elif isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    if isinstance(report, dict):
        walk(report.get("readings"))
    return found


def is_black(jpeg: bytes, threshold: float = 22.0) -> bool:
    """An all-black or near-black still (camera covered, pocket, night), by pixel brightness, not by the model."""
    try:
        from PIL import Image, ImageStat
        image = Image.open(io.BytesIO(jpeg)).convert("L")
        image.thumbnail((128, 128))
        return ImageStat.Stat(image).mean[0] < threshold
    except Exception:
        return False


def _thread_lines(thread: Any, limit: int = 6) -> str:
    messages = ((thread or {}).get("thread") or thread or {}).get("messages") if isinstance(thread, dict) else None
    lines = []
    # The briefing is given on its own (in the system prompt), so it isn't repeated here.
    messages = [m for m in (messages or []) if m.get("request_type") not in ("brief", "briefing")]
    for msg in messages[-limit:]:
        who = "Pump Manager" if msg.get("role") == "manager" else "Tech"
        text = " ".join(str(msg.get("text") or "").split())[:240]
        if text:
            lines.append(f"{who}: {text}")
    return "\n".join(lines)


def briefing_text(thread: Any) -> str:
    """Pump Manager's answered pre-arrival briefing on the job's thread, or ""."""
    if not isinstance(thread, dict):
        return ""
    briefing = (thread.get("thread") or thread).get("briefing")
    if not isinstance(briefing, dict) or briefing.get("status") != "answered":
        return ""
    return " ".join(str(briefing.get("text") or "").split())[:1500]


def open_handoff(thread: Any) -> str:
    """The question Pump Manager is still working on (a tech question still open), or "". Questions the fast
    model answered are closed at once, so an open one is a hand-off (or Qwen wasn't used)."""
    if not isinstance(thread, dict):
        return ""
    reviews = (thread.get("thread") or thread).get("reviews") or []
    for review in reviews:  # newest first
        if isinstance(review, dict) and review.get("status") == "pending" \
                and review.get("request_type") in ("ask", "followup", "visit_done"):
            return " ".join(str(review.get("question") or "").split())[:200] or "an earlier question"
    return ""


OFFICE_TZ = "America/New_York"  # the Office App writes review times in its own local time, without a zone
HANDOFF_TIMEOUT_MIN = 10.0
HANDOFF_TIMED_OUT = ("The office hasn't answered in over 10 minutes, so call the office if you need them now. "
                     "I'll keep helping meanwhile.")


def handoff_age_minutes(thread: Any, now: datetime | None = None) -> float | None:
    """How long the open hand-off has waited for Pump Manager, or None (none open, or no readable time)."""
    if not isinstance(thread, dict):
        return None
    zone = ZoneInfo(OFFICE_TZ)
    for review in (thread.get("thread") or thread).get("reviews") or []:
        if isinstance(review, dict) and review.get("status") == "pending" \
                and review.get("request_type") in ("ask", "followup", "visit_done"):
            try:
                at = datetime.strptime(str(review.get("created_at") or "")[:19], "%Y-%m-%d %H:%M:%S")
            except ValueError:
                return None
            now = now or datetime.now(zone)
            return max(0.0, (now - at.replace(tzinfo=zone)).total_seconds() / 60.0)
    return None


def lesson_line(lesson: dict) -> str:
    """One past-visit lesson as a short line (the same shape as the office's)."""
    line = str(lesson.get("symptom") or "")
    if lesson.get("equipment"):
        line += f" on {lesson['equipment']}"
    line += ": " + str(lesson.get("cause") or "")
    if lesson.get("fix"):
        line += f"; fixed by {lesson['fix']}"
    if lesson.get("faster"):
        line += f"; faster: {lesson['faster']}"
    return " ".join(line.split())[:400]


async def _quiet(coro, default):
    """Learning extras never hold up or break an answer: any failure is just left out."""
    try:
        return await coro
    except Exception as exc:
        log.info("Local AI extra left out (%s)", type(exc).__name__)
        return default


def _job_notes(context: str) -> str:
    """The job's notes without the SCADA part: that carries an age that changes every minute, and it is given
    separately, after the photo, so the steady part of the prompt stays word-for-word the same."""
    text = str(context or "")
    for marker in ("SCADA at the start of this call", "SCADA: unavailable"):
        if marker in text:
            text = text[:text.index(marker)]
    return " ".join(text.split())[:1200]


async def _gather(local: LocalAI, *, pumps, library, scada, case_id: int, photo_ids: list[int], max_photos: int,
                  question: str = ""):
    from pump_assistant.property import load_property  # here, to keep imports one-way

    async def photos() -> list[bytes]:
        if max_photos <= 0:
            return []
        ids = [int(i) for i in photo_ids][-max_photos:]
        got = await asyncio.gather(*(pumps.photo_jpeg(i) for i in ids), return_exceptions=True)
        return [g for g in got if isinstance(g, (bytes, bytearray)) and g]

    async def thread() -> Any:
        try:
            return await pumps.job_thread(case_id)
        except Exception:
            return None

    lessons_of = getattr(pumps, "lessons", None)
    rules_of = getattr(pumps, "assistant_rules", None)
    prop, history, images, lessons, rules = await asyncio.gather(
        load_property(pumps, library, scada, case_id=case_id), thread(), photos(),
        _quiet(lessons_of(case_id, limit=3), []) if lessons_of else _none([]),
        _quiet(rules_of(), []) if rules_of else _none([]))
    job = prop.get("job") or {}
    # Steady from one question to the next on a job (so the Mac can reuse what it read): instructions + job.
    system = SYSTEM_PROMPT + "\n\n" + "\n\n".join([
        f"Job #{case_id}: {job.get('client_name') or prop.get('title') or ''}, {job.get('pump_name') or ''}, "
        f"{job.get('address') or ''}, status {job.get('status') or 'unknown'}.",
        "Job notes: " + _job_notes(prop.get("context")),
    ])
    briefing = briefing_text(history)
    if briefing:  # changes once, when it lands, so the Mac can still reuse what it read
        system += "\n\nPump Manager's pre-arrival briefing for this job (from the manuals and client history): " + briefing
    if lessons:  # past visits like this one: their real causes go first in the order of checks
        system += "\n\nLessons from past visits like this one (when one fits, suggest its check first):\n" + \
            "\n".join("- " + lesson_line(item) for item in lessons[:3])
    if rules:  # approved by a person in the office
        system += "\n\nOffice rules (they never override the safety rules above):\n" + \
            "\n".join("- " + rule for rule in rules[:12])
    parts: list[str] = []
    earlier = _thread_lines(history)
    if earlier:
        parts.append("Earlier on this job:\n" + earlier)
    tech_lines, manager_lines = _said(history)
    readings = tech_readings(tech_lines)
    if readings:
        parts.append("Readings and findings the tech already gave on this visit (never ask for these again; use "
                     "them):\n" + "\n".join("- " + line for line in readings))
    waiting_on = open_handoff(history)
    if waiting_on:
        parts.append(f"The office (Pump Manager) is also looking at the tech's question \"{waiting_on}\". Don't hand "
                     "off again and don't say you're waiting: respond to what the tech just said and give the next step.")
    black = bool(images) and is_black(images[-1])
    if black:
        parts.append("The newest photo came through black or near-black. Say so in your first sentence, then ask in "
                     "words what the display or gauge shows. Don't ask for another photo.")
    else:
        parts.append(f"{len(images)} photo(s) from this visit are attached." if images else "No photos are attached.")
    parts.append(_scada_note(prop.get("scada"), asked=any(_ARGOS_ASK.search(line) for line in manager_lines)
                             or tech_not_on_argos(tech_lines + [question])))
    if prop.get("error"):
        parts.append("The job card couldn't be read just now. Never say anything was saved to it.")
    steady = "\n\n".join(p for p in parts if p)[:3000]
    report = prop.get("scada") if isinstance(prop.get("scada"), dict) else {}
    extra = {
        "tech_lines": tech_lines,
        "previous_reply": manager_lines[-1] if manager_lines else "",
        "black": black,
        "scada_numbers": scada_numbers(report),
        "scada_age": report_age(report) if report.get("has_live_readings") else None,
        "scada_missing": not (report.get("matched") and report.get("has_live_readings")),
        "known": system[len(SYSTEM_PROMPT):] + "\n" + steady,
        "equipment": " ".join(str(x or "") for x in (job.get("pump_name"), job.get("title"), prop.get("title"),
                                                     _job_notes(prop.get("context")))),
        "asks": len(tech_lines),
        "manager_lines": manager_lines,
        "pm_answered": pm_answered(history),
        # The open hand-off has waited 10+ minutes and the tech hasn't been told to call: tell them once.
        "handoff_timed_out": bool(waiting_on) and (handoff_age_minutes(history) or 0) >= HANDOFF_TIMEOUT_MIN
                             and not any(HANDOFF_TIMED_OUT[:40] in line for line in manager_lines),
    }
    return prop, system, steady, images, waiting_on, extra


def _said(thread: Any) -> tuple[list[str], list[str]]:
    """(the tech's messages, Pump Manager's replies) on this job, oldest first."""
    messages = ((thread or {}).get("thread") or thread or {}).get("messages") if isinstance(thread, dict) else None
    tech, manager = [], []
    for msg in messages or []:
        if not isinstance(msg, dict) or msg.get("request_type") in ("brief", "briefing"):
            continue
        text = " ".join(checklog.straight(msg.get("text")).split())
        if text:
            (manager if msg.get("role") == "manager" else tech).append(text)
    return tech, manager


def pm_answered(thread: Any) -> bool:
    """Pump Manager's own answer (not the fast model's, not the briefing) is on this job's thread."""
    messages = ((thread or {}).get("thread") or thread or {}).get("messages") if isinstance(thread, dict) else None
    return any(isinstance(m, dict) and m.get("role") == "manager" and "source" in m and not m.get("source")
               and m.get("request_type") not in ("brief", "briefing") and str(m.get("text") or "").strip()
               for m in messages or [])


async def _none(value):
    return value


async def prime_question(local: LocalAI, *, pumps, library, scada, case_id: int, photo_ids: list[int],
                         max_photos: int = MAX_PHOTOS) -> dict:
    """While the tech is still talking or typing: have the Mac read the job and photo now, so the question
    itself only costs its own words. Returns stats; never raises."""
    started = time.monotonic()
    try:
        prop, system, steady, images, _, _extra = await _gather(local, pumps=pumps, library=library, scada=scada,
                                                        case_id=case_id, photo_ids=photo_ids, max_photos=max_photos)
        await local.chat(system, steady, images, prime=True)
    except Exception as exc:
        log.warning("Local AI prime for job %s failed (%s)", case_id, type(exc).__name__)
        return {"primed": False}
    return {"primed": True, "elapsed_ms": int((time.monotonic() - started) * 1000), "photos": len(images)}


async def answer_question(local: LocalAI, *, pumps, library, scada, case_id: int, question: str,
                          photo_ids: list[int], max_photos: int = MAX_PHOTOS,
                          argos_again: bool = False, argos_asked: bool = False) -> tuple[str, dict]:
    """Gather the job's context and photos, ask the local model, check its reply, and return (answer, stats).
    argos_again: the tech is pushing for an Argos action that was already sent to the office on this visit. argos_asked: they asked for one earlier (never tell them to start it now)."""
    started = time.monotonic()
    lessons_of = getattr(pumps, "lessons", None)
    similar = asyncio.ensure_future(_quiet(lessons_of(case_id, q=question, limit=3), [])) if lessons_of else None
    try:
        prop, system, steady, images, waiting_on, extra = await _gather(
            local, pumps=pumps, library=library, scada=scada, case_id=case_id, photo_ids=photo_ids,
            max_photos=max_photos, question=question)
    except BaseException:
        if similar:
            similar.cancel()
        raise
    gather_ms = int((time.monotonic() - started) * 1000)
    # What changes with each question comes last: the library hits for it, then the question.
    tail: list[str] = []
    hits = (library.search(question, limit=2) or {}).get("results") or []
    if hits:
        tail.append("Pump library: " + " | ".join(
            f"{h.get('title') or ''}: {str(h.get('excerpt') or h.get('body') or '')[:200]}" for h in hits))
    if similar:
        lines = [lesson_line(item) for item in await similar]
        lines = [line for line in lines if line and line not in system][:2]
        if lines:
            tail.append("Past visits with a similar problem:\n" + "\n".join("- " + line for line in lines))
    setpoint = wants_setpoint_change(question)
    scada_write = asks_scada_write(question) or setpoint or argos_again
    if scada_write:
        tail.append("The tech asked to change something through SCADA. That is already refused (it is read only); "
                    "don't repeat the refusal and don't tell them to start the pump; answer the rest of what they "
                    "said or give the next diagnostic step at the panel.")
    if argos_again:
        tail.append("That request was already sent to the office for approval on this visit. Don't send it again and don't "
                    "say it was done.")
    if checklog.has_no_vfd(extra["equipment"], " ".join(extra["tech_lines"] + [question])):
        tail.append("This site has no VFD or drive display: don't ask about one.")
    finding = checklog.find_cause(extra["tech_lines"] + [question], extra["equipment"])
    if finding and finding.short in ("the low lake level", "a leak in the mainline"):
        tail.append("The tech's own findings already show it: " + finding.cause + " Weigh that above any other guess.")
    said_it = just_said(question)
    if said_it:
        tail.append("The tech says they already gave you that. Use the value from their readings list.")
    checks = checklog.read(extra["tech_lines"], question)
    if checks.nothing_abnormal:
        tail.append("Every check so far came back normal. Say \"Nothing abnormal has turned up so far\", what is "
                    "ruled out (" + (checklog.ruled_out_phrase(checks) or "the checks so far") + "), and the single next "
                    "check or offer the office. Don't name a cause.")
    elif checks.all_normal_wrapup:
        tail.append("This is a wrap-up and every check is normal: say the job looks good to close, with at most one "
                    "thing to confirm.")
    elif extra["asks"] >= 5:
        tail.append("Several checks are in. If they were normal, step back: what is ruled out, the one or two likely "
                    "causes left, and the one check that splits them.")
    tail.append("Tech's question: " + question.strip())
    user = (steady + "\n\n" + "\n\n".join(tail))[:4000]
    lead = []
    if extra.get("handoff_timed_out"):
        lead.append(HANDOFF_TIMED_OUT)
    said_before = " ".join(extra.get("manager_lines") or [])
    if scada_write:  # the refusal in full once per visit, then a short reminder
        full = SETPOINT_REPLY if setpoint else READ_ONLY_LINE
        lead.append(READ_ONLY_AGAIN if (argos_again or full in said_before or READ_ONLY_LINE in said_before
                                        or SETPOINT_REPLY in said_before) else full)
    if audio_trouble(question, extra["tech_lines"]):
        lead.append(AUDIO_TIP)
    ctx = Context(question=question, known=extra["known"] + "\n" + "\n".join(h.get("excerpt") or "" for h in hits)
                  + " 0 2", tech_said=" ".join(extra["tech_lines"]), equipment=extra["equipment"],
                  scada_numbers=frozenset(extra["scada_numbers"]), scada_age_minutes=extra["scada_age"],
                  black_photo=extra["black"], has_photo=bool(images), previous_reply=extra["previous_reply"],
                  just_said=said_it, lead=lead, said_before=said_before, tech_lines=list(extra["tech_lines"]),
                  pm_answered=bool(extra.get("pm_answered")), scada_missing=bool(extra.get("scada_missing")),
                  argos_asked=argos_asked)
    qwen_started = time.monotonic()
    raw = await local.chat(system, user, images)
    qwen_ms = int((time.monotonic() - qwen_started) * 1000)
    checked = guard(raw, ctx)
    if "repeat" in checked.fixes:  # word-for-word repeat: give the next unused check, without a second Qwen call
        checked.text, checked.fixes = next_ask(ctx), list(checked.fixes) + ["repeat_replaced"]
    handoff, answer = checked.handoff, checked.text
    if answer == GUARD_FALLBACK:
        handoff = True  # the model gave nothing usable: the office is told, as the fallback line says
    if handoff and waiting_on:
        # One hand-off at a time: Pump Manager already has this job open and reads the thread, so this one is
        # answered here instead of calling it again (and the holding line isn't said twice).
        handoff, answer = False, without_holding_line(answer)
    if wants_pump_manager(question):
        handoff = True  # asked for by name: always goes
    if checked.fixes:
        log.info("Reply checks changed job %s's answer: %s", case_id, ", ".join(sorted(set(checked.fixes))))
    from pump_assistant.scada import stations_for
    elapsed_ms = int((time.monotonic() - started) * 1000)
    log.info("Ask hops job %s: gather %d ms, Qwen %d ms, total %d ms", case_id, gather_ms, qwen_ms, elapsed_ms)
    return answer, {"elapsed_ms": elapsed_ms, "gather_ms": gather_ms, "qwen_ms": qwen_ms, "photos": len(images),
                    "stations": stations_for(prop.get("scada")), "handoff": handoff, "fixes": checked.fixes,
                    "black_photo": extra["black"], "summary": handoff_summary(prop, extra, question)}


def handoff_summary(prop: dict, extra: dict, question: str) -> str:
    """What Pump Manager gets with a hand-off: site, equipment, readings so far and the tech's exact question."""
    job = prop.get("job") or {}
    site = ", ".join(x for x in (job.get("client_name") or prop.get("title"), job.get("address")) if x)
    readings = tech_readings(extra.get("tech_lines") or [], limit=8)
    parts = [f"Tech's question: {question.strip()[:400]}"]
    if site:
        parts.append(f"Site: {site[:160]}")
    equipment = " ".join(str(extra.get("equipment") or "").split())[:300]
    if equipment:
        parts.append(f"Equipment and notes: {equipment}")
    if readings:
        parts.append("Readings and findings so far: " + " | ".join(readings))
    return "\n".join(parts)[:1500]


_ASKS_FOR_PM = re.compile(r"\b(pump\s*manager|ask\s+(?:the\s+)?(?:office|grok)|grok\s*bot)\b", re.I)
HOLDING_LINE = "Let me check that with Pump Manager. It has the manuals and this client's history; I'll read its answer when it's in."


def split_handoff(text: str) -> tuple[bool, str]:
    """(handed off?, the words to say). The marker counts anywhere in the reply and is never read out."""
    handoff, rest = _split_handoff(text)
    return handoff, (rest or HOLDING_LINE) if handoff else rest


STILL_WAITING = "Got it. The office is also looking at this. Tell me what that check showed and I'll give you the next step."
NEXT_STEP_LINE = "Tell me what that check showed, and we'll take the next step from there."
_SENTENCE = re.compile(r"(?<=[.!?])\s+")


def without_holding_line(text: str) -> str:
    """The model's words minus any "checking with Pump Manager" sentence, or STILL_WAITING if that was all."""
    kept = [s for s in _SENTENCE.split((text or "").strip()) if s and not re.search(r"pump\s*manager", s, re.I)]
    rest = " ".join(kept).strip()
    if re.match(r"(?i)^(in the meantime|meanwhile)\W*", rest):
        rest = re.sub(r"(?i)^(in the meantime|meanwhile)\W*", "", rest).strip()
        rest = rest[:1].upper() + rest[1:]
    return rest or STILL_WAITING


def wants_pump_manager(question: str) -> bool:
    """The tech asked for Pump Manager by name: it always gets the question."""
    return bool(_ASKS_FOR_PM.search(question or ""))
