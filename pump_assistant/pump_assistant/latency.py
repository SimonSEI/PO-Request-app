"""Per-turn hop timings. Numbers only: no audio, no images, no transcripts."""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone

from pump_assistant.db import Database


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    rank = max(0, min(len(ordered) - 1, math.ceil(p / 100.0 * len(ordered)) - 1))
    return ordered[rank]


class LatencyLog:
    HOPS = (
        "mic_end_to_first_audio_ms",
        "ack_send_ms",
        "ack_first_audio_ms",
        "capture_ms",
        "upload_ms",
        "recv_to_vision_ms",
        "vision_ms",
        "inject_ms",
        "inject_to_first_audio_ms",
        # Ask Pump Manager hops (POST /api/reviews and the voice that reads the answer).
        "mic_end_to_send_ms",
        "gather_ms",
        "qwen_ms",
        "office_save_ms",
        "return_ms",
        "voice_first_audio_ms",
    )

    def __init__(self, db: Database):
        self.db = db

    def record(self, *, kind: str, provider: str, model: str, hops: dict) -> dict:
        clean = {}
        for key, value in hops.items():
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            number = float(value)
            if number < 0 or number > 120_000:
                continue
            clean[key] = round(number, 1)
        row = {
            "created_at": _now(),
            "kind": kind,
            "provider": provider or "",
            "model": model or "",
            "hops": clean,
        }
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO latency (created_at, kind, provider, model, hops_json) VALUES (?, ?, ?, ?, ?)",
                (row["created_at"], kind, row["provider"], row["model"], json.dumps(clean)),
            )
        return row

    def recent(self, limit: int = 50) -> list[dict]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id, created_at, kind, provider, model, hops_json FROM latency ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        out = []
        for row in rows:
            out.append(
                {
                    "id": row["id"],
                    "created_at": row["created_at"],
                    "kind": row["kind"],
                    "provider": row["provider"],
                    "model": row["model"],
                    "hops": json.loads(row["hops_json"] or "{}"),
                }
            )
        return out

    def stats(self) -> dict:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT hops_json FROM latency").fetchall()
        buckets: dict[str, list[float]] = {hop: [] for hop in self.HOPS}
        for row in rows:
            hops = json.loads(row["hops_json"] or "{}")
            for hop in self.HOPS:
                if hop in hops:
                    buckets[hop].append(float(hops[hop]))
        return {
            hop: {"n": len(values), "p50": percentile(values, 50), "p95": percentile(values, 95)}
            for hop, values in buckets.items()
        }


class ClockOffset:
    """One-way upload estimate from a ping exchange. No media is involved."""

    def __init__(self):
        self.offset_ms: float | None = None
        self.rtt_ms: float | None = None

    def observe_pong(self, *, server_sent_ms: float, server_recv_ms: float, client_ms: float) -> None:
        rtt = server_recv_ms - server_sent_ms
        if rtt < 0 or rtt > 30_000:
            return
        # client_ms lines up with the middle of the round trip.
        self.rtt_ms = rtt
        self.offset_ms = server_recv_ms - (client_ms + rtt / 2.0)

    def upload_ms(self, *, client_sent_ms: float | None, server_recv_ms: float) -> float | None:
        if client_sent_ms is None or self.offset_ms is None:
            return None
        delta = server_recv_ms - (float(client_sent_ms) + self.offset_ms)
        if delta < 0 or delta > 60_000:
            return None
        return delta
