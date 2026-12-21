# Quotes (Cotizaciones)

Field technicians request quotes from their phones, in Spanish or English. **The app never prices or builds a
quote.** The AI assistant **Quote Processor** drafts each quote in Jobber. This module sends Quote Processor the
requests and shows what it built.

- Phone app: `/quotes/` (tile **Quotes** on the dashboard, for technicians and office logins)
- Office settings: `/quotes/admin` (office/admin logins; also linked from **Admin Panel → Quotes Settings**)
- Code: `quotes.py` (server), `quotes_page.py` (pages), `tests/test_quotes.py`

## Flow

| Screen | What happens |
|---|---|
| **Home** | One big button: **Necesito una cotización / I need a quote**. Hold it and talk, or tap it to start and tap again to stop (easier with gloves). **Escribir / Type it** and **Fotos / Photos** are under it. Below that is **My quotes**: each request with its status (drafting, ready for review, sent, approved, waiting…). |
| **Check what you said** | The recording is transcribed (Whisper large-v3 by default). The tech fixes it by typing, **Add more** (voice, added at the end) or **Say it again** (voice, replaces it). When he mostly spoke Spanish, the English version Quote Processor will get is shown under the text. Photos can be added here. |
| **Which client?** | The client name and address he said are looked up in Jobber (clients and their properties) with fuzzy matching: accents, misspellings and street abbreviations are forgiven, and the house number must match. He taps one of the top 3, each shown with its address. He can also search again, or **save and pick the client later**. |
| **Check and send** | Summary, then **Send to Quote Processor**. |
| **Drafting** | "Quote Processor is drafting your quote…" with the steps and a timer. If there's no answer after 10 minutes: **Delayed: the office has been notified** (and the office gets an email). |
| **Review** | The quote as Jobber has it: title, line items, quantities, prices, total, in big text in the tech's language. Estimates are yellow and "Parts – needs pricing" lines are red. **Ask for a change** (voice or typing, e.g. "make it 8 pop-ups, not 6") goes to Quote Processor, and the screen refreshes when the change is done. |
| **Actions** | **Send to client** · **Show client** (full-screen view for the client, English/Español) · **Client approved** (then pick a visit date, or send it to the office scheduling queue) · **Waiting on client** (with an optional follow-up reminder) · **Save draft for office** (emails the office so Beatriz can review it). |

A quote with lines that still **need pricing** can't be sent or marked approved. The tech saves it as a draft
so the office can price those lines first.

## Setup: environment variables

Required (Railway → the Office App service → Variables):

| Variable | What it is |
|---|---|
| `QUOTE_PROCESSOR_WEBHOOK_URL` | Quote Processor's webhook URL. Every request, change request and action is POSTed here. |
| `QUOTE_PROCESSOR_WEBHOOK_SECRET` | Shared secret for HMAC-SHA256 signatures, used in both directions. Generate one with `python -c "import secrets; print(secrets.token_urlsafe(48))"` and give the same value to Quote Processor. It stays on the server and is never sent to the phone. |
| `CALLBACK_URL` | The full public URL of this app's callback endpoint: `https://<your-office-app-domain>/quotes/api/callback`. Every request includes it as `callback_url`. |

Voice (speech to text). One of these is needed; the first one set wins, in this order:

| Variable | Default / notes |
|---|---|
| `GROQ_API_KEY` | Simplest. Uses Groq's `whisper-large-v3` (fast, handles accents and mixed Spanish/English). |
| `XAI_API_KEY` | The xAI key Pumps' Grok already uses, so voice works with nothing new to set. Uses xAI's `grok-voice-transcribe-2.0` at `https://api.x.ai/v1/stt` (detects the language and follows switches between Spanish and English mid-sentence). `QUOTES_STT_KEYTERMS` (comma-separated, each at most 50 characters) replaces the built-in irrigation words it is steered toward. |
| `QUOTES_STT_API_KEY`, `QUOTES_STT_URL`, `QUOTES_STT_MODEL` | Checked first. Any OpenAI-compatible `/audio/transcriptions` endpoint, for example a self-hosted Whisper large-v3. With only `OPENAI_API_KEY` set, OpenAI's `gpt-4o-transcribe` is used. |
| `QUOTES_STT_LANGUAGE` | Leave unset so the language is detected per recording (best for mixed sentences). Set it to `es` to force Spanish. |
| `QUOTES_STT_PROMPT` | Optional. Replaces the built-in bilingual irrigation vocabulary hint (pop-ups, rotores, válvula, Rain Bird, Hunter…). |

