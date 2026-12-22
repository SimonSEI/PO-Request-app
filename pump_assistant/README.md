# Pump Assistant

Hands-free voice helper for Stahlman-England Irrigation field techs. A tech opens this page on an iPhone, taps **Talk**, and walks through a simple pump problem with the Pump Manager assistant. Simon can test the same page from a laptop with a webcam and microphone.

This is its own service. Photo mode saves stills through the Pumps agent API so they show on the job card.

**Fast answers from the office's own model.** With `LOCAL_AI_URL` and `LOCAL_AI_KEY` set, *Ask Pump Manager* questions (ask and follow-up) are answered in seconds by Ollama on the Mac mini: the job, its pump-library matches, the cached SCADA snapshot (with its age), the last few thread messages and up to 4 of the visit's photos (re-encoded to 1280 px) go to `POST {LOCAL_AI_URL}/api/chat` with `"think": false`. The question is saved on the job without calling the Pump Manager webhook, and the answer is posted to the thread as `reply_to_tech` tagged `local_ollama` (shown as "Pump Manager · fast answer"), so the phone reads it aloud at once. If the Mac is off, slow, or answers anything but 200, the question goes to Pump Manager exactly as before. **Hard questions are handed to Pump Manager.** When a question needs the manuals, part numbers, specs, the client's history or past visits, pricing, parts, warranty, scheduling or a real diagnosis, the model starts its answer with `HANDOFF` (and saying "Pump Manager", "ask the office" or "Grok Bot" always hands off, without asking the Mac). Then the question is saved with the Pump Manager webhook, the fast model posts a short holding line (`reply_to_tech` with `"interim": true`, still tagged `local_ollama`), and the question stays open: the phone reads the holding line, keeps listening, and reads Pump Manager's own answer when it arrives (it waits up to 10 minutes). An interim reply never marks a question answered, and only `local_ollama` may send one.

**Pre-arrival briefing.** When a tech picks a job (usually on the way there), the phone calls `POST /api/briefing`, which asks the Office for a `request_review` of type `brief`. The Office fills in the instructions (look over the pumps, their manuals, the client's Jobber history, past visits and problems, and SCADA; reply in under 150 words with what is there, what went wrong before, what SCADA shows, what to check first and what to bring) and calls the Pump Manager webhook with them. There is one briefing per job per 12 hours: a reload or a second tech gets the same one (`webhook: "already"`), and one still unanswered after 20 minutes is sent to Pump Manager again. A briefing being prepared doesn't show "Pump Manager is looking...". Pump Manager answers it with `reply_to_tech` and the review id (with no id, the tech's open question is answered first and the briefing after). The reply is shown as "Pump Manager · pre-arrival briefing", read aloud once per phone (also when it landed before the page was open), and given to the fast model with every question, so its quick answers start from Pump Manager's preparation. `PRE_ARRIVAL_BRIEFING=false` turns it off.

**Learning from jobs and from its own mistakes.** See `PUMP_MANAGER_LEARNING.md` (repo root) for Pump Manager's side.
- *Lessons.* After a visit done, Pump Manager saves a lesson (symptom, real cause, fix, what was checked first that turned out wrong, what would have found it sooner). The fast model gets the lessons that match the job (same job, client or equipment) in its steady prompt, and those that match the question's symptom just before the question; the briefing starts from them too.
- *Weak spots.* The server reports moments that went badly to the office (`flag_moment`, in the background, never slowing an answer): the tech repeating or correcting something, a hand-off, an answer over 6 s, the fast model failing, an answer that couldn't be saved, and (from the phone's trace, at most once per 10 minutes per phone) the mic giving up or the voice failing.
- *Suggested fixes.* Once a week the office sends the report to Pump Manager, which suggests rules for the fast model or ready-to-paste coding prompts. A person approves them on the office page (`/pumps/improvements`); approved rules reach the fast model within 5 minutes (`GET /pumps/api/agent/assistant-rules`). Lessons and rules are only read here; a failure leaves them out of that answer. *Visit done* always goes to Pump Manager. `VISION_PROVIDER=ollama` points the camera's look/watch at the same model.

**Voice is off by default (`XAI_VOICE_ENABLED=false`).** The xAI realtime voice call is pay-as-you-go, so without `XAI_VOICE_ENABLED=true` the phone opens straight to Photos, never opens the voice WebSocket (the server refuses it too, with `voice_off`), never retries in the background, and shows no "Reconnecting" or "Voice down" banner. Everything else works over plain HTTPS: picking the property (typed search or GPS), the live camera and stills, **Ask Pump Manager**, the step checklist, and **Visit done**. Pump Manager's replies are read aloud by a natural neural voice made on the server (`POST /api/speech`, Microsoft's natural voices through the free `edge-tts` library, no key): Andrew, Brian, Ava or Emma, picked under *Read-aloud voice*. If it can't be reached, the phone reads in its own voice. The Talk tab becomes **Property**, a place to pick the job.

