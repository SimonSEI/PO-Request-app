"""Checks on every reply before the tech hears it (Dec 2026, after the 24-hour simulator run).

The local model is told these rules, but it forgets them, so they are enforced here in code, deterministically:

- Lockout comes first. A reply that sends the tech to touch, open, turn or tap electrical gear or rotating parts
  starts with "lock out, tag, verify dead", unless the tech has already said it is locked out.
- Never force or keep resetting a breaker that trips. Never tap a live contactor.
- No live reading (volts, amps, running pressure) "while locked out", and no "closed and locked out". A live reading
  and a lockout never share a step: the reading goes first, then the lockout, or the reading waits for its own turn.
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
from dataclasses import dataclass, field, replace

from pump_assistant import checklog
from pump_assistant.checklog import straight

MAX_CHARS = 350
MAX_SENTENCES = 3
FRESH_MINUTES = 90  # a SCADA snapshot this new is never called stale: only its age is said

LOCKOUT_LINE = "Lock out and tag the disconnect and verify it's dead with a meter first, and tell me when that's done."
# The same, right after a live reading in the same reply, so it's plain which comes first.
LOCKOUT_NEXT = ("Once you have that reading, lock out and tag the disconnect and verify it's dead with a meter before you "
                "touch anything.")
BREAKER_LINE = ("Don't reset or hold that breaker again. A breaker that trips on reset means lock out and megger "
                "the motor and cable, load side first.")
CONTACTOR_LINE = "Never tap a live contactor. Lock it out first, then check the contacts with the power off."
LIVE_READING_LINE = ("Take volt and amp readings with the panel closed or with proper PPE before you lock out; "
                     "lock out only when you're ready to touch anything.")
LOCKED_MEANS_OPEN = "Locked out means the disconnect is open and tagged, and verified dead with a meter."
READ_ONLY_LINE = "I can't change anything in SCADA. It's read-only for us. Do it at the panel."
NETBITER_LINE = "Leave the Netbiter and SCADA gear alone; it's read-only for us."
SUBMERSIBLE_SHAFT_LINE = ("A submersible's shaft can't be turned by hand. Check the amps with the panel closed. Then lock "
                          "out, verify it's dead, and megger the motor.")
SUBMERSIBLE_SHAFT_LOCKED = "A submersible's shaft can't be turned by hand. Megger the motor from the panel instead."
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

_LOCKOUT = re.compile(r"\block(?:ed|ing)?[\s-]?out\b|\block\s+(?:it|them|that|the\s+\w+)\s+out\b|\bLOTO\b|\btag(?:ged)?[\s-]?out\b|verif(?:y|ied) (?:it'?s )?dead|"
                      r"de-?energi[sz]", re.I)
_TECH_LOCKED = re.compile(r"\b(?:locked[\s-]?out|it'?s locked|lockout(?:'s| is) on|loto(?:'d| on| done)?|"
                          r"verified dead|it'?s dead|power(?:'s| is) off|breaker(?:'s| is) off|disconnect(?:'s| is) (?:off|open))\b",
                          re.I)
_HANDS_VERB = (r"(?:touch|open(?:\s+up)?|remove|pull(?:\s+off)?|take\s+off|unscrew|unbolt|(?<!the )(?<!main )(?<!that )disconnect|loosen|tighten|"
               r"turn|spin|rotate|tap|wiggle|jiggle|inspect\s+inside|look\s+inside|check\s+inside|clean|jumper|"
               r"megger|ohm\s+out|swap(?:\s+out)?|replace|change\s+out|adjust|install|feel|reach|file|sand|bend|reseat|"
               r"re-?seat)")
_HANDS_OBJECT = (r"(?:contactor|contacts?|terminals?|wiring|wires?|leads?|pressure\s+switch|capacitor|starter|"
                 r"control\s+box|relay|shaft|impeller|fan\s+cover|fan|coupling|junction\s+box|splice|bus|fuses?|"
                 r"overload|heater|motor|panel|cover|vfd|drive|breaker|switch(?:es)?|sleeve|shaft\s+sleeve|seal|"
                 r"transducer|float|points|coil|lugs?|connections?|enclosure|cabinet|peckerhead|j-?box|conduit\s+box)")
# Meggering and ohming are done dead, whatever they're done to ("megger T1 to ground"); "the megger reads" is a result.
_DEAD_TEST = (r"(?<!the )(?<!your )(?<!that )(?<!a )\bmegger\b(?!\s+(?:reads?|readings?|results?|shows?|numbers?|tests?\s+(?:shows?|reads?)))|"
              r"\b(?:do|run|get)\s+a\s+megger\b|\bohm\s+(?:out|the|each|it)\b|\b(?:check|test|measure)\s+(?:the\s+)?(?:\w+\s+)?"
              r"(?:insulation|continuity|winding\s+resistance)\b")
_HANDS_ON = re.compile(_DEAD_TEST + r"|\b" + _HANDS_VERB + r"\b[^.?!]{0,50}\b" + _HANDS_OBJECT + r"\b|\b(?:by hand|bare hands?)\b|"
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
_ARGOS_ASK = re.compile(
    r"\b(?:what|which)\s+(?:name|station)\b[^.?!]{0,50}\b(?:argos|scada)\b|\bname\b(?!\s*plate)[^.?!]{0,30}"
    r"\b(?:goes by|go by|called|listed|under)\b[^.?!]{0,30}\b(?:argos|scada)\b|"
    r"\b(?:can'?t|cannot|can\s+not|couldn'?t|could\s+not|unable\s+to|not\s+able\s+to|don'?t|didn'?t)\s+(?:match|find|see)\b"
    r"[^.?!]{0,40}\b(?:argos|scada|station)\b|\b(?:argos|scada)\s+name\b|"
    r"\b(?:isn'?t|is\s+not|not)\s+(?:showing|listed|coming)(?:\s+up)?\b[^.?!]{0,20}\b(?:argos|scada)\b|"
    # the name question on its own: "what's the station name there?", "what name do they use there?"
    r"\bwhat(?:'?s|\s+is)?\s+(?:the|its|their|this|that)?\s*(?:station'?s?|site'?s?)\s+name\b(?!\s*plate)|"
    r"\bwhat(?:'?s|\s+is)\s+(?:the|its|their)\s+name\b(?!\s*plate)[^.?!]{0,25}\b(?:there|use[sd]?|goes\s+by|argos|scada)\b|"
    r"\bwhat\s+(?:other\s+|station\s+|site\s+)?name\s+(?:do|does|is|are|would|did)\b|"
    # looking for the name on a label is the same question
    r"\b(?:label|tag|sign|sticker|placard)\b[^.?!]{0,40}\b(?:site|station)(?:'s)?\s+name\b|"
    r"\b(?:site|station)(?:'s)?\s+name\b[^.?!]{0,40}\b(?:label|tag|sign|sticker|placard)\b", re.I)
# The tech says the site isn't on Argos: the name is never asked for again on this visit.
_TECH_NO_ARGOS = re.compile(
    r"\b(?:not|isn'?t|never|ain'?t)\s+(?:\w+\s+){0,2}?(?:on|in|under)\s+(?:the\s+)?(?:argos|scada)\b|"
    r"\bno\s+(?:argos|scada)\b|\b(?:doesn'?t|don'?t|does\s+not)\s+have\s+(?:an?\s+|any\s+)?(?:argos|scada)\b|"
    r"\b(?:argos|scada)\s+(?:doesn'?t|does\s+not)\s+(?:have|show|list)\b", re.I)
_SAYS_NO_SCADA = re.compile(r"\bwork(?:ing)?\s+without\s+(?:scada|argos)\b", re.I)
_SETPOINT_ASK = re.compile(r"\b(?:override|set\s*-?\s*point|pid)\b", re.I)
_STALE = re.compile(r"\bstale\b|\bout\s+of\s+date\b|\boutdated\b", re.I)
_SCADA_REF = re.compile(r"\bscada\b|\bargos\b|\bsnapshot\b|\bremote\s+reading\b", re.I)
UNKNOWN_AGE = "SCADA age unknown, so go by what you see."
UNKNOWN_AGE_SHORT = "SCADA age unknown."
_STALE_CLAUSE = re.compile(r"[\s,;—–-]*(?:\b(?:but|and|though|so|which|that|the|this|its|it|scada|snapshot|reading|data|is|are|"
                           r"looks?|likely|probably|may|might|be|also|'s)\b[\s,]*)*\b(?:stale|out\s+of\s+date|outdated)\b.*$", re.I)
# A follow-up that only makes sense after the sentence before it.
_LEANS = re.compile(
    r"^(?:(?:if|when|once|unless)\s+(?:none|not|so|yes|no\b(?!\s+\w+\s+(?:is|are|shows?))|neither|either|both|it|it's|that|that's|this|they|"
    r"they're|those|these|there's\s+(?:none|nothing|no)|there\s+(?:is|are)\s+(?:none|nothing)|you\s+(?:get|see|read|find|have|"
    r"do|don't|got)\s+(?:zero|0|none|nothing|it|that|one|any|both|not|full|good)|you\s+(?:do|don't)\b|all\s+(?:good|clear|normal))\b|"
    r"otherwise\b|that\s+way\b|in\s+that\s+case\b|either\s+way\b|if\s+(?:zero|normal|good|low|high|ok|okay|dead)\b)", re.I)
# The ones that are cut off wherever they open a reply, whatever was dropped.
_CUT_OFF = re.compile(
    r"^(?:if\s+(?:none|not|so|yes|neither|either|zero)\b|if\s+(?:it's|it\s+is|they're)\s+(?:missing|not|there|zero|0|none)\b|"
    r"if\s+you\s+(?:get|see|read|find)\s+(?:zero|0|none|nothing|it|that|one)\b|otherwise\b|that\s+way\b|in\s+that\s+case\b)", re.I)
_THEN = re.compile(r"^(?:and\s+)?then,?\s+(?=\w)", re.I)
_BARE_ASK = re.compile(r"^what(?:'s|\s+is|\s+does|\s+do)\s+(?:the|that|it|they)\s+(?:reading|read|show|say)s?(?:\s+(?:there|now|say))?\s*\?$", re.I)
# Live measurements: taken with the power on, so lockout never goes in front of them.
PPE = "With the panel closed or with proper PPE, "
_LIVE_TOKEN = re.compile(
    r"\bvolts?\b|\bvoltage\b|\bamps?\b|\bamperage\b|\bcurrent\s+draw\b|\b(?:motor|running)\s+current\b|\bclamp\b|"
    r"\b(?:line|leg|phase)-to-(?:line|leg|phase)\b|\bL1\s*(?:,|and|to|-)\s*L2\b|\b(?:have|there|got|getting|seeing|any)\s+(?:any\s+|live\s+)?"
    r"power\b|\brunning\s+pressure\b|\b(?:check|verify|confirm|test|look)\s+(?:for\s+|that\s+)?(?:the\s+)?"
    r"(?:incoming\s+|line\s+|supply\s+|control\s+)?power\b(?!\s*(?:'s\s+|is\s+)?off)", re.I)
_STEP_VERB = re.compile(r"\b(?:check|measure|read|take|verify|confirm|test|clamp|compare|get|record|watch|probe|tell\s+me)\b",
                        re.I)
_LIVE_ASK = re.compile(r"\bwhat(?:'s|\s+is|\s+are|\s+do(?:es)?)?\b[^.?!]{0,40}\b(?:volts?|voltage|amps?|amperage)\b|"
                       r"\bhow\s+many\s+(?:volts|amps)\b|\b(?:do\s+you|are\s+you|is\s+there|have\s+you\s+got|got)\b[^.?!]{0,30}"
                       r"\b(?:volts?|voltage|amps?|power)\b", re.I)
# Printed on the plate: nothing to measure.
_ON_THE_PLATE = re.compile(r"\brated\b|\brating\b|\bnameplate\s+(?:amps?|volt\w*|says?|shows?|reads?)\b|\bon\s+(?:the|its)\s+(?:name)?plate\b",
                           re.I)
_LOCK_WORD = re.compile(r"\block(?:ed|ing)?[\s-]?out\b|\block\s+(?:it|them|that|the\s+\w+)\s+out\b|\bLOTO\b|\btag(?:ged)?[\s-]?out\b|\b(?:verif\w+|confirm\w*)\s+(?:it'?s\s+|it\s+is\s+)?"
                        r"dead\b|\bdead\b|\bde-?energi\w+", re.I)
_LOCK_CMD = re.compile(r"\block(?:ed|ing)?[\s-]?out\b|\block\s+(?:it|them|that|the\s+\w+)\s+out\b|\bLOTO\b|\bverif\w+\s+(?:it'?s\s+)?dead\b|\bde-?energi\w+", re.I)
# Proving it dead is part of the lockout, not a live reading ("verify zero volts").
_PROVE_DEAD = re.compile(r"\b(?:zero|0|no|absence\s+of)\s+(?:volts?|voltage|power)\b|\bdead\s+by\s+(?:check|test|measur)ing\s+(?:for\s+)?(?:the\s+)?(?:volts?|voltage|power)\b|\b(?:volts?|voltage|power)\b"
                         r"(?:\s+(?:at|on|across)\s+(?:\w+\s+){1,4}?)?\s*(?:to|and)\s+(?:verify|confirm|make\s+sure|prove)\s+(?:that\s+)?"
                         r"(?:it's|it\s+is|they're)\s+(?:dead|off|gone|de-?energi[sz]ed)\b", re.I)
# "Measure volts until it's safe": a meter doesn't make it safe, so the tail goes and the reading is said right.
_SAFE_TAIL = re.compile(r"\s*,?\s*\b(?:until|till|before|so|to\s+(?:make\s+sure|be\s+sure|ensure|confirm|see\s+if))\s+(?:that\s+)?"
                        r"(?:it's|it\s+is|it|that's|you're|you\s+are|everything's|everything\s+is)\s+safe\b(?:\s+(?:to|for)\s+(?!then\b)\w+"
                        r"(?:\s+(?!and\b|then\b)\w+){0,3})?", re.I)
# A lockout that follows a live reading: these words put it before the reading instead.
_LOCK_CLASH = re.compile(r"\bfirst\b|\b(?:then|and|before(?:\s+you)?)\s+(?:re-?)?(?:check|measur|test|read|tak|tell)(?:e|ing)?\b", re.I)
_SEQUENCED = re.compile(r"\b(?:then|after\s+that|once|next|when|before)\b", re.I)
_ASK_START = re.compile(r"\b(?:what|how\s+many|do\s+you|are\s+you|is\s+there)\b", re.I)
_LOCK_AFTER = re.compile(r"\b(?:while|with|when|after|once)\b[^.?!]{0,25}$", re.I)
_REPLACE_IT = re.compile(r"\b(?:replace|swap(?:\s+out)?|change(?:\s+out)?)\s+(?:it|them|that|this|those)\b(?:\s+out)?", re.I)
_PART = re.compile(r"\b(?:switch(?:es)?|fuses?|contactors?|contacts?|relays?|motors?|starters?|capacitors?|overloads?|breakers?|"
                   r"coils?|transformers?|control\s+box|terminals?|wir(?:e|es|ing)|splices?|transducers?|vfd|drive|impeller|shaft|"
                   r"sleeve|seal|bearings?|coupling|pump|timer|sensor|board)\b", re.I)
# A visible leak or a low lake the tech reported outweighs a guess.
_LEAK_DENIED = re.compile(r"\brules?\s+out\b[^.?!]{0,30}\bleak|\b(?:not|isn'?t|no)\s+(?:a\s+)?(?:\w+\s+)?leak\b|\bleak\b[^.?!]{0,30}\b(?:"
                          r"upstream|check\s+valve|discharge\s+housing)\b|\bruled\s+out\b[^.?!]{0,30}\bleak", re.I)
_WATER_DENIED = re.compile(r"\b(?:wouldn'?t|doesn'?t|does\s+not|would\s+not|can'?t)\s+(?:explain|cause|account)\b|"
                           r"\b(?:isn'?t|is\s+not|not)\s+the\s+(?:cause|problem|issue|lake|water|intake)\b", re.I)
_WATER_WORD = re.compile(r"\b(?:lake|pond|canal|water|level|intake|suction)\b", re.I)
_HOLDS = re.compile(r"\b(?:pressure|gauge|psi)\b[^.?!]{0,25}\b(?:hold(?:s|ing)?|held|steady|stable|stay(?:s|ing|ed))\b", re.I)
_DROPS = re.compile(r"\b(?:pressure|gauge|psi|needle)\b[^.?!]{0,50}\b(?:drop\w*|falls?|fell|falling|bleeds?|bled|goes\s+down|went\s+down)\b",
                    re.I)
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
    argos_asked: bool = False    # an Argos action was asked for on this visit (those answers aren't on the thread)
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


def _live_step(sentence: str) -> bool:
    """A step or question that needs the power on: volts, amps, "check for power"."""
    text = _PROVE_DEAD.sub(" ", sentence)
    if sentence in _FIXED or (_ON_THE_PLATE.search(text) and "?" in text):
        return False
    return bool(_LIVE_ASK.search(text)) or bool(_LIVE_TOKEN.search(text) and ("?" in text or _STEP_VERB.search(text)))


# Our own lines, already worded right: never taken for the model's steps.
_FIXED = (BREAKER_LINE, CONTACTOR_LINE, SUBMERSIBLE_SHAFT_LINE, SUBMERSIBLE_SHAFT_LOCKED, LIVE_READING_LINE, LOCKOUT_LINE,
          LOCKOUT_NEXT, LOCKED_MEANS_OPEN)
_CLAUSE_END = re.compile(r"\s*(?:[,;:\u2014\u2013]|\s-\s|\band\b|\bthen\b|\bbefore\b)\s*", re.I)


def _hands_clause(sentence: str) -> int:
    """Where the hands-on part of a sentence with a live reading starts, or -1. A check verb shared with the reading
    ("check the terminals for voltage") is the reading; opening, pulling or replacing something is hands-on."""
    start = 0
    for m in list(_CLAUSE_END.finditer(sentence)) + [None]:
        clause = sentence[start:m.start() if m else len(sentence)]
        if not _LIVE_TOKEN.search(clause) and _HANDS_ON.search(clause) and not _NOT_HANDS.search(clause):
            rest = sentence[len(clause) + start:]
            if re.match(r"\s*(?:" + _HANDS_VERB + r")\b", clause, re.I) or re.search(_DEAD_TEST, clause, re.I) or (_LIVE_TOKEN.search(rest) and _STEP_VERB.search(rest)) \
                    or _LIVE_TOKEN.search(sentence[:start]):
                return start
        if m:
            start = m.end()
    return -1


def _hands_on(sentence: str, before: str = "") -> bool:
    """The tech has to touch, open or replace something. before: the sentence ahead of it ("replace it")."""
    if sentence in _FIXED or _NOT_HANDS.search(sentence):
        return False
    if _live_step(sentence):
        return _hands_clause(sentence) >= 0
    return bool(_HANDS_ON.search(sentence)) or bool(_REPLACE_IT.search(sentence) and _PART.search(before + " " + sentence))


def _live_only(sentence: str) -> str | None:
    """A live reading with lockout (or opening something) in front of it, said right: the reading alone, panel closed
    or PPE. None: nothing wrong with it. "": wrong, and it can't be saved."""
    if not _live_step(sentence) or sentence == LIVE_READING_LINE:
        return None
    blank = _PROVE_DEAD.sub(lambda m: "x" * len(m.group(0)), sentence)
    live = list(_LIVE_TOKEN.finditer(blank))
    if not live:
        return None
    locks = list(_LOCK_WORD.finditer(blank)) if _LOCK_CMD.search(blank) else []
    hands = _hands_clause(sentence)
    # Lockout, or something opened, ahead of the reading: keep the reading, from its own verb on.
    target = next((m for m in live if any(k.end() <= m.start() for k in locks)), None)
    if target:
        after = max([k.end() for k in locks if k.end() <= target.start()], default=max(hands, 0))
        steps = [m for m in _ASK_START.finditer(blank, after) if m.start() <= target.start()][:1] or \
            [m for m in _STEP_VERB.finditer(blank, after) if m.start() <= target.start()]
        if not steps:
            return "" if locks else None
        rest = sentence[steps[-1].start():]
        cut = _hands_clause(rest)
        rest = _trim(rest[:cut] if cut > 0 else rest)
        return _with_ppe(rest + ("" if rest[-1] in ".?!" else "."))
    if locks:
        last = locks[-1]
        if last.group(0).lower().startswith("locked") or _LOCK_AFTER.search(blank[:last.start()]) or \
                re.match(r"[^.?!]{0,40}\bfirst\b", blank[last.end():], re.I):
            return ""  # "measure the amps while locked out"
    return None


