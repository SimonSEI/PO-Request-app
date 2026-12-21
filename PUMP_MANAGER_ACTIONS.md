# Pump Manager: doing tasks and suggesting improvements

Pump Manager answers questions from the "Ask Pump Manager" panel in Pumps. Besides text, its answer can
**offer actions** (shown as buttons) and **ideas to improve the app**. Nothing is done until someone in
the office clicks **Do it**. The click runs the app's own route, so Jobber changes still need that
person's click, as everywhere else in the app.

## What Pump Manager receives

Every question POSTed to `PUMP_MANAGER_WEBHOOK_URL` now also carries:

- `how_the_app_works`: a short description of the workflow and tabs.
- `actions_you_can_offer`: each action type with what it does and its params.
- `reply_format`: how to answer.
- `context.case_id`: the watchlist item open in the panel, when there is one.

## How to answer

POST to `<WEBSITE_URL>/pumps/api/assistant/reply` with `Authorization: Bearer <PUMP_APP_REPLY_TOKEN>`:

```json
{
  "conversation_id": "...",
  "message_id": "...",
  "answer": "Found Jobber quote #9301 for Banyan Bay. Click below to track it.",
  "actions": [
    {"type": "track", "kind": "quote", "number": "9301"},
    {"type": "status", "case_id": 128, "kind": "waiting_vendor", "text": "Asked Tom for a date"}
  ],
  "suggestions": ["Read fiberglass tank quotes from Wettech too"]
}
```

`actions` and `suggestions` are optional, at most 5 of each. `label` is optional on an action and
replaces the button text.

## Action types

| type | params | does |
|---|---|---|
| `track` | `kind` (quote, job or request), `number` | Puts a synced Jobber record on the Job Watchlist |
| `link` | `case_id`, `kind` (quote, invoice or job), `number` | Links a Jobber record to a watchlist item |
| `unlink_invoice` | `case_id` | Takes a wrongly linked invoice off an item (nothing changes in Jobber) |
| `status` | `case_id`, `kind`, `text`, `on` (optional) | Posts a status update (`kind`: parts_ordered, waiting_vendor, client_notified, scheduled, in_progress, work_done, on_hold or note) |
| `urgent` | `case_id`, `on` | Moves a quote up with the jobs, or back down |
| `follow_up_tomorrow` | `case_id` | Postpones the vendor follow-up to the next working day |
| `done` | `case_id`, `note` | Marks an item done |
| `new_item` | `title` or `client_name`, plus `site`, `vendor` and `description` (optional) | Starts a new watchlist item |

The app checks each action when the answer arrives. An unknown type, a missing item, or a Jobber
number that isn't synced shows as "can't", with the reason. The app builds the route itself; it is
never taken from Pump Manager's answer. Deleting, marking bills paid, and sending emails are not
offered.

## Agent API: Pump Manager acting directly (Nov 2026)

Pump Manager can also read and act without a click. Every call carries `PUMP_MANAGER_WEBHOOK_KEY` (the same key
the app sends with questions; find its value in Railway → Office App → Variables). Any of these works:
`Authorization: Bearer <key>`, `Authorization: <key>`, or `X-Api-Key: <key>`. Pump Manager's reply token
(`PUMP_APP_REPLY_TOKEN`) is accepted the same way. Without a key, or with a wrong one, the call gets a 401.
`GET /pumps/api/agent` lists the endpoints and action types.

### Read