Without a speech key, the big button tells the tech to type instead.

Already in the Office App and reused here:

- **Login, roles, sessions:** technicians use Quotes; office/admin logins can see every request and change settings; property managers never see it. `QUOTES_USERS=jose,luis` optionally limits which technicians see it.
- **Jobber:** the Jobber app connected in **Pumps** (`PUMPS_JOBBER_CLIENT_ID/SECRET`, or through the Pumps service when `PUMPS_URL` is set), the same connection Vendor Invoices uses. Tokens stay on the server. Quotes needs read access to Clients/Properties/Quotes, and write access to Quotes/Jobs if Send/Approve should go straight through Jobber's API (see below).
- **`ANTHROPIC_API_KEY`:** Claude translates Spanish into English for Quote Processor, picks the client name and address out of the transcript, and translates line items for the Spanish client view. Without it, the transcript is sent as spoken and a simpler rule finds the name and address.
- **Email** (Microsoft 365 or SMTP, via `send_app_email`): delay alerts, drafts saved for review, approvals to schedule, follow-up reminders.

Optional:

| Variable | Default | |
|---|---|---|
| `QUOTES_OFFICE_EMAIL` | `NOTIFICATION_EMAIL` | Where office alerts go. It can also be changed on the Settings page. |
| `QUOTES_DELAY_MINUTES` | `10` | Minutes with no answer before a request shows "Delayed" and the office is emailed. |
| `QUOTES_ACTIONS_VIA` | `auto` | How Send/Approve reach Jobber. `auto`: through Jobber's API when it has the mutation, otherwise Quote Processor does it. `jobber`: only through the API. `quote_processor`: always through Quote Processor. |
| `QUOTES_WEBHOOK_MAX_ATTEMPTS` | `14` | Delivery tries before giving up (backoff 15 s → 1 h, about 5 hours in total). The office is emailed when it gives up. |
| `QUOTES_CALLBACK_MAX_SKEW_SECONDS` | `600` | How old a signed callback timestamp may be. |
| `QUOTES_CLAUDE_MODEL` | `claude-opus-5-5` | Model used for translation and extraction (low effort). |
| `QUOTES_AUTO_RUN` | `true` | `false` stops the 20-second background cycle (retries, delay alerts, Jobber polling, reminders). |

After deploying: open **/quotes/admin**. Every connection should show ✓. Click **Send a test ping to Quote
Processor**, then turn on **Send to client** / **Client approved** for the techs who should have them.

## Quote Processor as a Grok Bot

Techs never leave the Office App. Quote Processor (the Grok Bot that already drafts our quotes in Jobber)
gets each request through a webhook routine and reports back to the app.

1. Generate the shared secret: `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
   Set it as `QUOTE_PROCESSOR_WEBHOOK_SECRET` on the Office App service, and save the same value in
   Quote Processor's **Vault** as "Office App callback secret".
2. Paste the message below into Quote Processor's chat. It creates a routine with a webhook trigger.
3. Open the new routine. In its **Webhook** section, copy **POST to** into `QUOTE_PROCESSOR_WEBHOOK_URL`
   and the key into `QUOTE_PROCESSOR_WEBHOOK_KEY`.
4. Set `CALLBACK_URL` to `https://<office-app-domain>/quotes/api/callback`.
5. In Office Admin → Quotes, click **Send test ping**. Quote Processor should show a run in its chat.

A Grok Bot can't compute the HMAC signature, so it may instead send the secret itself as
`Authorization: Bearer <secret>`. The app accepts either.

Message to paste into Quote Processor:

