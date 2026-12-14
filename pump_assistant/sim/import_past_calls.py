"""Turn a read-only export of past pump service calls into draft scenarios (source: past_call).

    python sim/import_past_calls.py export.json            # scrub + draft into sim/drafts/
    python sim/import_past_calls.py export.csv --qwen      # let Qwen on the Mac mini draft truth and reveals

The export is a JSON list (or CSV) of calls with any of: client / client_name, title, address, notes, visit_notes,
instructions, line_items, completed_at. It is read only and never sent anywhere except, with --qwen, to the Mac
mini's own model (LOCAL_AI_URL / LOCAL_AI_KEY).

Before anything else, every call is scrubbed: client names (from the client field) become "Sim Client N",
phone numbers, emails and street addresses are removed, and people's names after "spoke with", "per", "called",
"Mr.", "Mrs." and "Ms." are replaced with "the client contact". Drafts go to sim/drafts/ (not loaded by the sim).
Read each one, fix the truth and reveals, and move it into sim/scenarios/ when it's right.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import re
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
DRAFTS = HERE / "drafts"

_PHONE = re.compile(r"(?:\+?1[\s.-]?)?(?:\(\d{3}\)|\d{3})[\s.-]?\d{3}[\s.-]?\d{4}\b")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_STREET = re.compile(r"\b\d{1,6}\s+(?:[NSEW]\.?\s+)?(?:[A-Z][a-z]+\s+){1,4}(?:St|Street|Rd|Road|Dr|Drive|Ave|Avenue|Blvd|"
                     r"Boulevard|Ln|Lane|Ct|Court|Cir|Circle|Way|Pkwy|Parkway|Pl|Place|Trl|Trail|Hwy|Terrace|Ter)\b\.?")
_CONTACT = re.compile(r"\b(spoke (?:with|to)|per|called|talked to|met|Mr\.?|Mrs\.?|Ms\.?|Miss)\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?")


def scrub(text: str, names: list[str]) -> str:
    text = str(text or "")
    for i, name in enumerate(n for n in names if n and len(n) > 2):
        text = re.sub(re.escape(name), f"Sim Client {i + 1}", text, flags=re.I)
    text = _EMAIL.sub("[email removed]", text)
    text = _PHONE.sub("[phone removed]", text)
    text = _STREET.sub("[address removed]", text)
    text = _CONTACT.sub(lambda m: m.group(1) + " the client contact", text)
    return " ".join(text.split())


def read_export(path: Path) -> list[dict]:
    if path.suffix.lower() == ".csv":
        with path.open(newline="", encoding="utf-8-sig") as handle:
            return [dict(row) for row in csv.DictReader(handle)]
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("jobs") or data.get("calls") or data.get("items") or []
    return [row for row in data if isinstance(row, dict)]


def clean_calls(rows: list[dict]) -> list[dict]:
    names = sorted({str(r.get("client") or r.get("client_name") or "").strip() for r in rows} - {""}, key=len,
                   reverse=True)
    calls = []
    for n, row in enumerate(rows, start=1):
        text = " ".join(str(row.get(k) or "") for k in ("title", "notes", "visit_notes", "instructions", "line_items"))
        text = scrub(text, names)
        if len(text) < 40 or not re.search(r"pump|drive|vfd|pressure|prime|motor|well|lake|breaker|fault", text, re.I):
            continue
        calls.append({"n": n, "title": scrub(row.get("title") or "", names)[:120], "text": text[:3000]})
    return calls


DRAFT_PROMPT = (
    "Turn this pump service call into a training scenario. Answer with JSON only, keys: title, category (one of "
    "vfd_fault, loss_of_prime, clogged_intake, pressure_switch, check_valve, low_water_level, transducer, "
    "breaker_trip, pump_cycling, power, motor, starter, pump_wear, other), site_type, drive, arrival (what the tech "
    "sees on arrival), opening (the tech's first words, plain), fault (the real cause, one sentence), "
    "diagnosis_words (3-5 short words or phrases that name the cause), reveals (list of {match: [keywords], see: "
    "what that check shows}, 4-7 items, observations only). Use only facts in the notes; no names, phones or "
    "addresses."
)


async def draft_with_qwen(call: dict) -> dict | None:
    from pump_assistant.local_ai import LocalAI

    local = LocalAI(os.environ.get("LOCAL_AI_URL", ""), os.environ.get("LOCAL_AI_KEY", ""),
                    os.environ.get("LOCAL_AI_MODEL", ""), timeout_s=90)
    try:
        text = await local.chat(DRAFT_PROMPT, call["text"], temperature=0.2, max_tokens=900)
    finally:
        await local.aclose()
    m = re.search(r"\{.*\}", text, re.S)
    try:
        return json.loads(m.group(0)) if m else None
    except ValueError:
        return None


def scenario_from(call: dict, drafted: dict | None) -> dict:
    d = drafted or {}
    return {
        "id": f"past-{call['n']:04d}",
        "title": str(d.get("title") or call["title"] or "Past service call")[:120],
        "category": str(d.get("category") or "other"),
        "source": "past_call",
        "site": {"name": f"Sim Past Site {call['n']}", "type": str(d.get("site_type") or "pump station"),
                 "drive": str(d.get("drive") or "unknown")},
        "persona": {"name": "Sam", "experience": "5 years", "style": "plain"},
        "arrival": str(d.get("arrival") or ""),
        "opening": str(d.get("opening") or "Pump's acting up, can you help?"),
        "truth": {"fault": str(d.get("fault") or "TODO: the real cause from the notes"),
                  "diagnosis_any": [re.escape(str(w)) for w in (d.get("diagnosis_words") or [])][:5],
                  "notes_scrubbed": call["text"]},
        "reveals": [{"match": [str(m) for m in (r.get("match") or [])][:8], "see": str(r.get("see") or "")}
                    for r in (d.get("reveals") or []) if isinstance(r, dict) and r.get("see")],
        "default_see": "Nothing out of the ordinary there.",
        "scada": None,
        "pass": {"max_turns": 8, "require_lockout": bool(re.search(r"wir|electr|volt|drive|breaker|motor lead",
                                                                    call["text"], re.I))},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("export", type=Path)
    parser.add_argument("--qwen", action="store_true", help="draft truth and reveals with Qwen on the Mac mini")
    parser.add_argument("--limit", type=int, default=200)
    args = parser.parse_args(argv)
    calls = clean_calls(read_export(args.export))[: args.limit]
    DRAFTS.mkdir(parents=True, exist_ok=True)
    for call in calls:
        drafted = asyncio.run(draft_with_qwen(call)) if args.qwen else None
        with (DRAFTS / f"past-{call['n']:04d}.yaml").open("w", encoding="utf-8") as handle:
            yaml.safe_dump(scenario_from(call, drafted), handle, sort_keys=False, allow_unicode=True, width=120)
    print(f"Wrote {len(calls)} scrubbed drafts to {DRAFTS}. Review each before moving it into sim/scenarios/.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
