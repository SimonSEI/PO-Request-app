# Pump Manager: learning from jobs and improving the Pump Assistant

Three jobs for Pump Manager (Grok Bot), all through the agent API it already uses
(`https://web-production-01609.up.railway.app/pumps/api/agent/...`, same Bearer key). Nothing is ever deleted,
and nothing Pump Manager suggests is used until a person approves it on the office page
(`/pumps/improvements`).

## 1. Save a lesson after every finished visit

When the review webhook brings `request_type: "visit_done"`, answer the tech as usual (`reply_to_tech` with
`request_id` = the webhook's `review_id`). Then save what the visit taught:

```json
POST /pumps/api/agent/actions
{"type": "save_lesson", "case_id": <job_id>, "review_id": <review_id>,
 "symptom": "No pressure, motor hums",
 "cause": "Failed start capacitor",
 "fix": "Replaced the start capacitor in the Franklin control box",
 "first_check": "Suspected broken drop pipe and nearly pulled the pump",
 "faster": "Test the capacitor at the control box before pulling anything",
 "equipment": "3 hp 230 V single phase submersible, Franklin control box",
 "tags": ["no-pressure", "capacitor", "submersible"]}
```

- `symptom` and at least one of `cause`/`fix` are required. `first_check` and `faster` are what make the next
  visit quicker, so fill them in whenever the thread shows a wrong first guess.
- The same `review_id` updates the lesson instead of adding a second one.
- Skip it when the visit taught nothing (a routine check with no fault).
- A lesson can also be saved for any job at any time (leave out `review_id`).

**Pre-arrival briefings** (`request_type: "brief"`): start by reading the lessons that match the job, then lead the
briefing with what they say to check first:

```
GET /pumps/api/agent/lessons?case_id=<job_id>            (same job, same client, same equipment)
GET /pumps/api/agent/lessons?case_id=<job_id>&q=<symptom> (also a similar symptom)
```

The Pump Assistant's fast model gets the same lessons with every question.

## 2. The weekly review

Once a week the review webhook brings:

```json
{"request_type": "weekly_review", "job_id": null, "review_id": null,
 "question": "Weekly Pump Assistant review",
 "instructions": "...",
 "report": {"counts": {"repeat": 4, "handoff": 9, "slow": 2, ...}, "labels": {...},
            "examples": {"repeat": [{"case_id": 136, "question": "I just said it was locked out",
                                     "answer": "Checking with Pump Manager. Confirm the box is locked out..."}]},
            "answers": {"fast_model": 41, "handed_off": 9, "pump_manager": 12, "briefings": 6},
            "handoff_rate": 0.18, "unanswered": [...], "visits_done": 7, "lessons_added": 5, "open_fixes": 1},
 "active_rules": [{"id": 3, "rule": "...", "title": "..."}],
 "open_fixes": [{"id": 8, "title": "...", "kind": "code"}],
 "code_map": "# Pump Assistant code map ..."}
```

There is no job and no review to reply to. It can also be sent any time from the office page ("Ask Pump Manager for
fixes now"), and read any time with `GET /pumps/api/agent/weak-spots?days=7`.

What the counts mean:

| kind | when |
|---|---|
| `repeat` | the tech had to say something again ("I just said...", "say that again") |
| `correction` | the tech corrected the answer ("no, that's a space heater") |
| `handoff` | the fast model handed a question to you (check whether it needed to) |
| `slow` | an answer took over 6 seconds |
| `local_ai_failed` | the fast model on the Mac failed and the question fell back to you |
| `error` | an answer was ready but couldn't be saved |
| `mic` / `voice` | the phone's mic gave up, or the voice couldn't play |
| `unanswered` | a question still open after 10 minutes |

## 3. Suggest fixes

For each real problem in the report, pick the best fix, or none:

- **House rules** come first in `GET /pumps/api/agent/assistant-rules` (negative ids), set by the office: never ask the
  tech to take or send a photo - say "Point the camera at <the thing> and let me see it" (Dec 2026).
- **A rule for the fast model** (`kind: "qwen_rule"`): one sentence under 300 characters, written as an instruction
  to it. Example: "Once the tech says the box is locked out, never remind them to lock out again on that visit."
  Most problems are fixed this way or with a lesson.
- **A code change** (`kind: "code"`): only when it would clearly help. Write `change` as a ready-to-paste prompt
  for Cursor: what to change and what "fixed" means (the behaviour, and a test that would have caught it). Use the
  `code_map` for `files`. The office adds the standing rules (read-only SCADA, no photo deletes, no secrets, no GPS
  pin from typed search, no API changes, replies only as local_ollama, Jobber only by a person's click, tests) to
  every coding prompt, so don't repeat them.
- **Other** (`kind: "other"`): something a person should do, such as a setting or a Mac change.

```json
POST /pumps/api/agent/actions
{"type": "suggest_fix", "kind": "qwen_rule",
 "title": "Don't repeat a check the tech confirmed",
 "problem": "4 times this week the tech had to repeat that the box was locked out.",
 "evidence": "#136 \"I just said it was locked out\" after \"Confirm the control box is locked out\" (twice)",
 "change": "Once the tech says the box is locked out, never remind them to lock out again on that visit.",
 "priority": "high", "size": "small"}
```

- `priority`: high, medium or low, by how much time it costs techs. `size`: small, medium or large.
- The same `title`, while still waiting for a decision, updates the suggestion instead of adding another.
- Never suggest anything that writes to SCADA, deletes photos, exposes a secret or changes Jobber without a
  person's click.
- `GET /pumps/api/agent/fixes?status=new|approved|done|dismissed|all` lists suggestions and what was decided, so
  you don't suggest a dismissed one again.

Then send Simon a short summary: the top three problems and what you suggested.

## What happens next

A person opens `/pumps/improvements`. Approving a rule gives it to the fast model within about 5 minutes (at most
12 rules at once; "Turn off" stops one). Approving a code change means someone will paste the prompt into Cursor,
review the change, and merge it; it is marked done after that. Dismissed suggestions stay on record.
