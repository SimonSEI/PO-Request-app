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
import time
from collections import OrderedDict
from typing import Awaitable, Callable

import httpx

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


_NUM = r"(?:#|no\.?\s*|number\s+|id\s+)?\d+"
_PHOTO_IN_BRACKETS = re.compile(r"\s*\((?:see\s+)?(?:photo|picture|image|still)s?\s*" + _NUM + r"[^)]*\)", re.I)
_PHOTOS_NUMBERED = re.compile(r"\b(photo|picture|image|still)s\s*" + _NUM + r"(?:\s*(?:to|through|-|–|and|,|&)\s*" + _NUM + r")+",
                              re.I)
_PHOTO_NUMBERED = re.compile(r"\b(photo|picture|image|still)\s*" + _NUM + r"\b", re.I)
_COUNTED = re.compile(r"\b(these|those|the|all|all of the)\s+\d+\s+(photos|pictures|images|stills)\b", re.I)


def unnumber_photos(text: str) -> str:
    """Photo numbers are database ids, meaningless to the tech: "photo 272 came through black" is read as
    "one photo came through black", "Photos 282 to 285 show" as "The latest photos show"."""
    text = _PHOTO_IN_BRACKETS.sub("", text)
    text = _PHOTOS_NUMBERED.sub(lambda m: "the latest " + m.group(1).lower() + "s", text)
    text = _PHOTO_NUMBERED.sub(lambda m: "one " + m.group(1).lower(), text)
    text = _COUNTED.sub(lambda m: m.group(1) + " " + m.group(2), text)
    # A sentence that now starts with "the latest photos" / "one photo": capital letter again.
    return re.sub(r"(^|[.!?]\s+)(the latest|one) ", lambda m: m.group(1) + m.group(2)[0].upper() + m.group(2)[1:] + " ", text)


