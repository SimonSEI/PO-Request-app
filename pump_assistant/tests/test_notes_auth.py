import asyncio

import httpx
import pytest

from pump_assistant.auth import DeviceAuth, read_device_cookie, sign_device
from pump_assistant.db import Database
from pump_assistant.notes import NoteLedger
from pump_assistant.pumps_api import PumpsClient


def ledger(tmp_path, handler=None, posts=None):
    def default(request):
        if posts is not None:
            posts.append(request)
        return httpx.Response(200, json={"success": True, "action": "Note", "case_id": 5, "undo_id": 1})

    db = Database(tmp_path / "pa.sqlite")
    pumps = PumpsClient("https://pumps.test", "pump-secret-key", transport=httpx.MockTransport(handler or default))
    return NoteLedger(db, pumps, tmp_path / "photos"), db


def test_note_commit_is_idempotent_and_stuck_post_is_not_retried(tmp_path):
    posts = []
    book, db = ledger(tmp_path, posts=posts)
    book.stage(key="k1", kind="note", case_id=5, text="Checked the check valve.")

    async def run():
        first, second = await asyncio.gather(book.commit("k1"), book.commit("k1"))
        statuses = {first["status"], second["status"]}
        assert "committed" in statuses
        assert statuses <= {"committed", "already_committed"}
        third = await book.commit("k1")
        assert third["status"] == "already_committed"
        assert third["text"] == "Checked the check valve."

    asyncio.run(run())
    assert len(posts) == 1

    with db.connect() as conn:
        conn.execute("UPDATE notes SET status='posting' WHERE idempotency_key='k1'")
    # A fresh key left in posting must not be posted again.

    book.stage(key="k2", kind="note", case_id=5, text="other")
    with db.connect() as conn:
        conn.execute("UPDATE notes SET status='posting' WHERE idempotency_key='k2'")

    async def stuck():
        return await book.commit("k2", wait_s=0)

    result = asyncio.run(stuck())
    assert result["status"] == "unknown"
    assert len(posts) == 1


def test_cancelled_and_missing_keys_do_not_post(tmp_path):
    posts = []
    book, _db = ledger(tmp_path, posts=posts)
    book.stage(key="k", kind="note", case_id=5, text="no")
    book.cancel("k")

    async def run():
        assert (await book.commit("k"))["status"] == "cancelled"
        assert (await book.commit("missing"))["status"] == "not_found"

    asyncio.run(run())
    assert posts == []


def test_photo_is_kept_only_after_confirm_and_does_not_call_pumps(tmp_path):
    posts = []
    book, _db = ledger(tmp_path, posts=posts)
    book.stage(key="pic", kind="photo", case_id=5, text="Fault screen")
    jpeg = b"\xff\xd8\xff\xd9"

    async def run():
        saved = await book.commit("pic", photo_bytes=jpeg)
        again = await book.commit("pic", photo_bytes=b"different")
        return saved, again

    saved, again = asyncio.run(run())
    assert saved["attach_doc"] == "not_called"
    assert again["status"] == "already_committed"
    assert (tmp_path / "photos" / "pic.jpg").read_bytes() == jpeg
    assert posts == []


def test_photo_without_bytes_fails_closed(tmp_path):
    book, _db = ledger(tmp_path)
    book.stage(key="pic", kind="photo", case_id=5, text="Fault screen")

    async def run():
        return await book.commit("pic", photo_bytes=None)

    result = asyncio.run(run())
    assert result["status"] == "failed"
    assert not (tmp_path / "photos" / "pic.jpg").exists()


def test_device_tokens_and_cookie(tmp_path):
    from pump_assistant.db import Database as DB
    auth = DeviceAuth(DB(tmp_path / "pa.sqlite"))
    token = auth.mint("Simon laptop")
    assert auth.verify(token)["name"] == "Simon laptop"
    assert auth.verify("nope") is None
    assert auth.verify("") is None
    device = auth.verify(token)
    cookie = sign_device("secret", device["id"])
    assert read_device_cookie("secret", cookie) == device["id"]
    assert read_device_cookie("other", cookie) is None
    assert auth.revoke("Simon laptop") is True
    assert auth.verify(token) is None
    assert auth.by_id(device["id"]) is None
    with pytest.raises(ValueError):
        auth.mint("Simon laptop")
