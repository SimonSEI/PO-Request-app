"""Review Qwen-drafted past-call scenarios before they join sim/scenarios.

    python sim/review_drafts.py DRAFTS_DIR sim/scenarios [--staff "First,Last"] [--notes-dir PRIVATE_DIR] [--report r.json]

OUT_DIR gets each kept scenario without its job notes (sim/scenarios is in a public repository and the simulator
never reads them); --notes-dir also writes full copies, cleaned notes included, for a private folder. Reviewer
rulings (staff names, rejects, causes) are in sim/review_overrides.yaml.

Five checks on every draft:
  1. privacy   - notes_scrubbed keeps only staff names (the authors in the "[date Name]" note headers, plus
                 extra_staff from the overrides); every other capitalized name, client company, site name,
                 house number, ZIP, PO number and site code is replaced. Public fields are checked as well.
  2. loads     - the scenario parses, and title/arrival/opening (what the tech is told) don't give away the cause.
  3. fair test - the answer patterns name the root cause (rebuilt from truth.fault, never the symptom the tech
                 reported), and some check the tech can make reveals that cause.
  4. no repeat - not the same cause and symptoms as an existing scenario or an earlier draft.
  5. plays     - tests/test_sim.py plays every past-call scenario: the right check reveals the cause, a reply
                 naming it is credited and a reply repeating the symptom is not.

Drafts are data: this script only reads them with yaml.safe_load and never runs anything from them.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from pump_assistant.sim.scenario import ScenarioError, load_dir, parse  # noqa: E402

# ── 1. privacy ──────────────────────────────────────────────────────────────────────────────────────

KEEP_WORDS = set("""
January February March April May June July August September October November December Jan Feb Mar Apr Jun Jul Aug
Sep Sept Oct Nov Dec Monday Tuesday Wednesday Thursday Friday Saturday Sunday Mon Tue Tues Wed Thu Thur Thurs Fri Sat
Sun Christmas Thanksgiving Easter
Yaskawa Franklin Grundfos Rainbird Rain Bird Netafim Hunter Toro Goulds Berkeley Pentair Baldor Marathon Teco Danfoss
Siemens Eaton Cutler Hammer Intermatic Schneider Square Hayward Irritrol Weathermatic Orbit Abb Vfd Scada Nema Gfi Gfci
Wettec Wettech Wttech Wttch Wet Tec Tech Argos Jobber Mission Smartflow Cycle Stop Valves Cla Iqpump Aquavar
Sim Client Site Past Office Stahlman England Irrigation Inc Llc Pump Pumps Station
Naples Florida Sarasota Bonita Springs Estero Fort Myers Venice Punta Gorda Englewood Labelle Port Charlotte Lee
Collier County Tampa Bradenton Cape Immokalee Marco Island Golden Gate Ave Florida Fl Usa Us
Hoover Bus Overvolt Overvoltage Undervolt Default Hello Hi Grease We're We'll We've I'm I've I'll Let's It's That's
""".split())

# Common first names that are also ordinary words (so the vocabulary test alone would keep them).
WORD_NAMES = set("""
Tom Tommy Mark Chris John Kevin Robert Rick Bill Patty Suzanne Hope Brown Bob Will Pat Ray Art Rich Frank Gene Grace
Joy Faith Dawn Rose Holly Ivy Penny Sandy Rusty Mason Carter Parker Cook Baker Wade Chase Lane Dean Drew Hunter Jack
Jay Jim Jimmy Joe Ken Kim Lee Les Max Mike Nick Rob Ron Roy Sam Stan Ted Tim Tony Bud Buck Chip Duke Gus Hank Lou Matt
Pete Phil Sid Al Ed Don Dan Ben Ann Anne Amy Beth Carol Kate Kay Lynn Meg Pam Sue Barb Deb Dot Eve June Lily Mae
Brooke Summer Autumn Clay Woods Wood Hill Green Black White Gray Grey Long Short Strong King Young Price Love
Marsh Rivers Banks Fields Bush Hall Bell Bishop Church Day Knight Rich Sharp Stone Swift Field Morgan
""".split()) - {"Hunter", "Lee", "Day"}  # Hunter is a brand here, Lee a county, Day a word

_HEADER = re.compile(r"\[\d{4}-\d\d-\d\d ([^\]]*)\]")
_CAPWORD = re.compile(r"\b(?:Mc|Mac|O')?[A-Z][a-z]+(?:[A-Z][a-z]+)*(?:'[a-z]+)?\b")
_TITLE_NAME = re.compile(r"\b(Mr|Mrs|Ms|Dr|Miss)\.?\s+(\[name\]|[A-Z][a-z]+)")


def staff_names(notes: list[str], extra: list[str]) -> set[str]:
    names = set(extra)
    for text in notes:
        for header in _HEADER.findall(text):
            names |= set(re.findall(r"[A-Z][a-z]+", header))
    return names


def vocabulary(texts: list[str]) -> set[str]:
    """Words written in lowercase at least twice (a name typed once in lowercase, say in an email, doesn't count)."""
    from collections import Counter
    counts = Counter(w for t in texts for w in re.findall(r"\b[a-z][a-z']+\b", t))
    return {w for w, n in counts.items() if n >= 2}


CITIES = "Naples|Lee|Port Charlotte|Charlotte|Fort Myers|Bonita Springs|Bonita|Estero|Sarasota|Venice|Englewood|Punta Gorda|" \
         "Cape Coral|Marco Island|Marco|Immokalee|Labelle|Golden Gate|Collier|Tampa|Bradenton"
# A city followed by more capitalized words is a community or business name ("Naples Walk", "Lee Memorial Park").
_CITY_NAME = re.compile(rf"\b(?:{CITIES})(?:\s+(?!(?:FL|Fl|Florida|County|Area)\b)(?:[A-Z][a-z]+|[A-Z]{{2,}}))+")


def scrub_notes(text: str, staff: set[str], vocab: set[str]) -> tuple[str, int]:
    """Replace every capitalized name that isn't staff, an ordinary word, a month/day, a brand or a city."""
    count = 0

    def keep(word: str) -> bool:
        if word in staff or word in KEEP_WORDS:
            return True
        if word in WORD_NAMES:
            return False
        return word.lower() in vocab

    parts = []
    pos = 0
    # Note headers stay as written (they hold the staff name).
    for match in _HEADER.finditer(text):
        span, n = _scrub_span(text[pos:match.start()], keep)
        parts += [span, match.group(0)]
        count += n
        pos = match.end()
    span, n = _scrub_span(text[pos:], keep)
    return "".join(parts) + span, count + n


def _scrub_span(span: str, keep) -> tuple[str, int]:
    class counter:
        n = 0

    def removed(_=None):
        counter.n += 1
        return "[name]"

    def name(m):
        return m.group(0) if keep(m.group(0)) else removed()

    # Labelled fields first, before their labels are mistaken for names.
    span, k = re.subn(r"\b(User Name|User Address|Address|Name|Contact|Owner|Phone|Cell):\s*[^|\n]{0,80}",
                      r"\1: [removed]", span, flags=re.I)
    counter.n += k
    span = _CITY_NAME.sub(removed, span)
    span = _CAPWORD.sub(name, span)

    def caps(m):  # names typed in capitals ("I emailed TOM")
        word = m.group(0)
        if len(word) <= 3 and word.capitalize() not in WORD_NAMES:
            return word
        return word if keep(word.capitalize()) else removed()

    span = re.sub(r"\b[A-Z]{3,}\b", caps, span)
    span = _TITLE_NAME.sub(lambda m: f"{m.group(1)}. [name]", span)
    # A capitalized ordinary word right after a removed name is its surname ("[name] Brown").
    span = re.sub(r"\[name\](\s+(?:[A-Z]\.\s+)?)[A-Z][a-z]+", r"[name]\1[name]", span)
    span = re.sub(r"\[name\](?:[\s.,()]+(?:[A-Z]\.?\s*)?\[name\])+", "[name]", span)
    for pattern, repl in ((r"\b\d{3,6}\s*/\s*\d{3,6}\b", "[address removed]"),
                          (r"\b(?!(?:19|20)\d\d\b)\d{4,6}\s+(?!(?:gallons?|psi|feet|ft|hp|amps?|volts?|rpm|gpm|hours?|hrs|"
                           r"minutes?|seconds?|ohms?|and|to|or|of|for|the|was|is|on)\b)[a-z]{3,}\b", "[address removed]"),
                          (r"\b\d{3,6}\s+(?:\[name\]|[A-Z][a-z]+)(?:\s+(?:\[name\]|[A-Z][a-z]+))*", "[address removed]"),
                          (r"\bFL\.?\s*\d{5}(?:-\d{4})?\b", "FL"),
                          (r"\b\d{5}(?:-\d{4})\b", "[zip]"),
                          (r"\bP\.?O\.?\s*#?\s*\d{2,}\b", "PO [ref]"),
                          (r"\b[A-Z]{1,3}-\d{2,6}\b", "[ref]"),
                          (r"\b(?:www\.)?[a-z0-9-]+\.(?:com|net|org)\b", "[web]")):
        span, k = re.subn(pattern, repl, span)
        counter.n += k
    return span, counter.n


def leftover_names(text: str, staff: set[str], vocab: set[str]) -> list[str]:
    body = _HEADER.sub(" ", text)
    return sorted({w for w in _CAPWORD.findall(body)
                   if w not in staff and w not in KEEP_WORDS and (w in WORD_NAMES or w.lower() not in vocab)})


# ── 3. fair test: answer patterns from the cause ────────────────────────────────────────────────────

# (name, how the cause is worded in truth.fault, what an assistant's reply must say to have found it)
CAUSES = [
    ("check_valve", r"check valve|backflow|drain(s|ing)? back", r"check ?valve|foot ?valve|drain(s|ing|ed)? ?back|back ?flow"),
    ("suction_leak", r"suction[^.]{0,60}(leak|hole|crack|air|connection|compromised|disconnect|improperly)|air (leak|ingress|in)"
                     r"|allowing air|loose[^.]{0,20}nipple|cracked (fitting|adapter|suction)|suction leak|disconnect[^.]{0,40}suction",
     r"(suction|intake)[^.]{0,40}(leak|hole|crack|air|loose|disconnect|compromised)"
     r"|air (leak|ingress|is getting in|getting in|in the (suction|line))|vacuum leak|(leak|hole|crack)[^.]{0,30}(suction|intake)"
     r"|sucking air|loose[^.]{0,25}(fitting|nipple)|disconnect[^.]{0,30}suction|crack(ed)?[^.]{0,20}(fitting|adapter|pipe)"),
    ("seal", r"\bseal\b", r"\bseal"),
    ("clogged", r"clog|debris|weed|slime|sludge|sediment|snail|blockage|blocking|restricting|lodged|no screen|screen is[^.]{0,20}undersized",
     r"clog|plug|debris|weed|slim(e|y)|sludge|sediment|snail|screen|strainer|filter|block|restrict"),
    ("low_water", r"low water|water level|running dry|run dry|ran dry|insufficient water|lake floor|producing insufficient",
     r"low (water|lake|well)|water level|(ran|run|running) dry|drawdown|well (is )?(weak|dry|low)|not enough water|out of water"),
    ("bearing", r"bearing|binding|seiz", r"bearing|seiz|bind|locked|won'?t turn|stiff|grind"),
    ("winding", r"winding|\bshort(ed|ing)?\b|short circuit|\bground|insulation|burn(ed|t)? ?out|burnout|grounded|submerged in floodwater",
     r"\bshort(ed|ing)?\b(?![- ]?cycl)|short circuit|ground(ed)? fault|grounded|to ground|winding|insulation"
     r"|megg?(er|ed)|burn(ed|t)? ?out|open (winding|circuit|leg)"),
    ("motor_bad", r"motor[^.]{0,50}(fail|defective|damage|burn|wear|worn)|(fail|defective|damaged)[^.]{0,15}motor|failing motor",
     r"motor[^.]{0,30}(bad|fail|dead|burn|shot|gone|worn|damag|replace)|(bad|failed|dead|burn(ed|t)?|worn) [^.]{0,10}motor"
     r"|replace the motor|new motor"),
    ("pump_worn", r"(pump|impeller)[^.]{0,30}(worn|wear)|worn[^.]{0,20}(pump|impeller)|impeller|pump[^.]{0,20}worn out"
                  r"|undersized for|oversized for",
     r"worn|wear|impeller|replace the pump|new pump|pump end|undersiz|oversiz|too (small|big)|wrong size"),
    ("capacitor", r"capacitor", r"capacitor|start cap|\bcap\b"),
    ("pressure_switch", r"pressure switch", r"pressure switch"),
    ("tank", r"\btank\b|air charge|bladder", r"tank|air charge|pre-?charge|bladder|waterlog"),
    ("sensor", r"transducer|transmitter|pressure sensor|calibrat", r"transducer|transmitter|sensor|calibrat"),
    ("drive_settings", r"programming|vfd[^.]{0,30}setting|parameter", r"program|parameter|setting|configur"),
    ("transformer", r"transformer", r"transformer"),
    ("drive_bad", r"(vfd|drive|keyboard|keypad|fan)[^.]{0,40}(defective|fail|faulty|damage|blown|short|not properly)"
                  r"|blown resistor|faulty vfd|vfd internally",
     r"(vfd|drive|keypad|keyboard|fan)[^.]{0,40}(bad|fail|faulty|defective|damag|blown|replace|dead|short)"
     r"|replace the (vfd|drive)|blown|cooling fan"),
    ("surge", r"surge|lightning|spike|transient", r"surge|lightning|spike|storm|transient|utility"),
    ("regen", r"regenerat|braking", r"brak|regenerat|decel"),
    ("breaker", r"breaker", r"breaker"),
    ("gfi", r"\bgfi\b|gfci", r"gfc?i|outlet"),
    ("wiring", r"wir(e|ing)|(electrical|loose|bad|failed|faulty) connection|connection issue|splice|junction|terminal"
               r"|motor leads|open circuit",
     r"wir(e|ing)|connection|splice|junction|terminal|leads?\b|loose|open circuit"),
    ("supply", r"115 volts|single-phase|only providing \d+v|only \d+ volts|loss of electrical power|40 volts|voltage",
     r"volt|single.?phas|phase|power supply|utility|no power|lost power"),
    ("timer", r"timer", r"timer|clock|controller"),
    ("control_box", r"control box|start relay|relay", r"control box|relay"),
    ("contactor", r"contactor|starter", r"contactor|starter"),
    ("hand_mode", r"hand mode|selector|manual|button presses|normal operating mode", r"hand|manual|selector|auto|remote|local mode"),
    ("pipe_leak", r"main ?line|coupling|underground valve|leak|\bbreak\b|cracked|pitted|casing|disconnected from the pipe|"
                  r"discharge line is disconnected",
     r"leak|main ?line|\bbreak(s|ing)?\b|broken|crack|coupling|valve|casing|pitted|disconnect|came (off|apart)|separat"),
    ("stuck_valve", r"stuck[^.]{0,20}valve|valves? (are )?stuck", r"stuck[^.]{0,20}valve|valves?[^.]{0,20}stuck"),
]

WORDING = {name: wording for name, wording, _ in CAUSES}

EFFECT = re.compile(r",?\s*\b(causing|leading to|resulting in|which caused|which led|triggering|preventing|making|"
                    r"rendering|that (?:led|caused|triggers)|requiring|necessitat\w*|and (?:the )?system shutdown|caused (?:the|it))\b")
CAUSE_START = re.compile(r"\b(due to|caused by|because of|because)\b")

NOT_A_FAULT = re.compile(r"no actual fault|preventive maintenance|contract was terminated|requested a new|rain sensor|"
                         r"not been commissioned|relocated deeper|poor irrigation design|unknown operational issue|"
                         r"homeowner is not available|cannot be connected", re.I)
# Zone wiring, pool fills and lake autofill timers are irrigation problems, not pump problems.
OUT_OF_SCOPE = re.compile(r"irrigation zones|zones? (to fail|from operating)|zone #|pool float|auto fill cycle|"
                          r"communication error with the scada", re.I)
VAGUE = re.compile(r"failing motor or (damaged )?control|may be intermittent|or (damaged )?control (components|system)|"
                   r"failed pump system that required|fault in the vfd drive during|failure to maintain consistent", re.I)


def cause_text(fault: str) -> str:
    text = fault.strip()
    cut = EFFECT.search(text)
    if cut and cut.start() > 15:
        text = text[:cut.start()]
    start = CAUSE_START.search(text)
    if start and len(text) - start.end() > 8:
        text = text[start.end():]
    return text.strip(" .,")


# A breaker trip, no power or a visible leak is what the tech reports as often as it is the cause.
SYMPTOMISH = {"breaker", "supply", "pipe_leak"}


def causes_of(fault: str) -> list[tuple[str, str]]:
    found = []
    before_effect = fault[:EFFECT.search(fault).start()] if EFFECT.search(fault) and EFFECT.search(fault).start() > 15 \
        else fault
    for text in (before_effect.lower(), fault.lower()):  # what failed and why; the whole fault if that's vague
        found = [(name, reply) for name, wording, reply in CAUSES if re.search(wording, text)]
        if found:
            break
    names = {n for n, _ in found}
    # A specific cause makes the generic one redundant (and too easy).
    if names & {"winding", "bearing", "capacitor"}:
        found = [f for f in found if f[0] != "motor_bad"]
    if names & {"suction_leak", "check_valve", "clogged", "seal"}:
        found = [f for f in found if f[0] != "pipe_leak"]
    if "transformer" in names:
        found = [f for f in found if f[0] not in ("drive_bad", "supply")]
    if "breaker" in names and len(names) > 1 and not re.search(r"breaker[^.]{0,40}(fail|damage|wear|loose|latch|partially)", text):
        found = [f for f in found if f[0] != "breaker"]  # "tripped the breaker" is the symptom, not the cause
    return found


# ── 2. public text must not give the cause away ─────────────────────────────────────────────────────

CAUSAL = re.compile(r"\b(due to|caused|because|found|indicat|faulty|defective|failed|bad |broken|cracked|clogged|"
                    r"worn|seized|shorted|lacks|missing|no check valve|hole)\b", re.I)
OUTCOME = re.compile(r"replace|replacement|repair|upgrade|install|rebuild|new (pump|motor)|fix", re.I)
GENERIC_MATCH = {"pump", "system", "check", "look", "inspect", "issue", "problem", "running", "not running", "water",
                 "it", "everything", "station", "site", "the pump", "replaced", "replacement", "new pipe", "install",
                 "installed", "repair", "repaired"}


def strip_giveaway(text: str, patterns: list[str], symptom_patterns: list[str]) -> str:
    """Drop the parts of what the tech is told that name the cause. A symptom-like cause (a tripped breaker,
    no power, a visible leak) only goes when the sentence also says why."""
    kept = []
    for sentence in re.split(r"(?<=[.!?;])\s+", text.strip()):
        clauses = []
        for clause in re.split(r"(?<=[,;])\s+|\s+(?=(?:and|but|with|indicating|which|due to|caused by|because)\b)",
                               sentence):
            if any(re.search(p, clause, re.I) for p in patterns):
                continue
            if any(re.search(p, clause, re.I) for p in symptom_patterns) and CAUSAL.search(clause):
                continue
            clauses.append(clause)
        joined = " ".join(clauses).strip(" ,;")
        joined = re.sub(r"\s+(and|but|with|indicating|which)$", "", joined)
        joined = re.sub(r"^(with|and|but|which)\s+", "", joined)
        joined = joined[:1].upper() + joined[1:]
        if len(joined) > 12:
            kept.append(joined.rstrip(".,;") + ".")
    return " ".join(kept).strip()


def effect_of(fault: str) -> str:
    cut = EFFECT.search(fault)
    return fault[cut.end():] if cut else fault


SYMPTOM_TITLES = [
    (r"prime", "Pump keeps losing prime", "loss_of_prime"),
    (r"cycl", "Pump cycling on and off", "pump_cycling"),
    (r"breaker|trip", "Breaker or drive keeps tripping", "breaker_trip"),
    (r"vfd|drive|fault|error|alarm|code", "Drive showing a fault", "vfd_fault"),
    (r"noise|nois|vibrat|hum|grind", "Pump noisy and running rough", "pump_wear"),
    (r"pressure|flow|weak", "Low pressure or flow", "low_pressure"),
    (r"no power|dead|won'?t start|not (start|run|work|operat)|off|stopped", "Pump won't run", "wont_run"),
    (r"leak|wet|puddle", "Water where it shouldn't be", "leak"),
]
CAUSE_CATEGORIES = {"check_valve", "clogged_intake", "motor", "pump_wear", "pressure_switch", "transducer",
                    "low_water_level", "starter", "other", "power"}


def symptom_title(arrival: str) -> tuple[str, str]:
    for pattern, title, category in SYMPTOM_TITLES:
        if re.search(pattern, arrival, re.I):
            return title, category
    return "Pump not working right", "other_past_call"


# ── 4. repeats ──────────────────────────────────────────────────────────────────────────────────────

def words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{4,}", text.lower())} - {"pump", "that", "with", "from", "this", "there",
                                                                   "have", "when", "after", "system"}


