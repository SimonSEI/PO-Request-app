"""The tech's checks on this visit, read from their own words (Dec 2026, round 2).

What came back normal, what didn't, what that rules out, and the few field patterns plain enough to name without
the model. The reply guard uses it (no invented cause after a run of normal checks; install wrap-ups; no suction
talk on a submersible; no VFD asks where there is none) and so does the fallback while the model is down (name the
cause from the tech's own facts and give one next step that wasn't done yet).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field


def straight(text: str) -> str:
    """Curly apostrophes and quotes made plain: phones and the model write them, the patterns here don't."""
    return str(text or "").replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')


_SENTENCE = re.compile(r"(?<=[.!?;])\s+")
# "That is not normal" is a finding, whatever the word "normal" says.
_NOT_NORMAL = re.compile(r"\b(?:not|isn'?t|aren'?t|wasn'?t|weren'?t|never|don'?t\s+(?:look|sound|seem)|"
                         r"doesn'?t\s+(?:look|sound|seem))\s+(?:(?:very|really|quite|at\s+all|looking|reading|a)\s+)?"
                         r"(?:normal|right|good|ok|okay|fine|working|steady|balanced|clean|clear|tight)\b|"
                         r"\bbelow\s+(?:the\s+)?normal\b|(?<!nothing )\babnormal\w*", re.I)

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
_STREET_DRIVE = re.compile(r"\b\d+\s+(?:[A-Za-z']+\s+){1,3}drive\b", re.I)  # "12 Palm Drive" is an address
_TECH_NAMES_VFD = re.compile(r"\bvfd\b|\bvariable\s+(?:speed|frequency)\b|\bkeypad\b|\byaskawa\b|\babb\b|"
                             r"\bsub\s*drive\b|\biqpump\w*|\bdanfoss\b|\bmagnetek\b", re.I)
_VFD_ON_SITE = re.compile(r"\bvfd\b|\bvariable\s+(?:speed|frequency)\b|\bdrive\b|\binverter\b|\byaskawa\b|\babb\b|"
                          r"\bsub\s*drive\b|\biqpump\w*|\bmagnetek\b|\bdanfoss\b|\bhz\b", re.I)
NO_VFD = re.compile(r"\bacross[\s-]the[\s-]line\b|\bdol\b|\bdirect[\s-]on[\s-]line\b|\bmagnetic\s+starter\b|"
                    r"\bstarter\s+only\b", re.I)