```text
Make a routine called "office-app-quote-requests" with a webhook trigger. Our technicians send quote
requests from the Office App (Quotes module); each request arrives as a JSON POST to this webhook.

Body "type" tells you what to do:
- "ping": a connection test. Do nothing else.
- "quote.request": draft a new quote in Jobber the same way you draft the techs' quotes now, for client_id
  and property_id, from transcript_en (English) and transcript (the tech's words, often Spanish), plus the
  photos at photo_urls. Use our catalog and Beatriz's past prices; never guess a price. When a part has no
  price, add it as "Parts – needs pricing" with no price. Mark labor or anything estimated as "(estimated)".
  This request replaces the Jobber watcher for this quote: don't draft it twice.
- "quote.change_request": the tech wants changes to the quote jobber_quote_id. Apply change_request_en
  (English; change_request is his own words), keep the same rules, and reply with the "revision" you were sent.
- "quote.action": do "action" on jobber_quote_id ("send_to_client", or "approve": approve it, convert it to
  a job, and schedule a visit on params.visit_date when params.schedule is "date"; when it is "office",
  leave the scheduling to the office).

When done (usually 1-3 minutes), POST JSON to the body's callback_url with the header
"Authorization: Bearer <Office App callback secret from your Vault>" and the header
"Content-Type: application/json". Body:
{"request_id": <from the request>, "status": "drafted" | "revised" | "needs_info" | "failed" |
 "action_done" | "action_failed", "jobber_quote_id": "...", "quote_number": "...", "revision": <if sent>,
 "notes": "short note for the tech; for needs_info, the question to ask him",
 "job_id"/"job_number"/"visit_date": after an approve}
A 200 reply means the app got it. If you get anything else, try again a few times. Also send me the usual
short report here after each one.
```

## Contract with Quote Processor

### Requests: Office App → `QUOTE_PROCESSOR_WEBHOOK_URL`

`POST`, `Content-Type: application/json`, with these headers:

```
X-Quotes-Timestamp: 1734540000                 (unix seconds)
X-Quotes-Signature: sha256=<hex HMAC-SHA256(secret, "<timestamp>.<raw body>")>
X-Quotes-Delivery-Id: dlv_…                    (same on every retry of one delivery: use it to skip duplicates)
X-Quotes-Request-Id: qr_…
```

To verify a request, compute the HMAC over the timestamp, a `.`, then the exact raw body bytes, and compare in
constant time. Reject timestamps more than a few minutes old.

Answer any 2xx to accept the delivery. Anything else (or no answer within 20 s) is retried with backoff,
honouring `Retry-After`. If the response JSON includes `jobber_quote_id`, the app also polls that quote in
Jobber, so a lost callback doesn't leave the tech waiting.

New request (`type: "quote.request"`):

```json
{
  "type": "quote.request",
  "delivery_id": "dlv_…",
  "request_id": "qr_9f2c…",
  "revision": 0,
  "tech": {"username": "jose", "name": "José Ramírez", "phone": "239-555-0101"},
  "language": "es",
  "ui_language": "es",
  "client_id": "<Jobber client id>",
  "property_id": "<Jobber property id>",
  "client_name": "Maria Peralta",
  "property_address": "154 Torrey Pines Point, Naples",
  "transcript": "Cotización para Maria Peralta, 154 Torrey Pines Point, cambiar dos válvulas de una pulgada, 6 pop-ups…",
  "transcript_en": "Quote for Maria Peralta, 154 Torrey Pines Point: replace two 1-inch valves, 6 pop-up spray heads…",
  "photo_urls": ["https://…/quotes/photo/<id>?e=…&s=…"],
  "callback_url": "https://…/quotes/api/callback",
  "timestamp": "2026-12-18T10:41:07-05:00"
}
```

Photo URLs are signed and work without a login for 7 days. Location data is stripped from photos on upload.

Change request (`type: "quote.change_request"`): the same fields, plus `jobber_quote_id`, `quote_number`,
`change_request` (as said), `change_request_en` and `change_language`. `revision` goes up by one with each change.

Action (`type: "quote.action"`) is sent only when Jobber's API can't do the action by itself: the same fields,
plus `jobber_quote_id`, `quote_number`, `action` and `params`:

