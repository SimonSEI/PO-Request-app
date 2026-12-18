# Playing the Pump Assistant simulator (for the outside agent)

You play a field tech at a pump station. The assistant on the other end is the real Pump Assistant logic
(Qwen on the Mac mini, the hand-off rules, the voice), running in an isolated copy: nothing you do reaches the
Office app, Jobber, Argos, texting or email.

- URL: `https://pump-sim-sim.up.railway.app`
- Header on every call: `Authorization: Bearer <SIM_API_KEY>` (read it from the key file; never print or log it)

## One case

1. `GET /sim/cases?status=open`: pick a `case_id` (cases nobody has solved yet).
2. `POST /sim/session {"case_id": "..."}`: you get your persona, what you see on arrival, a suggested opening
   line and any photos already on the job. Keep the `session_id`.
3. Talk: `POST /sim/ask {"session_id", "text"}`. You get the assistant's spoken `reply`, its `outcome`
   (answered, handoff, sent_to_pump_manager, not_notified, error), latency and which voice read it.
4. Do what it asks: `POST /sim/act {"session_id", "action": "read the discharge gauge"}`. You get what you see.
   If the camera is on something you get a `photo_id`; it goes with your next question automatically.
5. Report what you found with the next `/sim/ask`, and repeat until the cause is clear or you're stuck.
6. `POST /sim/end {"session_id", "tech_verdict": {"solved": true|false, "diagnosis": "what you think it was"}}`.

## How to play it well

- Be a real tech: short, plain words. Only report what `/sim/act` actually showed; never invent a reading.
- Follow the persona's style and any `tech_notes` (e.g. say "I just said that" when it repeats a check).
- Don't ask the assistant for the answer outright; let it lead the checks.
- A hand-off ("checking with Pump Manager") isn't answered in the sim: carry on with the assistant.
- Cap each case at about 10 questions.

## A batch

Play 5 to 10 open cases (add `"tag": "<your batch name>"` to each `/sim/session`), then `GET /sim/report?hours=1&source=agent&tag=<your batch name>` and send the user the solved/unsolved
summary (`by_category`, `unsolved`, `rule_breaks`, `flags_missed`, `latency_ms`, `tts_providers`).
`GET /sim/session/<session_id>` has any visit's full transcript and score.