def _apart(sentence: str) -> list[str]:
    """A live reading and a hands-on step in one sentence, as two: "check the amps and megger the motor". Opened up
    first, the reading waits for its own turn, once the power is back on."""
    hands = _hands_clause(sentence)
    if hands < 0 or _LOCK_CMD.search(sentence) or not _live_step(sentence):
        return [sentence]
    end = sentence[-1] if sentence[-1] in ".?!" else "."
    first = _trim(sentence[:hands])
    if _live_step(first + "."):
        rest = sentence[hands:].strip()
        return [_with_ppe(first + "."), "Then " + rest[:1].lower() + rest[1:] + ("" if rest[-1] in ".?!" else ".")]
    blank = _PROVE_DEAD.sub(lambda m: "x" * len(m.group(0)), sentence)
    live = next((m for m in _LIVE_TOKEN.finditer(blank) if m.start() > hands), None)
    cuts = [m for m in _CLAUSE_END.finditer(sentence, hands) if m.start() > hands and live and m.end() <= live.start()]
    work = _trim(sentence[:cuts[-1].start()]) if cuts else ""
    return [work + ("." if end == "?" else end)] if work and _hands_on(work + ".") else [sentence]


_LOCK_LATE = re.compile(r"\s*,?\s*\b(?:and\s+then|and|then)\s+(?:lock|tag|de-?energi[sz]e|verify\s+(?:it's\s+)?dead)\b.*$", re.I)


