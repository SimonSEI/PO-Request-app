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
    watch_interval_s: float = 3.0
    watch_hamming_max: int = 4
    note_confirm_timeout_s: float = 45.0
    probe_realtime_image: bool = False

    @classmethod
    def from_env(cls) -> "Settings":
        data = os.environ.get("DATA_DIR", "").strip() or "/data"
        return cls(
            xai_api_key=os.environ.get("XAI_API_KEY", "").strip(),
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
            watch_interval_s=_float("WATCH_INTERVAL_S", 3.0),
            watch_hamming_max=_int("WATCH_HAMMING_MAX", 4),
            note_confirm_timeout_s=_float("NOTE_CONFIRM_TIMEOUT_S", 45.0),
            probe_realtime_image=os.environ.get("PROBE_REALTIME_IMAGE", "").strip() in ("1", "true", "yes"),
        )

    @property
    def prompts_dir(self) -> Path:
        return Path(__file__).resolve().parent.parent / "prompts"

    @property
    def static_dir(self) -> Path:
        return Path(__file__).resolve().parent.parent / "static"
