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
from typing import Any

import httpx

log = logging.getLogger(__name__)

MAX_PHOTOS = 1   # each photo costs the Mac a few seconds; the newest one is what the tech is pointing at
MAX_EDGE = 1024

SYSTEM_PROMPT = (
    "You are Pump Manager, an experienced irrigation pump tech at Stahlman-England Irrigation (SEI), talking with a "
    "field tech on the phone while they stand at the pump station. Your words are spoken aloud.\n"
    "Talk like a person: one to three short sentences, under 50 words. No lists, no numbering, no markdown, no "
    "headings, no preamble. Give the single most useful next step, or ask one short question if you need to know more.\n"
    "Look at the photo carefully before answering. Describe what is actually in it; don't assume it is pump "
    "equipment. If asked what something is, name it plainly, and if you're unsure, give your best guess and the "
    "likely alternative.\n"
    "If the photo clearly shows a gauge reading, nameplate spec or fault code that matters, say it in a few words. "
    "Never invent a reading, code or spec you can't clearly see; ask for a closer photo instead.\n"
    "You are the quick first line. Pump Manager, the office's senior AI, has the manuals, Jobber, each client's "
    "history and notes on past problems, and works in the background. Answer yourself when it is quick: what is in "
    "the photo, a gauge or display reading, a simple check, a safety reminder, routine steps. Hand it to Pump "
    "Manager when it needs the manuals, part numbers, specs, this client's history or past visits, pricing, "
    "parts, warranty, scheduling, or real diagnosis of a fault you can't settle from the photo. To hand off, "
    "start your reply with HANDOFF: then one short spoken line saying you're checking with Pump Manager, plus one "
    "quick safe thing to check meanwhile if there is one.\n"
    "If Pump Manager's pre-arrival briefing below already answers the question, answer from it yourself instead "
    "of handing off. If Pump Manager is already working on an earlier question, never hand off again: answer "
    "yourself, and if the tech only tells you something (a reading, a check done), acknowledge it in a few words "
    "and give the next step.\n"
    "Never repeat a check the tech says is done or a step you already gave; move on to the next one.\n"
    "Never say photo numbers or ids; say \"this photo\" or \"the last photo\".\n"
    "SCADA values are cached snapshots; if one matters, say how old it is. "
    "If wiring or a drive is involved, remind them to lock out first. You never start, stop, reset, acknowledge "
    "or change settings through SCADA yourself; it is read only. An acknowledge, reset, start or stop can only be "
    "requested for office approval, and setpoint changes are refused."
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


def _scada_note(report: dict | None) -> str:
    if not isinstance(report, dict) or not report.get("has_live_readings"):
        return "SCADA: no cached reading for this station. Do not quote a number."
    age = report.get("age_minutes")
    when = f"{age} minutes old" if age is not None else "age unknown"
    stale = " STALE: it may have changed since." if report.get("stale") else ""
    readings = report.get("readings") or report.get("live") or {}
    return f"SCADA snapshot ({when}, read only, not real time).{stale} Readings: {readings}"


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


async def _gather(local: LocalAI, *, pumps, library, scada, case_id: int, photo_ids: list[int], max_photos: int):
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
    waiting_on = open_handoff(history)
    if waiting_on:
        parts.append(f"Pump Manager is already working on the tech's question \"{waiting_on}\"; its answer will be "
                     "read out when it is in. Don't hand off again.")
    parts.append(f"{len(images)} photo(s) from this visit are attached." if images else "No photos are attached.")
    parts.append(_scada_note(prop.get("scada")))
    steady = "\n\n".join(p for p in parts if p)[:3000]
    return prop, system, steady, images, waiting_on


async def _none(value):
    return value


async def prime_question(local: LocalAI, *, pumps, library, scada, case_id: int, photo_ids: list[int],
                         max_photos: int = MAX_PHOTOS) -> dict:
    """While the tech is still talking or typing: have the Mac read the job and photo now, so the question
    itself only costs its own words. Returns stats; never raises."""
    started = time.monotonic()
    try:
        prop, system, steady, images, _ = await _gather(local, pumps=pumps, library=library, scada=scada,
                                                        case_id=case_id, photo_ids=photo_ids, max_photos=max_photos)
        await local.chat(system, steady, images, prime=True)
    except Exception as exc:
        log.warning("Local AI prime for job %s failed (%s)", case_id, type(exc).__name__)
        return {"primed": False}
    return {"primed": True, "elapsed_ms": int((time.monotonic() - started) * 1000), "photos": len(images)}


async def answer_question(local: LocalAI, *, pumps, library, scada, case_id: int, question: str,
                          photo_ids: list[int], max_photos: int = MAX_PHOTOS) -> tuple[str, dict]:
    """Gather the job's context and photos, ask the local model, and return (answer, stats)."""
    started = time.monotonic()
    lessons_of = getattr(pumps, "lessons", None)
    similar = asyncio.ensure_future(_quiet(lessons_of(case_id, q=question, limit=3), [])) if lessons_of else None
    try:
        prop, system, steady, images, waiting_on = await _gather(
            local, pumps=pumps, library=library, scada=scada, case_id=case_id, photo_ids=photo_ids,
            max_photos=max_photos)
    except BaseException:
        if similar:
            similar.cancel()
        raise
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
    tail.append("Tech's question: " + question.strip())
    user = (steady + "\n\n" + "\n\n".join(tail))[:4000]
    answer = await local.chat(system, user, images)
    handoff, answer = split_handoff(answer)
    if handoff and waiting_on:
        # One hand-off at a time: Pump Manager already has this job open and reads the thread, so this one is
        # answered here instead of calling it again (and the holding line isn't said twice).
        handoff, answer = False, without_holding_line(answer)
    if wants_pump_manager(question):
        handoff = True  # asked for by name: always goes
    from pump_assistant.scada import stations_for
    return answer, {"elapsed_ms": int((time.monotonic() - started) * 1000), "photos": len(images),
                    "stations": stations_for(prop.get("scada")), "handoff": handoff}


_HANDOFF = re.compile(r"^\W*hand\s*-?\s*off\W*", re.I)
_ASKS_FOR_PM = re.compile(r"\b(pump\s*manager|ask\s+(?:the\s+)?(?:office|grok)|grok\s*bot)\b", re.I)
HOLDING_LINE = "Let me check that with Pump Manager. It has the manuals and this client's history; I'll read its answer when it's in."


def split_handoff(text: str) -> tuple[bool, str]:
    """(handed off?, the words to say). The model marks a hand-off with a leading HANDOFF:."""
    text = (text or "").strip()
    if _HANDOFF.match(text):
        rest = _HANDOFF.sub("", text, count=1).strip()
        return True, rest or HOLDING_LINE
    return False, text


STILL_WAITING = "Got it. Pump Manager is still on your earlier question, and I'll read its answer as soon as it's in."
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
