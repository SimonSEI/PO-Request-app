"""Idempotent note and photo commits.

The text is stored when the assistant proposes it. A later confirm, including
one replayed after a dropped connection, posts that same text once. A second
call with the same key does not post again. A save that was in flight and did
not finish is not retried, because the office API is not idempotent.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path

from pump_assistant.db import Database
from pump_assistant.pumps_api import PumpsClient, PumpsError


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class NoteLedger:
    def __init__(self, db: Database, pumps: PumpsClient, photo_dir: Path):
        self.db = db
        self.pumps = pumps
        self.photo_dir = Path(photo_dir)
        self._lock = asyncio.Lock()

    def stage(self, *, key: str, kind: str, case_id: int, text: str) -> None:
        now = _now()
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO notes (idempotency_key, kind, case_id, text, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'awaiting', ?, ?)
                ON CONFLICT(idempotency_key) DO NOTHING
                """,
                (key, kind, int(case_id), text, now, now),
            )

    def cancel(self, key: str) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE notes SET status='cancelled', updated_at=? WHERE idempotency_key=? AND status='awaiting'",
                (_now(), key),
            )

    def get(self, key: str):
        with self.db.connect() as conn:
            return conn.execute("SELECT * FROM notes WHERE idempotency_key=?", (key,)).fetchone()

    def _cas(self, key: str, expected: str, new: str) -> bool:
        with self.db.connect() as conn:
            cur = conn.execute(
                "UPDATE notes SET status=?, updated_at=? WHERE idempotency_key=? AND status=?",
                (new, _now(), key, expected),
            )
            return cur.rowcount == 1

    def _finish(self, key: str, status: str, result: dict) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE notes SET status=?, result_json=?, updated_at=? WHERE idempotency_key=? AND status='posting'",
                (status, json.dumps(result), _now(), key),
            )

    async def commit(self, key: str, *, photo_bytes: bytes | None = None, wait_s: float = 2.0) -> dict:
        async with self._lock:
            return await self._commit(key, photo_bytes=photo_bytes, wait_s=wait_s)

    async def _commit(self, key: str, *, photo_bytes: bytes | None, wait_s: float) -> dict:
        row = self.get(key)
        if row is None:
            return {"status": "not_found", "idempotency_key": key}
        status = row["status"]
        if status == "committed":
            saved = json.loads(row["result_json"] or "{}")
            saved["status"] = "already_committed"
            saved["idempotency_key"] = key
            return saved
        if status == "cancelled":
            return {"status": "cancelled", "idempotency_key": key}
        if status == "posting":
            return await self._wait_posting(key, wait_s)
        if status not in ("awaiting", "failed"):
            return {"status": status, "idempotency_key": key}
        if not self._cas(key, status, "posting"):
            return await self._commit(key, photo_bytes=photo_bytes, wait_s=wait_s)
        try:
            if row["kind"] == "photo":
                result = self._save_photo(key, row, photo_bytes)
            else:
                body = await self.pumps.add_note(int(row["case_id"]), row["text"])
                result = {"status": "committed", "idempotency_key": key, "case_id": row["case_id"], "text": row["text"], "pumps": _public_pumps(body)}
        except PumpsError as exc:
            failed = {"status": "failed", "idempotency_key": key, "detail": str(exc)[:200]}
            self._finish(key, "failed", failed)
            return failed
        except Exception as exc:
            failed = {"status": "failed", "idempotency_key": key, "detail": "save failed"}
            self._finish(key, "failed", failed)
            raise exc
        self._finish(key, "committed", result)
        return result

    async def _wait_posting(self, key: str, wait_s: float) -> dict:
        if wait_s <= 0:
            return {
                "status": "unknown",
                "idempotency_key": key,
                "detail": "A save was already in progress and was not retried.",
            }
        steps = max(1, int(wait_s / 0.05))
        for _ in range(steps):
            await asyncio.sleep(0.05)
            row = self.get(key)
            if row is None:
                return {"status": "not_found", "idempotency_key": key}
            if row["status"] == "committed":
                saved = json.loads(row["result_json"] or "{}")
                saved["status"] = "already_committed"
                return saved
            if row["status"] == "failed":
                return json.loads(row["result_json"] or "{}") | {"status": "failed"}
        return {
            "status": "unknown",
            "idempotency_key": key,
            "detail": "A save was already in progress and was not retried.",
        }

    def _save_photo(self, key: str, row, photo_bytes: bytes | None) -> dict:
        self.photo_dir.mkdir(parents=True, exist_ok=True)
        path = self.photo_dir / f"{key}.jpg"
        if path.exists():
            return {
                "status": "committed",
                "idempotency_key": key,
                "case_id": row["case_id"],
                "stub": True,
                "attach_doc": "not_called",
                "path_name": path.name,
            }
        if not photo_bytes:
            raise PumpsError("The photo expired before it was confirmed. Take it again.")
        path.write_bytes(photo_bytes)
        return {
            "status": "committed",
            "idempotency_key": key,
            "case_id": row["case_id"],
            "text": row["text"],
            "stub": True,
            "attach_doc": "not_called",
            "path_name": path.name,
        }


def _public_pumps(body) -> dict:
    if not isinstance(body, dict):
        return {"success": True}
    return {k: body.get(k) for k in ("success", "action", "case_id", "undo_id") if k in body}