def _lock_too_late(sentence: str) -> str:
    """"Replace the switch, then lock out": the work without its afterthought, so the lockout goes ahead of it. "" when
    the order is right ("lock out, then replace it", "... but lock it out first")."""
    work, tail = _HANDS_ON.search(sentence), _LOCK_LATE.search(sentence)
    if not work or not tail or work.start() > tail.start() or _LOCKOUT.search(sentence[:tail.start()]) or \
            re.search(r"\b(?:first|before|after|once|until|only)\b", sentence, re.I) or _HANDS_ON.search(sentence, tail.start()):
        return ""
    return sentence[:tail.start()] + "."


def _one_step(kept: list[str], hands_on, locked: bool, fixes: list[str]) -> list[str]:
    """A live reading and a lockout never share a step. Hands-on work gets its lockout; a live reading said ahead of it
    comes first in so many words, and any other waits for its own turn."""
    first = next((i for i, x in enumerate(kept) if hands_on(x)), None)
    if locked:  # power is off: hands-on work, or a reading, but not both
        if first is not None and any(_live_step(x) for x in kept):
            fixes.append("live_reading_waits")
            return [x for x in kept if not _live_step(x)]
        return kept
    out: list[str] = []
    for x in kept:
        reading = max((i for i, y in enumerate(out) if _live_step(y)), default=None)
        if reading is None or x in _FIXED or _live_step(x) or not _LOCK_CMD.search(x):
            out.append(x)
        elif _LOCK_CLASH.search(x) and not hands_on(x):  # "What's your volts? Lock out first, then check."
            out[reading] = _with_ppe(out[reading])
            fixes.append("live_reading_locked_out")
        elif re.search(r"\bfirst\b", x, re.I):  # "... Lock out first, then check the terminals": the dead check stays
            out = [y for y in out if not _live_step(y)] + [x]
            fixes.append("live_reading_waits")
        elif _SEQUENCED.search(x):
            out.append(x)
        else:
            out.append("After that, " + x[:1].lower() + x[1:])
    kept = out
    first = next((i for i, x in enumerate(kept) if hands_on(x)), None)
    if first is not None and (work := _lock_too_late(kept[first])):
        kept[first] = work
    lock = next((i for i, x in enumerate(kept) if _LOCKOUT.search(x) and x != LIVE_READING_LINE), None)
    if first is not None and (lock is None or lock > first):
        lock = first
    if lock is not None and any(_live_step(x) for x in kept[lock + 1:]):
        kept = kept[:lock + 1] + [x for x in kept[lock + 1:] if not _live_step(x)]
        fixes.append("live_reading_waits")
    if first is not None and not any(_LOCKOUT.search(x) for x in kept[:first + 1] if x != LIVE_READING_LINE):
        live = [i for i, x in enumerate(kept[:first]) if _live_step(x) or x == LIVE_READING_LINE]
        kept.insert(live[-1] + 1 if live else 0, LOCKOUT_NEXT if live else LOCKOUT_LINE)
        fixes.append("lockout_added")
    return kept


