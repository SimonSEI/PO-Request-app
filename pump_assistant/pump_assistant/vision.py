"""Vision is a replaceable provider: xAI Grok (default) or the office's own Ollama (VISION_PROVIDER=ollama).

The realtime voice socket has no documented image input (see realtime.py).
Looking is a separate Responses API call. Provider and model are recorded on
every latency row so a later provider can be benchmarked beside this one.
"""

from __future__ import annotations

import base64
import io
import json
from dataclasses import dataclass
from typing import Protocol

import httpx

from pump_assistant.config import Settings


class VisionError(Exception):
    pass


@dataclass
class VisionRequest:
    image_jpeg: bytes
    question: str
    mode: str  # look | watch
    task_context: str = ""
    previous_note: str = ""


@dataclass
class VisionResult:
    text: str
    relevant: bool
    say: str
    provider: str
    model: str


class VisionProvider(Protocol):
    provider: str
    model: str

    async def describe(self, request: VisionRequest) -> VisionResult:
        """Answer from one JPEG. Must not claim a live camera of its own."""


def _parse_watch(text: str) -> tuple[bool, str]:
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return False, ""
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return False, ""
    say = str(data.get("say") or "").strip()
    relevant = bool(data.get("relevant")) and bool(say)
    return relevant, say[:400]


def vision_prompt(request: VisionRequest) -> str:
    if request.mode == "watch":
        return (
            "You are watching a pump station for a technician.\n"
            f"Current task: {request.task_context or 'general diagnosis'}\n"
            f"Previous observation: {request.previous_note or 'none'}\n"
            "Did anything relevant change (gauge reading, fault code on a keypad, "
            "valve position, a leak, exposed wiring)?\n"
            'Reply with JSON only: {"relevant": true or false, "say": "one short sentence"}.\n'
            "If nothing relevant changed, relevant is false and say is empty. "
            "Do not invent numbers."
        )
    return (
        "You are looking at one camera frame from a pump technician.\n"
        f"Question: {request.question or 'What do you see that matters for this pump?'}\n"
        f"Task context: {request.task_context or 'none'}\n"
        "Answer in a few sentences. If the frame does not show it, say what is missing. "
        "Do not invent gauge numbers or fault codes."
    )


class XaiVisionProvider:
    """POST /v1/responses on api.x.ai. reasoning effort defaults to low."""

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.provider = "xai"
        self.model = settings.vision_model
        self._effort = settings.vision_reasoning_effort
        self._detail = settings.vision_image_detail
        self._key = settings.xai_api_key
        self._url = settings.xai_base_url.rstrip("/") + "/v1/responses"
        self._client = httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(30.0, connect=10.0))

    async def aclose(self) -> None:
        await self._client.aclose()

    def _prompt(self, request: VisionRequest) -> str:
        return vision_prompt(request)

    async def describe(self, request: VisionRequest) -> VisionResult:
        if not request.image_jpeg:
            raise VisionError("No image")
        if not self._key:
            raise VisionError("Vision is not configured")
        encoded = base64.standard_b64encode(request.image_jpeg).decode("ascii")
        payload = {
            "model": self.model,
            "reasoning": {"effort": self._effort},
            "input": [{
                "role": "user",
                "content": [
                    {
                        "type": "input_image",
                        "image_url": f"data:image/jpeg;base64,{encoded}",
                        "detail": self._detail,
                    },
                    {"type": "input_text", "text": self._prompt(request)},
                ],
            }],
        }
        response = await self._client.post(
            self._url,
            headers={"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"},
            json=payload,
        )
        if response.status_code == 401:
            raise VisionError("Vision rejected the key")
        if response.status_code == 402:
            raise VisionError("Vision is out of credit. The xAI account needs credit added before the camera can be read.")
        if response.status_code == 429:
            raise VisionError("Vision is busy (rate limited). Try again in a moment.")
        if response.status_code >= 400:
            raise VisionError(f"Vision returned {response.status_code}")
        text = extract_output_text(response.json())
        if request.mode == "watch":
            relevant, say = _parse_watch(text)
            return VisionResult(text=text, relevant=relevant, say=say, provider=self.provider, model=self.model)
        return VisionResult(text=text.strip(), relevant=True, say=text.strip(), provider=self.provider, model=self.model)