| GET | returns |
|---|---|
| `/pumps/api/agent/jobs?status=open\|all&q=` | Jobs with client, Jobber client and property, Jobber job #, linked quote/invoice/request, synced Jobber items, vendor bills, steps, status, to-dos |
| `/pumps/api/agent/jobs/<id>` | One job, plus its description, suggested quote matches and the last 50 history entries |
| `/pumps/api/agent/bills` | Vendor bills to pay and bills paid lately (read only) |
| `/pumps/api/agent/maintenance?month=YYYY-MM` | The month's maintenance visits: told, visit done, the vendor's invoice in, our invoice # (from Jobber or typed) |
| `/pumps/api/agent/scada` | SCADA rows: state (incl. Awaiting payment), years, renewal quote/job/invoice, a renewal found in Jobber to confirm. Each row's latest Argos reading (`live`, `captured_at`) and `systems` - every Argos station at that site (Turn Leaf has two). Argos names match by site ("Lely - Pump System" -> LELY) or by `ARGOS_NAMES` in pumps.py (Corsa/Estero Crossing, Community School of Naples, The Reserve); stations not on the renewal list come after as `snapshot_only`, one row per site |
| `/pumps/api/agent/todos` | Open to-dos |
| `/pumps/api/agent/actions` | The action types and their params |
| `/pumps/api/agent/jobs/<id>/photos` | The job's shown field stills: its 5 most useful (sent with a question, tapped, or marked relevant first; no black frames or near-duplicates). The rest are hidden, never deleted: `?all=1` lists them too, and `set_photo_flags` with `relevant: true` or `hidden: false` keeps one shown. `?for_invoice=1` keeps only photos flagged for an invoice. Each row has metadata and `url` (same Bearer token). `GET` that url for the JPEG; add `?format=json` for base64 and `?thumb=1` for the thumbnail |
| `/pumps/api/agent/photos/unreviewed` | Stills not yet reviewed, across jobs |
| `/pumps/api/agent/photos/<id>` | One JPEG, or `?format=json` for metadata plus base64 |
| `/pumps/api/agent/jobs/<id>/thread` | The full tech / Pump Manager conversation for that job, including checklist steps |
| `/pumps/api/agent/reviews?status=pending` | Review requests waiting on Pump Manager |
| `/pumps/api/agent/sites` | Pump-site pins: client, address, pump name, lat/lng, and whether the pin came from Jobber, the Census geocoder, or a tech |
| `/pumps/api/agent/locate?lat=&lng=` | Best matching job and the nearest alternatives, with distance in metres |

### Act

`POST /pumps/api/agent/actions` with `{"type": "<action>", ...params at the top level}` - e.g.
`{"type": "link_quote", "case_id": 123, "number": "9203"}`. `{"action": "<action>", "params": {...}}` is accepted too.
`GET /pumps/api/agent/actions` lists every type, its params and this format. Linking a quote, invoice or job that's
already on the item answers success (`"already": true`) and adds nothing to its history. It takes the Ask panel's types
(above) and these:

| type | params | does |
|---|---|---|
| `link` | `case_id`, `kind` (quote, invoice, job or **bill**), `number` | Links a Jobber record by its #, or puts a vendor bill (by vendor invoice #) on the job |
| `add_note` | `case_id`, `text` | Adds a note to the job's history |
| `set_step` | `case_id`, `step`, `value` (`YYYY-MM-DD` done that day, `""` not done, `"na"` not needed) | Ticks, unticks or skips one step |
| `link_quote` | `case_id`, `number` | Links a synced Jobber quote, replacing an archived or wrong-client one |
| `link_invoice` | `case_id`, `number` | Links our Jobber invoice to the job's vendor bill |
| `visit_done` | `account`, `vendor` (Wettech/Gulfshore), `month` (YYYY-MM), `done` | Marks a maintenance visit done (or not) |
| `our_invoice` | `account`, `month`, `number` (`""` clears) | Our invoice # for the account's visit that month |
| `told` | `account`, `vendor`, `month`, `told`, `how` | The vendor told (or not) of the visit |
| `scada_renewal` | `scada_id` (or client), `year`, `quote`, `job`, `invoice` | Records a SCADA renewal; the invoice # moves the renewal date on |
| `ok_to_pay` | `case_id`, `undo` | Says a vendor bill can be paid (never marks it paid) |
| `create_todo` / `dismiss_todo` | `title`, `detail`, `due_on` / `todo_id` | Adds a to-do / ticks one done |
| `untrack` | `case_id`, `reason` | Not a Wettech job: takes it off Pumps (soft - cancelled, kept, Restore brings it back) |
| `no_track_account` | `account`, `on` | An account that isn't Wettech's pump work: its Jobber records aren't tracked |
| `attach_doc` | `case_id`, `filename`, `content_base64`, `kind` (report, bill or quote), `jobber_note` (optional) | Files the document on the item like an upload; a report on a maintenance item ticks "Report logged"; `jobber_note: true` also adds it to the item's Jobber job as a note with the file (our rebranded report only) |
| `bill_fields` | `doc_id`, `vendor`, `total`, `bill_date` (any of them) | Corrects a vendor bill as read (e.g. read without Claude: vendor and amount blank). Never marks it paid |
| `upload_photo` | `case_id`, `content_base64`, `source` (`interval`, `tap`, or `upload`), `caption`, `device_name`, `lat`, `lng` | Saves a still on the job. An interval frame that matches the previous one is skipped. Never deletes |
| `set_photo_flags` | `photo_id`, `relevant`, `hidden`, `for_invoice`, `reviewed`, `note` | Marks a still. Hidden stays on the job. There is no delete |
| `request_review` | `case_id`, `request_type` (`ask`, `visit_done`, `followup`), `question`, `photo_ids` | Opens a turn on the job thread. If `PUMP_MANAGER_REVIEW_WEBHOOK_URL` is set, a small JSON POST goes there |
| `reply_to_tech` | `case_id`, `text`, `request_id` (optional), `steps` (optional list) | Pump Manager's answer. Numbered lines become a checklist. Also a note on the job. Never ask the tech to take or send a photo - the camera is already on: say "Point the camera at the gauge and let me see it" |
| `tick_steps` | `case_id`, `message_id`, `done` (step numbers) | The tech ticks a step. The step stays |
| `confirm_pump_location` | `case_id`, `lat`, `lng` | Saves the GPS point the tech confirmed onto that pump (one pin, updated in place — not a trail) |

