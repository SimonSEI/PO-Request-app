"""Network rules for the simulator: nothing leaves except the configured models and voices.

GuardTransport wraps every httpx client the app makes in SIM_MODE. A request to any host that isn't on the
allowlist (the Mac mini's Qwen and voice, xAI's voice if it is set up) is refused before a socket opens, and
recorded, so a test or the report can prove no call reached the Office, Jobber, Argos, texting or email.

FaultTransport injects the infrastructure faults a scenario asks for (Qwen down or slow, xAI out of credit,
the Mac's voice down) while that scenario's question is being answered.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

import httpx

# Every fault a scenario may inject. "<target>_<kind>": the target is the transport's name.
INFRA_FAULTS = {
    "qwen_down": "The Mac mini's Qwen does not answer (connection refused)",
    "qwen_slow": "Qwen answers, but slowly (SIM_SLOW_S seconds extra)",
    "qwen_error": "Qwen answers 500",
    "xai_voice_402": "xAI's voice: 402 Payment Required (out of credit)",
    "mac_voice_down": "The Mac mini's Kokoro voice does not answer",
    "microsoft_voice_down": "Microsoft's voice fails too",
    "pump_manager_down": "Pump Manager is not notified (webhook error)",
    "anthropic_402": "Pump Manager's model is out of credit: the webhook fails",
    "jobber_sync_error": "The Office's job card fails: 'NoneType' object is not subscriptable",
    "office_down": "The Office API answers 503 to everything",
}


@dataclass
class Faults:
    """The faults active right now (set by the engine for one scenario's question, cleared after)."""
    active: set[str] = field(default_factory=set)
    slow_s: float = 8.0

    def on(self, name: str) -> bool:
        return name in self.active


@dataclass
class Blocked:
    host: str
    method: str
    path: str
    label: str
    at: float


class GuardTransport(httpx.AsyncBaseTransport):
    """Lets a request through only to an allowed host; anything else is refused and recorded."""

    def __init__(self, allowed_hosts: set[str], inner: httpx.AsyncBaseTransport | None = None, *,
                 label: str = "", blocked: list[Blocked] | None = None):
        self.allowed = {h.lower() for h in allowed_hosts if h}
        self.inner = inner or httpx.AsyncHTTPTransport()
        self.label = label
        self.blocked = blocked if blocked is not None else []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        host = (request.url.host or "").lower()
        if host not in self.allowed:
            self.blocked.append(Blocked(host, request.method, request.url.path, self.label, time.time()))
            raise httpx.ConnectError(f"SIM_MODE: outbound call to {host or 'unknown host'} blocked", request=request)
        return await self.inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self.inner.aclose()


class FaultTransport(httpx.AsyncBaseTransport):
    """Injects `<name>_down`, `<name>_slow`, `<name>_error` and `<name>_402` when the scenario has them on."""

    def __init__(self, name: str, faults: Faults, inner: httpx.AsyncBaseTransport):
        self.name = name
        self.faults = faults
        self.inner = inner

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        on = self.faults.on
        if on(self.name + "_down"):
            raise httpx.ConnectError(f"SIM fault: {self.name} down", request=request)
        if on(self.name + "_402"):
            return httpx.Response(402, json={"error": "Payment Required (simulated)"}, request=request)
        if on(self.name + "_error"):
            return httpx.Response(500, json={"error": "simulated server error"}, request=request)
        if on(self.name + "_slow"):
            await asyncio.sleep(self.faults.slow_s)
        return await self.inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self.inner.aclose()


def host_of(url: str) -> str:
    try:
        return (httpx.URL(url).host or "").lower() if url else ""
    except Exception:
        return ""