def clean(text: str) -> str:
    """Plain words to read: no markdown marks, links read as 'link', no photo numbers, spaces tidied."""
    text = re.sub(r"https?://\S+", "link", str(text or ""))
    text = unnumber_photos(text)
    text = re.sub(r"[*_`#>|~]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:MAX_CHARS]


def media_type(audio: bytes) -> str:
    """What the clip is, from its first bytes: the Mac's voice can be WAV (no MP3 hiss) or MP3."""
    head = bytes(audio[:12])
    if head[:4] == b"RIFF":
        return "audio/wav"
    if head[4:8] == b"ftyp":
        return "audio/mp4"
    return "audio/mpeg"


def sample_rate(audio: bytes) -> int | None:
    """WAV sample rate from the header, or None when the clip isn't WAV."""
    data = bytes(audio or b"")
    if data[:4] == b"RIFF" and len(data) >= 28:
        rate = int.from_bytes(data[24:28], "little")
        return rate or None
    return None


def parse_tts_order(raw: str | None) -> tuple[str, ...]:
    """microsoft,mac (default) or mac,microsoft. Unknown names are dropped; missing ones are appended."""
    allowed = ("microsoft", "mac")
    seen: list[str] = []
    for part in str(raw or "microsoft,mac").split(","):
        name = part.strip().lower()
        if name in allowed and name not in seen:
            seen.append(name)
    for name in allowed:
        if name not in seen:
            seen.append(name)
    return tuple(seen)


_MP3_KBPS = {  # Layer III bitrates by bitrate index: MPEG-1, then MPEG-2 / 2.5
    3: (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
    2: (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
}
CHUNK_GAP_S = 5.0  # a voice that goes quiet this long partway through has stopped
MIN_AUDIO_MS = 150  # a clip shorter than this is a voice failure (an empty or header-only file plays as silence)


def audio_ms(audio: bytes) -> int | None:
    """How long the clip plays, estimated from its header: MP3 (first frame's bitrate) or WAV (byte rate).
    0 for an empty or header-only clip; None when the format isn't one we can read (then only emptiness counts)."""
    data = bytes(audio or b"")
    if not data:
        return 0
    if data[:4] == b"RIFF" and len(data) >= 44:
        byte_rate = int.from_bytes(data[28:32], "little")
        return int((len(data) - 44) * 1000 / byte_rate) if byte_rate else None
    start = 0
    tagged = (data[:3] == b"ID3" and len(data) >= 10 and data[3] in (2, 3, 4)
              and all(b < 0x80 for b in data[6:10]))
    if tagged:  # skip the ID3v2 tag (its size is 4 syncsafe bytes)
        size = 0
        for b in data[6:10]:
            size = (size << 7) | (b & 0x7F)
        start = 10 + size
    for i in range(start, min(len(data) - 3, start + 4096)):
        if data[i] == 0xFF and (data[i + 1] & 0xE0) == 0xE0:
            version, layer = (data[i + 1] >> 3) & 3, (data[i + 1] >> 1) & 3
            index = data[i + 2] >> 4
            if layer != 1 or version == 1 or not 0 < index < 15:
                continue
            kbps = _MP3_KBPS[3 if version == 3 else 2][index]
            return int((len(data) - i) * 8 / kbps)
    return 0 if tagged and start >= len(data) else None


def playable(audio: bytes | None) -> bool:
    """Audio the phone can actually play: not empty and not (by its header) shorter than MIN_AUDIO_MS."""
    if not audio:
        return False
    ms = audio_ms(audio)
    return ms is None or ms >= MIN_AUDIO_MS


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


class LocalVoice:
    """Andrew made on our own Mac mini, next to the local model: a second or less, where Microsoft's
    service took 15-25 seconds from Railway. Any OpenAI-style speech server works
    (POST /v1/audio/speech, Bearer key). The key is never logged."""

    def __init__(self, url: str, key: str, voice: str, *, timeout_s: float = 8.0, audio_format: str = "mp3",
                 speed: float = 1.0, transport: httpx.AsyncBaseTransport | None = None):
        self.url = url.rstrip("/")
        self.voice = voice
        self.format = audio_format if audio_format in ("mp3", "wav", "aac") else "mp3"
        self.speed = speed
        self._key = key
        self._client = httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(timeout_s, connect=4.0))

    async def mp3(self, text: str) -> bytes:
        headers = {"Content-Type": "application/json"}
        if self._key:
            headers["Authorization"] = "Bearer " + self._key
        response = await self._client.post(self.url + "/v1/audio/speech", headers=headers, json={
            "model": "tts-1", "input": text, "voice": self.voice, "response_format": self.format, "speed": self.speed,
        })
        if response.status_code != 200:
            raise SpeechError("Local voice answered %d" % response.status_code)
        if not response.content:
            raise SpeechError("Local voice returned no audio")
        return response.content

    async def aclose(self) -> None:
        await self._client.aclose()


class XaiVoice:
    """xAI's text-to-speech (POST /v1/tts): a clean, studio-quality voice, about a second for a short answer.
    Same key as the photo model; the key is never logged. Any failure falls back to the Mac's voice."""

    FALLBACK_VOICE = "eve"  # the voice xAI documents as its default

    def __init__(self, base_url: str, key: str, voice: str = "rex", *, timeout_s: float = 8.0,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.url = (base_url or "https://api.x.ai").rstrip("/") + "/v1/tts"
        self.voice = (voice or self.FALLBACK_VOICE).strip().lower()
        self._key = key
        self._client = httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(timeout_s, connect=4.0))
        self._resting_until = 0.0  # after "no credit" or a bad key, don't make every answer wait on a refusal

    async def _post(self, text: str, voice: str) -> httpx.Response:
        return await self._client.post(self.url, headers={
            "Authorization": "Bearer " + self._key, "Content-Type": "application/json",
        }, json={"text": text, "voice_id": voice, "language": "en"})

    REST_S = 600.0

    async def mp3(self, text: str) -> bytes:
        if time.monotonic() < self._resting_until:
            raise SpeechError("xAI voice resting after a refusal")
        response = await self._post(text, self.voice)
        if response.status_code in (400, 404, 422) and self.voice != self.FALLBACK_VOICE:
            # A voice name xAI doesn't know: use its default from now on rather than losing the clear voice.
            log.warning("xAI voice %r refused (%d); using %r", self.voice, response.status_code, self.FALLBACK_VOICE)
            self.voice = self.FALLBACK_VOICE
            response = await self._post(text, self.voice)
        if response.status_code in (401, 402, 403):
            self._resting_until = time.monotonic() + self.REST_S
            reason = "no credit on the xAI account" if response.status_code == 402 else "key refused"
            raise SpeechError("xAI voice answered %d (%s); trying again in 10 minutes" % (response.status_code, reason))
        if response.status_code != 200:
            raise SpeechError("xAI voice answered %d" % response.status_code)
        if not response.content or response.headers.get("content-type", "").startswith("application/json"):
            raise SpeechError("xAI voice returned no audio")
        return response.content

    async def aclose(self) -> None:
        await self._client.aclose()


class _Feed:
    """A clip while Microsoft is still making it: every listener gets the chunks so far, then each new one."""

    def __init__(self) -> None:
        self.chunks: list[bytes] = []
        self.done = self.failed = False
        self._changed = asyncio.Event()

    def _wake(self) -> None:
        changed, self._changed = self._changed, asyncio.Event()
        changed.set()

    def push(self, chunk: bytes) -> None:
        self.chunks.append(chunk)
        self._wake()

    def close(self, failed: bool = False) -> None:
        if not self.done:
            self.done, self.failed = True, failed
            self._wake()

    async def listen(self):
        heard = 0
        while True:
            while heard < len(self.chunks):
                heard += 1
                yield self.chunks[heard - 1]
            if self.done:
                if self.failed:  # never end a cut-off clip as if it were whole: the phone reads it instead
                    raise SpeechError("The voice stopped partway")
                return
            await self._changed.wait()


class Speech:
    def __init__(self, *, enabled: bool = True, default: str = DEFAULT_VOICE, synth: Synth | None = None,
                 timeout_s: float = 30.0, cache_size: int = 48, local: LocalVoice | None = None,
                 premium: XaiVoice | None = None, order: str | tuple[str, ...] = "microsoft,mac",
                 first_audio_s: float = 3.5):
        self.enabled = enabled
        self.local = local
        self.premium = premium
        self.default = voice_id(default)
        self.order = parse_tts_order(order if isinstance(order, str) else ",".join(order))
        self._synth = synth or edge_synth
        self._streams = synth is None  # a test's stand-in synth is played whole
        self._timeout = timeout_s
        self._first_audio_s = max(0.05, float(first_audio_s or 3.5))
        self._cache: OrderedDict[tuple[str, str], bytes] = OrderedDict()
        self._sources: dict[tuple[str, str], str] = {}  # which voice made each cached clip: xai, mac, microsoft
        self._cache_size = cache_size
        self._pending: dict[tuple[str, str], asyncio.Task] = {}
        self._feeds: dict[tuple[str, str], _Feed] = {}  # the same clips, as they arrive

    def voices(self) -> list[dict]:
        """The voice the tech hears, by name: xAI's only when it is explicitly on, else Andrew (Microsoft)
        when Microsoft is first, else the Mac mini's (am_michael -> Michael)."""
        if self.premium:
            return [{"id": DEFAULT_VOICE, "name": self.premium.voice.title()}]
        if self.order[0] == "mac" and self.local:
            name = self.local.voice.split("_", 1)[-1].split("-")[-1].replace("MultilingualNeural", "")
            name = name.replace("Neural", "").strip().title() or "Andrew"
            return [{"id": DEFAULT_VOICE, "name": name}]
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
        return await asyncio.shield(self._start(key, words, vid)[0])

    def _start(self, key: tuple[str, str], words: str, vid: str) -> tuple[asyncio.Task, _Feed]:
        """The clip being made for this text, started now unless it already was (as soon as the answer was ready)."""
        if key not in self._pending:
            feed = self._feeds[key] = _Feed()
            task = self._pending[key] = asyncio.ensure_future(self._make(key, words, vid, feed))

            def finished(done: asyncio.Task) -> None:
                self._pending.pop(key, None)
                self._feeds.pop(key, None)
                feed.close(failed=True)  # no-op when it finished well
                if not done.cancelled():
                    done.exception()  # logged where it happened

            task.add_done_callback(finished)
        return self._pending[key], self._feeds[key]

    def prepare(self, text: str, voice: str | None = None) -> None:
        """Start making the clip now, so it is ready (or nearly) when the phone asks for it."""
        if not self.enabled or not clean(text):
            return
        task = asyncio.ensure_future(self.mp3(text, voice))
        task.add_done_callback(lambda t: t.cancelled() or t.exception())  # failures are logged in mp3

    def _log_voice(self, source: str, words: str, started: float, audio: bytes, first_ms: float | None = None) -> None:
        log.info("Voice: provider=%s first_audio_ms=%d format=%s sample_rate=%s chars=%d audio_ms=%s",
                 source, int(first_ms if first_ms is not None else (time.monotonic() - started) * 1000),
                 media_type(audio), sample_rate(audio), len(words), audio_ms(audio))

    async def _make(self, key: tuple[str, str], words: str, vid: str, feed: _Feed) -> bytes:
        audio = await self._premium_mp3(words)
        if audio:
            self._keep(key, audio, "xai")
            return audio
        for name in self.order:
            if name == "mac":
                audio = await self._local_mp3(words)
                if audio:
                    self._keep(key, audio, "mac")
                    return audio
            elif name == "microsoft":
                audio = await self._microsoft_mp3(words, vid, feed)
                if audio:
                    self._keep(key, audio, "microsoft")
                    return audio
        raise SpeechError("The natural voice is unavailable right now")

    async def _microsoft_mp3(self, words: str, vid: str, feed: _Feed) -> bytes | None:
        """Microsoft's free neural voice, or None so the next voice (or the phone) can speak."""
        started = time.monotonic()
        try:
            if self._streams:
                audio, first_ms = await self._microsoft_collect(words, vid, feed)
            else:
                audio = await asyncio.wait_for(self._synth(words, VOICES[vid][0]), self._first_audio_s)
                first_ms = (time.monotonic() - started) * 1000
        except asyncio.TimeoutError:
            if feed.chunks:
                log.warning("Microsoft voice stopped after %d bytes; trying the next voice", sum(map(len, feed.chunks)))
            else:
                log.warning("Microsoft voice: no first audio in %d ms; trying the next voice",
                            int(self._first_audio_s * 1000))
            feed.close(failed=True)
            return None
        except Exception as exc:  # network, service or package trouble: fall back, never fail the answer here
            log.warning("Natural voice failed after %d bytes: %s", sum(map(len, feed.chunks)), type(exc).__name__)
            feed.close(failed=True)
            return None
        if not playable(audio):
            log.warning("Microsoft voice returned %d bytes (%s ms of audio); trying the next voice",
                        len(audio or b""), audio_ms(audio))
            feed.close(failed=True)
            return None
        feed.close()
        self._log_voice("microsoft", words, started, audio, first_ms)
        return audio

    async def _microsoft_collect(self, words: str, vid: str, feed: _Feed) -> tuple[bytes, float]:
        """Whole Microsoft clip, with a short wait for each chunk; feed gets them as they arrive."""
        started = time.monotonic()
        agen = edge_stream(words, VOICES[vid][0])
        try:
            first = await asyncio.wait_for(agen.__anext__(), self._first_audio_s)
        except StopAsyncIteration:
            raise SpeechError("The voice returned no audio") from None
        first_ms = (time.monotonic() - started) * 1000
        feed.push(first)
        deadline = started + self._timeout
        try:
            while True:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise asyncio.TimeoutError
                feed.push(await asyncio.wait_for(agen.__anext__(), min(left, CHUNK_GAP_S)))
        except StopAsyncIteration:
            pass
        finally:
            await agen.aclose()
        return b"".join(feed.chunks), first_ms

    async def _premium_mp3(self, words: str) -> bytes | None:
        """xAI's clear voice, or None (then the Mac's) if it isn't set up or doesn't answer."""
        if not self.premium:
            return None
        started = time.monotonic()
        try:
            audio = await self.premium.mp3(words)
        except Exception as exc:  # timeout, outage, bad key: fall back, never fail the answer
            log.warning("xAI voice failed after %d ms (%s); using a free voice", (time.monotonic() - started) * 1000,
                        exc if isinstance(exc, SpeechError) else type(exc).__name__)
            return None
        if not playable(audio):
            log.warning("xAI voice returned %d bytes (%s ms of audio); using a free voice", len(audio or b""),
                        audio_ms(audio))
            return None
        self._log_voice("xai", words, started, audio)
        return audio

    async def _local_mp3(self, words: str) -> bytes | None:
        """The Mac mini's voice, or None (then Microsoft's) if it isn't set up or doesn't answer."""
        if not self.local:
            return None
        started = time.monotonic()
        try:
            audio = await self.local.mp3(words)
        except Exception as exc:  # timeout, Mac asleep, server down: fall back, never fail the answer
            log.warning("Local voice failed after %d ms (%s); trying the next voice",
                        (time.monotonic() - started) * 1000, type(exc).__name__)
            return None
        if not playable(audio):
            log.warning("Local voice returned %d bytes (%s ms of audio); trying the next voice", len(audio or b""),
                        audio_ms(audio))
            return None
        self._log_voice("mac", words, started, audio)
        return audio

    def _keep(self, key: tuple[str, str], audio: bytes, source: str = "") -> None:
        self._cache[key] = audio
        self._cache.move_to_end(key)
        if source:
            self._sources[key] = source
        while len(self._cache) > self._cache_size:
            old, _ = self._cache.popitem(last=False)
            self._sources.pop(old, None)

    def forget(self) -> None:
        """Drop every cached clip (the simulator, before a case that takes a voice down)."""
        self._cache.clear()
        self._sources.clear()

    def source_of(self, text: str, voice: str | None = None) -> str:
        """Which voice made the cached clip for this text: xai, mac, microsoft, or "" if none is cached."""
        return self._sources.get((voice_id(voice, self.default), clean(text)), "")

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
        if key in self._cache:
            yield await self.mp3(words, vid)
            return
        # The clip is nearly always being made already (prepare). Pass Microsoft's chunks on as they arrive, so the
        # phone starts in about a second; the Mac's and xAI's clips come whole.
        task, feed = self._start(key, words, vid)
        heard = False
        try:
            async for chunk in feed.listen():
                heard = True
                yield chunk
        except SpeechError:
            if heard:
                raise
        if not heard:
            yield await asyncio.shield(task)
