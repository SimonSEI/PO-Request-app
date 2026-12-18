"""SIM_MODE=1: the Pump Assistant with a fake Office, its own data folder and the /sim API for an outside agent.

Isolation:
- The Office API is the in-memory FakeOffice (sim.office), so no call can reach the Office app, its database,
  lessons, fixes or weak spots, Jobber, Argos, the reply webhook, texting or email. Writes are recorded only.
- Every other HTTP client goes through GuardTransport: only the configured Qwen, the Mac's voice and (if set up)
  xAI's voice may be called. Microsoft's voice is a recording stand-in; the live xAI voice call (/ws) is off.
- Data lives in SIM_DATA_DIR (default DATA_DIR/sim), never the production folder. Production device tokens and
  the Office key are ignored.
- /sim/* needs `Authorization: Bearer <SIM_API_KEY>`. If SIM_API_KEY isn't set, a key is made once and kept in
  <sim data folder>/sim_api_key (chmod 600). The key is never logged.
"""
from __future__ import annotations

import dataclasses
import logging
import os
import secrets
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from pump_assistant.config import Settings
from pump_assistant.local_ai import LocalAI
from pump_assistant.sim.autorun import AutoRunner
from pump_assistant.sim.engine import SimEngine, SimError
from pump_assistant.sim.net import INFRA_FAULTS, Faults, FaultTransport, GuardTransport, host_of
from pump_assistant.sim.office import SIM_OFFICE_KEY, SIM_OFFICE_URL, FakeOffice
from pump_assistant.sim.scenario import load_dir
from pump_assistant.sim.store import SimStore
from pump_assistant.sim.world import World

log = logging.getLogger("pump_assistant.sim")

SCENARIOS_DIR = Path(__file__).resolve().parents[2] / "sim" / "scenarios"



