# Pump Assistant code map

Where things live, for writing coding prompts. One GitHub repo; two Railway services deploy from it.

## Pump Assistant (the techs' phone app) — `pump_assistant/`
FastAPI server plus a single-page web app. Tests: `cd pump_assistant && python -m pytest -q`.

| What | Where |
|---|---|
| HTTP routes: questions (`POST /api/reviews`), priming, briefing, thread, photos, speech, SCADA watch, client log | `pump_assistant/pump_assistant/app.py` |
| Fast local model (Qwen on the Mac mini): system prompt, hand-off rules, what context it gets (job, briefing, lessons, rules, thread, photo, SCADA) | `pump_assistant/pump_assistant/local_ai.py` (`SYSTEM_PROMPT`, `_gather`, `answer_question`, `split_handoff`) |
| Read-aloud voice (Mac mini Kokoro, Microsoft voices as fallback), what is spoken (`clean`, photo numbers dropped) | `pump_assistant/pump_assistant/speech.py` |
| Calls to the Office App, with a strict allowlist of paths, actions and fields | `pump_assistant/pump_assistant/pumps_api.py` (`PumpsClient`, `_check_*`) |
| SCADA: read only, `assert_read_only`, station watch/unwatch heartbeat to the Mac | `pump_assistant/pump_assistant/scada.py` |
| Settings from environment variables | `pump_assistant/pump_assistant/config.py` |
| Job context for a property (job, equipment, library matches, SCADA) | `pump_assistant/pump_assistant/property.py` |
| Camera/photo vision, xAI realtime voice (off by default) | `vision.py`, `realtime.py`, `session.py`, `prompt.py` |
| Device sign-in tokens | `auth.py` |
| Phone UI: mic (always-on listening, watchdog, typing takes over), read-aloud, audio session for AirPods, thread view, briefing, priming, photo stills, trace log | `pump_assistant/static/app.js` |
| Page and styles | `pump_assistant/static/index.html`, `pump_assistant/static/app.css` |
| Tests | `pump_assistant/tests/` (`test_local_ai.py`, `test_briefing.py`, `test_speech.py`, `test_scada.py`, `test_allowlist.py`, `test_session.py`, ...) |

## Office App (Pumps, Jobber, the job thread) — repo root
Flask. Tests: `python -m pytest -q tests/test_pumps.py tests/test_pump_photos.py` and `tests/test_pumps_server.py` on its own.

| What | Where |
|---|---|
| Agent API for Pump Manager and the Pump Assistant (`/pumps/api/agent/*`), actions list `PM_AGENT_ACTIONS`, review webhook to Pump Manager (`_notify_review`), weekly review (`send_weekly_review`) | `pumps.py` |
| Field photos, the tech/Pump Manager thread, reviews (ask, followup, visit_done, brief), holding (interim) replies, briefings | `pump_photos.py` |
| Lessons, weak-spot flags, suggested fixes, approved rules, standing rules | `pump_learning.py` |
| Improvements page (approve fixes, rules, weak spots, lessons) | `pump_learning_page.py`, routes `/pumps/improvements` and `/pumps/api/learning/*` in `pumps.py` |
| Main Pumps page | `pumps_page.py` |

## How a question flows
1. Phone `sendReview` (app.js) → `POST /api/reviews` (app.py).
2. Qwen answers via `answer_question` (local_ai.py) in about 2 s, or starts with `HANDOFF` for hard questions.
3. Saved on the Office thread with `request_review` (notify only on hand-off) and `reply_to_tech` as `local_ollama` (`interim` on hand-off).
4. Pump Manager answers hand-offs through the review webhook; the phone polls `/api/thread` and reads new answers aloud.
5. Weak moments are sent as `flag_moment`; once a week the report goes to Pump Manager, which suggests fixes for a person to approve.
