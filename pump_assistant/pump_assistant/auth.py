"""Per-device allow-list. The database stores token hashes, not the tokens."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
from datetime import datetime, timezone

from pump_assistant.db import Database


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class DeviceAuth:
    def __init__(self, db: Database):
        self.db = db

    def seed(self, spec: str) -> int:
        """Insert DEVICE_TOKENS entries. Format: Name=token;Other=token."""
        added = 0
        for part in spec.split(";"):
            part = part.strip()
            if not part or "=" not in part:
                continue
            name, token = part.split("=", 1)
            name, token = name.strip(), token.strip()
            if name and token and self._insert(name, token, ignore_existing=True):
                added += 1
        return added

    def mint(self, name: str) -> str:
        name = name.strip()
        if not name:
            raise ValueError("A device needs a name")
        token = secrets.token_urlsafe(32)
        if not self._insert(name, token, ignore_existing=False):
            raise ValueError(f"A device named {name} already exists")
        return token

    def revoke(self, name: str) -> bool:
        with self.db.connect() as conn:
            cur = conn.execute(
                "UPDATE devices SET revoked_at=? WHERE name=? AND revoked_at IS NULL",
                (_now(), name.strip()),
            )
            return cur.rowcount == 1

    def by_id(self, device_id: int) -> dict | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT id, name, revoked_at FROM devices WHERE id=?",
                (int(device_id),),
            ).fetchone()
        if not row or row["revoked_at"]:
            return None
        return {"id": row["id"], "name": row["name"]}

    def list_devices(self) -> list[dict]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT name, created_at, revoked_at FROM devices ORDER BY name"
            ).fetchall()
        return [dict(r) for r in rows]

    def verify(self, token: str | None) -> dict | None:
        if not token or not token.strip():
            return None
        digest = hash_token(token.strip())
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT id, name, token_hash, revoked_at FROM devices WHERE token_hash=?",
                (digest,),
            ).fetchone()
        if not row or row["revoked_at"]:
            return None
        if not hmac.compare_digest(row["token_hash"], digest):
            return None
        return {"id": row["id"], "name": row["name"]}

    def _insert(self, name: str, token: str, *, ignore_existing: bool) -> bool:
        try:
            with self.db.connect() as conn:
                conn.execute(
                    "INSERT INTO devices (name, token_hash, created_at) VALUES (?, ?, ?)",
                    (name, hash_token(token), _now()),
                )
            return True
        except sqlite3.IntegrityError:
            if ignore_existing:
                return False
            return False


def sign_device(secret: str, device_id: int) -> str:
    msg = str(device_id).encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()
    return f"{device_id}.{sig}"


def read_device_cookie(secret: str, cookie: str | None) -> int | None:
    if not cookie or "." not in cookie or not secret:
        return None
    raw_id, sig = cookie.split(".", 1)
    if not raw_id.isdigit():
        return None
    expected = sign_device(secret, int(raw_id))
    if not hmac.compare_digest(expected, cookie):
        return None
    return int(raw_id)