def extract_output_text(payload: dict) -> str:
    parts: list[str] = []
    if isinstance(payload.get("output_text"), str):
        parts.append(payload["output_text"])
    for item in payload.get("output") or []:
        if not isinstance(item, dict):
            continue
        content = item.get("content")
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            for bit in content:
                if isinstance(bit, dict) and bit.get("text"):
                    parts.append(str(bit["text"]))
                elif isinstance(bit, str):
                    parts.append(bit)
    return "\n".join(p for p in parts if p).strip()


class OllamaVisionProvider:
    """The office's own Ollama: POST {LOCAL_AI_URL}/api/chat with "think": false (LOCAL_AI_* settings)."""

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        from pump_assistant.local_ai import LocalAI

        self.provider = "ollama"
        self._local = LocalAI(settings.local_ai_url, settings.local_ai_key, settings.local_ai_model,
                              timeout_s=settings.local_ai_timeout_s, transport=transport)
        self.model = self._local.model

    async def aclose(self) -> None:
        await self._local.aclose()

    async def describe(self, request: VisionRequest) -> VisionResult:
        from pump_assistant.local_ai import LocalAIError

        if not request.image_jpeg:
            raise VisionError("No image")
        if not self._local.configured:
            raise VisionError("Vision is not configured (set LOCAL_AI_URL and LOCAL_AI_KEY)")
        try:
            text = await self._local.chat("You help pump technicians. Be brief and exact.",
                                          vision_prompt(request), [request.image_jpeg])
        except LocalAIError as exc:
            raise VisionError(str(exc)) from None
        if request.mode == "watch":
            relevant, say = _parse_watch(text)
            return VisionResult(text=text, relevant=relevant, say=say, provider=self.provider, model=self.model)
        return VisionResult(text=text, relevant=True, say=text, provider=self.provider, model=self.model)


def build_vision(settings: Settings, transport: httpx.AsyncBaseTransport | None = None) -> VisionProvider:
    if settings.vision_provider == "xai":
        return XaiVisionProvider(settings, transport=transport)
    if settings.vision_provider == "ollama":
        return OllamaVisionProvider(settings, transport=transport)
    raise ValueError(
        f"Unknown VISION_PROVIDER {settings.vision_provider!r}. Use 'xai' or 'ollama'."
    )


def average_hash(jpeg: bytes) -> int | None:
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        image = Image.open(io.BytesIO(jpeg)).convert("L").resize((8, 8))
    except Exception:
        return None
    pixels = list(image.getdata())
    if len(pixels) != 64:
        return None
    avg = sum(pixels) / 64.0
    bits = 0
    for i, pixel in enumerate(pixels):
        if pixel >= avg:
            bits |= 1 << i
    return bits


def hamming(left: int, right: int) -> int:
    return (left ^ right).bit_count()


class FrameGate:
    """Skip near-duplicate watch frames. A requested look is never skipped."""

    def __init__(self, hamming_max: int = 4, min_interval_s: float = 3.0):
        self.hamming_max = hamming_max
        self.min_interval_s = min_interval_s
        self._last_hash: int | None = None
        self._last_at = 0.0
        self.skipped = 0

    def allow_watch(self, jpeg: bytes, now: float) -> bool:
        if now - self._last_at < self.min_interval_s:
            self.skipped += 1
            return False
        digest = average_hash(jpeg)
        if digest is not None and self._last_hash is not None and hamming(digest, self._last_hash) <= self.hamming_max:
            self.skipped += 1
            return False
        self._last_hash = digest
        self._last_at = now
        return True

    def remember(self, jpeg: bytes, now: float) -> None:
        digest = average_hash(jpeg)
        if digest is not None:
            self._last_hash = digest
        self._last_at = now
