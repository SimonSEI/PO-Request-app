"""xAI realtime voice socket and the image-input check.

Checked against docs.x.ai speech-to-speech on 2026-12-10. conversation.item.create
accepts user text, assistant text, a function call, or a function call output.
input_audio_buffer is audio. enable_image_understanding only applies to images
found by web_search. Camera frames are not a documented realtime input, so the
assistant looks through the vision provider instead.
"""

from __future__ import annotations

import asyncio
import json
import logging
from urllib.parse import urlencode

from pump_assistant.config import Settings
from pump_assistant.tools import keyterms, tool_defs

log = logging.getLogger("pump_assistant.realtime")

REALTIME_IMAGE_FINDING = {
    "supported": False,
    "source": "docs.x.ai speech-to-speech, checked 2026-12-10",
    "live_probe": "not_run",
    "detail": (
        "conversation.item.create accepts a user text message, an assistant text message, "
        "a function call, or a function call output. No image content type is documented. "
        "input_audio_buffer.append is audio only. enable_image_understanding is a web_search "
        "option for pictures found on the web, not a camera frame. Vision uses the look tool "
        "and a separate Responses API call."
    ),
}


def realtime_url(model: str, conversation_id: str | None = None, base: str = "wss://api.x.ai") -> str:
    params = {"model": model or "grok-voice-latest"}
    if conversation_id:
        params["conversation_id"] = conversation_id
    root = base.rstrip("/")
    if root.startswith("https://"):
        root = "wss://" + root[len("https://"):]
    elif root.startswith("http://"):
        root = "ws://" + root[len("http://"):]
    elif not root.startswith("ws"):
        root = "wss://" + root
    return f"{root}/v1/realtime?{urlencode(params)}"


def session_update(*, instructions: str, voice: str, input_rate: int, reasoning: str = "none") -> dict:
    return {
        "type": "session.update",
        "session": {
            "voice": voice,
            "instructions": instructions,
            # Voice reasoning is only "high" or "none". "none" is the documented
            # way to avoid a think-pause before the first audio sample.
            "reasoning": {"effort": reasoning},
            "turn_detection": {"type": "server_vad"},
            "resumption": {"enabled": True},
            "tools": tool_defs(),
            "audio": {
                "input": {
                    "format": {"type": "audio/pcm", "rate": int(input_rate)},
                    "transcription": {"language_hint": "en", "keyterms": keyterms()},
                },
                "output": {"format": {"type": "audio/pcm", "rate": 24000}},
            },
        },
    }


def force_message(text: str, *, interruptible: bool = True) -> dict:
    return {
        "type": "conversation.item.create",
        "item": {
            "type": "force_message",
            "role": "assistant",
            "interruptible": interruptible,
            "content": [{"type": "output_text", "text": text}],
        },
    }


def function_output(call_id: str, payload: dict) -> dict:
    return {
        "type": "conversation.item.create",
        "item": {"type": "function_call_output", "call_id": call_id, "output": json.dumps(payload)},
    }


def user_text(text: str) -> dict:
    return {
        "type": "conversation.item.create",
        "item": {
            "type": "message",
            "role": "user",
            "content": [{"type": "input_text", "text": text}],
        },
    }


def response_create(instructions: str | None = None) -> dict:
    if instructions:
        return {"type": "response.create", "response": {"instructions": instructions}}
    return {"type": "response.create"}


class XAIConnection:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.ws = None
        self.conversation_id: str | None = None

    async def connect(self, conversation_id: str | None = None) -> None:
        import websockets

        if not self.settings.xai_api_key:
            raise ConnectionError("Voice is not configured")
        url = realtime_url(
            self.settings.realtime_model,
            conversation_id,
            base=self.settings.xai_base_url,
        )
        self.ws = await websockets.connect(
            url,
            additional_headers={"Authorization": f"Bearer {self.settings.xai_api_key}"},
            max_size=4_000_000,
            open_timeout=10,
        )
        deadline = asyncio.get_running_loop().time() + 10
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise TimeoutError("xAI did not start a conversation")
            raw = await asyncio.wait_for(self.ws.recv(), timeout=remaining)
            if isinstance(raw, bytes):
                continue
            event = json.loads(raw)
            if event.get("type") == "conversation.created":
                self.conversation_id = ((event.get("conversation") or {}).get("id")) or conversation_id
                return

    async def send(self, payload: dict) -> None:
        if self.ws is None:
            raise ConnectionError("voice socket is closed")
        await self.ws.send(json.dumps(payload))

    async def recv(self) -> dict:
        if self.ws is None:
            raise ConnectionError("voice socket is closed")
        raw = await self.ws.recv()
        if isinstance(raw, bytes):
            return {"type": "binary", "size": len(raw)}
        return json.loads(raw)

    async def close(self) -> None:
        ws = self.ws
        self.ws = None
        if ws is not None:
            await ws.close()


def image_probe_item(jpeg_b64: str) -> dict:
    """The event a live probe would send. Production turns never send this."""
    return {
        "type": "conversation.item.create",
        "item": {
            "type": "message",
            "role": "user",
            "content": [{"type": "input_image", "image_url": f"data:image/jpeg;base64,{jpeg_b64}"}],
        },
    }


def interpret_image_probe(events: list[dict]) -> dict:
    """Decide whether a realtime session accepted an image item."""
    for event in events:
        if event.get("type") == "error":
            message = str((event.get("error") or event).get("message") or event.get("message") or "")
            return {
                "supported": False,
                "source": "live_probe",
                "live_probe": "rejected",
                "detail": message[:300] or "The realtime session returned an error for an image item.",
            }
        if event.get("type") in {"conversation.item.added", "conversation.item.created"}:
            return {
                "supported": True,
                "source": "live_probe",
                "live_probe": "accepted",
                "detail": "The realtime session accepted an image item.",
            }
    return {
        "supported": False,
        "source": "live_probe",
        "live_probe": "no_answer",
        "detail": "The realtime session did not accept an image item.",
    }