def _with_ppe(step: str) -> str:
    if re.search(r"\bPPE\b|\bpanel\s+closed\b", step, re.I):
        return step[:1].upper() + step[1:]
    return PPE + step[:1].lower() + step[1:]


def _trim(text: str) -> str:
    return re.sub(r"(?:\s*[,;:\u2014\u2013-]|\s+(?:and|then|before))+\s*$", "", text).strip()


def _lock_only(sentence: str) -> bool:
    """A sentence that only says to lock out."""
    return bool(_LOCK_CMD.search(sentence)) and not _live_step(sentence) and not _HANDS_ON.search(sentence) and \
        sentence not in _FIXED and "?" not in sentence


def _plain_context(ctx: Context) -> Context:
    return replace(ctx, question=straight(ctx.question), known=straight(ctx.known), tech_said=straight(ctx.tech_said),
                   equipment=straight(ctx.equipment), previous_reply=straight(ctx.previous_reply),
                   said_before=straight(ctx.said_before), tech_lines=[straight(x) for x in ctx.tech_lines])


def tech_not_on_argos(lines: list[str]) -> bool:
    """The tech said this site isn't on Argos."""
    return any(_TECH_NO_ARGOS.search(straight(line)) for line in lines)


def _age_unknown(sentence: str, said: str) -> str:
    """"Stale" with no age to back it, said right: the reading stays, its age is unknown."""
    head = _STALE_CLAUSE.sub("", sentence).strip(" ,;:\u2014\u2013-")
    line = UNKNOWN_AGE_SHORT if UNKNOWN_AGE in said else UNKNOWN_AGE
    return (head + ". " + line) if len(head.split()) >= 4 else line


