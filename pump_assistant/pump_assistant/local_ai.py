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
    "SCADA values are cached snapshots; if one matters, say how old it is. "
    "If wiring or a drive is involved, remind them to lock out first. Never suggest starting, stopping, resetting "
    "or changing settings through SCADA; it is read only."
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

    async def chat(self, system: str, user: str, images_jpeg: list[bytes] | None = None) -> str:
        if not self.configured:
            raise LocalAIError("Local AI is not configured")
        message: dict[str, Any] = {"role": "user", "content": user}
        images = [base64.b64encode(shrink_jpeg(img, self.image_edge)).decode("ascii") for img in (images_jpeg or []) if img]
        if images:
            message["images"] = images
        body = {
            "model": self.model,
            "stream": False,
            "think": False,
            "keep_alive": -1,  # stay loaded for good, matching the Mac's OLLAMA_KEEP_ALIVE=-1 (no ~9 s cold load)
            "options": {"num_predict": self.max_tokens, "temperature": 0.5},
            "messages": [{"role": "system", "content": system}, message],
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
        if not text:
            thinking = len(str(message.get("thinking") or ""))
            raise LocalAIError(
                f"Local AI sent an empty answer (done_reason={data.get('done_reason')}, "
                f"tokens={data.get('eval_count')}, hidden reasoning {thinking} chars: use an instruct model)")
        ms = lambda k: int((data.get(k) or 0) / 1e6)  # noqa: E731  (Ollama reports nanoseconds)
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


def _thread_lines(thread: Any, limit: int = 4) -> str:
    messages = ((thread or {}).get("thread") or thread or {}).get("messages") if isinstance(thread, dict) else None
    lines = []
    for msg in (messages or [])[-limit:]:
        who = "Pump Manager" if msg.get("role") == "manager" else "Tech"
        text = " ".join(str(msg.get("text") or "").split())[:240]
        if text:
            lines.append(f"{who}: {text}")
    return "\n".join(lines)


async def answer_question(local: LocalAI, *, pumps, library, scada, case_id: int, question: str,
                          photo_ids: list[int], max_photos: int = MAX_PHOTOS) -> tuple[str, dict]:
    """Gather the job's context and photos, ask the local model, and return (answer, stats)."""
    from pump_assistant.property import load_property  # here, to keep imports one-way

    started = time.monotonic()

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

    prop, history, images = await asyncio.gather(
        load_property(pumps, library, scada, case_id=case_id), thread(), photos())
    # Keep the prompt lean: every extra line is time the Mac spends before it can answer.
    hits = (library.search(question, limit=2) or {}).get("results") or []
    job = prop.get("job") or {}
    # The job's facts go with the instructions, which stay the same from one question to the next on a job, so
    # the Mac can reuse what it already read. Only the question, recent chat and photo are new each time.
    job_facts = "\n\n".join([
        f"Job #{case_id}: {job.get('client_name') or prop.get('title') or ''}, {job.get('pump_name') or ''}, "
        f"{job.get('address') or ''}, status {job.get('status') or 'unknown'}.",
        "Job notes: " + " ".join(str(prop.get("context") or "").split())[:1500],
        _scada_note(prop.get("scada")),
    ])
    parts: list[str] = []
    if hits:
        parts.append("Pump library: " + " | ".join(
            f"{h.get('title') or ''}: {str(h.get('excerpt') or h.get('body') or '')[:200]}" for h in hits))
    earlier = _thread_lines(history)
    if earlier:
        parts.append("Earlier on this job:\n" + earlier)
    parts.append(f"{len(images)} photo(s) from this visit are attached." if images else "No photos are attached.")
    parts.append("Tech's question: " + question.strip())
    user = "\n\n".join(p for p in parts if p)[:4000]
    answer = await local.chat(SYSTEM_PROMPT + "\n\n" + job_facts, user, images)
    from pump_assistant.scada import stations_for
    return answer, {"elapsed_ms": int((time.monotonic() - started) * 1000), "photos": len(images),
                    "stations": stations_for(prop.get("scada"))}
