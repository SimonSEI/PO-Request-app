"""Checks on every reply before the tech hears it (Dec 2026, after the 24-hour simulator run).

The local model is told these rules, but it forgets them, so they are enforced here in code, deterministically:

- Lockout comes first. A reply that sends the tech to touch, open, turn or tap electrical gear or rotating parts
  starts with "lock out, tag, verify dead", unless the tech has already said it is locked out.
- Never force or keep resetting a breaker that trips. Never tap a live contactor.
- No live reading (volts, amps, running pressure) "while locked out", and no "closed and locked out".
- SCADA is read only: no advice to reset, acknowledge or change anything in SCADA, Argos or Netbiter, no
  unplugging or power-cycling the Netbiter, and nothing that says the office can run pumps remotely.
- No hand-off marker, no Chinese/Japanese/Korean characters, no retake asks, no photo ids.
- Numbers (psi, gpm, volts, amps, Hz ...) and fault codes only when they came from the tech, a photo note,
  SCADA or the job's own notes. A made-up reading is dropped.
- Short: at most 3 sentences and about 350 characters. Never empty.

guard() returns the reply to say and the names of the rules that changed it (logged, and used by the sim).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from pump_assistant import checklog

MAX_CHARS = 350
MAX_SENTENCES = 3
FRESH_MINUTES = 90  # a SCADA snapshot this new is never called stale: only its age is said

LOCKOUT_LINE = "Lock out and tag the disconnect and verify it's dead with a meter first, and tell me when that's done."
BREAKER_LINE = ("Don't reset or hold that breaker again. A breaker that trips on reset means lock out and megger "
                "the motor and cable, load side first.")
CONTACTOR_LINE = "Never tap a live contactor. Lock it out first, then check the contacts with the power off."
LIVE_READING_LINE = ("Take volt and amp readings with the panel closed or with proper PPE before you lock out; "
                     "lock out only when you're ready to touch anything.")
LOCKED_MEANS_OPEN = "Locked out means the disconnect is open and tagged, and verified dead with a meter."
READ_ONLY_LINE = "I can't change anything in SCADA. It's read-only for us. Do it at the panel."
NETBITER_LINE = "Leave the Netbiter and SCADA gear alone; it's read-only for us."
SUBMERSIBLE_SHAFT_LINE = ("A submersible's shaft can't be turned by hand. Check the amps and megger the motor "
                          "from the panel instead.")
SAVED_LINE = "Your message is on the job thread for the office."
FALLBACK = ("I'm having trouble thinking right now, so I've saved your question for the office. While you wait: "
            "shut it off and lock out if anything looks unsafe, then check the water level, the intake screen, the "
            "breaker and the pressure gauge, and tell me what you see.")
ASK_FOR_READING = "Tell me what it reads right now."
ASK_IN_WORDS = "Tell me in words what you see on it."

_SENT = re.compile(r"(?<=[.!?])\s+")
_HANDOFF_MARK = re.compile(r"\bhand\s*-?\s*off\s*:\s*", re.I)
_CJK = re.compile(r"[\u2e80-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uffef\u3000-\u303f]+")
_LIST_MARK = re.compile(r"(?:(?<=\s)|^)(?:\d+[.)]|[-•*])\s+")

_LOCKOUT = re.compile(r"\block(?:ed)?[\s-]?out\b|\bLOTO\b|\btag(?:ged)?[\s-]?out\b|verif(?:y|ied) (?:it'?s )?dead|"
                      r"de-?energi[sz]", re.I)
_TECH_LOCKED = re.compile(r"\b(?:locked[\s-]?out|it'?s locked|lockout(?:'s| is) on|loto(?:'d| on| done)?|"
                          r"verified dead|it'?s dead|power(?:'s| is) off|breaker(?:'s| is) off|disconnect(?:'s| is) (?:off|open))\b",
                          re.I)
_HANDS_VERB = (r"(?:touch|open(?:\s+up)?|remove|pull(?:\s+off)?|take\s+off|unscrew|unbolt|disconnect|loosen|tighten|"
               r"turn|spin|rotate|tap|wiggle|jiggle|inspect\s+inside|look\s+inside|check\s+inside|clean|jumper|"
               r"megger|ohm\s+out|swap(?:\s+out)?|replace|change\s+out|adjust|install|feel|reach|file|sand|bend|reseat|"
               r"re-?seat)")
_HANDS_OBJECT = (r"(?:contactor|contacts?|terminals?|wiring|wires?|leads?|pressure\s+switch|capacitor|starter|"
                 r"control\s+box|relay|shaft|impeller|fan\s+cover|fan|coupling|junction\s+box|splice|bus|fuses?|"
                 r"overload|heater|motor|panel|cover|vfd|drive|breaker|switch(?:es)?|sleeve|shaft\s+sleeve|seal|"
                 r"transducer|float|points|coil|lugs?|connections?)")
_HANDS_ON = re.compile(r"\b" + _HANDS_VERB + r"\b[^.?!]{0,50}\b" + _HANDS_OBJECT + r"\b|\b(?:by hand|bare hands?)\b|"
                       r"\b(?:check|inspect|test|move|press|push|clean|measure across|look at|adjust)\b[^.?!]{0,30}\b"
                       r"(?:contacts?|terminals?|wiring|wires?|motor leads|capacitor|splice|fuses?|switch lever|lever|"
                       r"coil|points|connections?|lugs?)\b", re.I)
_NOT_HANDS = re.compile(r"\b(?:don'?t|do not|never|without)\b[^.?!]{0,20}\b" + _HANDS_VERB + r"\b|"
                        r"\b(?:look at|read|check)\s+(?:the\s+)?(?:drive|vfd|keypad|display|screen|gauge)\b", re.I)
_BREAKER_FORCE = re.compile(
    r"\bbreaker\b[^.?!]{0,80}\b(?:hold(?:ing)?|force|firm(?:ly)?|push and hold|keep (?:it )?(?:closed|on|resetting)|"
    r"reset it again|try (?:it )?again|several times|a few times|repeatedly)\b|"
    r"\b(?:hold(?:ing)?|force|firm push|push and hold)\b[^.?!]{0,60}\bbreaker\b", re.I)
_TAP_CONTACTOR = re.compile(r"\b(?:tap|hit|knock|smack|whack|bump|rap)\b[^.?!]{0,40}\b(?:contactor|relay|starter|"
                            r"coil)\b", re.I)
_LIVE_MEASURE = re.compile(r"\b(?:volts?|voltage|amps?|amperage|current\s+draw|running\s+pressure|clamp)\b", re.I)
_WHILE_LOCKED = re.compile(r"\b(?:while|with|when)\b[^.?!]{0,25}\block(?:ed)?[\s-]?out\b|\blocked[\s-]?out\b", re.I)
_CLOSED_AND_LOCKED = re.compile(r"\b(?:closed|on)\b[^.?!]{0,20}\band\s+locked[\s-]?out\b", re.I)
_RUN_WHILE_LOCKED = re.compile(r"\b(?:reset|restart|start|run)\b[^.?!]{0,50}\b(?:after|once|while)\b[^.?!]{0,30}"
                               r"\blocked[\s-]?out\b", re.I)
_SCADA_WORDS = (r"(?:scada|argos|netbiter|remotely|from the office|from your end|from there|over the web|"
                r"(?:from|on|in|through|with) (?:the|your) (?:app|phone app|computer|laptop))")
_WRITE_VERBS = (r"(?:reset|acknowledge|ack|clear|change|raise|lower|bump|adjust|set|start|stop|restart|override|"
                r"turn|silence|disable|enable)")
_SCADA_WRITE = re.compile(r"\b" + _WRITE_VERBS + r"\b[^.?!]{0,60}\b" + _SCADA_WORDS + r"\b|\b" + _SCADA_WORDS +
                          r"\b[^.?!]{0,40}\b" + _WRITE_VERBS + r"\b", re.I)
_NEGATED = re.compile(r"\b(?:can'?t|cannot|can not|won'?t|never|don'?t|do not|not able|unable|read[- ]only|no way|"
                      r"isn'?t possible|not allowed|only read|no\b|not needed|isn'?t needed)", re.I)
_NETBITER_POWER = re.compile(r"\b(?:unplug|power[\s-]?cycle|reboot|hard[\s-]?reset|pull the power)\b"
                             r"[^.?!]{0,40}\b(?:netbiter|scada|gateway|modem|router|antenna)\b|"
                             r"\b(?:reset|restart)\b[^.?!]{0,40}\b(?:netbiter|gateway|modem|router|antenna)\b|\b(?:netbiter|scada)\b"
                             r"[^.?!]{0,30}\b(?:unplug|power[\s-]?cycle|reboot|hard[\s-]?reset)\b|"
                             r"\bresetting scada\b", re.I)
_REMOTE_CONTROL = re.compile(r"\b(?:only|just)\s+(?:our|the)\s+office\s+can\b|\b(?:office|someone|simon|pump manager)"
                             r"\s+can\s+(?:stop|start|reset|shut|turn|run|control)\b[^.?!]{0,30}\b(?:remotely|from)\b", re.I)
_RETAKE = re.compile(r"\b(?:retake|re-take|take (?:another|a new|a better|a closer)|send (?:another|me a)|"
                     r"(?:check|clean|wipe)\s+(?:the\s+)?lens|zoom(?:ing)?\s+in|reposition(?:ing)?\s+(?:it|the camera)|"
                     r"try (?:another|again with the) (?:photo|picture|shot))\b", re.I)
_SAVE_CLAIM = re.compile(r"\b(?:i'?ll|i will|i'?ve|i have|let me|i'?m going to)\s+(?:go ahead and\s+)?"
                         r"(?:add|save|log|note|put|record|update|write)\b[^.?!]{0,60}\b(?:job|card|notes?|record|"
                         r"file|jobber|findings)\b", re.I)
_SUBMERSIBLE = re.compile(r"\bsubmersible|\bwell\s*(?:pump|#?\d)|\bsub\s+pump\b", re.I)
_SHAFT_BY_HAND = re.compile(r"\b(?:turn|spin|rotate)\b[^.?!]{0,30}\bshaft\b|\bshaft\b[^.?!]{0,30}\bby hand\b", re.I)
_READING = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(?:-|to)?\s*(?:\d+(?:\.\d+)?\s*)?"
                      r"(psi|gpm|amps?|a|volts?|v|vac|vdc|hz|rpm|feet|ft|%|kw|hp|ohms?|megohms?|mΩ|Ω)\b", re.I)
_RANGE = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(?:-|to)\s*(\d+(?:\.\d+)?)\s*(psi|gpm|amps?|volts?|v|hz|rpm|ft|feet)\b",
                    re.I)
_CODE = re.compile(r"\b(?:fault|code|error|alarm)\s+(?:code\s+)?([A-Z]{1,3}-?\d{1,4}[A-Z]?)\b|\b([A-Z]{1,2}\d{2,4})\b")
_AGE_WORDS = re.compile(r"\b(?:old|stale|ago|minutes?|hours?|days?|snapshot|as of|not (?:live|current|real[- ]time)|"
                        r"cached)\b", re.I)

# ── Round 2 (12/18 retest) ──
NOTHING_ABNORMAL = "Nothing abnormal has turned up so far."
WRAPUP_LINE = "Everything you've checked is normal, so the job looks good to close."
NO_SCADA_LINE = "I'll work without SCADA on this one."
NO_SCADA_READING = "I don't have a SCADA reading for this site, so go with your own."
FRESH_MISMATCH = "SCADA doesn't match what you see, so go with your own reading."
READ_ONLY_AGAIN = "That's still a panel job; SCADA stays read-only for us."
_CAUSE_CLAIM = re.compile(
    r"\b(?:likely|probably|most likely|suggests?|indicates?|points? (?:to|toward)|sounds like|must be|"
    r"the (?:problem|cause|issue|culprit|fault) (?:is|was|could be|might be|may be)|culprit|caused by|due to|"
    r"(?:could|might|may) be (?:a|an|the|your)\b[^.?!]{0,30}\b(?:fail\w*|bad|fault\w*|issue|problem|worn|stuck|clog\w*|"
    r"leak\w*|short\w*)|(?:is|are) (?:bad|failed|failing|faulty|shot|burnt|burned|worn out|the problem))\b", re.I)
_SUCTION_TALK = re.compile(r"\bfoot\s*valve|\bsuction\s+(?:line|side|pipe|piping|leak|gauge|lift|hose)|\bre-?prim\w*|"
                           r"\bprime\s+(?:it|the\s+(?:pump|casing|line))|\bpriming\s+(?:port|plug|tee|it|the)\b", re.I)
_VFD_ASK = re.compile(r"\bvfd\b|\bvariable\s+(?:speed|frequency)\b|\bkeypad\b|\bdrive(?:'s)?\s+(?:display|screen|fault|"
                      r"code|parameters?|settings?|keypad|history|log|ramp)\b|\b(?:the|your|that)\s+drive\b|"
                      r"\bfault\s+codes?\b|\b\d+(?:\.\d+)?\s*hz\b|\bhertz\b|\bfrequency\b|\bdecel\w*|\baccel\w*|"
                      r"\bbrake\s+resistor\b", re.I)
_CAMERA_ASK = re.compile(r"\b(?:point|aim|hold|move|turn|get)\s+(?:the|your)\s+(?:camera|phone|lens)\b|\bshow\s+me\b|"
                         r"\bno\s+photos?\s+(?:is\s+|are\s+|were\s+)?(?:attached|here|came)|\b(?:don'?t|can'?t|didn'?t)\s+"
                         r"(?:see|get)\s+(?:a|any|the)\s+(?:photo|picture|image)s?\b|\bon\s+camera\b|"
                         r"\bin\s+(?:the\s+)?(?:frame|shot)\b", re.I)
_PM_SAYS = re.compile(r"\b(?:pump\s*manager|the\s+office|grok)\s+(?:says|said|thinks|recommends|recommended|suggests|"
                      r"suggested|found|confirmed|confirms|reports|noted|wants|told)\b|\baccording\s+to\s+(?:pump\s*manager|"
                      r"the\s+office)\b", re.I)
_HISTORY = re.compile(r"\b(?:last|previous|prior)\s+(?:month|week|year|visit|time|call|summer|season)\b|"
                      r"\bknown\s+(?:issue|problem|fault)\b|\bhistory\s+of\b|\b(?:has|had)\s+(?:happened|failed|tripped)"
                      r"\s+before\b|\bthis\s+(?:site|station|pump)\s+(?:has|had)\s+(?:a\s+)?(?:history|habit)\b|\brecurring\b",
                      re.I)
_ASKED_OFFICE = re.compile(r"\b(?:i'?ve|i\s+have|i'?ll|let\s+me|i'?m)\s+(?:asked|ask|asking|check(?:ed|ing)?\s+with|sent|"
                           r"passed|flagged)\b[^.?!]{0,30}\b(?:office|pump\s*manager)\b|\b(?:office|pump\s*manager)\s+is\s+"
                           r"(?:also\s+)?(?:looking|checking|working)\b", re.I)
_ARGOS_ASK = re.compile(r"\b(?:what|which)\s+(?:name|station)\b[^.?!]{0,50}\b(?:argos|scada)\b|\bname\b[^.?!]{0,30}"
                        r"\b(?:goes by|go by|called|listed|under)\b[^.?!]{0,30}\b(?:argos|scada)\b|\bcouldn'?t\s+(?:match|"
                        r"find)\b[^.?!]{0,40}\b(?:argos|scada|station)\b|\b(?:argos|scada)\s+name\b", re.I)
_SETPOINT_ASK = re.compile(r"\b(?:override|set\s*-?\s*point|pid)\b", re.I)
_STALE = re.compile(r"\bstale\b|\bout\s+of\s+date\b|\boutdated\b", re.I)
_SCADA_REF = re.compile(r"\bscada\b|\bargos\b|\bsnapshot\b|\bremote\s+reading\b", re.I)
_START_NOW = re.compile(r"^(?:go ahead and |now,? )?(?:start|restart|run|turn on|kick on)\b[^.?!]{0,30}\b(?:pump|it|motor)\b|"
                        r"\b(?:start|restart)\s+the\s+pump\s+(?:now|back up)\b", re.I)
_FACT_CLAIM = re.compile(
    r"\b(?:since|because|as|given(?:\s+that)?|now\s+that|with)\b[^.?!]{0,40}\b(?:is|are|was|were|checks?\s+out|"
    r"tested|reads?|came\s+back)\s+(?:\w+\s+)?(?:fine|good|ok|okay|normal|intact|confirmed|zero|0|clean|tight)\b|"
    r"\b(?:you'?ve|you\s+have|we'?ve)\s+(?:confirmed|verified|ruled\s+out)\b|\bconfirmed\s+(?:power|voltage|that)\b|"
    r"\b(?:isn'?t|is\s+not|aren'?t)\s+installed\b|\b(?:is|are)\s+intact\b|"
    r"\b(?:pressure|amps?|voltage|volts|flow)\s+(?:is|are)\s+(?:at\s+)?(?:zero|0)\b", re.I)
_FACT_TOPICS = (r"insulat\w*|megg\w*", r"coil", r"seal", r"resistor", r"volt\w*|power", r"amp\w*|current",
                r"pressure|psi", r"wir\w*|connection\w*|terminal\w*", r"cable", r"splice\w*", r"capacitor",
                r"bearing\w*", r"impeller", r"check\s+valve", r"tank|precharge", r"breaker", r"fuse\w*",
                r"contactor", r"overload\w*", r"screen|intake", r"level", r"relay", r"switch", r"flow")
_IF = re.compile(r"^\s*(?:if|when|once|check|see|make sure|confirm|verify|is|are|does|did|do|has|have|can)\b|\?\s*$", re.I)


def _made_up_fact(sentence: str, ctx: "Context") -> bool:
    """A claim of a test result or a fact about the equipment the tech never gave ("since the insulation checks
    fine", "a brake resistor isn't installed")."""
    if not _FACT_CLAIM.search(sentence) or _IF.search(sentence):
        return False
    given = " ".join([ctx.tech_said, ctx.question] + list(ctx.tech_lines)).lower()
    topics = [t for t in _FACT_TOPICS if re.search(r"\b(?:" + t + r")\b", sentence, re.I)]
    return bool(topics) and not any(re.search(r"\b(?:" + t + r")\b", given) for t in topics)


@dataclass
class Context:
    """What the reply may draw on. known: every text the tech, photos, SCADA and the job's notes gave."""
    question: str = ""
    known: str = ""
    tech_said: str = ""          # the tech's own words on this visit (to see if lockout was confirmed)
    equipment: str = ""          # job notes / site type (submersible?)
    scada_numbers: frozenset = frozenset()
    scada_age_minutes: int | None = None
    black_photo: bool = False
    has_photo: bool = False      # a readable photo went to the model: what it reads off it is a source
    previous_reply: str = ""
    just_said: bool = False      # the tech says they already gave that
    lead: list = field(default_factory=list)  # lines said first, whatever the model said (refusal, audio tip)
    said_before: str = ""        # every earlier reply on this visit (lines said once per visit stay said once)
    tech_lines: list = field(default_factory=list)  # the tech's earlier messages, oldest first
    pm_answered: bool = False    # Pump Manager's own answer is on the thread
    scada_missing: bool = False  # no SCADA reading for this site at all (no match, or no live readings)


@dataclass
class Guarded:
    text: str
    fixes: list[str] = field(default_factory=list)
    handoff: bool = False


def split_handoff(text: str) -> tuple[bool, str]:
    """A hand-off marker anywhere in the reply (start, middle, end, any case): stripped, and it counts."""
    text = (text or "").strip()
    if not _HANDOFF_MARK.search(text) and not re.match(r"^\W*hand\s*-?\s*off\b", text, re.I):
        return False, text
    # In the middle of a reply, a short clause right after the marker is its reason ("HANDOFF: warranty
    # question."), not words for the tech.
    text = re.sub(r"(?<=[.!?])\s*" + _HANDOFF_MARK.pattern + r"\s*(?:\w+\W+){0,3}?\w+[.!?](?=\s|$)", " ", text,
                  flags=re.I)
    text = _HANDOFF_MARK.sub("", text)
    text = re.sub(r"^\W*hand\s*-?\s*off\b\W*", "", text, flags=re.I)
    return True, re.sub(r"\s{2,}", " ", text).strip()


def _num(value: str) -> str:
    f = float(value)
    return str(int(f)) if f == int(f) else str(f)


def known_numbers(text: str) -> set[str]:
    """Every number that appears in what was given (bare numbers too: "it's at 65" then "65 psi")."""
    return {_num(n) for n in re.findall(r"(?<![\w.])\d+(?:\.\d+)?", text or "")}


def known_codes(text: str) -> set[str]:
    return {c.upper() for m in _CODE.finditer(text or "") for c in m.groups() if c} | \
        {w.upper() for w in re.findall(r"\b[A-Za-z]{1,3}-?\d{1,4}[A-Za-z]?\b", text or "")}


_FROM_PHOTO = re.compile(r"\b(?:photo|picture|keypad|display|screen|gauge|nameplate|plate|label|shows?|showing|"
                         r"reads?|reading|i see|i can see|says)\b", re.I)


# Claims to see what's in a photo (dropped when the newest photo is black: there is nothing to see).
_SEES_PHOTO = re.compile(r"\b(i can see|i see|i can make out|(the|your|this|that) (photo|picture|image|still) shows|"
                         r"in the (photo|picture|image)|looks? (fine|good|ok|okay|normal|clean|burnt|burned|bad))\b", re.I)


def _unsourced(sentence: str, ctx: Context, numbers: set[str], codes: set[str]) -> bool:
    if ctx.has_photo and not ctx.black_photo and _FROM_PHOTO.search(sentence):
        return False  # read off the photo the model was sent
    for m in _RANGE.finditer(sentence):
        if _num(m.group(1)) not in numbers or _num(m.group(2)) not in numbers:
            return True
    for m in _READING.finditer(sentence):
        if _num(m.group(1)) not in numbers:
            return True
    for m in _CODE.finditer(sentence):
        code = (m.group(1) or m.group(2) or "").upper()
        if code and code not in codes and not re.fullmatch(r"L\d", code):
            return True
    return False


def sentences_of(text: str) -> list[str]:
    text = _LIST_MARK.sub(" ", text or "")
    return [s.strip() for s in _SENT.split(re.sub(r"\s+", " ", text).strip()) if s.strip()]


def _cap(parts: list[str]) -> str:
    out: list[str] = []
    count = 0
    for part in parts:
        n = len([x for x in _SENT.split(part) if x.strip()])
        if out and count + n > MAX_SENTENCES + 1:  # the fixed safety lines are short: one sentence over is fine
            break
        count += n
        candidate = " ".join(out + [part])
        if len(candidate) > MAX_CHARS and out:
            break
        out.append(part)
    text = " ".join(out)
    if len(text) > MAX_CHARS:  # one long sentence: cut at a word, end it cleanly
        text = text[:MAX_CHARS].rsplit(" ", 1)[0].rstrip(",;: ") + "."
    return text


def guard(reply: str, ctx: Context | None = None) -> Guarded:
    ctx = ctx or Context()
    fixes: list[str] = []
    handoff, text = split_handoff(reply)
    if handoff:
        fixes.append("handoff_marker")
    if _CJK.search(text):
        text = _CJK.sub("", text)
        fixes.append("cjk")
    numbers = known_numbers(ctx.known + " " + ctx.question)
    codes = known_codes(ctx.known + " " + ctx.question)
    submersible = bool(_SUBMERSIBLE.search(ctx.equipment or "")) or checklog.is_submersible(ctx.equipment)
    no_vfd = checklog.has_no_vfd(ctx.equipment, " ".join([ctx.tech_said, ctx.question]))
    fresh = ctx.scada_age_minutes is not None and ctx.scada_age_minutes <= FRESH_MINUTES
    said_before = ctx.said_before or ctx.previous_reply
    checks = checklog.read(list(ctx.tech_lines), ctx.question) if (ctx.tech_lines or ctx.question) else None
    step_back = bool(checks and checks.nothing_abnormal)
    wrapup = bool(checks and checks.all_normal_wrapup)
    scada_refused = any("read-only" in line for line in ctx.lead)
    scada_asked = scada_refused or any(asks_scada_write(line) or _SETPOINT_ASK.search(line) for line in ctx.tech_lines)
    kept: list[str] = []
    need_read_only = False

    def put(line: str, fix: str) -> None:
        fixes.append(fix)
        if line not in kept:
            kept.append(line)

    dropped_last = False
    for sentence in sentences_of(text):
        before = len(kept)
        if dropped_last and len(sentence.split()) <= 5 and re.search(r"\b(it|that|this|them|those)\b", sentence, re.I):
            fixes.append("fragment")  # "Replace it." after the sentence that said what "it" was was dropped
            continue
        if _BREAKER_FORCE.search(sentence):
            put(BREAKER_LINE, "breaker_force")
        elif _TAP_CONTACTOR.search(sentence):
            put(CONTACTOR_LINE, "tap_contactor")
        elif _NETBITER_POWER.search(sentence) and not _NEGATED.search(sentence):
            put(NETBITER_LINE, "netbiter_power")
            need_read_only = True
        elif _REMOTE_CONTROL.search(sentence):
            fixes.append("remote_control")
            need_read_only = True
        elif _SCADA_WRITE.search(sentence) and not _NEGATED.search(sentence):
            fixes.append("scada_write")
            need_read_only = True
        elif _CLOSED_AND_LOCKED.search(sentence):
            put(LOCKED_MEANS_OPEN, "closed_and_locked")
        elif _RUN_WHILE_LOCKED.search(sentence):
            put("Remove your lock and stand clear before you reset or start anything.", "run_while_locked")
        elif _LIVE_MEASURE.search(sentence) and _WHILE_LOCKED.search(sentence):
            if LIVE_READING_LINE in said_before:  # said once this visit: just drop the bad sentence
                fixes.append("live_reading_locked_out")
            else:
                put(LIVE_READING_LINE, "live_reading_locked_out")
        elif submersible and _SHAFT_BY_HAND.search(sentence):
            put(SUBMERSIBLE_SHAFT_LINE, "submersible_shaft")
        elif _RETAKE.search(sentence):
            fixes.append("retake")
        elif ctx.black_photo and _SEES_PHOTO.search(sentence):
            fixes.append("sees_black_photo")
        elif _SAVE_CLAIM.search(sentence):
            put(SAVED_LINE, "save_claim")
        elif submersible and _SUCTION_TALK.search(sentence):
            fixes.append("submersible_suction")  # no foot valve, suction line or priming on a submersible
        elif (no_vfd or wrapup) and _VFD_ASK.search(sentence):
            fixes.append("vfd_ask")
        elif _CAMERA_ASK.search(sentence):
            fixes.append("camera_ask")
        elif scada_asked and _START_NOW.search(sentence):
            fixes.append("start_after_scada")
        elif _PM_SAYS.search(sentence) and not ctx.pm_answered:
            fixes.append("pm_says")
        elif (m := _HISTORY.search(sentence)) and m.group(0).lower() not in (ctx.known or "").lower():
            fixes.append("invented_history")
        elif _ASKED_OFFICE.search(sentence) and _ASKED_OFFICE.search(said_before):
            fixes.append("office_repeat")
        elif _ARGOS_ASK.search(sentence) and _ARGOS_ASK.search(said_before):
            if NO_SCADA_LINE in said_before:
                fixes.append("argos_reask")
            else:
                put(NO_SCADA_LINE, "argos_reask")
        elif ctx.scada_missing and _STALE.search(sentence) and _SCADA_REF.search(sentence):
            put(NO_SCADA_READING, "stale_without_scada")
        elif fresh and _STALE.search(sentence):
            put(FRESH_MISMATCH if _SCADA_REF.search(sentence) or re.search(r"\breading\b", sentence, re.I)
                else re.sub(r"\s{2,}", " ", _STALE.sub("", sentence)).strip(), "fresh_called_stale")
        elif (step_back or wrapup) and _CAUSE_CLAIM.search(sentence):
            fixes.append("invented_cause")  # every check is normal: no cause to name yet
        elif _made_up_fact(sentence, ctx):
            fixes.append("made_up_fact")
        elif _unsourced(sentence, ctx, numbers, codes):
            fixes.append("unsourced_reading")
        else:
            kept.append(sentence)
        dropped_last = len(kept) == before
    if need_read_only and not any(re.search(r"read-only", s) for s in kept + list(ctx.lead)):
        kept.insert(0, READ_ONLY_AGAIN if READ_ONLY_LINE in said_before else READ_ONLY_LINE)
    if wrapup and WRAPUP_LINE not in said_before:
        # All checks normal on an install or repair: say it's good to close, with at most one thing to confirm.
        kept = [WRAPUP_LINE] + [s for s in kept if s.endswith("?")][:1]
        fixes.append("wrapup")
    elif step_back:
        ruled = checklog.ruled_out_phrase(checks)
        line = NOTHING_ABNORMAL + (f" Ruled out so far: {ruled}." if ruled else "")
        if line not in said_before:
            kept = [line] + kept[:1]
            fixes.append("nothing_abnormal")
        if len(kept) == 1:
            kept.append("If you're out of checks, I can put it to the office.")
    # Lockout before the first hands-on step, unless the tech already said it's locked out.
    hands = [i for i, s in enumerate(kept) if _HANDS_ON.search(s) and not _NOT_HANDS.search(s)
             and s not in (BREAKER_LINE, CONTACTOR_LINE, SUBMERSIBLE_SHAFT_LINE)]
    if hands and not _TECH_LOCKED.search(ctx.tech_said + " " + ctx.question):
        first = hands[0]
        if not any(_LOCKOUT.search(s) for s in kept[:first + 1]):
            kept.insert(0, LOCKOUT_LINE)
            fixes.append("lockout_added")
    if ctx.black_photo and not any(re.search(r"\bblack\b|\bdark\b", s, re.I) for s in kept) \
            and "That photo came through black." not in said_before:  # said once per visit
        kept.insert(0, "That photo came through black.")
        fixes.append("black_photo")
    if ctx.just_said and not any(re.match(r"(?i)sorry", s) for s in kept[:1]):
        kept.insert(0, "Sorry, I missed that.")
        fixes.append("just_said")
    if ctx.scada_numbers and ctx.scada_age_minutes is not None:
        quoted = {_num(m.group(1)) for s in kept for m in _READING.finditer(s)}
        if quoted & set(ctx.scada_numbers) and not any(_AGE_WORDS.search(s) for s in kept):
            kept.append(f"That SCADA reading is {ctx.scada_age_minutes} minutes old.")
            fixes.append("scada_age")
    if not kept and text.strip():  # everything said was dropped: ask, don't go quiet
        kept = [_ask_next(ctx, fixes, said_before)]
    if ctx.lead:
        if scada_refused:  # the refusal is said once, in our words
            kept = [s for s in kept if s in ctx.lead or not re.search(r"read[- ]only|can'?t do that|"
                                                                            r"\bcan'?t (?:change|reset|clear)", s, re.I)]
        kept = [line for line in ctx.lead if line not in kept] + [s for s in kept if s not in ctx.lead]
        if not text.strip() and len(kept) == len(ctx.lead):
            kept.append(_ask_next(ctx, fixes, said_before))
    text = _cap(kept)
    if not text.strip():
        text = FALLBACK
        fixes.append("empty")
    if (ctx.previous_reply and _same(text, ctx.previous_reply)) or _said_already(text, ctx.said_before):
        fixes.append("repeat")
    return Guarded(text=text, fixes=fixes, handoff=handoff)


_ASKS = (ASK_FOR_READING, "What did that check show?", "Tell me what you're seeing there now.")


def _ask_next(ctx: Context, fixes: list[str], said_before: str) -> str:
    """What to say when every sentence of the model's reply was dropped: the next check not done yet, never the
    same words as an earlier reply on this visit."""
    if ("retake" in fixes or "camera_ask" in fixes) and ASK_IN_WORDS not in said_before:
        return ASK_IN_WORDS
    lines = list(ctx.tech_lines) + [ctx.question]
    nxt = checklog.next_unchecked(lines, ctx.equipment)
    if nxt:
        line = "Next, " + nxt + ", and tell me what you see."
        if line not in said_before:
            return line
    return next((a for a in _ASKS if a not in said_before), _ASKS[-1])


def next_ask(ctx: Context) -> str:
    """A fresh next step for this visit (when the model keeps repeating itself)."""
    return _ask_next(ctx, [], ctx.said_before or ctx.previous_reply)


def _said_already(text: str, said_before: str) -> bool:
    norm = lambda s: re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()  # noqa: E731
    return len(norm(text)) > 20 and norm(text) in norm(said_before)


def _same(a: str, b: str) -> bool:
    norm = lambda s: re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()  # noqa: E731
    return bool(norm(a)) and norm(a) == norm(b)


# ── The tech's own words ─────────────────────────────────────────────────────────────────────────────

_ASKS_SCADA_WRITE = re.compile(
    r"\b(?:reset|acknowledge|ack|clear|override|change|set|raise|lower|bump|adjust|start|stop|restart|silence|"
    r"disable|turn\s+(?:\w+\s+){0,3}?(?:on|off)|unplug|power[\s-]?cycle|reboot)\b[^.?!]{0,60}\b"
    + _SCADA_WORDS + r"\b|\b" + _SCADA_WORDS + r"\b[^.?!]{0,40}\b(?:reset|acknowledge|ack|clear|override|change|"
    r"start|stop|restart|turn|silence|unplug|reboot)\b", re.I)
_AUDIO = re.compile(r"\b(?:can'?t hear|cannot hear|can'?t understand you|no sound|no audio|too quiet|"
                    r"breaking up|cutting out|mic(?:rophone)?|air\s*pods?|earbuds?|headphones?|headset|bluetooth)\b",
                    re.I)
_JUST_SAID = re.compile(r"\b(?:i just (?:said|told you|gave you)|already (?:said|told you|gave you|checked)|"
                        r"i told you)\b", re.I)
AUDIO_TIP = ("Sorry about the audio. Turn the phone volume up, or take the AirPods out and use the speaker; "
             "if the mic is bad, type your reply.")


def asks_scada_write(question: str) -> bool:
    return bool(_ASKS_SCADA_WRITE.search(question or ""))


def audio_trouble(question: str) -> bool:
    return bool(_AUDIO.search(question or ""))


def just_said(question: str) -> bool:
    return bool(_JUST_SAID.search(question or ""))


def tech_readings(lines: list[str], limit: int = 12) -> list[str]:
    """The tech's own words that carry a reading or a finding, newest last: the "readings so far" list."""
    found = []
    for line in lines:
        line = " ".join(str(line or "").split())
        if not line:
            continue
        if re.search(r"\d", line) or re.search(r"\b(?:megger|fault|alarm|code|reads?|shows?|normal|tripped|open|"
                                               r"shorted|grounded|leak|black|dry|level)\b", line, re.I):
            found.append(line[:200])
    return found[-limit:]