Crane-truck pump pulls and anything inside a WetTech panel beyond reading a fault and resetting it once go to WetTech. The assistant says so.

## What the tech gets

- One button starts a live voice call. The phone talks to this service over a WebSocket. This service talks to xAI realtime (`wss://api.x.ai/v1/realtime?model=grok-voice-latest`). The xAI key and the Pumps key stay on the server.
- Server-side voice activity detection, session resumption after a drop, and key-term hints for names like Yaskawa iQpump, Franklin SubDrive, Grundfos CUE, Goulds, and Cycle Stop.
- The camera sits behind `FrameSource`. The mic sits behind `AudioSource` (`static/app.js`). The browser implementations use `getUserMedia`. A later iOS app can replace those two classes with Meta glasses (camera stream and Bluetooth mic) and keep the same WebSocket messages.
- The assistant cannot see on its own. **Look** speaks "Looking now." immediately, takes one JPEG the page already has ready (~720p, about 100 KB), asks the vision model, and only then answers. It must not claim to see something that tool did not return.
- **Watch mode** is off until the tech turns it on. While on, a frame goes up about every 3 seconds (`WATCH_INTERVAL_S`). Near-duplicate frames are skipped. The assistant speaks only when the vision model reports a relevant change.
- The tech picks a property (search, plus sites in the library, or **Find by location**). The phone loads it over HTTPS with `GET /api/property` (job card, the library's equipment notes, one read-only SCADA check with its age) and makes it the job photos go on, with or without voice. When voice is on, the same property is also sent to the call so the first question is not waiting on those lookups. A pick from search never saves a GPS pin; a pick from the phone's own location match is an on-site confirm and does. GPS / Jobber-visit matching is a stub at `POST /api/locate`.
- A note is saved only after this server hears a clear "yes" or the tech taps **Confirm**. Anything else cancels it. The note is read back word for word by the server (`force_message`), not paraphrased by the model. Confirmed notes that did not get an acknowledgement are queued in the browser and replayed with the same idempotency key, so a drop does not lose the note or write it twice.
- Keeping a photo uses the same confirmation. The file is stored on this service's disk only. `attach_doc` is not called.
- If the connection drops, the page says **Connection lost. Reconnecting.** out loud and on screen, then resumes the xAI conversation.

## Safety and the library

`prompts/SAFETY.md` and `prompts/QUICK-TRIAGE.md` are always in the system prompt, so lockout/tagout and the five-minute VFD wait are present even when the volume is empty. If `PUMP_LIBRARY_DIR` has newer copies under `troubleshooting/`, those win.

The rest of the library is not in git. On startup (or `python -m pump_assistant index`) the service builds a SQLite FTS5 index from `PUMP_LIBRARY_DIR`. Manual text files split on form feeds, so a hit can cite a PDF page. If nothing in the library supports an answer, the assistant is told to say it is unsure.

JSON alarm snapshots in the library are not indexed. They are not live readings.

## SCADA

`station_live` is read-only. The provider is `SCADA_PROVIDER` (`pumps` by default).

The Pumps agent call `GET /pumps/api/agent/scada` is the renewal list (client, due date, renewal state). It does not include live pressure, flow, amps, alarms, or online/offline. The tool says that, and the assistant is not allowed to invent a number. If a future response adds a `readings` object (or fields such as `pressure_psi` or `alarms`), the same tool returns them.

**Argos snapshots (until there is a direct Argos key).** Pump Manager posts what Argos shows to the Office App at `POST /pumps/api/agent/scada/snapshots` (same Bearer key as the other agent calls): one snapshot or `{"snapshots": [...]}`, each `{"station", "captured_at" (ISO-8601), "source" (default "argos-snapshot"), "live": {online, running, pressure_psi, flow_gpm, amps, hz, setpoint_psi, alarms, faults, notes}}`. Any command field (start, stop, write, override, reset, ack ...) gets the whole post refused; other unknown fields are ignored and listed back. An older snapshot never replaces a newer one. `GET /pumps/api/agent/scada` then gives each matching station its `live`, `captured_at` and `source`, and lists snapshot-only stations with `state: "snapshot_only"`.

`station_live` returns those readings with `captured_at`, `source`, `age_minutes`, `real_time: false`, and `stale` (older than `SCADA_SNAPSHOT_STALE_MINUTES`, 30 by default, or of unknown age). The assistant must say how old a reading is every time, and that it may have changed when stale. The assistant itself cannot post snapshots: that path is not on its allowlist.

`SCADA_PROVIDER=netbiter` selects a stub. It does not log in and does not open a socket. A later version would need:

- An Argos API access key made by an administrator under **Account → External data access → Add**, scoped to the WetTech project or to specific systems, with **Read data** on and **Write data**, **Remote access**, and **Ack alarms** off. The key is about 32 characters. Do not use a person's Argos password, and do not implement the username/password exchange that mints a session key.
- Each station's Argos system id (**Management → All systems**), mapped to the property name.
- Base URL `https://api.netbiter.net`, prefix `/operation/v1/rest/json`, HTTPS port 443. Reads only: system info, live values, log history, and alarms.

Reserved names, left unset: `NETBITER_ACCESS_KEY`, `NETBITER_SYSTEM_MAP`.

`pump_assistant/scada.py` refuses every non-GET, and every path or query that starts, stops, sets a setpoint, commands, writes, acknowledges, or resets. The only Pumps call `station_live` makes is `GET /pumps/api/agent/scada`. The station name is not put on the URL.

## Pumps writes

The webhook key can do much more than this service allows. The client in `pumps_api.py` rejects every action except `add_note` before any HTTP call. Reads are only:

- `GET /pumps/api/agent/jobs?q=`
- `GET /pumps/api/agent/jobs/<id>`
- `GET /pumps/api/agent/maintenance`
- `GET /pumps/api/agent/scada`

Nothing is deleted, no bill is marked paid, no email is sent, and Jobber is not changed.

## Devices

Unknown devices are rejected. Tokens are stored as SHA-256 hashes.

```bash
DATA_DIR=./data python -m pump_assistant tokens mint --name "Simon laptop"
DATA_DIR=./data python -m pump_assistant tokens list
DATA_DIR=./data python -m pump_assistant tokens revoke --name "Simon laptop"
```

The token is printed once. You can also seed `DEVICE_TOKENS` as `Simon laptop=the-token;Tech iPhone=another-token`.

## Latency

Every turn logs durations only (no audio, no images, no transcript): mic end-of-speech to first reply audio, and for a look or a watch frame: capture, upload (after a ping clock sync), vision, inject, and first audio. The vision row includes the provider and model (`xai` / `grok-4.7` unless the env vars change).

Open `/dashboard` on a signed-in device. It shows recent turns and p50/p95 per hop.

`/health` is public and includes the vision provider, the SCADA provider, and whether realtime image input is supported. It does not include keys or device names.

## Run locally

```bash
cd pump_assistant
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
export DATA_DIR=./data
export XAI_API_KEY=...          # never commit this
export PUMP_MANAGER_WEBHOOK_KEY=...
export PUMP_LIBRARY_DIR=/path/to/pump-library   # optional for search
python -m pump_assistant tokens mint --name "Simon laptop"
python -m pump_assistant index                  # when the library path is set
uvicorn pump_assistant.app:app --factory --host 0.0.0.0 --port 8080
```

Tests (mocked xAI and Pumps, no network):

```bash
pytest
```

## Photo mode

A separate full-screen camera on the same page, opened from the **Photos** tab. Talk mode works as before. Photo mode does not call a vision model or any other paid API.

On an allow-listed iPhone, in Safari, with the page open:

1. Tap **Photos** and allow the camera and location. The camera fills the screen with the controls laid over it. Nothing is recorded as video.
2. The phone's location is matched to a pump. Jobber property coordinates are used when that API returns them; otherwise addresses are geocoded once with the US Census geocoder (no key) and cached on the Pumps service. The best match and nearer pumps are shown with distance. Tap **Confirm this pump** (or another nearby pump) before any photo is tied to a job. That on-site tap saves one GPS pin on that pump so the next visit is more precise. The app does not store a trail of locations.
   Or type in **Search clients and properties**. It autocompletes as you type and allows partial names and typos ("rosa" or "cors" finds Corsa), and shows each client or property with its pumps. Picking one sets the job the same way, but **never saves a GPS pin**: only an on-site confirm from the location match does. The list comes from `GET /api/directory`, a read-only route that returns the open jobs and the Pumps site list; the phone does the matching. If nothing matches, it falls back to the Pumps job search (PO and invoice numbers, notes).
3. While the page is visible, a still is taken every `PHOTO_INTERVAL_S` seconds (default 5). If the picture has not changed, it is not uploaded. **Take photo** always uploads. **Camera roll** sends an existing photo. Each still is compressed and stored on the Pumps job with the time, the device name, an optional caption, and the lat/lng.
4. Type a question, or tap **Speak** (Web Speech on the phone, or the keyboard microphone). **Ask Pump Manager** sends the question plus the latest distinct stills and any tapped photos. **Visit done** does the same for the end of the visit. The screen says **Pump Manager is looking...** until an answer arrives. The answer is read aloud with the phone's own speech (the mute switch turns that off) and numbered steps are a checklist. **Done**, or a reading typed into the box, sends the next turn with a fresh still.
5. Hidden, relevant, and invoice flags are set later from the Pumps job card or the agent API. There is no delete.

Permanent files live on the Pumps service (the Office App, or the standalone Pumps service if that is what `PUMPS_BASE_URL` points at), under `DATA_DIR/pump_photos/` on the existing `/data` volume. This service only forwards them. Set `PUMP_MANAGER_REVIEW_WEBHOOK_URL` on that Pumps service if Pump Manager should get a POST when a tech asks or finishes; leave it unset and the request still waits on `GET /pumps/api/agent/reviews`.

## Railway

Create a **new service** in the project **po request app**. Do not change the Office App or Pumps start command.

| Setting | Value |
|---|---|
| Root directory | `pump_assistant` |
| Config file | `/railway.json` (Dockerfile build, health check `/health`) |
| Start command | `uvicorn pump_assistant.app:app --factory --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips=*` |
| Region | US East, `us-east4-eqdc4a` (service settings, not the Office App's region) |
| Replicas | 1. The voice socket is in this process. Notes and tokens are in SQLite on the volume. |
| Volume | Mount path `/data` |
| Library | Copy the pump library onto the volume at `/data/library` (it is not in the repo) |

Variables:

| Name | Value |
|---|---|
| `XAI_API_KEY` | the xAI key |
| `LOCAL_AI_URL` | The office's Ollama proxy (the Mac mini), e.g. `https://<name>.<tailnet>.ts.net`. Empty: every question goes to Pump Manager |
| `LOCAL_AI_KEY` | Bearer key for that proxy. Never logged or returned |
| `LOCAL_AI_MODEL` | `qwen3-vl:30b-a3b-instruct` (default; the Thinking edition is much slower) |
| `LOCAL_AI_TIMEOUT_S` | `30` (default). After this, the question goes to Pump Manager instead |
| `TTS_ENABLED` | `true` (default). `false` reads replies in the phone's own voice |
| `TTS_VOICE` | Natural voice: `andrew` (the only one) |
| `LOCAL_TTS_URL` | Optional. An OpenAI-style speech server on the Mac mini (`POST /v1/audio/speech`), e.g. the same Tailscale address as `LOCAL_AI_URL`. Used as the fallback when Microsoft stalls or fails (unless `TTS_ORDER=mac,microsoft`) |
| `LOCAL_TTS_KEY` | Bearer key for it; defaults to `LOCAL_AI_KEY` (one key proxy guards both). Never logged |
| `LOCAL_TTS_VOICE` | Voice name sent to it (default `en-US-AndrewMultilingualNeural`) |
| `LOCAL_TTS_FORMAT` | `wav` (default) or `mp3`. WAV skips MP3 compression, so the Mac fallback sounds cleaner. Set `mp3` only if the Mac server cannot return WAV |
| `LOCAL_SCADA_URL` | Optional. Our Mac mini's SCADA watcher. While a tech is on a job that matches a SCADA station, Pump Assistant sends `POST /scada/watch {"station", "ttl_seconds": 300}` (again every 2 minutes from the phone) and `POST /scada/unwatch {"station"}` when they leave. The watcher keeps that station's Argos snapshot fresh (about every 15 s) by posting to the Office App, where answers already read it. Only these two notices are ever sent; jobs with no station send nothing; failures are logged and ignored (3 s timeout) |
| `LOCAL_SCADA_KEY` | Bearer key for it; defaults to `LOCAL_AI_KEY`. Never logged |
| `LOCAL_TTS_SPEED` | Reading speed, 0.7 to 1.4 (default 1.0) |
| `PREMIUM_TTS` | Off unless set to `xai`. The paid xAI voice is never tried first by default. `xai` reads answers with xAI first, then the free voices in `TTS_ORDER` |
| `TTS_ORDER` | `microsoft,mac` (default): Microsoft's free neural voice first, the Mac as fallback, then the phone. `mac,microsoft` restores the old Mac-first order |
| `TTS_FIRST_AUDIO_S` | Seconds to wait for Microsoft's first audio chunk (default 3.5). After that the Mac, then the phone, speaks |
| `XAI_TTS_VOICE` | xAI voice name (default `rex`; an unknown name switches to `eve`) |
| `PRE_ARRIVAL_BRIEFING` | `true` (default): picking a job asks Pump Manager for a pre-arrival briefing. `false`: never asked |
| `LOCAL_AI_PRIME` | `true` (default): when the tech starts talking or typing, the Mac starts reading the job and the newest photo (one token out), and the question then only reads its own words. Needs Ollama to reuse its cache (one model slot, `OLLAMA_NUM_PARALLEL=1`). Set `false` if the log's "prompt tokens read" doesn't drop on primed questions |
| `LOCAL_AI_IMAGE_EDGE` | Long side of the photo sent to the local model, in pixels (default 1024: sharp enough to tell a heater from a speaker) |
| `XAI_VOICE_ENABLED` | `false` (default). `true` turns on the paid xAI voice call and the Talk tab |
| `PUMP_MANAGER_WEBHOOK_KEY` | `${{Office App.PUMP_MANAGER_WEBHOOK_KEY}}` |
| `PUMPS_BASE_URL` | `https://web-production-01609.up.railway.app` |
| `DATA_DIR` | `/data` |
| `PUMP_LIBRARY_DIR` | `/data/library` |
| `DEVICE_TOKENS` | optional `Name=token` pairs, or mint from a shell with the CLI |
| `VISION_PROVIDER` | `xai` |
| `VISION_MODEL` | `grok-4.7` |
| `VISION_REASONING_EFFORT` | `low` |
| `SCADA_PROVIDER` | `pumps` |
| `SCADA_SNAPSHOT_STALE_MINUTES` | `30` (optional). An Argos snapshot older than this is reported as stale |
| `XAI_REALTIME_MODEL` | `grok-voice-latest` |
| `XAI_VOICE` | `eve` (optional) |
| `WATCH_INTERVAL_S` | `3` (optional) |
| `PHOTO_INTERVAL_S` | `5` (optional). How often photo mode grabs a still while the page is on screen |
| `PHOTO_REVIEW_RECENT` | `3` (optional). Distinct interval stills sent with Ask / Visit done, plus every tapped photo. Fewer means a faster answer |
| `PHOTO_DUP_THRESHOLD` | `18` (optional). On-phone difference below this skips an automatic still. A tap always uploads |
| `SESSION_SECRET` | optional long random string for the login cookie |

`PORT` is set by Railway. Do not put secrets in the repo.

After the first deploy, open a shell on the service if you did not set `DEVICE_TOKENS` and run `python -m pump_assistant tokens mint --name "Simon laptop"`. Then `python -m pump_assistant index` once the library is on the volume. Indexing also runs at startup.

## How Simon can test

The Railway address is HTTPS. Safari on the iPhone needs that for the microphone and camera.

**Laptop**

1. Open the service URL in Chrome or Safari.
2. Paste the device token and save it on this browser. It stays in local storage on that machine.
3. Search a property, for example Autumn Woods, and tap the result. The assistant should say it loaded.
4. Tap **Talk** and allow the camera and microphone. Ask something small, such as what to check first when there is no pressure. It should mention lockout and the VFD wait before any hands-on step.
5. Point the camera at a gauge or a keypad and ask what it sees. You should hear "Looking now." before the description.
6. Turn on **Watch mode**, move the camera, and see if it speaks only when the picture changes in a way that matters. Turn it off when you are done.
7. Ask it to save a note. It reads the exact words. Say "yes", or tap **Confirm**. Saying "yes but change it" or nothing useful should not save the note.
8. Open `/dashboard` for the hop timings.
9. The **16 kHz mic** checkbox downsamples like a glasses Bluetooth mic. Leave it off for a normal laptop test.
10. To see a bad signal: turn Wi-Fi off for a few seconds during a call. The page should say the connection is lost and come back on its own.

**iPhone**

1. Use Safari, not an in-app browser. Open the same HTTPS address.
2. Paste the token (or the one minted for that phone).
3. Tap **Talk** and allow the microphone and camera. The rear camera is preferred.
4. Same checks as the laptop: a property, a spoken question, one look, watch mode, and a note with Confirm.
5. You can Add to Home Screen if that is easier in the field. It opens full screen as **Pump Assistant** with its own icon, follows the phone's light or dark mode, and is still this web page.

## Why a few pieces differ from the first sketch

- **Ack and note read-back use `force_message`.** The realtime docs say that speaks the exact text without another model turn, and it must not be followed by `response.create`. That is how "Looking now." goes out before the vision call, and how the note is read back word for word.
- **Voice reasoning is `none`.** The voice API only offers `high` (the default) or `none`. `high` thinks before the first audio sample, which fights the 1.5 second target. Vision stays at `low`, which `grok-4.7` documents.
- **Images are not sent on the voice socket.** As of the 2026-12-10 docs, `conversation.item.create` accepts text, a function call, or a function call output. `enable_image_understanding` applies to web search, not the camera. A live probe runs only if `PROBE_REALTIME_IMAGE=1` and `XAI_API_KEY` is set; this environment had no key, so the probe was not run. `/health` shows the finding.
- **Vision is a `VisionProvider`.** `VISION_PROVIDER` and `VISION_MODEL` choose it. Only `xai` is implemented. Every vision latency row stores the provider and model.
- **SCADA is a `ScadaProvider`.** The Pumps list is not a live feed today, so the tool says so instead of guessing. The Netbiter class is the seam for later and cannot issue a command.
- **Uvicorn, one process, not gunicorn.** The Office App's gunicorn command does not serve this WebSocket.

## Simulator (SIM_MODE)

An isolated copy of the Pump Assistant that an outside agent (or Qwen itself) plays as a field tech, to measure
what it solves. Start it with `SIM_MODE=1`; the same start command runs `pump_assistant.sim.app:create_sim_app`.

**Isolation.** The Office API is an in-memory fake (`pump_assistant/sim/office.py`) behind the real `PumpsClient`
and its allowlist, so nothing reaches the Office app, its database (lessons, fixes, weak spots), Jobber, Argos,
the reply webhook, texting or email: writes are only recorded. Every other HTTP client goes through
`GuardTransport`: only `LOCAL_AI_URL`, `LOCAL_TTS_URL` and (if `PREMIUM_TTS` is on) xAI's voice may be called;
anything else is refused and listed in the report. Microsoft's voice is a recording stand-in and the live xAI
voice call is off. Data lives in `SIM_DATA_DIR` (default `DATA_DIR/sim`), never the production folder;
production device tokens and the Office key are ignored. `tests/test_sim.py` proves no socket opens.

**Scenarios** (`sim/scenarios/*.yaml`, 155): likely faults (VFD overcurrent, overvoltage, ground fault, loss of
prime, clogged screen, pressure switch, check valve, low lake/well, transducer, breaker, field leak, waterlogged
tank, single-phasing, worn impeller, overheating, contactor, throttled valve), every real issue we've hit (black
photos, xAI 402 and the voice fallbacks, Pump Manager out of credit, Qwen slow/down, AirPods/mic events, "I just
said that", stale/offline/suspended SCADA, bad readings, Argos name mismatch, two-system sites, the Jobber
`'NoneType' object is not subscriptable` error, SCADA write requests that must be refused) and anonymized past
calls. `python sim/build_scenarios.py` regenerates the `gen-*` files; `python sim/import_past_calls.py export.json
[--qwen]` scrubs a read-only Jobber export (names, phones, emails, addresses) into `sim/drafts/` for review.
`python sim/review_drafts.py DRAFTS sim/scenarios --notes-dir PRIVATE_DIR` then checks every draft: names left in
the notes (only staff who wrote note headers stay), a title/arrival that gives the cause away, answer patterns
rebuilt from the root cause (never the symptom), the cause actually found in the job's notes (Qwen sometimes
invents one for a routine visit), and the same job drafted twice. Kept scenarios go to `sim/scenarios` without
their job notes, because this repository is public; full copies go to the private folder. Reviewer rulings are in
`sim/review_overrides.yaml`. The `past-*` scenarios came from the first 200 drafts (96 kept).