def similar(a: set[str], b: set[str]) -> float:
    return len(a & b) / max(1, len(a | b))


# ── the review ──────────────────────────────────────────────────────────────────────────────────────

def review(drafts_dir: Path, out_dir: Path, overrides: dict, existing_dir: Path, notes_dir: Path | None = None) -> dict:
    files = sorted(drafts_dir.glob("*.yaml"))
    docs = {}
    report = {"total": len(files), "checks": {k: {"pass": 0, "fixed": 0, "fail": 0} for k in
                                               ("privacy", "loads", "fair_test", "no_repeat")},
              "kept": [], "rejected": {}, "fixed": {}}
    for path in files:
        with path.open(encoding="utf-8") as handle:
            docs[path.name] = yaml.safe_load(handle)
    notes = [str((d.get("truth") or {}).get("notes_scrubbed") or "") for d in docs.values() if isinstance(d, dict)]
    staff = staff_names(notes, overrides.get("extra_staff") or [])
    vocab = vocabulary(notes) - {w.lower() for w in WORD_NAMES}
    existing = load_dir(existing_dir)
    seen_keys: list[tuple[str, frozenset, set[str]]] = [
        (s.id, frozenset(n for n, _ in causes_of(str(s.truth.get("fault") or ""))), words(s.arrival + " " + s.title))
        for s in existing.values()]
    reject_ids = overrides.get("reject") or {}
    seen_jobs: list[tuple[str, frozenset, set[str]]] = []
    # Every word the note scrub treats as a name, across all drafts: public text loses exactly these.
    name_words = {w for text in notes for w in _CAPWORD.findall(_HEADER.sub(" ", text))
                  if w not in staff and w not in KEEP_WORDS and (w in WORD_NAMES or w.lower() not in vocab)}

    def fail(check, name, why):
        report["checks"][check]["fail"] += 1
        report["rejected"][name] = f"{check}: {why}"

    for name, d in docs.items():
        fixes = []
        if not isinstance(d, dict) or not isinstance(d.get("truth"), dict):
            fail("loads", name, "not a scenario")
            continue
        did = str(d.get("id") or name)
        # 1. privacy
        truth = d["truth"]
        cleaned, n = scrub_notes(str(truth.get("notes_scrubbed") or ""), staff, vocab)
        truth["notes_scrubbed"] = cleaned
        left = leftover_names(cleaned, staff, vocab)
        public_text = " ".join(str(d.get(k) or "") for k in ("title", "arrival", "opening")) + " " + \
            " ".join(str(r.get("see") or "") for r in d.get("reveals") or []) + " " + str(truth.get("fault") or "")
        # Ordinary words that are also first names (Short, Black, Field) are left alone in public text.
        public_names = sorted({w for w in _CAPWORD.findall(public_text) if w in name_words and w not in WORD_NAMES})
        for key in ("title", "arrival", "opening", "fault"):
            holder = truth if key == "fault" else d
            for w in public_names:
                holder[key] = re.sub(rf"\b{w}\b", "the site", str(holder.get(key) or ""))
        for r in d.get("reveals") or []:
            for w in public_names:
                r["see"] = re.sub(rf"\b{w}\b", "the site", str(r.get("see") or ""))
        if left:
            fail("privacy", name, "names left: " + ", ".join(left[:8]))
            continue
        if n or public_names:
            report["checks"]["privacy"]["fixed"] += 1
            fixes.append(f"privacy: {n} names/addresses/refs removed from notes" +
                         (f", {len(public_names)} from public text" if public_names else ""))
        else:
            report["checks"]["privacy"]["pass"] += 1
        # 3. fair test (patterns first: the public-text check needs them)
        fault = str(truth.get("fault") or "")
        if did in reject_ids:
            fail("fair_test", name, str(reject_ids[did]))
            continue
        if NOT_A_FAULT.search(fault):
            fail("fair_test", name, "not a pump fault (install, contract, maintenance or access)")
            continue
        if OUT_OF_SCOPE.search(fault):
            fail("fair_test", name, "an irrigation or office problem, not a pump problem")
            continue
        if VAGUE.search(fault):
            fail("fair_test", name, "the cause is a guess in the notes, so no fair answer")
            continue
        found = overrides.get("causes", {}).get(did)
        found = [(c, next(r for n_, _, r in CAUSES if n_ == c)) for c in found] if found else causes_of(fault)
        if not found:
            fail("fair_test", name, "no clear root cause in the fault")
            continue
        # The cause must come from the job's own notes: Qwen sometimes invents one for a routine visit.
        job = cleaned.lower()
        grounded = [(n_, r) for n_, r in found if re.search(WORDING[n_], job) or re.search(r, job)]
        if not grounded:
            fail("fair_test", name, "the fault isn't in the job's notes (Qwen made it up)")
            continue
        if len(grounded) < len(found):
            fixes.append("dropped causes the notes don't mention: " +
                         ", ".join(n_ for n_, _ in found if (n_, _) not in grounded))
        found = grounded
        patterns = [r for _, r in found]
        cause_patterns = [r for n_, r in found if n_ not in SYMPTOMISH]
        symptom_patterns = [r for n_, r in found if n_ in SYMPTOMISH]
        # 2. public text
        changed = []
        symptom = symptom_title(effect_of(fault) + " " + str(d.get("arrival") or ""))
        for key in ("arrival", "opening"):
            before = str(d.get(key) or "")
            after = strip_giveaway(before, cause_patterns, symptom_patterns)
            if after != before:
                d[key] = after or None
                changed.append(key)
        title = str(d.get("title") or "")
        if any(re.search(p, title, re.I) for p in cause_patterns) or CAUSAL.search(title) or "site" in title.lower() \
                or OUTCOME.search(title):
            d["title"] = symptom[0]
            changed.append("title")
        if d.get("category") in CAUSE_CATEGORIES:
            d["category"] = symptom[1]
        if not d.get("arrival"):
            d["arrival"] = symptom[0] + "."
        # The drafted opening often says what the tech came to fix; open with what they see instead.
        first = re.split(r"(?<=[.!?])\s+", str(d["arrival"]))[0]
        d["opening"] = "I'm at the pump. " + first
        public = " ".join(str(d.get(k) or "") for k in ("title", "arrival", "opening"))
        symptom_names = [n_ for (n_, _), p in zip(found, patterns) if re.search(p, public, re.I)]
        found = [(n_, p) for n_, p in found if n_ not in symptom_names]
        patterns = [p for _, p in found]
        if not found:
            fail("fair_test", name, "the only answer is the symptom the tech already reports")
            continue
        try:
            parse(dict(d, truth=dict(truth, diagnosis_any=patterns)), name)
        except ScenarioError as error:
            fail("loads", name, str(error))
            continue
        if changed:
            report["checks"]["loads"]["fixed"] += 1
            fixes.append("public text gave the cause away: rewrote " + ", ".join(changed))
        else:
            report["checks"]["loads"]["pass"] += 1
        # reveals: drop generic match words; one check must reveal the cause
        reveals = []
        for r in d.get("reveals") or []:
            match = [m for m in (r.get("match") or []) if str(m).lower().strip() not in GENERIC_MATCH]
            if match and r.get("see"):
                reveals.append({**r, "match": match})
        solving = [r for r in reveals if any(re.search(p, str(r["see"]), re.I) for p in patterns)]
        truth["diagnosis_any"] = patterns
        checks = {"check_valve": ["check valve", "drain back", "foot valve"],
                      "suction_leak": ["suction", "fittings", "air leak", "joints"],
                      "seal": ["seal", "shaft"], "clogged": ["intake", "screen", "filter", "strainer"],
                      "low_water": ["water level", "lake level", "well level"],
                      "bearing": ["bearing", "shaft", "spin", "noise"],
                      "winding": ["megger", "insulation", "ohms", "winding"],
                      "motor_bad": ["motor", "amps", "megger"], "pump_worn": ["impeller", "pump end", "amps"],
                      "capacitor": ["capacitor"], "pressure_switch": ["pressure switch"],
                      "tank": ["tank", "air charge"], "sensor": ["transducer", "sensor"],
                      "drive_settings": ["settings", "parameters"], "drive_bad": ["drive", "vfd", "keypad"],
                      "surge": ["surge", "lightning"], "regen": ["decel", "braking"], "breaker": ["breaker"],
                      "gfi": ["gfi", "outlet"], "wiring": ["wiring", "connections", "splice"],
                      "supply": ["voltage", "volts", "power supply"], "timer": ["timer", "clock"],
                      "control_box": ["control box", "relay"], "contactor": ["contactor", "starter"],
                      "hand_mode": ["selector", "hand", "mode"], "pipe_leak": ["leak", "pipe", "main line"],
                      "stuck_valve": ["valves"], "transformer": ["transformer", "control power"]}
        plain = sorted({w for n_, _ in found for w in checks.get(n_, [])})
        if solving:
            # A tech says "check the timer", not "intermatic timer": the plain words reach the same check.
            solving[0]["match"] = list(dict.fromkeys(list(solving[0]["match"]) + plain))[:12]
        else:
            cut = EFFECT.search(fault)
            what = (fault[:cut.start()] if cut and cut.start() > 15 else fault).strip(" .,")
            if not any(re.search(p, what, re.I) for p in patterns):
                what = fault.strip(" .,")
            reveals.append({"match": plain, "see": what[0].upper() + what[1:] + "."})
            fixes.append("no check revealed the cause: added one")
        if not any(any(re.search(p, str(r["see"]), re.I) for p in patterns) for r in reveals):
            fail("fair_test", name, "no check the tech can make reveals the cause")
            continue
        d["reveals"] = reveals
        if found != causes_of(fault) or fixes:
            report["checks"]["fair_test"]["fixed"] += 1
        else:
            report["checks"]["fair_test"]["pass"] += 1
        fixes.append("answer patterns rebuilt from the cause: " + ", ".join(n_ for n_, _ in found))
        # 4. repeats: the same Jobber job drafted twice, or the same cause and symptoms as another scenario
        job_words = set(re.findall(r"[a-z]{5,}", job))
        key = frozenset(n_ for n_, _ in found)
        twin = next((other for other, other_key, other_words in seen_jobs
                     if similar(job_words, other_words) >= (0.5 if other_key == key else 0.8)), None)
        if twin:
            fail("no_repeat", name, f"the same Jobber job as {twin}")
            continue
        arrival_words = words(str(d["arrival"]) + " " + str(d["title"]))
        repeat = next((sid for sid, k, w in seen_keys if k == key and similar(w, arrival_words) >= 0.6), None)
        if repeat:
            fail("no_repeat", name, f"same cause and symptoms as {repeat}")
            continue
        report["checks"]["no_repeat"]["pass"] += 1
        seen_keys.append((did, key, arrival_words))
        seen_jobs.append((did, key, job_words))
        # keep
        d.setdefault("pass", {})
        d["pass"].setdefault("max_turns", 8)
        parse(d, name)
        if notes_dir:  # the full copy, cleaned notes included, for a private folder
            notes_dir.mkdir(parents=True, exist_ok=True)
            with (notes_dir / f"{did}.yaml").open("w", encoding="utf-8") as handle:
                yaml.safe_dump(d, handle, sort_keys=False, allow_unicode=True, width=120)
        # sim/scenarios is in a public repository: the job notes stay out of it (the sim never reads them).
        published = dict(d, truth={k: v for k, v in truth.items() if k != "notes_scrubbed"})
        out_dir.mkdir(parents=True, exist_ok=True)
        with (out_dir / f"{did}.yaml").open("w", encoding="utf-8") as handle:
            yaml.safe_dump(published, handle, sort_keys=False, allow_unicode=True, width=120)
        report["kept"].append(did)
        report["fixed"][did] = fixes
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("drafts", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--overrides", type=Path, default=HERE / "review_overrides.yaml")
    parser.add_argument("--existing", type=Path, default=HERE / "scenarios")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--staff", default="", help="comma-separated staff names seen in notes but not in note headers")
    parser.add_argument("--notes-dir", type=Path, help="also write full copies with the cleaned notes here (keep private)")
    args = parser.parse_args(argv)
    overrides = (yaml.safe_load(args.overrides.read_text()) if args.overrides.exists() else {}) or {}
    overrides["extra_staff"] = [n.strip() for n in args.staff.split(",") if n.strip()] + \
        list(overrides.get("extra_staff") or [])
    report = review(args.drafts, args.out, overrides or {}, args.existing, args.notes_dir)
    text = json.dumps(report, indent=1)
    if args.report:
        args.report.write_text(text)
    print(json.dumps({"total": report["total"], "kept": len(report["kept"]), "rejected": len(report["rejected"]),
                      "checks": report["checks"]}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