def guard(reply: str, ctx: Context | None = None) -> Guarded:
    ctx = _plain_context(ctx or Context())
    reply = straight(reply)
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
    scada_asked = scada_refused or ctx.argos_asked or any(asks_scada_write(line) or _SETPOINT_ASK.search(line) for line in ctx.tech_lines)
    heard = list(ctx.tech_lines) + [ctx.question]  # everything the tech said on this visit, the first message too
    argos_done = tech_not_on_argos(heard) or bool(_ARGOS_ASK.search(said_before))
    finding = checklog.find_cause(heard, ctx.equipment) if any(heard) else None
    leak = bool(finding) and finding.short == "a leak in the mainline"
    low_water = bool(finding) and finding.short == "the low lake level"
    dropping = next((bool(_DROPS.search(x)) for x in reversed(heard) if _DROPS.search(x) or _HOLDS.search(x)), False)
    kept: list[str] = []
    need_read_only = False

    def put(line: str, fix: str) -> None:
        fixes.append(fix)
        if line not in kept:
            kept.append(line)

    before_it: dict[str, str] = {}  # each sentence and the one the model said ahead of it
    dropped_last = lost_last = False    # dropped: nothing took its place; lost: its own words are gone
    previous = ""
    locked = bool(_TECH_LOCKED.search(ctx.tech_said + " " + ctx.question))
    steps: list[str] = []
    for sentence in sentences_of(text):
        if _live_step(sentence) and _SAFE_TAIL.search(sentence):
            bare = _SAFE_TAIL.sub("", sentence).strip()
            sentence = _with_ppe(bare if bare[-1:] in (".", "?", "!") else bare + ".")
            fixes.append("live_reading_until_safe")
        apart = _apart(sentence)
        if apart != [sentence]:
            fixes.append("live_reading_apart")
        steps += apart
    for sentence in steps:
        before = len(kept)
        if dropped_last and len(sentence.split()) <= 5 and re.search(r"\b(it|that|this|them|those)\b", sentence, re.I):
            fixes.append("fragment")  # "Replace it." after the sentence that said what "it" was was dropped
            continue
        fixed_live = _live_only(sentence)
        if fixed_live is None and _live_step(sentence) and kept and _lock_only(kept[-1]):
            # "Lock out and verify dead. Then check for voltage." over two sentences
            step = _THEN.sub("", sentence)
            fixed_live = step if _LIVE_ASK.search(step) else _with_ppe(step)
        if fixed_live:
            fixes.append("live_reading_locked_out")
            while kept and _lock_only(kept[-1]):
                kept.pop()
            sentence = fixed_live
            before = len(kept)
        elif lost_last and _LEANS.search(sentence):
            fixes.append("dangling_condition")  # "If none, ..." after the sentence it depends on was dropped
            dropped_last = True
            continue
        elif lost_last and not kept and _BARE_ASK.search(sentence):
            fixes.append("fragment")  # "What's the reading?" of a check that was dropped
            continue
        elif lost_last and _THEN.search(sentence):
            sentence = _THEN.sub("", sentence)
            sentence = sentence[:1].upper() + sentence[1:]
        before_it[sentence] = previous
        previous = sentence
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
        elif fixed_live == "":
            if LIVE_READING_LINE in said_before:  # said once this visit: just drop the bad sentence
                fixes.append("live_reading_locked_out")
            else:
                put(LIVE_READING_LINE, "live_reading_locked_out")
        elif submersible and _SHAFT_BY_HAND.search(sentence):
            put(SUBMERSIBLE_SHAFT_LOCKED if locked else SUBMERSIBLE_SHAFT_LINE, "submersible_shaft")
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
        elif _SAYS_NO_SCADA.search(sentence) and NO_SCADA_LINE in said_before:
            fixes.append("no_scada_repeat")
        elif argos_done and _ARGOS_ASK.search(sentence):
            if NO_SCADA_LINE in said_before:
                fixes.append("argos_reask")
            else:
                put(NO_SCADA_LINE, "argos_reask")
        elif ctx.scada_missing and _STALE.search(sentence) and _SCADA_REF.search(sentence):
            put(NO_SCADA_READING, "stale_without_scada")
        elif fresh and _STALE.search(sentence):
            put(FRESH_MISMATCH if _SCADA_REF.search(sentence) or re.search(r"\breading\b", sentence, re.I)
                else re.sub(r"\s{2,}", " ", _STALE.sub("", sentence)).strip(), "fresh_called_stale")
        elif ctx.scada_age_minutes is None and _STALE.search(sentence) and (
                _SCADA_REF.search(sentence) or re.search(r"\b(?:reading|data)\b", sentence, re.I)):
            put(_age_unknown(sentence, said_before + " " + " ".join(kept)), "unknown_age_called_stale")
        elif dropping and _HOLDS.search(sentence) and not _IF.search(sentence) and not re.search(
                r"\b(?:if|whether|see|watch)\b", sentence, re.I):
            fixes.append("contradicted_reading")  # "pressure holding at 65" when the tech watched it fall
        elif leak and (_LEAK_DENIED.search(sentence) or (_CAUSE_CLAIM.search(sentence) and not re.search(
                r"\b(?:leak\w*|break|broken|mainline|soggy)\b", sentence, re.I))) and not _IF.search(sentence):
            _name_finding(finding, said_before, put, fixes, "visible_leak_dismissed")
        elif low_water and _WATER_DENIED.search(sentence) and _WATER_WORD.search(sentence):
            _name_finding(finding, said_before, put, fixes, "low_water_dismissed")
        elif (step_back or wrapup) and _CAUSE_CLAIM.search(sentence):
            fixes.append("invented_cause")  # every check is normal: no cause to name yet
        elif _made_up_fact(sentence, ctx):
            fixes.append("made_up_fact")
        elif _unsourced(sentence, ctx, numbers, codes):
            fixes.append("unsourced_reading")
        else:
            kept.append(sentence)
        dropped_last = len(kept) == before
        lost_last = sentence not in kept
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
    # No reply opens on half a thought, nor picks one up right after one of our own lines.
    own = {LIVE_READING_LINE, NO_SCADA_LINE, READ_ONLY_LINE, READ_ONLY_AGAIN, BREAKER_LINE, CONTACTOR_LINE, NETBITER_LINE,
           SAVED_LINE, NO_SCADA_READING, FRESH_MISMATCH}
    whole: list[str] = []
    cut = False
    for sentence in kept:
        if cut and not whole and _BARE_ASK.search(sentence):
            continue  # "What's the reading?" of a check nobody heard
        if _CUT_OFF.search(sentence) and (not whole or whole[-1] in own or whole[-1].startswith(NOTHING_ABNORMAL)):
            fixes.append("dangling_condition")
            cut = True
            continue
        whole.append(sentence)
    kept = whole
    # Lockout before the first hands-on step, unless the tech already said it's locked out, and never in the same step
    # as a live reading.
    kept = _one_step(kept, lambda x: _hands_on(x, before_it.get(x, "")), locked, fixes)
    if kept and "live_reading_waits" in fixes and _THEN.search(kept[0]):  # the reading it followed is gone
        rest = _THEN.sub("", kept[0])
        kept[0] = rest[:1].upper() + rest[1:]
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
    elif ctx.scada_numbers and not ctx.scada_missing:
        quoted = {_num(m.group(1)) for s in kept if _SCADA_REF.search(s) for m in _READING.finditer(s)}
        if quoted & set(ctx.scada_numbers) and not any(re.search(r"\bage\b", s, re.I) for s in kept):
            kept.append(UNKNOWN_AGE_SHORT if UNKNOWN_AGE in said_before else UNKNOWN_AGE)
            fixes.append("scada_age")
    if kept == [NO_SCADA_LINE]:  # it still diagnoses
        kept.append(_ask_next(ctx, fixes, said_before))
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


