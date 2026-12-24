"""HTTP and WebSocket entrypoint. The phone talks only to this process."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import itertools
import json
import logging
import secrets
import time
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from pump_assistant.auth import DeviceAuth, read_device_cookie, sign_device
from pump_assistant.config import Settings
from pump_assistant.db import Database
from pump_assistant.latency import LatencyLog
from pump_assistant import argos_request, checklog, fallback, learning
from pump_assistant.reply_guard import FALLBACK as GUARD_FALLBACK
from pump_assistant.reply_guard import READ_ONLY_AGAIN
from pump_assistant.library_index import Library
from pump_assistant.local_ai import _said as said_on_thread
from pump_assistant.local_ai import (HOLDING_LINE, STILL_WAITING, LocalAI, LocalAIError, answer_question,
                                     prime_question, wants_pump_manager, without_holding_line)
from pump_assistant.notes import NoteLedger
from pump_assistant.pumps_api import DisallowedAction, PumpsClient, PumpsError, PumpsNoAnswer, UpstreamAuthError
from pump_assistant.realtime import REALTIME_IMAGE_FINDING, VoiceRefused, XAIConnection
from pump_assistant.property import load_property
from pump_assistant.scada import NETBITER_CREDENTIALS_NOTE, StationWatcher, build_scada, stations_for
from pump_assistant.session import VoiceSession
from pump_assistant.speech import LocalVoice, Speech, XaiVoice, SpeechError, clean as clean_speech, media_type
from pump_assistant.vision import build_vision

ARGOS_VISIT_S = 4 * 3600  # an Argos request made again within this long is the same visit asking again

log = logging.getLogger("pump_assistant")

SAVE_WAIT_S = 3.0  # how long a new question waits for the job's last answer to be saved
SAVE_FLUSH_S = 8.0  # how long a shutdown waits for saves still going out
SAVE_FAILED = "I couldn't save that to the job card. Please note it yourself or tell the office."
OFFICE_UNREACHED = "I couldn't reach the office just now, so call them if it's urgent; your question is saved on the job."
QWEN_AND_OFFICE_DOWN = ("I'm having trouble thinking right now, and I couldn't reach the office either, so call the "
                        "office if it's urgent. While you wait: shut it off and lock out if anything looks unsafe, "
                        "then check the water level, the intake screen, the breaker and the pressure gauge.")


def _secret(settings: Settings) -> str:
    if settings.session_secret:
        return settings.session_secret
    path = settings.data_dir / "session_secret"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    value = secrets.token_hex(32)
    path.write_text(value)
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return value


def create_app(
    settings: Settings | None = None,
    *,
    pumps_transport=None,
    vision_transport=None,
    realtime_factory=None,
    speech_synth=None,
    local_tts_transport=None,
    premium_tts_transport=None,
    local_scada_transport=None,
    local_ai_transport=None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await asyncio.to_thread(app.state.library.rebuild)
        yield
        if app.state.save_tasks:  # a deploy mid-visit: let the last answers reach the job card first
            await asyncio.wait(set(app.state.save_tasks), timeout=SAVE_FLUSH_S)
        await app.state.pumps.aclose()
        await app.state.local_ai.aclose()
        if app.state.speech.local:
            await app.state.speech.local.aclose()
        if app.state.speech.premium:
            await app.state.speech.premium.aclose()
        await app.state.scada_watch.aclose()
        closer = getattr(app.state.vision, "aclose", None)
        if closer:
            await closer()

    app = FastAPI(title="Pump Assistant", docs_url=None, redoc_url=None, lifespan=lifespan)
    db = Database(settings.data_dir / "pump_assistant.sqlite")
    auth = DeviceAuth(db)
    auth.seed(settings.device_tokens)
    pumps = PumpsClient(settings.pumps_base_url, settings.pumps_api_key, transport=pumps_transport)
    vision = build_vision(settings, transport=vision_transport)
    local_ai = LocalAI(settings.local_ai_url, settings.local_ai_key, settings.local_ai_model,
                       timeout_s=settings.local_ai_timeout_s, image_edge=settings.local_ai_image_edge,
                       transport=local_ai_transport)
    app.state.settings = settings
    app.state.db = db
    app.state.auth = auth
    app.state.secret = _secret(settings)
    app.state.pumps = pumps
    app.state.vision = vision
    app.state.local_ai = local_ai
    app.state.scada = build_scada(
        settings.scada_provider, pumps, stale_minutes=settings.scada_snapshot_stale_minutes
    )
    app.state.library = Library(settings.pump_library_dir, settings.data_dir / "library.sqlite")
    app.state.ledger = NoteLedger(db, pumps, settings.data_dir / "photo_stubs")
    app.state.latency = LatencyLog(db)
    local_voice = (LocalVoice(settings.local_tts_url, settings.local_tts_key, settings.local_tts_voice,
                              audio_format=settings.local_tts_format, speed=settings.local_tts_speed,
                              transport=local_tts_transport) if settings.local_tts_url else None)
    premium_voice = (XaiVoice(settings.xai_base_url, settings.xai_api_key, settings.xai_tts_voice,
                              transport=premium_tts_transport)
                     if settings.premium_tts == "xai" and settings.xai_api_key else None)
    app.state.speech = speech = Speech(enabled=settings.tts_enabled, default=settings.tts_voice, synth=speech_synth,
                                       local=local_voice, premium=premium_voice, order=settings.tts_order,
                                       first_audio_s=settings.tts_first_audio_s)
    app.state.scada_watch = scada_watch = StationWatcher(settings.local_scada_url, settings.local_scada_key,
                                                         transport=local_scada_transport)
    job_stations: dict[int, tuple[float, list[str]]] = {}  # case_id -> (when, SCADA stations it matched)
    app.state.job_stations = job_stations

    def remember_stations(case_id: int, stations: list[str]) -> None:
        job_stations[int(case_id)] = (time.monotonic(), stations)
        while len(job_stations) > 500:
            job_stations.pop(next(iter(job_stations)))

    async def stations_of(case_id: int) -> list[str]:
        """The SCADA stations a job matched (usually none), from the last 10 minutes or looked up once."""
        seen = job_stations.get(int(case_id))
        if seen and time.monotonic() - seen[0] < 600:
            return seen[1]
        loaded = await load_property(pumps, app.state.library, app.state.scada, case_id=int(case_id))
        stations = stations_for(loaded.get("scada"))
        remember_stations(case_id, stations)
        return stations

    async def file_argos_request(*, action: str, station: str, case_id: int, device_name: str,
                                 reason: str = "", again: bool = False) -> dict:
        """File one acknowledge/reset/start/stop for office approval. Returns {"say", "filed", "request"}.
        Nothing is done to a pump: Pump Manager acts only after Simon approves this one request."""
        what = argos_request.label(action)
        station = (station or "").strip()
        if not station and case_id > 0:
            try:
                found_stations = await stations_of(case_id)
            except Exception:  # the job's stations couldn't be read: ask rather than guess
                found_stations = []
            if len(found_stations) == 1:
                station = found_stations[0]
        if not station:
            return {"say": argos_request.WHICH_STATION.format(what=what), "filed": False, "request": None}
        try:
            saved = await pumps.request_argos_action(station=station, action=action, case_id=case_id or None,
                                                     device_name=device_name, reason=reason[:500])
        except DisallowedAction:
            return {"say": argos_request.SETPOINT_REPLY, "filed": False, "request": None}
        except PumpsError as exc:
            text = str(exc)
            if "station" in text.lower():
                say = f"I couldn't tell which station you mean. {text[:250]}"
            else:
                say = "I couldn't reach the office to file that request. Call the office."
            return {"say": say[:400], "filed": False, "request": None}
        req = (saved or {}).get("request") or {}
        say = argos_request.filed_reply(action, req.get("station") or station, bool((saved or {}).get("existing")),
                                        again)
        return {"say": say, "filed": True, "request": req, "existing": bool((saved or {}).get("existing"))}

    app.state.file_argos_request = file_argos_request

    app.state.probe = dict(REALTIME_IMAGE_FINDING)
    app.state.realtime_factory = realtime_factory or (lambda _resume=None: XAIConnection(settings))

    static = settings.static_dir
    if static.is_dir():
        app.mount("/static", StaticFiles(directory=static), name="static")

    def device_from(request: Request):
        header = request.headers.get("authorization") or ""
        token = header[7:].strip() if header.lower().startswith("bearer ") else ""
        found = auth.verify(token) if token else None
        if found:
            return found
        device_id = read_device_cookie(app.state.secret, request.cookies.get("pa_device"))
        if device_id is None:
            return None
        return auth.by_id(device_id)

    @app.get("/health")
    def health():
        return {
            "ok": True,
            "voice_configured": bool(settings.xai_api_key),
            "voice_enabled": settings.xai_voice_enabled,
            "pumps_configured": bool(settings.pumps_api_key),
            "vision_provider": vision.provider,
            "vision_model": vision.model,
            "local_ai_configured": local_ai.configured,
            "local_ai_model": local_ai.model if local_ai.configured else "",
            "local_voice_configured": bool(app.state.speech.local),
            "premium_voice_configured": bool(app.state.speech.premium),
            "tts_order": list(app.state.speech.order),
            "local_scada_configured": bool(settings.local_scada_url and settings.local_scada_key),
            "scada_provider": app.state.scada.name,
            "scada_read_only": True,
            "library": app.state.library.status,
            "realtime_image_input": app.state.probe,
        }

    def _asset_version() -> str:
        digest = hashlib.sha1()
        for name in ("app.js", "app.css"):
            try:
                digest.update((static / name).read_bytes())
            except OSError:
                pass
        return digest.hexdigest()[:10]

    @app.get("/")
    def index():
        # The page names this build's app.js and app.css, so a phone never runs an old copy after an update.
        try:
            html = (static / "index.html").read_text()
        except OSError:
            return FileResponse(static / "index.html")
        version = _asset_version()
        html = html.replace("/static/app.js\"", f"/static/app.js?v={version}\"")
        html = html.replace("/static/app.css\"", f"/static/app.css?v={version}\"")
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})

    @app.get("/dashboard")
    def dashboard():
        return FileResponse(static / "dashboard.html")

    @app.post("/api/login")
    async def login(request: Request):
        body = await request.json()
        found = auth.verify(str(body.get("token") or ""))
        if not found:
            return JSONResponse({"error": "Unknown device"}, status_code=401)
        secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
        response = JSONResponse({"ok": True, "name": found["name"]})
        response.set_cookie(
            "pa_device",
            sign_device(app.state.secret, found["id"]),
            httponly=True,
            samesite="lax",
            secure=secure,
            max_age=60 * 60 * 24 * 180,
            path="/",
        )
        return response

    @app.get("/api/me")
    def me(request: Request):
        found = device_from(request)
        if not found:
            return JSONResponse({"error": "Unknown device"}, status_code=401)
        response = JSONResponse({"name": found["name"]})
        if not read_device_cookie(app.state.secret, request.cookies.get("pa_device")):
            # Phones signed in before the cookie existed get it now (Andrew's voice stream needs it).
            secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
            response.set_cookie("pa_device", sign_device(app.state.secret, found["id"]), httponly=True,
                                samesite="lax", secure=secure, max_age=60 * 60 * 24 * 180, path="/")
        return response

    @app.get("/api/config")
    def config():
        return {
            "voice_enabled": settings.xai_voice_enabled,
            "tts": {"enabled": speech.enabled, "default": speech.default, "voices": speech.voices()},
            "watch_interval_s": settings.watch_interval_s,
            "audio_rate_browser": 24000,
            "audio_rate_glasses": 16000,
            "vision_provider": vision.provider,
            "vision_model": vision.model,
            "scada_provider": app.state.scada.name,
            "photo_interval_s": settings.photo_interval_s,
            "photo_review_recent": settings.photo_review_recent,
            "photo_dup_threshold": settings.photo_dup_threshold,
        }

    @app.get("/api/latency")
    def latency(request: Request):
        if not device_from(request):
            return JSONResponse({"error": "Unknown device"}, status_code=401)
        return {"turns": app.state.latency.recent(), "stats": app.state.latency.stats()}

    @app.get("/api/properties")
    async def properties(request: Request, q: str = ""):
        if not device_from(request):
            return JSONResponse({"error": "Unknown device"}, status_code=401)
        jobs = []
        error = ""
        try:
            payload = await pumps.search_jobs(q)
            jobs = (payload or {}).get("jobs") or []
        except UpstreamAuthError:
            error = "Pumps rejected the key"
        except PumpsError as exc:
            error = str(exc)[:200]
        sites = app.state.library.site_equipment(q).get("results", []) if q.strip() else []
        return {"jobs": jobs[:20], "sites": sites[:8], "error": error}

    @app.get("/api/property")
    async def property_load(request: Request, case_id: int | None = None, q: str = ""):
        """Load one property over HTTPS: the job card, equipment notes, and one read-only SCADA check.

        This is what picking a property on the phone does whether or not voice is on, so Photos,
        Ask Pump Manager and Visit done work without the voice socket. Reads only; nothing is saved.
        """
        if not device_from(request):
            return JSONResponse({"error": "Unknown device"}, status_code=401)
        if not case_id and not q.strip():
            return JSONResponse({"error": "Give case_id or q"}, status_code=400)
        loaded = await load_property(pumps, app.state.library, app.state.scada, case_id=case_id, query=q)
        if loaded.get("case_id"):
            stations = stations_for(loaded.get("scada"))
            remember_stations(loaded["case_id"], stations)
            scada_watch.fire("watch", stations, ttl_seconds=300)  # only jobs with a SCADA station
        return {key: loaded[key] for key in ("title", "case_id", "job", "equipment", "scada", "error")}

    def _case_from(body) -> int:
        try:
            return int((body or {}).get("case_id") or 0) if isinstance(body, dict) else 0
        except (TypeError, ValueError):
            return 0

    async def _json_body(request: Request):
        try:  # sendBeacon posts a Blob, so don't insist on the content type
            return json.loads((await request.body()) or b"{}")
        except ValueError:
            return None

    flag_tasks: set[asyncio.Task] = set()
    flag_throttle = learning.Throttle(600)

    async def _send_flag(kind: str, case_id: int, question: str, answer: str, detail: str, device_name: str,
                         heard: bool) -> None:
        try:
            if heard and case_id > 0 and not answer:  # what the tech was reacting to: the last answer they heard
                thread = await pumps.job_thread(case_id)
                messages = ((thread or {}).get("thread") or thread or {}).get("messages") or []
                said = [m for m in messages if isinstance(m, dict) and m.get("role") == "manager"]
                answer = str(said[-1].get("text") or "") if said else ""
            await pumps.flag(kind=kind, case_id=case_id, question=question, answer=answer, detail=detail,
                             device_name=device_name)
        except Exception as exc:  # the report is a nice-to-have: never more than a log line
            log.info("Weak spot %s not reported (%s)", kind, type(exc).__name__)

    def flag_later(kind: str | None, *, case_id: int = 0, question: str = "", answer: str = "", detail: str = "",
                   device_name: str = "", heard: bool = False) -> None:
        """Report a moment that went badly, in the background (the tech never waits on it)."""
        if not kind:
            return
        task = asyncio.ensure_future(_send_flag(kind, int(case_id or 0), question or "", answer or "", detail or "",
                                                str(device_name or "")[:80], heard))
        flag_tasks.add(task)
        task.add_done_callback(flag_tasks.discard)

    app.state.flag_later = flag_later
    app.state.flag_tasks = flag_tasks  # the simulator waits on these to see which weak-spot flags fired

    @app.post("/api/client-log")
    async def client_log(request: Request):
        """What the phone's mic and voice did (listening, heard, errors, sent), so a question that never
        arrives can be traced. Short labels only; no secrets are ever sent here."""
        found = device_from(request)
        if not found:
            return JSONResponse({"error": "Unknown device"}, status_code=401)
        body = await _json_body(request)
        events = body.get("events") if isinstance(body, dict) else None
        case_id = _case_from(body)
        for item in (events if isinstance(events, list) else [])[:40]:
            if isinstance(item, dict):
                event = " ".join(str(item.get("e") or "").split())[:40]
                detail = " ".join(str(item.get("d") or "").split())[:200]
                log.info("Phone %s: +%ss %s %s", str(found.get("name") or "")[:40], str(item.get("t") or "")[:8],
                         event, detail)
                kind = learning.CLIENT_EVENTS.get(event)
                if kind and flag_throttle.ok((found.get("name"), kind)):
                    flag_later(kind, case_id=case_id, detail=(event + " " + detail).strip(),
                               device_name=found.get("name") or "")
        return {"ok": True}

    primes: dict[tuple[int, int], float] = {}  # (case_id, photo id) -> when the Mac was last asked to read it
    prime_tasks: set[asyncio.Task] = set()

    @app.post("/api/reviews/prime")
    async def prime_review(request: Request):
        """The tech started talking or typing a question: have the Mac read the job and newest photo now, in
        the background, so the answer only waits for the question's own words. Saves nothing anywhere."""
        if not device_from(request):
            return JSONResponse({"error": "Unknown device"}, status_code=401)
        body = await _json_body(request)
        case_id = _case_from(body)
        if case_id <= 0:
            return JSONResponse({"error": "Give case_id"}, status_code=400)
        try:
            ids = [int(i) for i in (body.get("photo_ids") or [])][-50:]
        except (TypeError, ValueError):
            return JSONResponse({"error": "photo_ids must be numbers"}, status_code=400)
        if not local_ai.configured or not settings.local_ai_prime:
            return {"primed": False}
        key = (case_id, ids[-1] if ids else 0)
        now = time.monotonic()
        if now - primes.get(key, -1e9) < 45:  # already read this job + photo
            return {"primed": "already"}
        primes[key] = now
        while len(primes) > 200:
            primes.pop(next(iter(primes)))
        task = asyncio.ensure_future(prime_question(
            local_ai, pumps=pumps, library=app.state.library, scada=app.state.scada, case_id=case_id,
            photo_ids=ids, max_photos=settings.local_ai_photos))
        prime_tasks.add(task)
        task.add_done_callback(prime_tasks.discard)
        return {"primed": "started"}

    briefs: dict[int, float] = {}  # case_id -> when this server last asked the Office for its briefing

    @app.post("/api/briefing")
    async def ask_for_briefing(request: Request):
        """The tech picked a job (usually on the way there): ask Pump Manager for a pre-arrival briefing, so it
        looks over the manuals, Jobber history, past problems and SCADA before anyone is waiting on it. The
        Office keeps one per job per 12 hours, so a reload or a second tech doesn't ask twice."""
        found = device_from(request)
        if not found:
            return JSONResponse({"error": "Unknown device"}, status_code=401)
        case_id = _case_from(await _json_body(request))
        if case_id <= 0:
            return JSONResponse({"error": "Give case_id"}, status_code=400)
        if not settings.pre_arrival_briefing:
            return {"briefing": "off"}
        now = time.monotonic()
        if now - briefs.get(case_id, -1e9) < 600:
            return {"briefing": "already"}
        briefs[case_id] = now
        while len(briefs) > 500:
            briefs.pop(next(iter(briefs)))
        try:
            saved = await pumps.request_review(case_id=case_id, request_type="brief", question="", photo_ids=[],
                                               device_name=found["name"])
        except (PumpsError, DisallowedAction, ValueError, TypeError) as exc:
            briefs.pop(case_id, None)  # try again next time the job is picked
            log.warning("Briefing for job %s not asked (%s)", case_id, type(exc).__name__)
            return JSONResponse({"error": "Pump Manager couldn't be asked for a briefing just now"}, status_code=502)
        review = (saved or {}).get("review") or {}
        webhook = (saved or {}).get("webhook")
        log.info("Briefing for job %s: %s (webhook %s)", case_id,
                 "already asked" if review.get("existing") else "asked", webhook)
        return {"briefing": "answered" if review.get("status") == "answered" else
                ("already" if review.get("existing") else "requested"),
                "review_id": review.get("id"), "webhook": webhook}

    @app.post("/api/scada/watch")
    async def scada_watch_route(request: Request):
        """Heartbeat while the tech is on a job: keep its SCADA station fresh on the Mac mini (read only).
        Jobs with no SCADA station send nothing to the Mac."""
        if not device_from(request):
            return JSONResponse({"error": "Unknown device"}, status_code=401)
        case_id = _case_from(await _json_body(request))
        if case_id <= 0:
            return JSONResponse({"error": "Give case_id"}, status_code=400)
        if not scada_watch.configured:
            return {"watching": [], "configured": False}
        try:
            stations = await stations_of(case_id)
        except Exception as exc:  # the Office is slow or down: the watcher just isn't asked this time
            log.warning("SCADA watch: could not look up job %s (%s)", case_id, type(exc).__name__)
            stations = []
        scada_watch.fire("watch", stations, ttl_seconds=300)
        return {"watching": stations, "configured": True}

    @app.post("/api/scada/unwatch")
    async def scada_unwatch_route(request: Request):
        """The tech left the job (picked another, or closed the page): stop keeping its station fresh."""
        if not device_from(request):
            return JSONResponse({"error": "Unknown device"}, status_code=401)
        case_id = _case_from(await _json_body(request))
        seen = job_stations.get(case_id)
        stations = seen[1] if seen else []
        scada_watch.fire("unwatch", stations)
        return {"unwatched": stations}

    @app.get("/api/directory")
    async def directory(request: Request):
        """Every client, property and pump the phone can pick from, for typed search on the confirm screen.

        Read-only: the open-job list and the Pumps site list, both already on the allowlist. The phone
        matches typos and partial names itself. Picking from this list never saves a GPS pin.
        """
        if not device_from(request):
            return JSONResponse({"error": "Unknown device"}, status_code=401)

        async def read(call):
            try:
                return await call, ""
            except UpstreamAuthError:
                return None, "Pumps rejected the key"
            except PumpsError as exc:
                return None, str(exc)[:200]

        (jobs_payload, jobs_error), (sites_payload, sites_error) = await asyncio.gather(
            read(pumps.search_jobs("")), read(pumps.sites()))
        pumps_by_case: dict[int, dict] = {}
        others: list[dict] = []
        for job in (jobs_payload or {}).get("jobs") or []:
            if not isinstance(job, dict) or not str(job.get("id") or "").isdigit():
                continue
            prop = job.get("property") if isinstance(job.get("property"), dict) else {}
            pumps_by_case[int(job["id"])] = {
                "case_id": int(job["id"]),
                "client_name": str(job.get("client_name") or job.get("account_name") or ""),
                "account_name": str(job.get("account_name") or ""),
                "address": str(job.get("site") or prop.get("label") or ""),
                "pump_name": str(job.get("title") or ""),
                "pinned": False,
            }
        for site in (sites_payload or {}).get("sites") or []:
            if not isinstance(site, dict):
                continue
            case_id = site.get("case_id")
            entry = {
                "case_id": int(case_id) if str(case_id or "").isdigit() else None,
                "client_name": str(site.get("client_name") or ""),
                "account_name": "",
                "address": str(site.get("address") or ""),
                "pump_name": str(site.get("pump_name") or ""),
                "pinned": site.get("source") == "tech",
            }
            known = pumps_by_case.get(entry["case_id"]) if entry["case_id"] else None
            if known:
                known["pinned"] = entry["pinned"]
                known["address"] = known["address"] or entry["address"]
                known["client_name"] = known["client_name"] or entry["client_name"]
            elif entry["case_id"] is None:
                # A maintenance property with no open job. Shown so the tech knows it exists, not pickable.
                others.append(entry)
            # A site whose job is closed is left out: photos go on open jobs.
        error = jobs_error or sites_error
        return {"pumps": list(pumps_by_case.values()) + others, "error": error if not pumps_by_case else ""}

    @app.post("/api/locate")
    async def locate(request: Request):
        """Match the phone's current fix to a pump. Nothing is stored here (no location trail)."""
        if not device_from(request):
            return JSONResponse({"error": "Unknown device"}, status_code=401)
        body = {}
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}
        lat, lng = body.get("lat"), body.get("lng", body.get("lon"))
        base = {"matched": False, "hook": "gps_jobber_visit", "job": None, "alternatives": [], "sites": []}
        if lat is None or lng is None:
            base["message"] = "Location is off. Search for the job, then confirm it."
            return base
        try:
            found = await pumps.locate(float(lat), float(lng))
        except Exception:
            base["message"] = "Could not match this spot. Search for the job."
            return base
        if not isinstance(found, dict):
            base["message"] = "Could not match this spot. Search for the job."
            return base
        message = "Confirm this pump before photos are saved."
        if not found.get("matched"):
            message = "No pump pin is close. Pick the job, then confirm it."
        return {**base, **found, "hook": "gps_jobber_visit", "message": message}

    def _device(request: Request):
        return device_from(request)

    @app.post("/api/photos")
    async def post_photo(request: Request):
        found = _device(request)
        if not found:
            return JSONResponse({"error": "Unknown device"}, status_code=401)
        body = await request.json()
        if not isinstance(body, dict):
            return JSONResponse({"error": "Photo was empty"}, status_code=400)
        try:
            result = await pumps.upload_photo(
                case_id=int(body.get("case_id") or 0),
                content_base64=str(body.get("jpeg_base64") or body.get("content_base64") or ""),
                caption=str(body.get("caption") or ""),
                device_name=found["name"],
                source=str(body.get("source") or "tap"),
                lat=body.get("lat"),
                lng=body.get("lng"),
            )
        except (PumpsError, DisallowedAction, ValueError, TypeError) as exc:
            return JSONResponse({"error": str(exc)[:300]}, status_code=400)
        return result

    @app.get("/api/photos")
    async def get_photos(request: Request, case_id: int = 0):
        if not _device(request):
            return JSONResponse({"error": "Unknown device"}, status_code=401)
        try:
            return await pumps.job_photos(case_id)
        except (PumpsError, DisallowedAction, ValueError) as exc:
            return JSONResponse({"error": str(exc)[:300]}, status_code=400)

    @app.get("/api/thread")
    async def get_thread(request: Request, case_id: int = 0):
        if not _device(request):
            return JSONResponse({"error": "Unknown device"}, status_code=401)
        try:
            payload = await pumps.job_thread(case_id)
        except (PumpsError, DisallowedAction, ValueError) as exc:
            return JSONResponse({"error": str(exc)[:300]}, status_code=400)  # the phone keeps the thread it has
        held = unsaved_answers.get(int(case_id or 0))
        if not held:
            return payload
        thread = payload.get("thread") if isinstance(payload, dict) and isinstance(payload.get("thread"), dict) else payload
        if not isinstance(thread, dict):
            return payload
        messages = list(thread.get("messages") or [])
        if not any(isinstance(m, dict) and m.get("role") == "manager" and m.get("text") == held.get("text")
                   for m in messages):
            messages.append(held)
            thread = {**thread, "messages": messages}
            if isinstance(payload, dict) and isinstance(payload.get("thread"), dict):
                return {**payload, "thread": thread}
            return thread
        unsaved_answers.pop(int(case_id or 0), None)
        return payload

    unsaved_answers: dict[int, dict] = {}  # job -> the last answer the Office hasn't stored yet
    save_tasks: set[asyncio.Task] = set()
    app.state.save_tasks = save_tasks
    app.state.unsaved_answers = unsaved_answers
    last_save: dict[int, asyncio.Task] = {}  # job -> its newest save, so one job's saves land in order
    held_ids = itertools.count(1)

    def hold_unsaved(case_id: int, text: str) -> None:
        # It needs an id of its own: the phone tells answers it has read aloud from new ones by id.
        unsaved_answers[case_id] = {"id": f"unsaved-{next(held_ids)}", "role": "manager", "text": text,
                                    "source": "local_ollama", "saved": False}

    async def saves_landed(case_id: int) -> None:
        """A quick next question waits briefly for the last answer to reach the thread the model reads."""
        task = last_save.get(case_id)
        if task and not task.done():
            await asyncio.wait({task}, timeout=SAVE_WAIT_S)

    async def persist_local_answer(*, case_id: int, request_type: str, asked: str, ids: list[int],
                                   device_name: str, answer: str, handoff: bool, question: str,
                                   already_saved: dict | None = None, after: asyncio.Task | None = None) -> None:
        """Write the question and the fast answer to the Office. Retries once; never drops the spoken answer."""
        if after and not after.done():
            await asyncio.wait({after})
        started = time.monotonic()
        saved = already_saved
        last_exc: Exception | None = None
        for _attempt in range(2):
            try:
                if saved is None:
                    saved = await pumps.request_review(case_id=case_id, request_type=request_type, question=asked,
                                                       photo_ids=ids, device_name=device_name, notify=handoff)
                review_id = int(((saved or {}).get("review") or {}).get("id") or 0)
                await pumps.reply_as_local_ai(case_id=case_id, review_id=review_id, text=answer, interim=handoff)
                unsaved_answers.pop(case_id, None)
                save_ms = (time.monotonic() - started) * 1000
                log.info("Office save job %s in %d ms", case_id, int(save_ms))
                app.state.latency.record(kind="save", provider="office", model="", hops={"office_save_ms": save_ms})
                return
            except PumpsNoAnswer as exc:  # it may have landed: sending it again could put it on the job twice
                last_exc = exc
                break
            except Exception as exc:  # nothing else is waiting on this task, so nothing may end it quietly
                last_exc = exc
                if already_saved is None and saved is not None and not ((saved or {}).get("review") or {}).get("id"):
                    saved = None  # the review itself didn't land: ask again
        log.warning("Answer for job %s not saved (%s)", case_id, type(last_exc).__name__)
        hold_unsaved(case_id, answer)
        flag_later("error", case_id=case_id, question=question, answer=answer,
                   detail="answer not saved: " + type(last_exc).__name__, device_name=device_name)

    def save_later(*, case_id: int, **kwargs) -> None:
        task = asyncio.ensure_future(persist_local_answer(case_id=case_id, after=last_save.get(case_id), **kwargs))
        last_save[case_id] = task
        save_tasks.add(task)

        def finished(done: asyncio.Task) -> None:
            save_tasks.discard(done)
            if last_save.get(case_id) is done:
                last_save.pop(case_id, None)

        task.add_done_callback(finished)

    argos_filed: dict[int, list[dict]] = {}  # per job: the Argos requests filed on this visit
    argos_wanted: dict[int, float] = {}  # per job: when an Argos action was last asked for
    fallbacks: dict[int, dict] = {}  # per job: what the fallback has said during this outage of the model

    def already_filed(case_id: int, want: dict) -> bool:
        """This visit already sent the office the same action (at the same station, or none named this time)."""
        recent = [f for f in argos_filed.get(case_id, []) if time.monotonic() - f["at"] < ARGOS_VISIT_S]
        argos_filed[case_id] = recent
        name = " ".join(want["station"].lower().split())
        return any(f["action"] == want["action"] and (not name or any(name in n or n in name for n in f["names"]))
                   for f in recent)

    async def spoken_fallback(case_id: int, told: bool, question: str, argos_again: bool = False) -> str:
        """The rule-based answer while the model is down, from the tech's own facts on this visit."""
        lines, equipment = [], ""
        try:
            lines, _ = said_on_thread(await asyncio.wait_for(pumps.job_thread(case_id), 4))
        except Exception as exc:
            log.info("Fallback for job %s without the thread (%s)", case_id, type(exc).__name__)
        try:
            prop = await asyncio.wait_for(load_property(pumps, app.state.library, app.state.scada,
                                                        case_id=case_id), 4)
            job = prop.get("job") or {}
            equipment = " ".join(str(x or "") for x in (job.get("pump_name"), job.get("title"), prop.get("title"),
                                                        str(prop.get("context") or "")[:1200]))
        except Exception as exc:
            log.info("Fallback for job %s without the job card (%s)", case_id, type(exc).__name__)
        text = fallback.reply(fallbacks.setdefault(case_id, {}), told, question, lines, equipment)
        if argos_request.wants_setpoint_change(question):  # the refusal still comes first
            text = fallback.with_lead(argos_request.SETPOINT_REPLY, text)
        elif argos_again:
            text = fallback.with_lead(READ_ONLY_AGAIN, text)
        return text

    @app.post("/api/reviews")
    async def post_review(request: Request):
        found = _device(request)
        if not found:
            return JSONResponse({"error": "Unknown device"}, status_code=401)
        body = await request.json()
        if not isinstance(body, dict):
            return JSONResponse({"error": "Nothing to send"}, status_code=400)
        ids = []
        for item in body.get("photo_ids") or []:
            try:
                ids.append(int(item))
            except (TypeError, ValueError):
                continue
        try:
            case_id = int(body.get("case_id") or 0)
            request_type = str(body.get("request_type") or "")
            question = str(body.get("question") or "")
        except (ValueError, TypeError) as exc:
            return JSONResponse({"error": str(exc)[:300]}, status_code=400)
        argos_again = False
        await saves_landed(case_id)
        if request_type in ("ask", "followup") and case_id > 0:
            # The tech had to say it again, or corrected the answer: worth a look in the weekly report.
            flag_later(learning.kind_of(question), case_id=case_id, question=question, device_name=found["name"],
                       heard=True)
        if request_type in ("ask", "followup") and question.strip():
            # A setpoint change is refused; acknowledge/reset/start/stop is filed for office approval, never done.
            # With the local model up, the refusal goes in front of its answer and the diagnosis carries on.
            if argos_request.wants_setpoint_change(question) and not (local_ai.configured and case_id > 0):
                return {"answered": True, "handoff": False, "argos": True, "filed": False,
                        "message": {"text": argos_request.SETPOINT_REPLY}}
            want = argos_request.wants_argos_action(question)
            if want and case_id > 0:
                argos_wanted[case_id] = time.monotonic()
            argos_again = bool(want) and case_id > 0 and already_filed(case_id, want)
            if argos_again and not local_ai.configured:
                step = checklog.next_unchecked([question], "")
                return {"answered": True, "handoff": False, "argos": True, "filed": False,
                        "message": {"text": f"{READ_ONLY_AGAIN} Next, {step}, and tell me what you see."}}
            if want and not argos_again:  # asked again on the same visit: not filed twice, and the visit moves on below
                filed = await file_argos_request(action=want["action"], station=want["station"], case_id=case_id,
                                                 device_name=found["name"], reason=question,
                                                 again=bool(argos_filed.get(case_id)))
                if filed["filed"] and case_id > 0:
                    names = {" ".join(str(n or "").lower().split())
                             for n in (want["station"], (filed["request"] or {}).get("station"))}
                    argos_filed.setdefault(case_id, []).append(
                        {"action": want["action"], "names": names - {""}, "at": time.monotonic()})
                return {"answered": True, "handoff": False, "argos": True, "filed": filed["filed"],
                        "request": filed["request"], "message": {"text": filed["say"]}}
        # Fast path: the office's own model answers a question in seconds. Visit done still goes to Pump
        # Manager, which files the visit. If the model fails, the tech still hears a spoken answer at once.
        local_failed = False
        asked_at = time.monotonic()
        mic_end_to_send_ms = body.get("mic_end_to_send_ms")
        if local_ai.configured and request_type in ("ask", "followup") and question.strip() and case_id > 0:
            try:
                if wants_pump_manager(question):  # asked for Pump Manager by name: no need to wait for Qwen
                    answer, stats = HOLDING_LINE, {"elapsed_ms": 0, "photos": 0, "stations": [], "handoff": True,
                                                   "summary": ""}
                else:
                    answer, stats = await answer_question(
                        local_ai, pumps=pumps, library=app.state.library, scada=app.state.scada,
                        case_id=case_id, question=question, photo_ids=ids, max_photos=settings.local_ai_photos,
                        argos_again=argos_again,
                        argos_asked=time.monotonic() - argos_wanted.get(case_id, -ARGOS_VISIT_S) < ARGOS_VISIT_S)
            except LocalAIError as exc:
                local_failed = True
                log.warning("Local AI failed for job %s (%s); falling back to Pump Manager", case_id, exc)
                flag_later("local_ai_failed", case_id=case_id, question=question, detail=str(exc)[:200],
                           device_name=found["name"])
            except Exception as exc:  # context gathering trouble: still never leave the tech without an answer
                local_failed = True
                log.warning("Local AI path failed for job %s (%s); falling back to Pump Manager",
                            case_id, type(exc).__name__)
                flag_later("local_ai_failed", case_id=case_id, question=question, detail=type(exc).__name__,
                           device_name=found["name"])
            else:
                handoff = bool(stats.get("handoff"))
                remember_stations(case_id, stats.get("stations") or [])
                scada_watch.fire("watch", stats.get("stations") or [], ttl_seconds=300)
                # Pump Manager gets the site, equipment, readings so far and the exact question with a hand-off.
                asked = question
                if handoff and stats.get("summary"):
                    asked = (question.strip() + "\n\nFor Pump Manager:\n" + stats["summary"])[:2000]
                saved = None
                # Hand-off wording depends on whether Pump Manager was actually told, so that one Office
                # call still happens before the phone hears the holding line. Easy answers go back at once.
                if handoff:
                    try:
                        saved = await pumps.request_review(case_id=case_id, request_type=request_type, question=asked,
                                                           photo_ids=ids, device_name=found["name"], notify=True)
                    except (PumpsError, DisallowedAction, ValueError, TypeError) as exc:
                        flag_later("error", case_id=case_id, question=question, answer=answer,
                                   detail="answer not saved: " + type(exc).__name__, device_name=found["name"])
                        text = QWEN_AND_OFFICE_DOWN if answer == GUARD_FALLBACK else (answer + " " + SAVE_FAILED)[:450]
                        speech.prepare(text)
                        hold_unsaved(case_id, text)
                        return {"answered": True, "handoff": False, "source": "local_ollama", "saved": False,
                                "webhook": "error", "elapsed_ms": stats["elapsed_ms"],
                                "message": {"text": text, "role": "manager"}}
                    if (saved or {}).get("webhook") != "sent":
                        handoff = False  # never "Pump Manager is working on it" when it wasn't told
                        if answer == GUARD_FALLBACK:
                            answer = QWEN_AND_OFFICE_DOWN
                        else:  # and never "let me check with Pump Manager" either
                            rest = without_holding_line(answer)
                            if rest == STILL_WAITING:
                                rest = "Tell me what you've found so far and I'll give you the next step."
                            answer = (OFFICE_UNREACHED + " " + rest)[:400]
                speech.prepare(answer)  # the voice starts as soon as the words are final
                save_later(case_id=case_id, request_type=request_type, asked=asked, ids=ids,
                           device_name=found["name"], answer=answer, handoff=handoff, question=question,
                           already_saved=saved)
                fallbacks.pop(case_id, None)  # the model is back: the next outage starts with the full line
                if handoff:
                    flag_later("handoff", case_id=case_id, question=question, answer=answer, device_name=found["name"])
                if stats["elapsed_ms"] > learning.SLOW_MS:
                    flag_later("slow", case_id=case_id, question=question, answer=answer,
                               detail=f"{stats['elapsed_ms']} ms", device_name=found["name"])
                log.info("Local AI %s job %s in %d ms with %d photo(s) (model %s)",
                         "handed to Pump Manager" if handoff else "answered", case_id, stats["elapsed_ms"],
                         stats["photos"], local_ai.model)
                return_ms = (time.monotonic() - asked_at) * 1000
                hops = {"gather_ms": stats.get("gather_ms"), "qwen_ms": stats.get("qwen_ms"),
                        "return_ms": return_ms}
                if isinstance(mic_end_to_send_ms, (int, float)):
                    hops["mic_end_to_send_ms"] = mic_end_to_send_ms
                app.state.latency.record(kind="ask", provider="local_ollama", model=local_ai.model, hops=hops)
                log.info("Ask return job %s in %d ms (gather %s, Qwen %s)", case_id, int(return_ms),
                         stats.get("gather_ms"), stats.get("qwen_ms"))
                webhook = (saved or {}).get("webhook") if handoff else "skipped"
                return {**(saved or {}), "webhook": webhook, "answered": True,
                        "handoff": handoff, "source": "local_ollama", "elapsed_ms": stats["elapsed_ms"],
                        "fixes": sorted(set(stats.get("fixes") or [])),
                        "message": {"text": answer, "role": "manager"}}
        try:
            saved = await pumps.request_review(
                case_id=case_id,
                request_type=request_type,
                question=question,
                photo_ids=ids,
                device_name=found["name"],
            )
        except (PumpsError, DisallowedAction, ValueError, TypeError) as exc:
            if local_failed:
                text = await spoken_fallback(case_id, False, question, argos_again)
                speech.prepare(text)
                return {"answered": True, "handoff": False, "source": "fallback", "webhook": "error", "saved": False,
                        "message": {"text": text, "role": "manager"}}
            return JSONResponse({"error": str(exc)[:300]}, status_code=400)
        if not local_failed:
            return saved
        # The model is down: a canned spoken answer now, honest about whether the office was told.
        told = (saved or {}).get("webhook") == "sent"
        text = await spoken_fallback(case_id, told, question, argos_again)
        speech.prepare(text)
        return {**(saved or {}), "answered": True, "handoff": told, "source": "fallback",
                "message": {"text": text, "role": "manager"}}

    @app.post("/api/argos-requests")
    async def post_argos_request(request: Request):
        """The phone asks the office to acknowledge/reset/start/stop one station. Filed for approval only."""
        found = _device(request)
        if not found:
            return JSONResponse({"error": "Unknown device"}, status_code=401)
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            return JSONResponse({"error": "Nothing to send"}, status_code=400)
        action = str(body.get("action") or "").strip().lower().replace(" ", "_")
        action = {"ack": "acknowledge_alarm", "acknowledge": "acknowledge_alarm"}.get(action, action)
        if action not in ("acknowledge_alarm", "reset", "start", "stop"):
            return JSONResponse({"error": argos_request.SETPOINT_REPLY, "say": argos_request.SETPOINT_REPLY},
                                status_code=400)
        try:
            case_id = int(body.get("case_id") or 0)
        except (TypeError, ValueError):
            return JSONResponse({"error": "case_id is a job number"}, status_code=400)
        filed = await file_argos_request(action=action, station=str(body.get("station") or "")[:120],
                                         case_id=max(case_id, 0), device_name=found["name"],
                                         reason=str(body.get("reason") or ""))
        return {"filed": filed["filed"], "request": filed["request"], "say": filed["say"]}

    @app.post("/api/speech")
    async def post_speech(request: Request):
        """Text -> MP3 in a natural voice. 503 means the phone should use its own voice."""
        if not _device(request):
            return JSONResponse({"error": "Unknown device"}, status_code=401)
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict) or not str(body.get("text") or "").strip():
            return JSONResponse({"error": "Nothing to read"}, status_code=400)
        try:
            audio = await speech.mp3(str(body.get("text")), str(body.get("voice") or ""))
        except SpeechError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        return Response(audio, media_type=media_type(audio), headers={"Cache-Control": "private, max-age=3600"})

    @app.get("/api/speech/stream")
    async def speech_stream(request: Request, text: str = "", voice: str = ""):
        """Andrew's voice as a stream: an <audio> element plays it while it is still being made. The phone's
        sign-in cookie is the auth, because an audio element can't send a header."""
        if not _device(request):
            return JSONResponse({"error": "Unknown device"}, status_code=401)
        if not speech.enabled:
            return JSONResponse({"error": "Natural voice is turned off"}, status_code=503)
        if not clean_speech(text):
            return JSONResponse({"error": "Nothing to read"}, status_code=400)
        done = speech.cached(text, voice)
        if done:
            return Response(done, media_type=media_type(done), headers={"Cache-Control": "private, max-age=3600"})
        chunks = speech.stream(text, voice)
        voice_started = time.monotonic()
        try:
            first = await chunks.__anext__()
        except (SpeechError, StopAsyncIteration) as exc:
            return JSONResponse({"error": str(exc) or "No audio"}, status_code=503)
        first_ms = (time.monotonic() - voice_started) * 1000
        provider = speech.source_of(text, voice) or ("microsoft" if speech.order[0] == "microsoft" else "mac")
        log.info("Voice first audio: provider=%s first_audio_ms=%d format=%s", provider, int(first_ms),
                 media_type(speech.cached(text, voice) or first))
        app.state.latency.record(kind="voice", provider=provider, model="",
                                 hops={"voice_first_audio_ms": first_ms})
        done = speech.cached(text, voice)
        if done:  # made whole (the Mac mini's voice): send it with its length, which iPhone plays at once
            await chunks.aclose()
            return Response(done, media_type=media_type(done), headers={"Cache-Control": "private, max-age=3600"})

        async def body():
            yield first
            async for chunk in chunks:
                yield chunk

        return StreamingResponse(body(), media_type="audio/mpeg", headers={"Cache-Control": "no-store"})

    @app.post("/api/steps")
    async def post_steps(request: Request):
        if not _device(request):
            return JSONResponse({"error": "Unknown device"}, status_code=401)
        body = await request.json()
        if not isinstance(body, dict):
            return JSONResponse({"error": "Nothing to tick"}, status_code=400)
        done = []
        for item in body.get("done") or []:
            try:
                done.append(int(item))
            except (TypeError, ValueError):
                continue
        try:
            return await pumps.tick_steps(
                case_id=int(body.get("case_id") or 0),
                message_id=int(body.get("message_id") or 0),
                done=done,
            )
        except (PumpsError, DisallowedAction, ValueError, TypeError) as exc:
            return JSONResponse({"error": str(exc)[:300]}, status_code=400)

    @app.post("/api/sites/confirm")
    async def confirm_site(request: Request):
        found = _device(request)
        if not found:
            return JSONResponse({"error": "Unknown device"}, status_code=401)
        body = await request.json()
        if not isinstance(body, dict):
            return JSONResponse({"error": "No location"}, status_code=400)
        try:
            return await pumps.confirm_pump_location(
                case_id=int(body.get("case_id") or 0),
                lat=float(body.get("lat")),
                lng=float(body.get("lng")),
                pump_name=str(body.get("pump_name") or ""),
                client_name=str(body.get("client_name") or ""),
                address=str(body.get("address") or ""),
                device_name=found["name"],
            )
        except (PumpsError, DisallowedAction, ValueError, TypeError) as exc:
            return JSONResponse({"error": str(exc)[:300]}, status_code=400)

    @app.get("/api/scada-setup")
    def scada_setup(request: Request):
        if not device_from(request):
            return JSONResponse({"error": "Unknown device"}, status_code=401)
        return {"provider": app.state.scada.name, "netbiter": NETBITER_CREDENTIALS_NOTE, "read_only": True}

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
        await ws.accept()
        try:
            raw = await ws.receive_json()
        except Exception:
            await ws.close(code=4400)
            return
        token = str(raw.get("token") or "")
        # A token that was sent and is wrong is a rejection. The cookie is only
        # a fallback when the phone did not send a token.
        if token:
            found = auth.verify(token)
        else:
            device_id = read_device_cookie(app.state.secret, ws.cookies.get("pa_device"))
            found = auth.by_id(device_id) if device_id is not None else None
        if not found:
            await ws.send_json({"type": "error", "error": "Unknown device", "code": "auth"})
            return
        if not settings.xai_voice_enabled:
            # Voice is off (XAI_VOICE_ENABLED=false): never call xAI. The phone should not have opened this.
            await ws.send_json({"type": "error", "error": "Voice is turned off.", "code": "voice_off"})
            await ws.close(code=4403)
            return
        session = VoiceSession(
            settings=settings,
            xai=app.state.realtime_factory(raw.get("conversation_id")),
            pumps=pumps,
            library=app.state.library,
            vision=vision,
            scada=app.state.scada,
            ledger=app.state.ledger,
            latency=app.state.latency,
            audio_rate=int(raw.get("audio_rate") or 24000),
            mic_profile=str(raw.get("mic_profile") or "browser"),
            resume_id=str(raw.get("conversation_id") or "") or None,
            argos_filer=file_argos_request,
            device_name=found["name"],
        )
        reader = None
        try:
            try:
                await session.start()
            except VoiceRefused as exc:
                log.error("voice connect refused (status %s): %s", exc.status, exc)
                await ws.send_json({"type": "error", "error": str(exc), "code": "voice", "fatal": exc.fatal})
                return
            except Exception:
                log.exception("voice connect failed")
                await ws.send_json({"type": "error", "error": "Voice did not connect. Trying again.", "code": "voice"})
                return
            await session.replay_keys(raw.get("replay_commits") or [])
            reader = asyncio.create_task(_xai_reader(session))
            while True:
                incoming = await _next_client(ws, session)
                if incoming is None:
                    continue
                if incoming["type"] == "websocket.disconnect":
                    break
                if incoming.get("text"):
                    await session.on_client_message(json.loads(incoming["text"]))
                elif incoming.get("bytes"):
                    await session.on_client_message({
                        "type": "audio",
                        "pcm_b64": base64.b64encode(incoming["bytes"]).decode("ascii"),
                        "rate": int(raw.get("audio_rate") or 24000),
                    })
        except Exception:
            log.exception("websocket ended")
        finally:
            await session.close()
            if reader is not None:
                reader.cancel()

    return app