def fake_mp3(text: str, ms_per_char: int = 65) -> bytes:
    """A silent but well-formed MP3 (MPEG-2 Layer III, 48 kbps, 24 kHz mono) about as long as reading the text,
    so the sim measures audio length the way the real voices produce it."""
    frame = bytes([0xFF, 0xF3, 0x64, 0xC4]) + bytes(140)  # 144 bytes = 24 ms
    frames = max(1, (len(text or "") * ms_per_char) // 24)
    return frame * frames

def _on(value: str | None, default: bool = False) -> bool:
    if value is None or not str(value).strip():
        return default
    return str(value).strip().lower() in ("1", "true", "yes", "on")


@dataclass
class SimConfig:
    data_dir: Path
    key_file: Path
    api_key: str
    autorun: bool
    autorun_pause_s: float
    autorun_hours: str
    tts: bool
    world_model: bool
    slow_s: float
    scenarios_dir: Path

    @classmethod
    def from_env(cls, env=None) -> "SimConfig":
        env = os.environ if env is None else env
        base = Path((env.get("DATA_DIR") or "/data").strip())
        data = Path((env.get("SIM_DATA_DIR") or "").strip() or base / "sim")
        if data.resolve() == base.resolve():
            raise RuntimeError("SIM_DATA_DIR must not be the production DATA_DIR")
        key_file = data / "sim_api_key"
        key = (env.get("SIM_API_KEY") or "").strip()
        if not key:
            key = _key_from_file(key_file)
        return cls(data_dir=data, key_file=key_file, api_key=key, autorun=_on(env.get("SIM_AUTORUN")),
                   autorun_pause_s=float(env.get("SIM_AUTORUN_PAUSE_S") or 20),
                   autorun_hours=(env.get("SIM_AUTORUN_HOURS") or "").strip(), tts=_on(env.get("SIM_TTS"), True),
                   world_model=_on(env.get("SIM_WORLD_MODEL"), True), slow_s=float(env.get("SIM_SLOW_S") or 8),
                   scenarios_dir=Path((env.get("SIM_SCENARIOS_DIR") or "").strip() or SCENARIOS_DIR))


def _key_from_file(path: Path) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    key = "sim_" + secrets.token_urlsafe(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(key + "\n")
    return key


def sim_settings(base: Settings, config: SimConfig) -> Settings:
    """The app's settings with every production link cut: fake Office, sim data folder, no devices, no live
    voice call, no SCADA watcher. Qwen, the Mac's voice and xAI's voice stay as configured."""
    return dataclasses.replace(
        base, data_dir=config.data_dir, pumps_base_url=SIM_OFFICE_URL, pumps_api_key=SIM_OFFICE_KEY,
        device_tokens="", session_secret="", xai_voice_enabled=False, local_scada_url="", local_scada_key="",
        scada_provider="pumps", pump_library_dir=base.pump_library_dir)


def allowed_hosts(settings: Settings) -> set[str]:
    hosts = {host_of(settings.local_ai_url), host_of(settings.local_tts_url)}
    if settings.premium_tts == "xai" and settings.xai_api_key:
        hosts.add(host_of(settings.xai_base_url))
    return {h for h in hosts if h}


def create_sim_app(*, base: Settings | None = None, config: SimConfig | None = None,
                   inner: dict[str, httpx.AsyncBaseTransport] | None = None) -> FastAPI:
    """inner: the real transports behind the guard, by name (qwen, mac_voice, xai_voice); tests pass mocks."""
    from pump_assistant.app import create_app

    config = config or SimConfig.from_env()
    settings = sim_settings(base or Settings.from_env(), config)
    inner = inner or {}
    faults = Faults(slow_s=config.slow_s)
    blocked: list = []
    allowed = allowed_hosts(settings)

    def guarded(name: str, label: str | None = None) -> GuardTransport:
        return GuardTransport(allowed, inner.get(name), label=label or name, blocked=blocked)

    office = FakeOffice(faults)
    microsoft_calls: list[str] = []

    async def microsoft(text: str, _voice: str) -> bytes:  # stand-in: Microsoft's service is never called
        if faults.on("microsoft_voice_down"):
            raise RuntimeError("simulated Microsoft voice outage")
        microsoft_calls.append(text[:80])
        return fake_mp3(text)

    def no_live_voice(*_args, **_kwargs):
        raise RuntimeError("The live xAI voice call is off in SIM_MODE")

    app = create_app(
        settings,
        pumps_transport=office.transport,
        local_ai_transport=FaultTransport("qwen", faults, guarded("qwen")),
        local_tts_transport=FaultTransport("mac_voice", faults, guarded("mac_voice")),
        premium_tts_transport=FaultTransport("xai_voice", faults, guarded("xai_voice")),
        vision_transport=guarded("vision"),
        local_scada_transport=guarded("scada_watch"),
        speech_synth=microsoft,
        realtime_factory=no_live_voice,
    )
    scenarios = load_dir(config.scenarios_dir)
    store = SimStore(config.data_dir / "sim.sqlite")
    world_ai = LocalAI(settings.local_ai_url, settings.local_ai_key, settings.local_ai_model,
                       timeout_s=settings.local_ai_timeout_s, transport=guarded("qwen", "qwen_world"))
    tech_ai = LocalAI(settings.local_ai_url, settings.local_ai_key, settings.local_ai_model,
                      timeout_s=settings.local_ai_timeout_s, transport=guarded("qwen", "qwen_tech"))
    engine = SimEngine(app, office=office, faults=faults, store=store, scenarios=scenarios,
                       world=World(world_ai, use_model=config.world_model), tts=config.tts, blocked=blocked)
    runner = AutoRunner(engine, tech_ai, pause_s=config.autorun_pause_s, hours=config.autorun_hours)
    app.state.sim = engine
    app.state.sim_runner = runner
    app.state.sim_office = office
    app.state.sim_faults = faults
    app.state.sim_blocked = blocked
    app.state.sim_microsoft = microsoft_calls
    app.state.sim_config = config
    log.info("SIM_MODE on: %d scenarios, data in %s, key in %s, outbound allowed to %s", len(scenarios),
             config.data_dir, "SIM_API_KEY" if os.environ.get("SIM_API_KEY") else config.key_file,
             ", ".join(sorted(allowed)) or "nothing")

    inner_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        async with inner_lifespan(application):
            if config.autorun:
                runner.start()
            try:
                yield
            finally:
                await runner.stop()
                await engine.aclose()
                await world_ai.aclose()
                await tech_ai.aclose()

    app.router.lifespan_context = lifespan
    _routes(app, engine, runner, config)
    return app


def _routes(app: FastAPI, engine: SimEngine, runner: AutoRunner, config: SimConfig) -> None:
    def authorized(request: Request) -> bool:
        header = request.headers.get("authorization") or ""
        token = header[7:].strip() if header.lower().startswith("bearer ") else ""
        return bool(token) and secrets.compare_digest(token.encode(), config.api_key.encode())

    async def body_of(request: Request) -> dict:
        try:
            data = await request.json()
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def guard(handler):
        async def wrapped(request: Request):
            if not authorized(request):
                return JSONResponse({"error": "Bearer SIM_API_KEY required"}, status_code=401)
            try:
                return await handler(request)
            except SimError as exc:
                return JSONResponse({"error": str(exc)}, status_code=exc.status)
        wrapped.__name__ = handler.__name__
        return wrapped

    @guard
    async def cases(request: Request):
        status = request.query_params.get("status") or "open"
        if status not in ("open", "solved", "unsolved", "all"):
            raise SimError("status is open, solved, unsolved or all")
        listed = engine.cases(status, request.query_params.get("source"))
        return {"cases": listed, "count": len(listed)}

    @guard
    async def session(request: Request):
        body = await body_of(request)
        return await engine.start(str(body.get("case_id") or ""), tag=str(body.get("tag") or ""))

    @guard
    async def ask(request: Request):
        body = await body_of(request)
        return await engine.ask(str(body.get("session_id") or ""), str(body.get("text") or ""),
                                body.get("photo_ids"))

    @guard
    async def act(request: Request):
        body = await body_of(request)
        return await engine.act(str(body.get("session_id") or ""), str(body.get("action") or ""))

    @guard
    async def end(request: Request):
        body = await body_of(request)
        return await engine.end(str(body.get("session_id") or ""), body.get("tech_verdict"))

    @guard
    async def report(request: Request):
        try:
            hours = float(request.query_params.get("hours") or 0)
        except ValueError:
            raise SimError("hours is a number") from None
        since = time.time() - hours * 3600 if hours > 0 else 0.0
        source = request.query_params.get("source") or None
        tag = request.query_params.get("tag") or None
        return {**engine.report(since=since, source=source, tag=tag),
                "autorun": {"on": runner.running, "played_since_start": runner.played,
                            "hours": config.autorun_hours or "any time", "playing_now": runner.allowed_now()}}

    @guard
    async def transcript(request: Request):
        found = engine.transcript(request.path_params["session_id"])
        if not found:
            raise SimError("No such session", 404)
        return found

    @guard
    async def info(_request: Request):
        return {"sim_mode": True, "scenarios": len(engine.scenarios), "infra_faults": INFRA_FAULTS,
                "autorun": runner.running, "tts": config.tts, "world_model": bool(engine.world.local)}

    app.add_api_route("/sim/cases", cases, methods=["GET"])
    app.add_api_route("/sim/session", session, methods=["POST"])
    app.add_api_route("/sim/ask", ask, methods=["POST"])
    app.add_api_route("/sim/act", act, methods=["POST"])
    app.add_api_route("/sim/end", end, methods=["POST"])
    app.add_api_route("/sim/report", report, methods=["GET"])
    app.add_api_route("/sim/session/{session_id}", transcript, methods=["GET"])
    app.add_api_route("/sim/info", info, methods=["GET"])