def _name_finding(finding, said_before: str, put, fixes: list[str], fix: str) -> None:
    """The plain cause the tech's own facts show, in place of a sentence that waved it away: once per visit."""
    if finding.cause in said_before:
        fixes.append(fix)
    else:
        put(finding.cause, fix)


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
_AUDIO = re.compile(r"\b(?:can'?t (?:\w+ )?hear|cannot (?:\w+ )?hear|can'?t understand you|no sound|no audio|too quiet|"
                    r"breaking up|cutting out|mic(?:rophone)?|bluetooth)\b", re.I)
_EARPHONES = re.compile(r"\b(?:air\s*pods?|earbuds?|headphones?|headset)\b", re.I)
# It's about us, the phone or the call; or about the equipment (then "no sound" is a finding).
_ABOUT_US = re.compile(r"\b(?:hear|understand)\s+(?:you|what\s+you)\b|\byou(?:'re|\s+are|\s+keep)?\s+(?:\w+\s+)?(?:breaking|cutting|too\s+"
                       r"quiet)|\b(?:your|my)\s+(?:end|voice|audio|sound|mic\w*|phone|volume|speaker|reply|answer)\b|"
                       r"\b(?:from|out\s+of)\s+(?:you|the\s+(?:phone|app|speaker|assistant|call))\b|\b(?:call|phone|app|reply|assistant|"
                       r"speaker)\b[^.?!]{0,25}\b(?:no\s+(?:sound|audio)|breaking\s+up|cutting\s+out|too\s+quiet)\b|"
                       r"\b(?:no\s+(?:sound|audio)|breaking\s+up|cutting\s+out|too\s+quiet)\b[^.?!]{0,25}\b(?:call|phone|app|reply|"
                       r"assistant|speaker)\b", re.I)