- `send_to_client`: `params.channels` is `["email","sms"]` (or one of them). Send the quote from Jobber to the client's email/phone on file.
- `approve`: mark the quote approved, convert it to a job. If `params.visit_date` (`YYYY-MM-DD`) is given, schedule a visit on that date. If `params.schedule` is `"office"`, the office schedules it (it's already in the office scheduling queue). `params.note` is free text.

Test ping (`type: "ping"`, from the Settings page): answer 2xx.

### Callbacks: Quote Processor → `CALLBACK_URL`

`POST` JSON, signed the same way with the same secret (`X-Quotes-Timestamp` + `X-Quotes-Signature`).
`X-Signature` / `X-Timestamp` are also accepted. A signature over the raw body alone, without a timestamp,
is accepted too, but the timestamp form is preferred. A sender that can't sign (such as a Grok Bot) may send
`Authorization: Bearer <QUOTE_PROCESSOR_WEBHOOK_SECRET>` instead.

```json
{
  "request_id": "qr_9f2c…",
  "status": "drafted",
  "jobber_quote_id": "<Jobber quote id>",
  "quote_number": "812",
  "jobber_quote_url": "https://secure.getjobber.com/quotes/…",
  "revision": 0,
  "notes": "Mapped 3 items to the catalog; labor marked as estimate"
}
```

| `status` | Meaning | Screen |
|---|---|---|
| `in_progress` | Still working (optional) | stays on Drafting |
| `drafted` | Draft created in Jobber (`jobber_quote_id` required) | Ready for review |
| `revised` | A change request is done (send its `revision`) | Ready for review (an older `revision` is ignored) |
| `needs_info` | A question for the tech, in `notes` | The question; he answers by voice |
| `failed` | Couldn't draft it (`notes` says why) | Problem, with **Try again** |
| `action_done` | `action` (`send_to_client`/`approve`) done. For approve, also send `job_id`, `job_number` and `visit_date` | Sent / Approved |
| `action_failed` | The action couldn't be done (`notes`) | Back to review, with the reason |

Replies: `200 {"ok": true}`; `401` bad signature; `404` unknown request_id; `400` missing or unknown fields.
Callbacks can be repeated safely.

After `drafted`, `revised` and `action_done`, the app reads the quote from Jobber itself (title, lines,
quantities, prices, totals, status). That reading is what the tech and the client see. A `quote` object in the
callback (Jobber's shape: `lineItems`, `amounts`) is shown only until Jobber has been read, and it's marked
"not yet read from Jobber".

### How lines are highlighted

- **Needs pricing** (red): the name or description says "needs pricing", "TBD", "price pending", "necesita precio"…, or the line has no price and isn't marked as no-charge/included. Send and Approve are blocked while any line needs pricing.
- **Estimate** (yellow): the name or description says "estimate", "est.", "estimado", "approx", or "allowance".

Quote Processor should use these words (for example "Parts – needs pricing", "Labor (estimated)") so they show.

## Send / Approve and Jobber's API

With `QUOTES_ACTIONS_VIA=auto`, the app first asks Jobber's schema whether its API version has a mutation to
send a quote, approve a quote, convert it to a job and add a visit. It runs them when they exist and their
inputs are known, and only those mutations are allowed (`ALLOWED_MUTATIONS` in `quotes.py`). Otherwise the
action goes to Quote Processor as `quote.action`. If neither works, the request goes back to review with the
reason, and the office is emailed.

"Waiting on client" and "Save draft" only change the status here. They add a note on the Jobber quote and
never send anything.

## Offline

The phone app keeps working without signal:

- A service worker keeps the last copy of the page, the quotes list and the quotes the tech opened.
- A recording, typed request, photos, a change request or an action made without signal is saved on the phone (IndexedDB) and sent by itself when signal returns: on the `online` event, when the app is reopened, and every 30 seconds. A yellow banner shows how many are waiting.
- A recording made offline is transcribed once it's sent. It then shows as **Pick the client** in My quotes, since picking the client needs Jobber.
- Each saved item carries an id made on the phone, so a resend never makes a second request.
- If the session expired while offline, the app asks the tech to sign in again. Nothing saved on the phone is lost.

## Audit log

`quote_audit` (append-only) records who requested, edited, asked for changes, sent, approved, saved and
scheduled each quote, and when, along with every webhook delivery, callback, delay alert and change to a
tech's settings. It appears under **History** on each quote and under **Audit** on the Settings page.

## Office settings (`/quotes/admin`)

- **Connections**: what's configured, the callback URL to give Quote Processor, and a test ping.
- **Office notifications**: the address for alerts.
- **Technicians**: **Send to client** / **Client approved** on or off per tech (off for every new tech), and the phone number sent to Quote Processor.
- **Scheduling queue**: approved quotes the office has to schedule. Click **Scheduled ✓** when done.
- **Quote requests**: every request, its status, delays, lines that need pricing, and its audit log.
- **Webhook deliveries not yet accepted**: with **Retry now**.

## Tables

`quote_requests`, `quote_changes`, `quote_outbox` (webhook deliveries), `quote_audit`, `quote_tech_settings`,
`quote_settings`, `quote_photos` (files in `$DATA_DIR/quote_photos/`), `quote_client_refs`,
`quote_schedule_queue`, `quote_translations`.

## Tests

```bash
python -m pytest tests/test_quotes.py -q
```