async def _next_client(ws: WebSocket, session: VoiceSession):
    """Send queued server messages, then wait for the phone or another one.

    One task does both so a TestClient (and a slow phone) cannot deadlock a
    background writer against receive().
    """
    while True:
        while not session.out.empty():
            await ws.send_json(session.out.get_nowait())
        inbound = asyncio.create_task(ws.receive())
        outbound = asyncio.create_task(session.out.get())
        done, _pending = await asyncio.wait({inbound, outbound}, return_when=asyncio.FIRST_COMPLETED)
        if inbound not in done:
            await ws.send_json(outbound.result())
            inbound.cancel()
            continue
        if outbound in done:
            session.out.put_nowait(outbound.result())
        else:
            outbound.cancel()
        return inbound.result()


async def _xai_reader(session: VoiceSession) -> None:
    try:
        while not session.closed:
            event = await session.xai.recv()
            await session.on_xai_event(event)
    except asyncio.CancelledError:
        raise
    except Exception:
        await session.on_xai_down()


def app():
    """ASGI app. Uvicorn is started with --factory so import does not touch /data.

    SIM_MODE=1 starts the isolated simulator instead (pump_assistant/sim): fake Office, own data folder, no
    outbound calls except the configured models and voices."""
    import os

    if os.environ.get("SIM_MODE", "").strip().lower() in ("1", "true", "yes", "on"):
        from pump_assistant.sim.app import create_sim_app
        return create_sim_app()
    return create_app()
