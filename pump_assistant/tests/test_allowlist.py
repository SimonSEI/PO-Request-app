import asyncio
import json

import httpx
import pytest

from pump_assistant.pumps_api import (
    ALLOWED_WRITE_ACTIONS,
    UPSTREAM_WRITE_ACTIONS,
    DisallowedAction,
    PumpsClient,
    UpstreamAuthError,
)


def client(handler, key="pump-secret-key"):
    return PumpsClient("https://pumps.test", key, transport=httpx.MockTransport(handler))


def test_every_disallowed_write_is_blocked_before_http():
    seen = []

    def handler(request):
        seen.append(request.url.path)
        return httpx.Response(200, json={"success": True})

    pumps = client(handler)

    async def run():
        for action in UPSTREAM_WRITE_ACTIONS:
            with pytest.raises(DisallowedAction):
                await pumps.run_action({"type": action, "case_id": 5, "text": "nope", "undo": True})
            with pytest.raises(DisallowedAction):
                await pumps.run_action({"action": action, "params": {"case_id": 5, "text": "nope"}})
        for method, path in (
            ("GET", "/pumps/api/agent/bills"),
            ("GET", "/pumps/api/agent/todos"),
            ("GET", "/pumps/api/agent/actions"),
            ("POST", "/pumps/api/agent/undo"),
            ("DELETE", "/pumps/api/agent/jobs/5"),
            ("POST", "/pumps/api/agent/jobs/5"),
            ("GET", "/pumps/api/agent/jobs/../../etc/passwd"),
            ("POST", "/api/pumps/docs/1/invoice"),
        ):
            with pytest.raises(DisallowedAction):
                await pumps._request(method, path, body={"type": "add_note", "case_id": 5, "text": "x"})

    asyncio.run(run())
    assert seen == []
    assert "add_note" not in UPSTREAM_WRITE_ACTIONS
    assert ALLOWED_WRITE_ACTIONS == frozenset({
        "add_note", "upload_photo", "request_review", "tick_steps", "confirm_pump_location",
    })
    for blocked in ("set_photo_flags", "reply_to_tech", "delete_photo", "delete"):
        assert blocked not in ALLOWED_WRITE_ACTIONS
    for name in ("ok_to_pay", "untrack", "attach_doc", "scada_renewal", "set_step", "link_quote", "link_invoice"):
        assert name in UPSTREAM_WRITE_ACTIONS


def test_add_note_is_the_only_post_and_key_stays_in_the_header():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"success": True, "action": "Note", "case_id": 5, "undo_id": 9})

    pumps = client(handler)

    async def run():
        body = await pumps.add_note(5, "Reset the drive once after a suction check.")
        assert body["success"] is True
        with pytest.raises(DisallowedAction):
            await pumps.add_note(5, "x" * 1001)
        with pytest.raises(DisallowedAction):
            await pumps._request(
                "POST",
                "/pumps/api/agent/actions",
                body={"type": "add_note", "case_id": 5, "text": "ok", "jobber_note": True},
            )

    asyncio.run(run())
    assert len(seen) == 1
    request = seen[0]
    assert request.method == "POST"
    assert request.url.path == "/pumps/api/agent/actions"
    assert request.headers["authorization"] == "Bearer pump-secret-key"
    assert "pump-secret-key" not in str(request.url)
    assert json.loads(request.content)["type"] == "add_note"


def test_reads_use_the_documented_gets():
    seen = []

    def handler(request):
        seen.append((request.method, request.url.path, dict(request.url.params)))
        return httpx.Response(200, json={"success": True, "jobs": [], "job": {}, "scada": [], "rows": []})

    pumps = client(handler)

    async def run():
        await pumps.search_jobs("Autumn", status="open")
        await pumps.get_job(26)
        await pumps.maintenance("2026-10")
        await pumps.scada()

    asyncio.run(run())
    assert seen == [
        ("GET", "/pumps/api/agent/jobs", {"status": "open", "q": "Autumn"}),
        ("GET", "/pumps/api/agent/jobs/26", {}),
        ("GET", "/pumps/api/agent/maintenance", {"month": "2026-10"}),
        ("GET", "/pumps/api/agent/scada", {}),
    ]


def test_upstream_401_does_not_echo_the_key():
    def handler(request):
        return httpx.Response(401, json={"success": False, "error": "nope pump-secret-key"})

    pumps = client(handler)

    async def run():
        with pytest.raises(UpstreamAuthError) as caught:
            await pumps.search_jobs("Autumn")
        assert "pump-secret-key" not in str(caught.value)

    asyncio.run(run())
