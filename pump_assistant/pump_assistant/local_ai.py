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

MAX_PHOTOS = 4
MAX_EDGE = 1280

SYSTEM_PROMPT = (
    "You are Pump Manager's fast assistant for Stahlman-England Irrigation (SEI) field technicians working on "
    "irrigation pump stations: VFDs, motors, pumps, pressure tanks, filters, controllers.\n"
    "Answer directly in plain spoken language, a few short sentences; it is read aloud on site.\n"
    "Call out what the photos clearly show: gauge readings with units, nameplate specs (HP, volts, amps, RPM, model), "
    "fault codes on a keypad or controller, valve positions, leaks, burnt or loose wiring.\n"
    "Then give concrete next troubleshooting steps as a numbered list, most likely cause first.\n"
    "Never invent a reading, code or spec you cannot clearly see; say what to photograph closer instead.\n"
    "SCADA values are cached snapshots: say how old they are, and if stale, say they may have changed.\n"
    "Safety first: lock out and tag out before touching wiring or opening a drive. "
    "Never tell anyone to start, stop, reset or change settings through SCADA; it is read only."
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
    def __init__(self, url: str, key: str, model: str, *, timeout_s: float = 30.0,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.url = (url or "").strip().rstrip("/")
        self._key = (key or "").strip()
        self.model = (model or "").strip() or "qwen3-vl:30b"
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
        images = [base64.b64encode(shrink_jpeg(img)).decode("ascii") for img in (images_jpeg or []) if img]
        if images:
            message["images"] = images
        body = {
            "model": self.model,
            "stream": False,
            "think": False,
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
            text = _clean_reply(str(data["message"]["content"]))
        except (ValueError, KeyError, TypeError):
            raise LocalAIError("Local AI sent no answer") from None
        if not text:
            raise LocalAIError("Local AI sent an empty answer")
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
    for msg in (messages or [])[-limit:]:
        who = "Pump Manager" if msg.get("role") == "manager" else "Tech"
        text = " ".join(str(msg.get("text") or "").split())[:400]
        if text:
            lines.append(f"{who}: {text}")
    return "\n".join(lines)


async def answer_question(local: LocalAI, *, pumps, library, scada, case_id: int, question: str,
                          photo_ids: list[int]) -> tuple[str, dict]:
    """Gather the job's context and photos, ask the local model, and return (answer, stats)."""
    from pump_assistant.property import load_property  # here, to keep imports one-way

    started = time.monotonic()

    async def photos() -> list[bytes]:
        ids = [int(i) for i in photo_ids][-MAX_PHOTOS:]
        got = await asyncio.gather(*(pumps.photo_jpeg(i) for i in ids), return_exceptions=True)
        return [g for g in got if isinstance(g, (bytes, bytearray)) and g]

    async def thread() -> Any:
        try:
            return await pumps.job_thread(case_id)
        except Exception:
            return None

    prop, history, images = await asyncio.gather(
        load_property(pumps, library, scada, case_id=case_id), thread(), photos())
    hits = (library.search(question, limit=3) or {}).get("results") or []
    parts = [
        f"Job #{case_id}: {prop.get('title') or ''}",
        prop.get("context") or "",
        _scada_note(prop.get("scada")),
    ]
    if hits:
        parts.append("Pump library:\n" + "\n".join(
            f"- {h.get('citation') or h.get('title') or ''}: {str(h.get('excerpt') or h.get('body') or '')[:300]}" for h in hits))
    earlier = _thread_lines(history)
    if earlier:
        parts.append("Earlier on this job:\n" + earlier)
    parts.append(f"{len(images)} photo(s) from this visit are attached." if images else "No photos are attached.")
    parts.append("Tech's question: " + question.strip())
    user = "\n\n".join(p for p in parts if p)[:12000]
    answer = await local.chat(SYSTEM_PROMPT, user, images)
    return answer, {"elapsed_ms": int((time.monotonic() - started) * 1000), "photos": len(images)}
