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
        "add_note", "upload_photo", "request_review", "tick_steps", "confirm_pump_location", "reply_to_tech",
        "flag_moment", "request_argos_action",
    })
    # Lessons and suggested fixes are Pump Manager's; approving a fix is a person's, in the office.
    for blocked in ("set_photo_flags", "delete_photo", "delete", "save_lesson", "suggest_fix", "decide_fix"):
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


def test_reply_to_tech_is_only_ever_the_local_models_answer():
    """The Pump Assistant may post its own fast model's answer (tagged local_ollama), never as Pump Manager."""
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"success": True, "message": {"id": 9}})

    pumps = client(handler)
    base = {"type": "reply_to_tech", "case_id": 5, "request_id": 3, "text": "Check the suction line."}

    async def run():
        for bad in (
            dict(base),                                         # no source: would look like Pump Manager
            {**base, "source": "pump_manager"},
            {**base, "source": "local_ollama", "steps": ["x"], "author": "Pump Manager"},
            {**base, "source": "local_ollama", "request_id": None},
            {**base, "source": "local_ollama", "text": "x" * 4001},
            {**base, "source": "local_ollama", "text": "   "},
        ):
            with pytest.raises(DisallowedAction):
                await pumps.run_action(bad)
        with pytest.raises(DisallowedAction):
            await pumps.run_action({"type": "request_review", "case_id": 5, "request_type": "ask",
                                    "question": "q", "notify": True})
        await pumps.reply_as_local_ai(case_id=5, review_id=3, text="Check the suction line.")

    asyncio.run(run())
    assert seen == [{**base, "source": "local_ollama"}]


def test_a_holding_reply_is_only_ever_interim_true_and_only_as_the_local_model():
    import pytest as _pytest
    from pump_assistant.pumps_api import DisallowedAction, PumpsClient
    client = PumpsClient("https://pumps.test", "k")
    ok = {"type": "reply_to_tech", "case_id": 41, "request_id": 7, "text": "Checking with Pump Manager.",
          "source": "local_ollama", "interim": True}
    client.check_action(ok) if hasattr(client, "check_action") else client._check_reply_to_tech(ok)
    for bad in ({**ok, "interim": False}, {**ok, "interim": "yes"}, {**ok, "source": ""}):
        with _pytest.raises(DisallowedAction):
            client._check_reply_to_tech(bad)


def test_flag_moment_takes_only_known_kinds_and_fields():
    import pytest as _pytest
    from pump_assistant.pumps_api import DisallowedAction, PumpsClient
    client = PumpsClient("https://pumps.test", "k")
    ok = {"type": "flag_moment", "kind": "repeat", "case_id": 41, "question": "I just said it", "answer": "",
          "detail": "", "device_name": "Tech"}
    client._check("POST", "/pumps/api/agent/actions", ok)
    for bad in ({**ok, "kind": "start_pump"}, {**ok, "status": "approved"}, {**ok, "question": "x" * 401}):
        with _pytest.raises(DisallowedAction):
            client._check("POST", "/pumps/api/agent/actions", bad)
    for action in ("save_lesson", "suggest_fix"):
        with _pytest.raises(DisallowedAction):
            client._check("POST", "/pumps/api/agent/actions", {"type": action, "case_id": 41})
    client._check("GET", "/pumps/api/agent/lessons", None)
    client._check("GET", "/pumps/api/agent/assistant-rules", None)
    for path in ("/pumps/api/agent/fixes", "/pumps/api/agent/weak-spots", "/pumps/api/learning/overview"):
        with _pytest.raises(DisallowedAction):
            client._check("GET", path, None)
