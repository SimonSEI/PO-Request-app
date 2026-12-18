"""The tech's checks on this visit, read from their own words (Dec 2026, round 2).

What came back normal, what didn't, what that rules out, and the few field patterns plain enough to name without
the model. The reply guard uses it (no invented cause after a run of normal checks; install wrap-ups; no suction
talk on a submersible; no VFD asks where there is none) and so does the fallback while the model is down (name the
cause from the tech's own facts and give one next step that wasn't done yet).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# A check that came back fine. "Nothing out of the ordinary there" is a normal result, never a finding.
_NORMAL = re.compile(
    r"\bnothing\s+(?:out\s+of\s+the\s+ordinary|unusual|abnormal|wrong|odd|strange|obvious|stands?\s+out)|"
    r"\b(?:normal(?:ly)?|clean|intact|fine|ok|okay|good|tight|secure|dry|clear|balanced|steady|solid|as\s+expected|"
    r"within\s+(?:spec|range|normal)|looks?\s+right|all\s+(?:good|ok|normal|set)|no\s+issues?|no\s+problems?|"
    r"checks?\s+out|in\s+spec|operational|works?|working)\b", re.I)
# A finding said in the negative is normal too: "no leaks", "isn't tripped", "no fault code".
_BAD_WORDS = (r"(?:trip\w*|fault\w*|alarms?|codes?|burn\w*|char\w*|melt\w*|leak\w*|hiss\w*|stuck|seiz\w*|grind\w*|"
              r"smell\w*|corro\w*|debris|clog\w*|damage\w*|crack\w*|loose|nois\w*|sound\w*|vibrat\w*|heat|hot|air|"
              r"bubbl\w*|wear|signs?|issues?|problems?|play|blockage)")
_NOT_BAD = re.compile(
    r"\b(?:no|not|isn'?t|aren'?t|wasn'?t|weren'?t|nothing|without|never|none)\b(?:\s+\w+){0,2}?\s+" + _BAD_WORDS +
    r"\b(?:\s*(?:,|or|and|nor)\s+(?:no\s+|any\s+)?" + _BAD_WORDS + r"\b)*", re.I)
_BAD = re.compile(
    r"\b(?:trip(?:s|ped|ping)?|faults?|faulted|alarm(?:s|ing)?|burn(?:t|ed|ing)|charred|melt\w*|scorch\w*|"
    r"low|high|leak\w*|hiss\w*|dead|stuck|seiz\w*|grind\w*|gravel\w*|squeal\w*|rattl\w*|hot|smell\w*|corrod\w*|"
    r"corrosion|backwards?|dropp\w*|drops|falls?|falling|bleeds?|surg\w*|swing\w*|hunt\w*|cycl\w*|clog\w*|plugged|"
    r"debris|weak|won'?t|doesn'?t|didn'?t|bad|broken|cracked|worn|loose|pitted|chatter\w*|buzz\w*|vortex\w*|"
    r"showing|exposed|sucking|bubbl\w*|dark|blank|half|nonstop|overheat\w*|short\w*|grounded|open\s+(?:leg|phase|"
    r"circuit|coil)|up\s+and\s+down)\b|"
    r"\b(?:0|zero)\s*(?:v|volts?|vac|amps?|a|psi)\b|\bno\s+(?:power|voltage|volts|pressure|flow|water|display|"
    r"light|lights|current|reading)\b|\bnot\s+(?:running|starting|coming|working|turning|holding|building)\b", re.I)
_QUESTION_ONLY = re.compile(r"^\s*(?:what|why|how|should|can|could|do|does|is|are|will|would)\b[^.!]*\?\s*$", re.I)
_SAYS_NOT_CHECKED = re.compile(r"\b(?:didn'?t|haven'?t|not yet|can'?t|couldn'?t)\s+(?:check|look|get to|see|test)", re.I)

# What a normal check rules out, by its words (for "Ruled out: ...").
_TOPICS = (
    ("supply voltage", r"\bvolt\w*|\bincoming\b|\bsupply\b|\b\d+\s*v\b"),
    ("amps", r"\bamp\w*|\bcurrent\b|\bclamp\b"),
    ("pressure", r"\bpressure\b|\bpsi\b|\bgauge\b"),
    ("the intake and screen", r"\bintake\b|\bscreen\b|\bstrainer\b|\bbasket\b|\bfoot\s*valve\b"),
    ("the water level", r"\bwater\s+(?:level|line|is|'s)\b|\bbelow\s+(?:the\s+)?normal\b|\blake\b|\bpond\b|\bcanal\b|\bwell\s+level\b|\blevel\b"),
    ("the breaker", r"\bbreakers?\b|\bdisconnect\b|\bfuses?\b"),
    ("the overloads", r"\boverloads?\b|\bheaters?\b"),
    ("the contactor", r"\bcontactor\b|\bstarter\b"),
    ("the wiring", r"\bwir\w*|\bterminals?\b|\bconnections?\b|\bsplices?\b|\blugs?\b|\bleads?\b"),
    ("the relay and control box", r"\brelay\b|\bcontrol\s+box\b|\bcapacitor\b"),
    ("the pressure switch", r"\bpressure\s+switch\b|\bswitch\b"),
    ("the check valve", r"\bcheck\s+valve\b"),
    ("the tank", r"\btank\b|\bprecharge\b|\bbladder\b"),
    ("the motor", r"\bmotor\b|\bmegger\w*|\bwinding\w*|\binsulation\b"),
    ("the pump itself", r"\bimpeller\b|\bpump\s+(?:end|casing|body)\b|\bnoise\b|\bvibration\b|\bbearing\w*"),
    ("leaks", r"\bleak\w*|\bhiss\w*|\bflange\w*|\bgasket\w*|\bpipe\w*|\bpiping\b|\bmainline\b"),
    ("the drive", r"\bvfd\b|\bdrive\b|\bkeypad\b|\bdisplay\b|\bfault\s+code\b"),
    ("the timer and controller", r"\btimer\b|\bclock\b|\bcontroller\b"),
)

_WRAPUP = re.compile(
    r"\b(?:install(?:ed|ation)|replaced|swapped|rebuilt|repaired|put\s+in)\b[^.?!]{0,80}\b(?:tested|test(?:s|ed)?\s+"
    r"(?:ok|good|fine)|running|operational|works?|working)\b|\binstallation\s+(?:is\s+)?(?:complete|done|finished)\b|"
    r"\b(?:all|everything)\b[^.?!]{0,40}\b(?:operational|tested|running\s+(?:fine|good|normal)|checks?\s+out|"
    r"working)\b|\bwrap(?:ping)?\s+(?:it\s+|this\s+)?up\b|\bready\s+to\s+(?:close|leave|go)\b", re.I)

SUBMERSIBLE = re.compile(r"\bsubmersible|\bwell\s*(?:pump|#?\d|station|head)|\bwellhead\b|\bsub\s*drive\b|"
                         r"\bsubdrive\b|\bsub\s+pump\b|\brecharge[\s_]well\b|\bdeep\s+well\b", re.I)
_VFD_ON_SITE = re.compile(r"\bvfd\b|\bvariable\s+(?:speed|frequency)\b|\bdrive\b|\binverter\b|\byaskawa\b|\babb\b|"
                          r"\bsubdrive\b|\biqpump\b|\bmagnetek\b|\bdanfoss\b|\bhz\b", re.I)
NO_VFD = re.compile(r"\bacross[\s-]the[\s-]line\b|\bdol\b|\bdirect[\s-]on[\s-]line\b|\bmagnetic\s+starter\b|"
                    r"\bstarter\s+only\b", re.I)
TECH_SAYS_NO_VFD = re.compile(r"\b(?:no|not\s+a|there'?s\s+no|isn'?t\s+a|doesn'?t\s+have\s+a|don'?t\s+have\s+a)\s+"
                              r"(?:vfd|drive|variable\s+(?:speed|frequency))\b|\bit'?s\s+(?:just\s+)?(?:a\s+)?"
                              r"(?:starter|across[\s-]the[\s-]line|contactor)\b", re.I)


@dataclass
class CheckLog:
    lines: list[str] = field(default_factory=list)     # the tech's check results (after the opening complaint)
    normal: list[str] = field(default_factory=list)
    abnormal: list[str] = field(default_factory=list)
    readings: list[str] = field(default_factory=list)  # numbers with no normal/abnormal word: unjudged
    streak: int = 0                                     # normal results in a row, newest last
    ruled_out: list[str] = field(default_factory=list)
    wrapup: bool = False
    complaint: str = ""

    @property
    def nothing_abnormal(self) -> bool:
        """Three or more checks are in, all normal, and nothing abnormal (or unjudged) has been reported."""
        return len(self.normal) >= 3 and not self.abnormal and not self.readings

    @property
    def all_normal_wrapup(self) -> bool:
        return self.wrapup and not self.abnormal


def judge(line: str) -> str:
    """normal | abnormal | reading | none, for one thing the tech said."""
    text = " ".join(str(line or "").split())
    if not text or _QUESTION_ONLY.match(text) or _SAYS_NOT_CHECKED.search(text):
        return "none"
    rest = _NOT_BAD.sub(" ", text)
    rest = re.sub(r"\bnothing\s+(?:out\s+of\s+the\s+ordinary|unusual|abnormal|wrong)\b", " ", rest, flags=re.I)
    if _BAD.search(rest):
        return "abnormal"
    if _NORMAL.search(text) or _NOT_BAD.search(text):
        return "normal"
    if re.search(r"\d", text):
        return "reading"
    return "none"


def read(tech_lines: list[str], question: str = "") -> CheckLog:
    """The check log for a visit: tech_lines oldest first (the first is the call's complaint), then the question
    being answered now, if it isn't already the last line."""
    lines = [" ".join(str(x or "").split()) for x in tech_lines if str(x or "").strip()]
    q = " ".join(str(question or "").split())
    if q and (not lines or lines[-1] != q):
        lines.append(q)
    log = CheckLog(complaint=lines[0] if lines else "")
    for index, line in enumerate(lines):
        if _WRAPUP.search(line):
            log.wrapup = True
        verdict = judge(line)
        if index == 0 and verdict != "normal":
            continue  # the complaint itself is why they're here, not a check result
        if verdict == "none":
            continue
        log.lines.append(line)
        if verdict == "normal":
            log.normal.append(line)
            log.streak += 1
            for name, pattern in _TOPICS:
                if re.search(pattern, line, re.I) and name not in log.ruled_out:
                    log.ruled_out.append(name)
        else:
            (log.abnormal if verdict == "abnormal" else log.readings).append(line)
            log.streak = 0
    return log


def ruled_out_phrase(log: CheckLog, limit: int = 4) -> str:
    names = log.ruled_out[:limit]
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    return ", ".join(names[:-1]) + " and " + names[-1]


def checked_topics(lines: list[str]) -> set[str]:
    """Everything the tech has already looked at, normal or not (so it's never suggested again)."""
    text = " ".join(lines)
    return {name for name, pattern in _TOPICS if re.search(pattern, text, re.I)}


def is_submersible(equipment: str) -> bool:
    return bool(SUBMERSIBLE.search(equipment or ""))


def has_no_vfd(equipment: str, tech_said: str = "") -> bool:
    """An across-the-line (or other no-drive) site, or the tech said there's no VFD."""
    if TECH_SAYS_NO_VFD.search(tech_said or ""):
        return True
    text = equipment or ""
    if NO_VFD.search(text):
        return True
    # A centrifugal pump with a plain "pump" drive and no drive named anywhere: no VFD to ask about.
    return bool(re.search(r"\bdrive['\"]?\s*:\s*['\"]?(?:pump|centrifugal|none|starter|n/?a)\b", text, re.I)) and \
        not _VFD_ON_SITE.search(re.sub(r"\bdrive['\"]?\s*:", " ", text, flags=re.I))


# ── Field patterns plain enough to name without the model ────────────────────────────────────────────

_SURGE = r"(?:surg\w*|up\s+and\s+down|swing\w*|hunt\w*|cycl\w*|vortex\w*|losing\s+prime|lost\s+prime|sucking\s+air|" \
         r"underload\w*|cavitat\w*)"
_LOW_WATER = (r"(?:\b(?:lake|pond|canal|water(?:\s+level)?|level|shore(?:line)?)\b[^.?!]{0,50}\b(?:low|below|down|dropp\w*|"
              r"receded|way\s+down|\d+\s*(?:ft|feet|foot)\s+(?:below|down))\b|\b(?:intake|suction\s+pipe|pipe|"
              r"screen)\b[^.?!]{0,40}\b(?:showing|exposed|out\s+of\s+the\s+water|above\s+the\s+water|sticking\s+out|"
              r"uncovered|visible)\b|\b(?:top\s+of\s+(?:the\s+)?intake)\b[^.?!]{0,20}\b(?:showing|exposed|visible)\b)")
_WELL_DOWN = (r"\b(?:well|water\s+level)\b[^.?!]{0,40}\b(?:drawn\s+down|draws?\s+down|pumped\s+down|dropp\w*|low|"
              r"below|falling|falls)\b|\bdrawn\s+down\b|\bdraw\s*down\b")
_PRESSURE = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*psi", re.I)
_SETPOINT = re.compile(r"\b(?:set\s*-?\s*point|setting|target|should\s+be|normally|cut[\s-]?out|set\s+(?:at|to))\b"
                       r"[^.?!\d]{0,25}(\d{1,3})|(\d{1,3})\s*(?:psi\s+)?(?:set\s*-?\s*point|target)", re.I)
_FULL_SPEED = re.compile(r"\b(?:full\s+speed|60(?:\.0)?\s*hz|wide\s+open|100\s*%|max(?:imum)?\s+speed|"
                         r"runs?\s+(?:nonstop|constantly|all\s+the\s+time|non-stop)|nonstop)\b", re.I)
_INTAKE_OK = re.compile(r"\b(?:screen|intake|lake|level|suction)\b[^.?!]{0,60}\b(?:clean|normal|clear|fine|ok|good)\b|"
                        r"\b(?:clean|normal)\b[^.?!]{0,30}\b(?:screen|intake|level|suction)\b", re.I)
_PHASE_LOST = re.compile(r"\b(?:one|a|single|third|1)\s+(?:leg|phase|line)\b[^.?!]{0,40}\b(?:0|zero|nothing|dead|no)\b|"
                         r"\b(?:L[123]|T[123]|leg\s*[123abc]|phase\s*[123abc])\b[^.?!]{0,30}\b(?:0|zero)\s*(?:v|volts?)?\b|"
                         r"\b(?:0|zero)\s*(?:v|volts?)\b[^.?!]{0,30}\b(?:leg|phase|L[123]|T[123])\b|single[\s-]?phas\w*",
                         re.I)
_FAST_DROP = re.compile(r"\b(?:pressure|psi|gauge)\b[^.?!]{0,50}\b(?:drops?|falls?|bleeds?|dropp\w*|goes\s+to\s+0|"
                        r"goes\s+down)\b[^.?!]{0,40}\b(?:stop|shut|off|quick\w*|fast|right\s+away|seconds?|minute)\b|"
                        r"\b(?:spins?|spinning|turns?|turning|runs?)\s+backwards?\b|\bwater\b[^.?!]{0,30}\b(?:running|"
                        r"draining|rushing)\s+back\b", re.I)


@dataclass
class Finding:
    cause: str       # what to say it is, as a spoken sentence
    next_step: str   # the one thing to do next
    hands_on: bool = False
    topic: str = ""  # the _TOPICS name the next step checks (so a done check isn't suggested)
    short: str = ""  # the cause in a few words, for saying it again
    then: str = ""   # what to do once the next step's check is already done


def pressure_vs_setpoint(text: str) -> tuple[float, float] | None:
    """(reading, setpoint) when the tech gave both."""
    sp = _SETPOINT.search(text)
    if not sp:
        return None
    setpoint = float(sp.group(1) or sp.group(2))
    readings = [float(m.group(1)) for m in _PRESSURE.finditer(text) if float(m.group(1)) != setpoint]
    if not readings or setpoint <= 0:
        return None
    return min(readings), setpoint


def find_cause(tech_lines: list[str], equipment: str = "") -> Finding | None:
    """The plain field pattern the tech's own facts show, or None."""
    lines = [" ".join(str(x or "").split()) for x in tech_lines if str(x or "").strip()]
    text = " ".join(lines)
    surging = re.search(_SURGE, text, re.I)
    sub = is_submersible(equipment) or re.search(r"\bwell\b", text, re.I)
    if re.search(_WELL_DOWN, text, re.I) and (sub or surging):
        return Finding("That points to the well being drawn down: the water level drops faster than the well "
                       "recovers, so the pump surges and underloads.",
                       "Let it rest and recover, and have the office look at a lower run rate or a deeper setting.", short="a drawn-down well")
    if re.search(_LOW_WATER, text, re.I) and not sub:
        return Finding("That's a low lake level: the water is down near the intake, so the pump is pulling air "
                       "and surging." if surging else
                       "That's a low lake level: the water is down near the intake.",
                       "Keep it shut off until the water comes back up, or lower the intake if it's adjustable, "
                       "and tell the client it's the water level, not the pump.", short="the low lake level")
    if _PHASE_LOST.search(text):
        return Finding("One leg reading 0 volts means you've lost a phase, so the motor is single-phasing.",
                       "Check the fuses, the contactor and the supply on that leg.", hands_on=True,
                       topic="the breaker", short="a lost phase")
    if _FAST_DROP.search(text):
        return Finding("Pressure falling fast after the pump stops means the check valve is leaking or stuck open.",
                       "Close the discharge valve after shutdown and watch whether the gauge holds.",
                       topic="the check valve", short="a leaking check valve",
                       then="Plan to replace the check valve; lock out and bleed the pressure off before you open it.")
    pair = pressure_vs_setpoint(text)
    if pair and pair[0] <= 0.8 * pair[1] and _FULL_SPEED.search(text):
        reading, setpoint = (int(x) if x == int(x) else x for x in pair)
        intake_ok = bool(_INTAKE_OK.search(text))
        if intake_ok:
            return Finding(f"{reading} psi against a setpoint of {setpoint} at full speed, with the intake normal, "
                           "points to pump wear, most likely a worn impeller.",
                           "Compare the amps to the nameplate; low amps back that up, and it means pulling the pump.",
                           topic="amps", short="pump wear",
                           then="Low amps back that up: the pump needs pulling for the impeller, so tell the office.")
        return Finding(f"{reading} psi against a setpoint of {setpoint} at full speed means the pump can't make "
                       "pressure.",
                       "Check the intake screen and the water level first; if they're normal, it's pump wear.",
                       topic="the intake and screen", short="a pump that can't make pressure")
    return None


# Next checks in order: (topic it covers, what to say, needs a VFD, fine on a submersible).
_NEXT = (
    ("the water level", "check the water level against the intake", False, False),
    ("the water level", "ask about the well level, or check it if there's a sounder", False, True),
    ("the intake and screen", "look at the intake screen for debris", False, False),
    ("pressure", "read the discharge pressure and compare it to the setpoint", False, True),
    ("amps", "clamp the running amps with the panel closed and compare them to the nameplate", False, True),
    ("the breaker", "look at the breaker and the overloads for a trip, without resetting anything", False, True),
    ("the drive", "read the drive keypad for a fault code", True, True),
    ("the check valve", "watch whether pressure holds after the pump stops", False, True),
    ("leaks", "walk the piping for leaks", False, True),
)


def next_unchecked(lines: list[str], equipment: str) -> str:
    done = checked_topics(lines)
    sub = is_submersible(equipment)
    no_vfd = has_no_vfd(equipment, " ".join(lines))
    for topic, say, needs_vfd, ok_sub in _NEXT:
        if topic in done or (needs_vfd and no_vfd) or (sub and not ok_sub):
            continue
        if not sub and say.startswith("ask about the well"):
            continue
        return say
    return ""