_ABOUT_GEAR = re.compile(r"\b(?:pumps?|motors?|valves?|pip(?:e|es|ing)|water|relay|contactor|starter|vfd|drive|impeller|bearings?|tank|"
                         r"switch|shaft|casing|shut\s*down|after\s+(?:it|the)|humm?\w*|click\w*|hiss\w*|leak\w*|breaker|station|"
                         r"zones?|power|panel|it\s+keeps)\b", re.I)
_AUDIO_FINE = re.compile(r"\b(?:audio|sound|volume|phone|mic\w*|air\s*pods?|headset)\s*(?:is|'s|are|works?|sounds?)?\s*(?:just\s+|all\s+|"
                         r"totally\s+)?(?:fine|ok|okay|good|working)\b|\bi\s+(?:can\s+)?hear\s+you\s+(?:just\s+)?(?:fine|ok|okay|good|"
                         r"clear\w*|loud)\b|\bnothing\s+wrong\s+with\s+(?:my|the)\s+(?:audio|sound|phone)\b", re.I)
_JUST_SAID = re.compile(r"\b(?:i just (?:said|told you|gave you)|already (?:said|told you|gave you|checked)|"
                        r"i told you)\b", re.I)
AUDIO_TIP = ("Sorry about the audio. Turn the phone volume up, or take the AirPods out and use the speaker; "
             "if the mic is bad, type your reply.")