TECH_SAYS_NO_VFD = re.compile(r"\b(?:no|not\s+a|there'?s\s+no|isn'?t\s+a|doesn'?t\s+have\s+a|don'?t\s+have\s+a|"
                              r"don'?t\s+see\s+(?:a|any)|what)\s+"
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
    text = " ".join(straight(line).split())
    if not text or _QUESTION_ONLY.match(text) or _SAYS_NOT_CHECKED.search(text):
        return "none"
    if _NOT_NORMAL.search(text):
        return "abnormal"
    rest = _NOT_BAD.sub(" ", text)
    rest = re.sub(r"\bnothing\s+(?:out\s+of\s+the\s+ordinary|unusual|abnormal|wrong)\b", " ", rest, flags=re.I)
    if _BAD.search(rest):
        return "abnormal"
    if _NORMAL.search(text) or _NOT_BAD.search(text):
        return "normal"
    if re.search(r"\d", text):
        return "reading"
    return "none"


def judge_sentences(line: str) -> tuple[str, list[str]]:
    """(the message's verdict, its normal sentences). Each sentence is judged alone, so a clean intake doesn't make
    the low pressure in the next sentence normal. One abnormal sentence makes the message abnormal; pressure at full
    speed with nothing to compare it to stays an open reading."""
    judged = [(s, judge(s)) for s in _SENTENCE.split(" ".join(straight(line).split())) if s.strip()]
    fine = [s for s, v in judged if v == "normal"]
    if any(v == "abnormal" for _, v in judged):
        return "abnormal", fine
    if any(v == "reading" and _PRESSURE.search(s) and _FULL_SPEED.search(s) for s, v in judged):
        return "reading", fine
    return ("normal" if fine else "reading" if any(v == "reading" for _, v in judged) else "none"), fine


def _plain_finding(line: str) -> bool:
    """A fact in the opening message that is already a finding: an exposed intake or a visible leak."""
    return bool(re.search(_LOW_WATER, line, re.I)) or leak_seen([line])


def read(tech_lines: list[str], question: str = "") -> CheckLog:
    """The check log for a visit: tech_lines oldest first (the first is the call's complaint), then the question
    being answered now, if it isn't already the last line."""
    lines = [" ".join(straight(x).split()) for x in tech_lines if str(x or "").strip()]
    q = " ".join(straight(question).split())
    if q and (not lines or lines[-1] != q):
        lines.append(q)
    log = CheckLog(complaint=lines[0] if lines else "")
    for index, line in enumerate(lines):
        if _WRAPUP.search(line):
            log.wrapup = True
        verdict, fine = judge_sentences(line)
        if index == 0 and verdict != "normal" and not _plain_finding(line):
            continue  # the complaint itself is why they're here, not a check result
        if verdict == "none":
            continue
        log.lines.append(line)
        for sentence in fine:  # only what a normal sentence is about is ruled out, not the rest of the message
            for name, pattern in _TOPICS:
                if re.search(pattern, sentence, re.I) and name not in log.ruled_out:
                    log.ruled_out.append(name)
        if verdict == "normal":
            log.normal.append(line)
            log.streak += 1
        else:
            (log.abnormal if verdict == "abnormal" else log.readings).append(line)
            log.streak = 0
    if unjudged_pressure(lines) or pressure_low(lines):
        log.ruled_out = [name for name in log.ruled_out if name != "pressure"]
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
    tech_said = straight(tech_said)
    if TECH_SAYS_NO_VFD.search(tech_said):
        return True
    text = _STREET_DRIVE.sub(" ", straight(equipment))
    if NO_VFD.search(text) or TECH_SAYS_NO_VFD.search(text):
        return True
    # The site's drive is a plain pump, motor or starter (submersible, electric ...) and no VFD is named in the site
    # data, the job's notes or by the tech: there is none to ask about.
    return bool(re.search(r"\bdrive['\"]?\s*:\s*['\"]?(?:pump|centrifugal|none|starter|n/?a|submersible|electric(?:al)?)\b",
                          text, re.I)) and \
        not _VFD_ON_SITE.search(re.sub(r"\bdrive['\"]?\s*:", " ", text, flags=re.I)) and \
        not _TECH_NAMES_VFD.search(tech_said)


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


_NAMEPLATE_PSI = re.compile(r"\b(?:nameplate|rated)\b[^.?!]{0,80}?(\d{2,3})\s*psi|\bgpm\s*(?:@|at)\s*(\d{2,3})\s*psi", re.I)
_PLATE_AMPS = re.compile(r"\b(?:nameplate|fla|rated)\b(?:\s+(?:is|of|at|says|reads|shows|amps?|fla))*\s*[:=]?\s*"
                         r"(\d{1,3}(?:\.\d+)?)\b(?!\s*(?:hp|v\b|volts?|psi|gpm|hz|-))|"
                         r"(\d{1,3}(?:\.\d+)?)\s*-?\s*(?:a|amps?)?\s+(?:nameplate|fla)\b", re.I)
_AMPS = re.compile(r"(?<![\w.])(\d{1,3}(?:\.\d+)?)\s*(?:amps?\b|(?-i:A)\b)|\bamps?\b[^.?!\d]{0,20}(\d{1,3}(?:\.\d+)?)\b", re.I)
_SAYS_LOW = re.compile(r"\b(?:low|weak|poor|no|losing|lost)\s+(?:\w+\s+)?pressure\b|\bpressure\b[^.?!]{0,40}\b(?:low|weak|poor)\b",
                       re.I)


def _pressure_target(text: str) -> tuple[float, str] | None:
    """What the pressure should be, from the setpoint or else the pump's nameplate."""
    if m := _SETPOINT.search(text):
        return float(m.group(1) or m.group(2)), "setpoint"
    if m := _NAMEPLATE_PSI.search(text):
        return float(m.group(1) or m.group(2)), "nameplate"
    return None


def pressure_vs_setpoint(text: str) -> tuple[float, float] | None:
    """(reading, what it should be) when the tech gave both."""
    target = _pressure_target(text)
    if not target:
        return None
    readings = [float(m.group(1)) for m in _PRESSURE.finditer(text) if float(m.group(1)) != target[0]]
    if not readings or target[0] <= 0:
        return None
    return min(readings), target[0]


def amps_vs_nameplate(text: str) -> tuple[float, float] | None:
    """(running amps, nameplate amps) when the tech gave both."""
    plate = _PLATE_AMPS.search(text)
    if not plate:
        return None
    rated = float(plate.group(1) or plate.group(2))
    running = [float(m.group(1) or m.group(2)) for m in _AMPS.finditer(text)]
    running = [a for a in running if a != rated and a > 0]
    return (running[-1], rated) if running and rated > 0 else None


def _sentences(lines: list[str]) -> list[str]:
    return [s for line in lines for s in _SENTENCE.split(" ".join(straight(line).split())) if s.strip()]


def full_speed_pressure(lines: list[str]) -> float | None:
    """The last pressure the tech read with the pump at full speed."""
    found = [m.group(1) for s in _sentences(lines) if _FULL_SPEED.search(s) for m in _PRESSURE.finditer(s)
             if not _NAMEPLATE_PSI.search(s)]
    return float(found[-1]) if found else None


def pressure_low(lines: list[str]) -> bool:
    """The tech called a pressure they read low, weak or not normal."""
    return any(judge(s) == "abnormal" and _PRESSURE.search(s) and (_NOT_NORMAL.search(s) or _SAYS_LOW.search(s))
               for s in _sentences(lines))


def unjudged_pressure(lines: list[str]) -> bool:
    """Pressure at full speed, and nothing to say whether it is right: no setpoint, no nameplate, no word on it."""
    return full_speed_pressure(lines) is not None and not _pressure_target(" ".join(_sentences(lines))) and \
        not pressure_low(lines) and not any(judge(s) == "normal" and _PRESSURE.search(s) for s in _sentences(lines))


_LEAK_SEEN = re.compile(r"\bsoggy\b|\bpuddl\w*|\bgeyser\b|\bwet\s+(?:area|spot|patch|ground)\b|\bwater\b[^.?!]{0,20}\b(?:bubbling|"
                        r"spraying|gushing|shooting|coming)\s+up\b|\bbubbling\s+up\b|\b(?:mainline|main|lateral|"
                        r"pipe)\s+(?:is\s+|has\s+a\s+)?(?:broken|break|leaking|leak|cracked|busted)\b", re.I)
_AT_THE_PUMP = re.compile(r"\b(?:seal|packing|casing|flange|pump|well\s*head)\b", re.I)


def leak_seen(lines: list[str]) -> bool:
    """The tech saw water out on the piping (not a drip at the pump itself)."""
    return any((m := _LEAK_SEEN.search(s)) and not _AT_THE_PUMP.search(s) and "?" not in s
               and not re.search(r"\b(?:no|not|any|without|if|isn'?t|aren'?t)\b[^.?!]{0,25}$", s[:m.start()], re.I)
               for s in _sentences(lines))


def find_cause(tech_lines: list[str], equipment: str = "") -> Finding | None:
    """The plain field pattern the tech's own facts show, or None."""
    lines = [" ".join(straight(x).split()) for x in tech_lines if str(x or "").strip()]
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
    if leak_seen(lines):
        return Finding("The water you found out there points to a leak in the mainline, and that keeps the pump coming on.",
                       "Close the isolation valve to that section and see whether the pressure holds.",
                       short="a leak in the mainline",
                       then="Mark the spot and tell the office that section needs a dig and repair.")
    if _FAST_DROP.search(text):
        return Finding("Pressure falling fast after the pump stops means the check valve is leaking or stuck open.",
                       "Close the discharge valve after shutdown and watch whether the gauge holds.",
                       topic="the check valve", short="a leaking check valve",
                       then="Plan to replace the check valve; lock out and bleed the pressure off before you open it.")
    pair, target = pressure_vs_setpoint(text), _pressure_target(text)
    amps = amps_vs_nameplate(text)
    intake_ok = bool(_INTAKE_OK.search(text))
    full = full_speed_pressure(lines)
    low_vs_target = bool(pair and pair[0] <= 0.8 * pair[1] and _FULL_SPEED.search(text))
    called_low = full is not None and not target and (pressure_low(lines) or bool(_SAYS_LOW.search(text)))
    if amps and amps[0] <= 0.85 * amps[1] and (low_vs_target or called_low):
        return Finding(f"{_n(pair[0] if low_vs_target else full)} psi at full speed with only {_n(amps[0])} amps against a "
                       f"{_n(amps[1])} amp nameplate points to pump wear, most likely a worn impeller.",
                       "Tell the office the pump needs pulling to check the impeller.", short="pump wear")
    if low_vs_target:
        against = f"{_n(pair[0])} psi against a {target[1]} of {_n(pair[1])} at full speed"
        if intake_ok:
            return Finding(f"{against}, with the intake normal, points to pump wear, most likely a worn impeller.",
                           "Compare the amps to the nameplate; low amps back that up, and it means pulling the pump.",
                           topic="amps", short="pump wear",
                           then="Low amps back that up: the pump needs pulling for the impeller, so tell the office.")
        return Finding(f"{against} means the pump can't make pressure.",
                       "Check the intake screen and the water level first; if they're normal, it's pump wear.",
                       topic="the intake and screen", short="a pump that can't make pressure")
    if full is not None and not target and pressure_low(lines):
        return Finding(f"{_n(full)} psi at full speed, when that's low for this station, means the pump can't make pressure.",
                       "Clamp the running amps with the panel closed and compare them to the nameplate; low amps mean "
                       "pump wear." if intake_ok else
                       "Check the intake screen and the water level first; if they're normal, it's pump wear.",
                       topic="amps" if intake_ok else "the intake and screen", short="a pump that can't make pressure")
    return None


def _n(value: float) -> str:
    return str(int(value)) if value == int(value) else str(value)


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


def next_unchecked(lines: list[str], equipment: str, skip: set | tuple = ()) -> str:
    """The first check not done yet (and not in skip: steps already given)."""
    done = checked_topics(lines)
    sub = is_submersible(equipment)
    no_vfd = has_no_vfd(equipment, " ".join(lines))
    for topic, say, needs_vfd, ok_sub in _NEXT:
        if topic in done or say in skip or (needs_vfd and no_vfd) or (sub and not ok_sub):
            continue
        if not sub and say.startswith("ask about the well"):
            continue
        return say
    return ""
