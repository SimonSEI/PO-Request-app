"""One voice call: the phone's socket on one side, xAI realtime on the other.

Writes are decided here, not by the model. Camera frames go to the vision
provider and come back as text. The realtime socket is not sent an image.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
import uuid
from typing import Any, Awaitable, Callable

from pump_assistant.argos_request import SETPOINT_REPLY
from pump_assistant.audio import choose_input_rate, prepare_input_audio
from pump_assistant.confirm import Confirmation
from pump_assistant.latency import ClockOffset, LatencyLog
from pump_assistant.library_index import Library
from pump_assistant.notes import NoteLedger
from pump_assistant.prompt import build_instructions
from pump_assistant.pumps_api import ARGOS_ACTIONS, DisallowedAction, PumpsClient, PumpsError, UpstreamAuthError
from pump_assistant.realtime import force_message, function_output, response_create, session_update, user_text
from pump_assistant.property import load_property
from pump_assistant.scada import ScadaProvider
from pump_assistant.tools import TOOL_NAMES
from pump_assistant.vision import FrameGate, VisionError, VisionProvider, VisionRequest

log = logging.getLogger("pump_assistant.session")

MAX_JPEG = 180_000
LOOK_INSTRUCTIONS = (
    "Answer using only the look tool result in this turn. "
    "If it does not show the answer, say so. Do not claim you can see the scene."
)
WATCH_INSTRUCTIONS = (
    "One short sentence about the camera change in the latest user message. "
    "Do not add measurements that are not in that message."
)


class VoiceSession:
    def __init__(
        self,
        *,
        settings,
        xai,
        pumps: PumpsClient,
        library: Library,
        vision: VisionProvider,
        scada: ScadaProvider,
        ledger: NoteLedger,
        latency: LatencyLog,
        audio_rate: int = 24000,
        mic_profile: str = "browser",
        resume_id: str | None = None,
        clock: Callable[[], float] | None = None,
        argos_filer: Callable[..., Awaitable[dict]] | None = None,
        device_name: str = "",
    ):
        self.settings = settings
        self.xai = xai
        self.pumps = pumps
        self.library = library
        self.vision = vision
        self.scada = scada
        self.ledger = ledger
        self.latency = latency
        self.mic_profile = mic_profile if mic_profile in ("browser", "glasses") else "browser"
        self.declared_rate = int(audio_rate or 24000)
        self.input_rate = choose_input_rate(self.declared_rate, self.mic_profile)
        self.resume_id = (resume_id or "").strip() or None
        self.clock = clock or time.time
        self.argos_filer = argos_filer  # files an acknowledge/reset/start/stop for office approval; never acts
        self.device_name = device_name
        self.conversation_id: str | None = None
        self.property_context = ""
        self.property_name = ""
        self.case_id: int | None = None
        self.confirm = Confirmation(settings.note_confirm_timeout_s)
        self.clock_sync = ClockOffset()
        self.frame_gate = FrameGate(settings.watch_hamming_max, settings.watch_interval_s)
        self.watch_enabled = False
        self.latest_jpeg: bytes | None = None
        self.latest_jpeg_at = 0.0
        self.photo_hold: dict[str, bytes] = {}
        self.last_user_text = ""
        self.last_watch_note = ""
        self.emitted: list[dict] = []
        self.out: asyncio.Queue = asyncio.Queue()
        self.closed = False
        self.hold_model_audio = False
        self._pending_force = 0
        self._force_ids: set[str] = set()
        self._queued_calls: list[dict] = []
        self._waiters: dict[str, asyncio.Future] = {}
        self.frame_requested = asyncio.Event()
        self._busy = 0
        self.idle = asyncio.Event()
        self.idle.set()
        self._lock = asyncio.Lock()
        self._turn: dict | None = None
        self._ping_sent_ms: float | None = None
        self._response_open = False
        self._current_rid = ""
        # A reply the tech talked over. Its remaining audio and captions are dropped.
        self._drop_rid = ""
        self._vision_error = ""
        self._watch_pause_until = 0.0

    def emit(self, msg: dict) -> None:
        self.emitted.append(msg)
        self.out.put_nowait(msg)

    def _ms(self) -> float:
        return self.clock() * 1000.0

    async def start(self) -> None:
        await self.xai.connect(self.resume_id)
        self.conversation_id = getattr(self.xai, "conversation_id", None) or self.resume_id
        await self._push_session()
        self.emit({
            "type": "ready",
            "conversation_id": self.conversation_id,
            "audio_out_rate": 24000,
            "audio_in_rate": self.input_rate,
            "watch_interval_s": self.settings.watch_interval_s,
            "server_ms": self._ms(),
        })

    async def _push_session(self) -> None:
        instructions = build_instructions(
            self.settings.pump_library_dir,
            self.settings.prompts_dir,
            self.property_context,
        )
        await self.xai.send(session_update(
            instructions=instructions,
            voice=self.settings.voice,
            input_rate=self.input_rate,
        ))

    async def close(self) -> None:
        self.closed = True
        for fut in self._waiters.values():
            if not fut.done():
                fut.cancel()
        try:
            await self.xai.close()
        except Exception:
            pass

    async def on_xai_down(self) -> None:
        if self.closed:
            return
        self.emit({
            "type": "connection_lost",
            "conversation_id": self.conversation_id,
            "say": "Connection lost. Reconnecting.",
        })

    def _spawn(self, coro) -> None:
        self.idle.clear()
        self._busy += 1

        async def wrap():
            try:
                await coro
            except Exception:
                log.exception("session task failed")
                self.emit({"type": "error", "error": "Something went wrong on that step.", "code": "internal"})
            finally:
                self._busy -= 1
                if self._busy == 0:
                    self.idle.set()

        asyncio.create_task(wrap())

    async def on_client_message(self, msg: dict) -> None:
        kind = msg.get("type")
        if kind == "pong":
            if self._ping_sent_ms is not None and msg.get("client_ms") is not None:
                self.clock_sync.observe_pong(
                    server_sent_ms=self._ping_sent_ms,
                    server_recv_ms=self._ms(),
                    client_ms=float(msg["client_ms"]),
                )
            return
        if kind == "audio":
            await self._audio(msg)
            return
        if kind == "user_text":
            await self._user_text(str(msg.get("text") or ""))
            return
        if kind == "frame":
            await self._frame(msg)
            return
        if kind == "watch":
            self.watch_enabled = bool(msg.get("enabled"))
            self.emit({"type": "status", "status": "watching" if self.watch_enabled else "listening"})
            return
        if kind == "select_property":
            await self._select_property(msg)
            return
        if kind == "confirm":
            await self._screen_confirm(str(msg.get("idempotency_key") or ""))
            return
        if kind == "cancel":
            await self._screen_cancel(str(msg.get("idempotency_key") or ""))
            return
        if kind == "replay_commits":
            for key in (msg.get("keys") or [])[:20]:
                await self._replay(str(key))
            return
        if kind == "ping":
            self._ping_sent_ms = self._ms()
            self.emit({"type": "ping", "server_ms": self._ping_sent_ms})

    async def replay_keys(self, keys: list) -> None:
        for key in keys[:20]:
            await self._replay(str(key))

    async def on_xai_event(self, event: dict) -> None:
        etype = event.get("type") or ""
        if etype == "input_audio_buffer.speech_stopped":
            self._turn = {"t0": self.clock(), "kind": "voice", "first": False}
            self.emit({"type": "status", "status": "thinking"})
            if self.confirm.pending is not None:
                self.hold_model_audio = True
                await self.xai.send({"type": "response.cancel"})
            return
        if etype == "input_audio_buffer.speech_started":
            self.hold_model_audio = False
            # Barge-in: the tech started talking. The phone stops what it is playing, and the
            # reply in progress is cancelled, unless it is a forced read-back (a note being confirmed).
            self.emit({"type": "interrupt"})
            if self._response_open and self._current_rid and self._current_rid not in self._force_ids:
                self._drop_rid = self._current_rid
                await self.xai.send({"type": "response.cancel"})
            self.emit({"type": "status", "status": "listening"})
            return
        if etype == "conversation.item.input_audio_transcription.completed":
            text = str(event.get("transcript") or event.get("text") or "")
            await self._user_text(text, from_voice=True)
            return
        if etype == "response.created":
            self._response_open = True
            rid = str(event.get("response_id") or (event.get("response") or {}).get("id") or "")
            self._current_rid = rid
            if self._pending_force and rid:
                self._pending_force -= 1
                self._force_ids.add(rid)
            return
        if etype in {"response.output_audio.delta", "response.audio.delta"}:
            await self._audio_out(event)
            return
        if etype in {"response.output_audio_transcript.delta", "response.audio_transcript.delta"}:
            if self._drop_rid and str(event.get("response_id") or "") == self._drop_rid:
                return
            if not self.hold_model_audio:
                delta = str(event.get("delta") or "")
                if delta:
                    self.emit({"type": "caption", "role": "assistant", "text": delta})
            return
        if etype == "response.function_call_arguments.done":
            name = event.get("name") or ""
            if name == "look":
                await self._ack_look()
            self._queued_calls.append(event)
            return
        if etype == "response.done":
            self._response_open = False
            calls = self._queued_calls
            self._queued_calls = []
            if calls:
                self._spawn(self._execute(calls))
            elif self._turn and not self._turn.get("saved"):
                self._finish_voice_turn()
            self._check_timeout()
            return
        if etype == "error":
            message = str((event.get("error") or {}).get("message") or event.get("message") or "voice error")
            log.info("xai error type=%s", message[:120])
            self.emit({"type": "error", "error": message[:200], "code": "xai"})

    async def _audio(self, msg: dict) -> None:
        raw = msg.get("pcm_b64") or ""
        try:
            pcm = base64.b64decode(raw)
        except Exception:
            return
        if len(pcm) > 64_000:
            return
        rate = int(msg.get("rate") or self.declared_rate)
        try:
            pcm = prepare_input_audio(pcm, rate, self.input_rate)
        except ValueError:
            return
        await self.xai.send({"type": "input_audio_buffer.append", "audio": base64.b64encode(pcm).decode("ascii")})

    async def _audio_out(self, event: dict) -> None:
        rid = str(event.get("response_id") or "")
        if self._drop_rid and rid == self._drop_rid:
            return
        forced = rid in self._force_ids or (self._pending_force and not rid)
        if self.hold_model_audio and not forced:
            return
        delta = event.get("delta") or ""
        if not delta:
            return
        if forced and self._turn is not None and not self._turn.get("ack_audio"):
            self._turn["ack_audio"] = True
            self._record("ack", {"ack_first_audio_ms": (self.clock() - self._turn.get("ack_at", self.clock())) * 1000.0})
        if not forced and self._turn is not None and not self._turn.get("first"):
            self._turn["first"] = True
            hop = (self.clock() - self._turn["t0"]) * 1000.0
            if self._turn.get("kind") == "vision":
                self._turn["inject_to_first_audio_ms"] = hop
                self._record("vision", {
                    "capture_ms": self._turn.get("capture_ms"),
                    "upload_ms": self._turn.get("upload_ms"),
                    "recv_to_vision_ms": self._turn.get("recv_to_vision_ms"),
                    "vision_ms": self._turn.get("vision_ms"),
                    "inject_ms": self._turn.get("inject_ms"),
                    "inject_to_first_audio_ms": hop,
                    "ack_send_ms": self._turn.get("ack_send_ms"),
                }, provider=self._turn.get("provider") or self.vision.provider, model=self._turn.get("model") or self.vision.model)
                self._turn["saved"] = True
            else:
                self._record("voice", {"mic_end_to_first_audio_ms": hop})
                self._turn["saved"] = True
        self.emit({"type": "audio", "pcm_b64": delta, "rate": 24000})
        self.emit({"type": "status", "status": "speaking"})

    def _finish_voice_turn(self) -> None:
        if self._turn and not self._turn.get("saved") and self._turn.get("kind") == "voice":
            self._turn["saved"] = True

    def _record(self, kind: str, hops: dict, provider: str = "", model: str = "") -> None:
        if kind == "voice":
            provider = provider or "xai"
            model = model or self.settings.realtime_model
        self.latency.record(kind=kind, provider=provider, model=model, hops=hops)
        log.info(
            "latency kind=%s provider=%s model=%s hops=%s",
            kind, provider, model,
            {k: v for k, v in hops.items() if isinstance(v, (int, float))},
        )

    async def _ack_look(self) -> None:
        started = self.clock()
        self._pending_force += 1
        await self.xai.send(force_message("Looking now."))
        ack_ms = (self.clock() - started) * 1000.0
        self._turn = {"t0": self.clock(), "kind": "vision", "first": False, "ack_at": started, "ack_send_ms": ack_ms, "saved": False}
        self.emit({"type": "status", "status": "looking"})
        log.info("latency kind=ack provider=%s model=%s ack_send_ms=%.1f", self.vision.provider, self.vision.model, ack_ms)

    async def _user_text(self, text: str, *, from_voice: bool = False) -> None:
        text = text.strip()
        if not text:
            return
        self.last_user_text = text[:500]
        if self.confirm.pending is not None:
            decision = self.confirm.decide(text, self.clock())
            self.hold_model_audio = False
            await self._apply_decision(decision)
            return
        if from_voice:
            return
        await self.xai.send(user_text(text))
        await self.xai.send(response_create())

    def _check_timeout(self) -> None:
        decision = self.confirm.tick(self.clock())
        if decision == "timeout":
            self.hold_model_audio = False
            self._spawn(self._apply_decision("timeout"))

    async def _apply_decision(self, decision: str) -> None:
        if decision == "none":
            return
        pending_key = None
        if decision == "yes":
            pending = self.confirm.take_for_commit()
            if pending is None:
                return
            pending_key = pending.key
            photo = self.photo_hold.pop(pending.key, None)
            result = await self.ledger.commit(pending.key, photo_bytes=photo)
            said = "Saved." if result.get("status") in {"committed", "already_committed"} else "I could not save that."
            if pending.kind == "photo" and result.get("status") in {"committed", "already_committed"}:
                said = "Photo kept on this service only. It is not on the job."
            await self._say_exact(said)
        else:
            pending = self.confirm.cancel()
            if pending is not None:
                pending_key = pending.key
                self.photo_hold.pop(pending.key, None)
                self.ledger.cancel(pending.key)
            said = "I did not save that."
            await self._say_exact(said)
            result = {"status": "cancelled" if decision != "timeout" else "timeout", "idempotency_key": pending_key}
        if pending_key:
            self.emit({
                "type": "note_result",
                "idempotency_key": pending_key,
                "status": result.get("status"),
                "detail": result.get("detail") or "",
            })

    async def _say_exact(self, text: str) -> None:
        self._pending_force += 1
        await self.xai.send(force_message(text))

    async def _screen_confirm(self, key: str) -> None:
        pending = self.confirm.pending
        if pending is None or pending.key != key:
            await self._replay(key)
            return
        decision = self.confirm.screen_confirm(self.clock())
        self.hold_model_audio = False
        await self._apply_decision(decision if decision == "yes" else decision)

    async def _screen_cancel(self, key: str) -> None:
        pending = self.confirm.pending
        if pending is not None and pending.key == key:
            self.confirm.cancel()
            self.photo_hold.pop(key, None)
            self.ledger.cancel(key)
        else:
            self.ledger.cancel(key)
        self.emit({"type": "note_result", "idempotency_key": key, "status": "cancelled"})
        await self._say_exact("I did not save that.")

    async def _replay(self, key: str) -> None:
        if not key:
            return
        photo = self.photo_hold.get(key)
        result = await self.ledger.commit(key, photo_bytes=photo)
        self.photo_hold.pop(key, None)
        self.emit({
            "type": "note_result",
            "idempotency_key": key,
            "status": result.get("status"),
            "detail": result.get("detail") or "",
        })

    async def _frame(self, msg: dict) -> None:
        raw = msg.get("jpeg_b64") or ""
        try:
            jpeg = base64.b64decode(raw)
        except Exception:
            self.emit({"type": "error", "error": "That frame was not a JPEG.", "code": "frame"})
            return
        if len(jpeg) > MAX_JPEG:
            self.emit({"type": "error", "error": "That frame is too large. Send about 100 KB.", "code": "frame"})
            return
        self.latest_jpeg = jpeg
        self.latest_jpeg_at = self.clock()
        meta = {
            "jpeg": jpeg,
            "capture_ms": _num(msg.get("capture_ms")),
            "client_sent_ms": _num(msg.get("client_sent_ms")),
            "received": self.clock(),
        }
        rid = str(msg.get("request_id") or "")
        fut = self._waiters.get(rid)
        if fut is not None and not fut.done():
            fut.set_result(meta)
            return
        if msg.get("purpose") == "watch" and self.watch_enabled:
            self._spawn(self._watch(meta))

    async def _request_frame(self) -> dict | None:
        rid = str(uuid.uuid4())
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._waiters[rid] = fut
        self.frame_requested.set()
        self.emit({"type": "need_frame", "request_id": rid})
        try:
            return await asyncio.wait_for(fut, timeout=4)
        except asyncio.TimeoutError:
            return None
        finally:
            self._waiters.pop(rid, None)

    async def _execute(self, calls: list[dict]) -> None:
        async with self._lock:
            outputs = []
            needs_reply = False
            for call in calls:
                name = str(call.get("name") or "")
                call_id = str(call.get("call_id") or call.get("id") or "")
                args = _args(call.get("arguments"))
                if name not in TOOL_NAMES:
                    outputs.append((call_id, {"error": f"{name} is not available"}))
                    needs_reply = True
                    continue
                if name == "propose_note":
                    await self._propose("note", call_id, args)
                    continue
                if name == "attach_photo":
                    await self._propose("photo", call_id, args)
                    continue
                if name == "request_argos_action":
                    outputs.append((call_id, await self._argos_request(args)))
                    needs_reply = True
                    continue
                if name == "look":
                    payload = await self._look(args)
                    outputs.append((call_id, payload))
                    needs_reply = True
                    continue
                payload = await self._read_tool(name, args)
                outputs.append((call_id, payload))
                needs_reply = True
            for call_id, payload in outputs:
                if call_id:
                    await self.xai.send(function_output(call_id, payload))
            if needs_reply:
                hint = LOOK_INSTRUCTIONS if any(c.get("name") == "look" for c in calls) else None
                if self._turn and self._turn.get("kind") == "vision":
                    self._turn["t0"] = self.clock()
                    self._turn["inject_ms"] = 0.0
                await self.xai.send(response_create(hint))

    async def _look(self, args: dict) -> dict:
        question = str(args.get("question") or "What do you see that matters?")
        frame = await self._request_frame()
        if frame is None:
            return {"error": "No camera frame arrived. Say you cannot see it."}
        recv = frame["received"]
        vision_started = self.clock()
        upload = self.clock_sync.upload_ms(client_sent_ms=frame.get("client_sent_ms"), server_recv_ms=recv * 1000.0)
        try:
            result = await self.vision.describe(VisionRequest(
                image_jpeg=frame["jpeg"],
                question=question,
                mode="look",
                task_context=self._task_context(),
            ))
        except VisionError as exc:
            self._report_vision_error(str(exc))
            return {"error": str(exc) + " Say you cannot see right now and why.", "saw": False}
        vision_ms = (self.clock() - vision_started) * 1000.0
        if self._turn is not None:
            self._turn.update({
                "capture_ms": frame.get("capture_ms"),
                "upload_ms": upload,
                "recv_to_vision_ms": (vision_started - recv) * 1000.0,
                "vision_ms": vision_ms,
                "provider": result.provider,
                "model": result.model,
                "kind": "vision",
            })
        self.frame_gate.remember(frame["jpeg"], self.clock())
        self._vision_error = ""
        return {
            "saw": True,
            "provider": result.provider,
            "model": result.model,
            "answer": result.text[:2000],
            "note": "This is the only thing you can see. Do not add details.",
        }

    def _report_vision_error(self, message: str) -> None:
        """Show a vision failure on the phone once, not on every frame."""
        if message != self._vision_error:
            self._vision_error = message
            self.emit({"type": "error", "error": message, "code": "vision"})

    async def _watch(self, frame: dict) -> None:
        if frame["received"] < self._watch_pause_until:
            return
        if not self.frame_gate.allow_watch(frame["jpeg"], frame["received"]):
            return
        vision_started = self.clock()
        try:
            result = await self.vision.describe(VisionRequest(
                image_jpeg=frame["jpeg"],
                question="What changed that matters to the current task?",
                mode="watch",
                task_context=self._task_context(),
                previous_note=self.last_watch_note,
            ))
        except VisionError as exc:
            log.info("watch vision failed provider=%s model=%s error=%s", self.vision.provider, self.vision.model, exc)
            self._report_vision_error(str(exc))
            # Do not retry a failing paid call every few seconds.
            self._watch_pause_until = self.clock() + 60.0
            return
        vision_ms = (self.clock() - vision_started) * 1000.0
        upload = self.clock_sync.upload_ms(client_sent_ms=frame.get("client_sent_ms"), server_recv_ms=frame["received"] * 1000.0)
        hops = {
            "capture_ms": frame.get("capture_ms"),
            "upload_ms": upload,
            "vision_ms": vision_ms,
        }
        if not result.relevant:
            self._record("watch", hops, provider=result.provider, model=result.model)
            return
        self.last_watch_note = result.say
        inject_at = self.clock()
        await self.xai.send(user_text("[camera watch] " + result.say))
        self._turn = {
            "t0": self.clock(),
            "kind": "vision",
            "first": False,
            "saved": False,
            "provider": result.provider,
            "model": result.model,
            "capture_ms": frame.get("capture_ms"),
            "upload_ms": upload,
            "vision_ms": vision_ms,
            "inject_ms": (self.clock() - inject_at) * 1000.0,
        }
        await self.xai.send(response_create(WATCH_INSTRUCTIONS))

    async def _argos_request(self, args: dict) -> dict:
        """Files the request only. Setpoints and anything else are refused before the office is called."""
        action = str(args.get("action") or "").strip().lower()
        if action not in ARGOS_ACTIONS:
            return {"filed": False, "say": SETPOINT_REPLY}
        if self.argos_filer is None:
            return {"filed": False, "say": "I can't send requests to the office from here. Call the office."}
        try:
            result = await self.argos_filer(action=action, station=str(args.get("station") or "")[:120],
                                            case_id=int(self.case_id or 0), device_name=self.device_name,
                                            reason=str(args.get("reason") or "")[:500])
        except Exception as exc:  # never leave the model without an answer to say
            log.warning("Argos request failed: %s", type(exc).__name__)
            return {"filed": False, "say": "I couldn't reach the office to file that request. Call the office."}
        return {"filed": bool(result.get("filed")), "say": str(result.get("say") or "")[:400]}

    async def _read_tool(self, name: str, args: dict) -> dict:
        try:
            if name == "search_manuals":
                return self.library.search(str(args.get("query") or ""))
            if name == "get_fault_code":
                return self.library.fault_code(str(args.get("code") or ""), str(args.get("brand") or ""))
            if name == "site_equipment":
                return self.library.site_equipment(str(args.get("site") or ""))
            if name == "search_jobs":
                return await self.pumps.search_jobs(str(args.get("q") or ""))
            if name == "get_job":
                return await self.pumps.get_job(int(args.get("case_id") or 0))
            if name == "get_maintenance":
                month = str(args.get("month") or "").strip() or None
                return await self.pumps.maintenance(month)
            if name == "get_scada":
                return await self.pumps.scada()
            if name == "station_live":
                return await self.scada.station_live(str(args.get("station") or self.property_name or ""))
        except UpstreamAuthError:
            return {"error": "Pumps rejected the key. Tell the tech the office list is unavailable."}
        except (PumpsError, DisallowedAction, ValueError) as exc:
            return {"error": str(exc)[:200]}
        return {"error": "That tool is not available."}

    async def _propose(self, kind: str, call_id: str, args: dict) -> None:
        previous = self.confirm.pending
        try:
            case_id = int(args.get("case_id") or self.case_id or 0)
            text = str(args.get("text") or args.get("caption") or "").strip()
            pending = self.confirm.propose(kind=kind, case_id=case_id, text=text, now=self.clock())
        except (ValueError, TypeError) as exc:
            if call_id:
                await self.xai.send(function_output(call_id, {"error": str(exc)}))
                await self.xai.send(response_create())
            return
        if previous is not None and previous.key != pending.key:
            self.photo_hold.pop(previous.key, None)
            self.ledger.cancel(previous.key)
        self.ledger.stage(key=pending.key, kind=kind, case_id=pending.case_id, text=pending.text)
        if kind == "photo":
            if self.latest_jpeg and (self.clock() - self.latest_jpeg_at) < 15:
                self.photo_hold[pending.key] = self.latest_jpeg
            else:
                frame = await self._request_frame()
                if frame:
                    self.photo_hold[pending.key] = frame["jpeg"]
        self.emit({
            "type": "note_pending",
            "idempotency_key": pending.key,
            "case_id": pending.case_id,
            "kind": kind,
            "text": pending.text,
        })
        if call_id:
            await self.xai.send(function_output(call_id, {
                "status": "awaiting_yes",
                "idempotency_key": pending.key,
                "instruction": "The backend is reading this back. Do not say it was saved.",
            }))
        await self._say_exact(self.confirm.readback(pending))

    async def _select_property(self, msg: dict) -> None:
        query = str(msg.get("q") or msg.get("site") or "").strip()
        case_id = msg.get("case_id")
        loaded = await load_property(
            self.pumps, self.library, self.scada,
            case_id=int(case_id) if case_id else None, query=query,
        )
        if loaded["case_id"]:
            self.case_id = loaded["case_id"]
        title = loaded["title"]
        self.property_name = title
        self.property_context = loaded["context"]
        await self._push_session()
        short = title[:80]
        await self._say_exact(f"Loaded {short}.")
        self.emit({"type": "property_loaded", "title": title, "summary": self.property_context[:500]})

    def _task_context(self) -> str:
        bits = [self.property_name, self.last_user_text]
        return " ".join(b for b in bits if b)[:400]


def _args(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _num(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number < 0 or number > 120_000:
        return None
    return number


def _clip(payload: Any) -> str:
    try:
        text = json.dumps(payload, default=str)
    except Exception:
        text = str(payload)
    return text[:4000]