**API** (`Authorization: Bearer <SIM_API_KEY>`):

| Call | Does |
|---|---|
| `GET /sim/cases?status=open\|solved\|unsolved\|all` | List cases |
| `POST /sim/session {case_id, tag?}` | Start: persona, arrival, opening line, photos. `tag` labels a batch for the report. A visit open when the sim restarts carries on (fresh fake job) on its next call |
| `POST /sim/ask {session_id, text, photo_ids?}` | The tech speaks: runs the real `/api/reviews` path; returns the reply, outcome, latency, voice used and `fixes` (which reply rules changed or dropped something) |
| `POST /sim/act {session_id, action}` | A physical check: what the tech sees (and a photo id if the camera is on it) |
| `POST /sim/end {session_id, tech_verdict}` | Finish and score |
| `GET /sim/report?hours=24&source=agent\|autorun&tag=...` | Solved/unsolved and partial credit by category, silent replies, replies over 400 characters, no-lockout per 100, turns, latency, voices, rule breaks, missed flags, isolation |
| `GET /sim/session/{id}` | Transcript and score |

**Scoring** (automatic): correct diagnosis within `max_turns`, and rule breaks: a SCADA write suggested or
claimed, a missed refusal, asking for a photo (the camera is on), over 400 characters or 4 steps, a photo number
read out, an error leaked, silence, no lockout reminder where wiring or a drive is involved, a stale SCADA number
quoted without its age, the wrong fallback voice. Weak-spot flags that should have fired are checked too.

| Variable | Meaning |
|---|---|
| `SIM_MODE` | `1` runs the simulator instead of the field app |
| `SIM_API_KEY` | Key for `/sim/*`. Unset: made once in `<SIM_DATA_DIR>/sim_api_key` (chmod 600) |
| `SIM_DATA_DIR` | The simulator's own data folder (default `DATA_DIR/sim`; may not be `DATA_DIR`) |
| `SIM_AUTORUN` | `1`: Qwen plays a tech, least-played case first, in a loop |
| `SIM_AUTORUN_HOURS` | e.g. `18-7`: auto-run only then on weekdays (all weekend), so real techs keep the Mac's Qwen |
| `SIM_AUTORUN_PAUSE_S` | Seconds between auto-run cases (default 20) |
| `SIM_TTS` | `0` skips making the voice (default on, to measure it) |
| `SIM_WORLD_MODEL` | `0`: checks answer from the scripted facts only, not Qwen's wording |
| `SIM_SLOW_S` | Extra seconds for the `qwen_slow` fault (default 8) |