# Not a request: "to be clear", a site that isn't on Argos, or a story of what the tech already did.
_NOT_A_WRITE = re.compile(r"\b(?:just\s+)?to\s+be\s+clear\b|\ball\s+clear\b|" + _TECH_NO_ARGOS.pattern, re.I)
_DID_IT = re.compile(r"^\W*(?:ok(?:ay)?[,.]?\s+|so[,.]?\s+|yeah[,.]?\s+)?(?:i|we)\s+(?:just\s+|already\s+|then\s+)?(?:reset|set|shut|cut|"
                     r"\w{3,}ed)\b", re.I)


def asks_scada_write(question: str) -> bool:
    """Each sentence on its own: a verb in one and "Argos" in the next is no request."""
    return any(_ASKS_SCADA_WRITE.search(_NOT_A_WRITE.sub(" ", s)) and not _DID_IT.search(s)
               for s in _SENT.split(straight(question)))


def audio_trouble(question: str, earlier: list[str] | tuple = ()) -> bool:
    """The tech can't hear us (or we can't hear them). "No sound from the check valve" is a finding, not that, and
    once the tech says their audio is fine only a plain "I can't hear you" brings the tip back."""
    text = straight(question)
    if _AUDIO_FINE.search(text):
        return False
    fine_before = any(_AUDIO_FINE.search(straight(line)) for line in earlier)
    for sentence in _SENT.split(text):
        if _AUDIO.search(sentence):
            if re.search(r"\bhear\s+you\b", sentence, re.I) or (not fine_before and (
                    _ABOUT_US.search(sentence) or not _ABOUT_GEAR.search(sentence))):
                return True
        elif _EARPHONES.search(sentence) and not fine_before:
            return True
    return False


def just_said(question: str) -> bool:
    return bool(_JUST_SAID.search(straight(question)))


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