`status` also takes `waiting_quote`, `quote_received` and `waiting_approval`.

The answer is `{"success", "action", "case_id", "undo_id"}`, or `{"success": false, "error"}` with a 400.

- Each action runs through the app's own route, the same one an office click uses, as the user **"Pump Manager"**.
  It is logged in the job's history as "Pump Manager action: <what>".
- Each action goes on the Undo list (24 hours), labelled with Pump Manager's name. Office users can undo it there.
  Pump Manager can undo its own actions with `POST /pumps/api/agent/undo {"undo_id"}`, but not anyone else's.
- **Never allowed:** deleting, marking bills paid (or unpaid, or on hold), and sending email. These are refused
  even if an action would lead to one of those routes.
- Jobber is still only changed by a person's click. Routes that write to Jobber (drafting a quote or an
  invoice, adding a Jobber note) refuse Pump Manager the same way they refuse the mailbox scan.

## Tech-requested Argos actions: approve each one (Dec 2026)

A tech can ask, through the Pump Assistant, for one of `acknowledge_alarm`, `reset`, `start` or `stop` at one station. The Office App only stores the request and tells you on the review webhook (`{"request_type": "argos_action", "argos_request_id", "job_id", "station", "action", "tech"}`). Nothing in the Office App or the Pump Assistant talks to Argos. You act on Argos yourself, and only after Simon approves that one request. Setpoint, PID, override and every other change can't be requested: those are refused with a 400 and no row is made.

- `GET /pumps/api/agent/argos-requests?status=pending|approved|denied|done|failed|expired|all&case_id=&log=1` lists requests, pending first. `log=1` adds each request's audit log.
- `POST /pumps/api/agent/argos-requests/<id>/status` with `{"status", "note"}` moves one request on. You may set `approved`, `denied`, `done` or `failed`. A note is required for `denied` and `failed`. Allowed moves: pending → approved or denied; approved → done, failed or denied. A pending request can't go straight to done. Setting the same status again changes nothing. Any other move is a 409. Add `"tell_tech": true` when approving to also tell the tech it was approved; this is off by default.
- A request still pending after 2 hours expires, and an expired request can't be approved. Approved requests don't expire; after 2 hours they show as "approved, not finished".
- On done, failed, denied or expired, the tech gets a message on the job thread. Every change is kept in the audit log.
- Only `PUMP_MANAGER_WEBHOOK_KEY` opens these routes. `SCADA_SNAPSHOT_KEY` does not.
