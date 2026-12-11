"""Natural read-aloud voices for Pump Manager's answers.

The phone's own speech engine sounds robotic on most phones. This turns the
text into speech on the server with neural voices that sound like a
professional person reading (Microsoft's natural voices, through the free
edge-tts library, no key). The phone plays the MP3. If this fails, the phone
falls back to its own voice, so a reply is never silent.
"""
from __future__ import annotations

import asyncio
import logging
import re
from collections import OrderedDict
from typing import Awaitable, Callable

log = logging.getLogger(__name__)

# id -> (neural voice, label shown on the phone). One voice for every answer (the office, Dec 2026).
VOICES: dict[str, tuple[str, str]] = {
    "andrew": ("en-US-AndrewMultilingualNeural", "Andrew"),
}
DEFAULT_VOICE = "andrew"
MAX_CHARS = 2500

Synth = Callable[[str, str], Awaitable[bytes]]


class SpeechError(RuntimeError):
    pass


def clean(text: str) -> str:
    """Plain words to read: no markdown marks, links read as 'link', spaces tidied."""
    text = re.sub(r"https?://\S+", "link", str(text or ""))
    text = re.sub(r"[*_`#>|~]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:MAX_CHARS]


def voice_id(name: str | None, default: str = DEFAULT_VOICE) -> str:
    key = (name or "").strip().lower()
    return key if key in VOICES else (default if default in VOICES else DEFAULT_VOICE)


async def edge_synth(text: str, neural_voice: str) -> bytes:
    import edge_tts  # imported here so tests and a missing package never break startup

    chunks: list[bytes] = []
    async for part in edge_tts.Communicate(text, neural_voice).stream():
        if part.get("type") == "audio" and part.get("data"):
            chunks.append(part["data"])
    return b"".join(chunks)


async def edge_stream(text: str, neural_voice: str):
    """MP3 bytes as Microsoft makes them, so the phone can start playing in about a second."""
    import edge_tts

    async for part in edge_tts.Communicate(text, neural_voice).stream():
        if part.get("type") == "audio" and part.get("data"):
            yield part["data"]


class Speech:
    def __init__(self, *, enabled: bool = True, default: str = DEFAULT_VOICE, synth: Synth | None = None,
                 timeout_s: float = 30.0, cache_size: int = 48):
        self.enabled = enabled
        self.default = voice_id(default)
        self._synth = synth or edge_synth
        self._streams = synth is None  # a test's stand-in synth is played whole
        self._timeout = timeout_s
        self._cache: OrderedDict[tuple[str, str], bytes] = OrderedDict()
        self._cache_size = cache_size

    def voices(self) -> list[dict]:
        return [{"id": k, "name": label} for k, (_v, label) in VOICES.items()]

    async def mp3(self, text: str, voice: str | None = None) -> bytes:
        if not self.enabled:
            raise SpeechError("Natural voice is turned off")
        words = clean(text)
        if not words:
            raise SpeechError("Nothing to read")
        vid = voice_id(voice, self.default)
        key = (vid, words)
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        try:
            audio = await asyncio.wait_for(self._synth(words, VOICES[vid][0]), self._timeout)
        except asyncio.TimeoutError:
            log.warning("Natural voice timed out on %d characters", len(words))
            raise SpeechError("The voice took too long") from None
        except Exception as exc:  # network, service or package trouble: the phone uses its own voice
            log.warning("Natural voice failed: %s", type(exc).__name__)
            raise SpeechError("The natural voice is unavailable right now") from None
        if not audio:
            raise SpeechError("The voice returned no audio")
        self._cache[key] = audio
        while len(self._cache) > self._cache_size:
            self._cache.popitem(last=False)
        return audio

    def cached(self, text: str, voice: str | None = None) -> bytes | None:
        return self._cache.get((voice_id(voice, self.default), clean(text)))

    async def stream(self, text: str, voice: str | None = None):
        """Yield MP3 bytes as they arrive; the finished clip is cached. Raises SpeechError before any audio."""
        if not self.enabled:
            raise SpeechError("Natural voice is turned off")
        words = clean(text)
        if not words:
            raise SpeechError("Nothing to read")
        vid = voice_id(voice, self.default)
        key = (vid, words)
        if key in self._cache or not self._streams:
            yield await self.mp3(words, vid)
            return
        parts: list[bytes] = []
        try:
            async for chunk in edge_stream(words, VOICES[vid][0]):
                parts.append(chunk)
                yield chunk
        except Exception as exc:
            log.warning("Natural voice stream failed after %d bytes: %s", sum(map(len, parts)), type(exc).__name__)
            if not parts:
                raise SpeechError("The natural voice is unavailable right now") from None
            return
        if parts:
            self._cache[key] = b"".join(parts)
            while len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)
