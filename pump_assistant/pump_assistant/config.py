"""Environment configuration. Secrets stay in the environment, never in the repo."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    return int(raw)


def _float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    return float(raw)


@dataclass(frozen=True)
class Settings:
    xai_api_key: str = ""
    # The pay-as-you-go xAI voice call. Off by default: the phone opens to Photos and never opens the voice socket.
    xai_voice_enabled: bool = False
    # Pump Manager's answers read aloud by a natural neural voice made on the server (no key). Off -> phone voice.
    tts_enabled: bool = True
    # The office's own Ollama (Mac mini) answers Ask Pump Manager in seconds; Pump Manager is the fallback.
    local_ai_url: str = ""
    local_ai_key: str = ""
    local_ai_model: str = "qwen3-vl:30b-a3b-instruct"
    local_ai_timeout_s: float = 30.0
    local_ai_photos: int = 1
    local_ai_image_edge: int = 1024
    local_ai_prime: bool = True
    pre_arrival_briefing: bool = True
    tts_voice: str = "andrew"
    local_tts_url: str = ""
    local_tts_key: str = ""
    local_tts_voice: str = "en-US-AndrewMultilingualNeural"
    local_tts_format: str = "mp3"
    local_scada_url: str = ""
    local_scada_key: str = ""
    local_tts_speed: float = 1.0
    # The clearest voice: xAI's text-to-speech (same key as the photo model). "" = off (tests); from_env turns it
    # on whenever XAI_API_KEY is set, unless PREMIUM_TTS=off. The Mac's Kokoro voice is the fallback.
    premium_tts: str = ""
    xai_tts_voice: str = "rex"
    xai_base_url: str = "https://api.x.ai"
    realtime_model: str = "grok-voice-latest"
    voice: str = "eve"
    pumps_base_url: str = "https://web-production-01609.up.railway.app"
    pumps_api_key: str = ""
    pump_library_dir: str = ""
    data_dir: Path = field(default_factory=lambda: Path("/data"))
    device_tokens: str = ""
    session_secret: str = ""
    vision_provider: str = "xai"
    vision_model: str = "grok-4.7"
    vision_reasoning_effort: str = "low"
    vision_image_detail: str = "high"
    scada_provider: str = "pumps"
    scada_snapshot_stale_minutes: float = 30.0
    watch_interval_s: float = 3.0
    watch_hamming_max: int = 4
    note_confirm_timeout_s: float = 45.0
    probe_realtime_image: bool = False
    photo_interval_s: float = 5.0
    # Automatic stills sent with each question. Fewer means Pump Manager answers sooner; tapped photos always go.
    photo_review_recent: int = 3
    photo_dup_threshold: float = 18.0

    @classmethod
    def from_env(cls) -> "Settings":
        data = os.environ.get("DATA_DIR", "").strip() or "/data"
        return cls(
            xai_api_key=os.environ.get("XAI_API_KEY", "").strip(),
            xai_voice_enabled=os.environ.get("XAI_VOICE_ENABLED", "").strip().lower() in ("1", "true", "yes", "on"),
            local_ai_url=os.environ.get("LOCAL_AI_URL", "").strip().rstrip("/"),
            local_ai_key=os.environ.get("LOCAL_AI_KEY", "").strip(),
            local_ai_model=os.environ.get("LOCAL_AI_MODEL", "").strip() or "qwen3-vl:30b-a3b-instruct",
            local_ai_timeout_s=max(1.0, _float("LOCAL_AI_TIMEOUT_S", 30.0)),
            local_ai_photos=max(0, min(_int("LOCAL_AI_PHOTOS", 1), 4)),
            local_ai_prime=os.environ.get("LOCAL_AI_PRIME", "true").strip().lower() not in ("0", "false", "no", "off"),
            pre_arrival_briefing=os.environ.get("PRE_ARRIVAL_BRIEFING", "true").strip().lower()
            not in ("0", "false", "no", "off"),
            local_ai_image_edge=max(384, min(_int("LOCAL_AI_IMAGE_EDGE", 1024), 1600)),
            tts_enabled=os.environ.get("TTS_ENABLED", "true").strip().lower() not in ("0", "false", "no", "off"),
            tts_voice=os.environ.get("TTS_VOICE", "andrew").strip().lower() or "andrew",
            local_tts_url=os.environ.get("LOCAL_TTS_URL", "").strip().rstrip("/"),
            # The Mac mini's key proxy guards both, so the voice reuses the model's key unless told otherwise.
            local_tts_key=(os.environ.get("LOCAL_TTS_KEY", "").strip() or os.environ.get("LOCAL_AI_KEY", "").strip()),
            local_tts_voice=os.environ.get("LOCAL_TTS_VOICE", "").strip() or "en-US-AndrewMultilingualNeural",
            # wav skips MP3 compression (the hiss heard on Michael); iPhone plays both.
            local_scada_url=os.environ.get("LOCAL_SCADA_URL", "").strip().rstrip("/"),
            local_scada_key=(os.environ.get("LOCAL_SCADA_KEY", "").strip() or os.environ.get("LOCAL_AI_KEY", "").strip()),
            local_tts_format=os.environ.get("LOCAL_TTS_FORMAT", "").strip().lower() or "mp3",
            local_tts_speed=max(0.7, min(_float("LOCAL_TTS_SPEED", 1.0), 1.4)),
            premium_tts=("" if os.environ.get("PREMIUM_TTS", "xai").strip().lower() in ("0", "false", "no", "off", "")
                         else "xai"),
            xai_tts_voice=os.environ.get("XAI_TTS_VOICE", "").strip().lower() or "rex",
            xai_base_url=os.environ.get("XAI_BASE_URL", "https://api.x.ai").strip().rstrip("/"),
            realtime_model=os.environ.get("XAI_REALTIME_MODEL", "grok-voice-latest").strip(),
            voice=os.environ.get("XAI_VOICE", "eve").strip() or "eve",
            pumps_base_url=os.environ.get(
                "PUMPS_BASE_URL", "https://web-production-01609.up.railway.app"
            ).strip().rstrip("/"),
            pumps_api_key=os.environ.get("PUMP_MANAGER_WEBHOOK_KEY", "").strip(),
            pump_library_dir=os.environ.get("PUMP_LIBRARY_DIR", "").strip(),
            data_dir=Path(data),
            device_tokens=os.environ.get("DEVICE_TOKENS", "").strip(),
            session_secret=os.environ.get("SESSION_SECRET", "").strip(),
            vision_provider=os.environ.get("VISION_PROVIDER", "xai").strip().lower() or "xai",
            vision_model=os.environ.get("VISION_MODEL", "grok-4.7").strip() or "grok-4.7",
            vision_reasoning_effort=os.environ.get("VISION_REASONING_EFFORT", "low").strip() or "low",
            vision_image_detail=os.environ.get("VISION_IMAGE_DETAIL", "high").strip() or "high",
            scada_provider=os.environ.get("SCADA_PROVIDER", "pumps").strip().lower() or "pumps",
            scada_snapshot_stale_minutes=max(1.0, _float("SCADA_SNAPSHOT_STALE_MINUTES", 30.0)),
            watch_interval_s=_float("WATCH_INTERVAL_S", 3.0),
            watch_hamming_max=_int("WATCH_HAMMING_MAX", 4),
            note_confirm_timeout_s=_float("NOTE_CONFIRM_TIMEOUT_S", 45.0),
            probe_realtime_image=os.environ.get("PROBE_REALTIME_IMAGE", "").strip() in ("1", "true", "yes"),
            photo_interval_s=max(2.0, _float("PHOTO_INTERVAL_S", 5.0)),
            photo_review_recent=max(1, min(_int("PHOTO_REVIEW_RECENT", 3), 24)),
            photo_dup_threshold=max(0.0, min(_float("PHOTO_DUP_THRESHOLD", 18.0), 80.0)),
        )

    @property
    def prompts_dir(self) -> Path:
        return Path(__file__).resolve().parent.parent / "prompts"

    @property
    def static_dir(self) -> Path:
        return Path(__file__).resolve().parent.parent / "static"
