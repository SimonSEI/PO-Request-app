"""Spot a tech asking for an Argos action: acknowledge an alarm, reset, start or stop (Dec 2026).

Only a request aimed at the station ("reset the pump at Corsa", "can you ack the alarm at Hodges") matches. A
troubleshooting question ("should I reset the breaker?", "I reset it and it tripped again") does not. Setpoint,
PID, pressure-setting, speed and override changes never match here; wants_setpoint_change spots them so they can
be refused. Nothing in this module talks to Argos: a match only files a request for the office to approve.
"""

from __future__ import annotations

import re

from pump_assistant.checklog import straight

ACTION_LABELS = {"acknowledge_alarm": "alarm acknowledge", "reset": "reset", "start": "start", "stop": "stop"}

_VERBS = (
    (re.compile(r"\b(?:acknowledge|ack|acknowledged)\b(?:\s+(?:the|that|this|those|these|all|an?))?(?:\s+\w+)?\s*\balarms?\b"
                r"|\b(?:acknowledge|ack)\b", re.I), "acknowledge_alarm"),
    (re.compile(r"\b(?:reset|clear\s+the\s+fault|fault\s+reset)\b", re.I), "reset"),
    (re.compile(r"\b(?:stop|shut\s+(?:\w+\s+){0,3}?(?:off|down)|turn\s+(?:\w+\s+){0,3}?off|kill)\b", re.I),
     "stop"),
    (re.compile(r"\b(?:start|turn\s+(?:\w+\s+){0,3}?on|kick\s+(?:\w+\s+){0,3}?on)\b", re.I), "start"),
)
_SETPOINT = re.compile(
    r"\bset\s*-?\s*points?\b|\bpid\b|\bpressure\s+settings?\b|\b(?:set|change|raise|lower|bump|adjust|increase|"
    r"decrease|drop|move)\b[^.?!]{0,40}\b(?:pressure|psi|speed|hz|hertz|frequency|target)\b|\boverride\b|"
    r"\bcut[\s-]?(?:in|out)\b", re.I)
_CHANGE = re.compile(r"\b(?:change|set|raise|lower|bump|adjust|increase|decrease|drop|move|put|make|update|"
                     r"override|tweak|tune|can\s+you|could\s+you|please)\b", re.I)
# Things a tech resets with their own hands: these are troubleshooting, not a station command.
_LOCAL = re.compile(r"\b(?:breakers?|gfci?|gfi|overloads?|overload\s+relay|capacitors?|timers?|clock|contactors?|"
                    r"pressure\s+switch|disconnect|thermal|heaters?)\b", re.I)
# A request to us/the office, not a question about what the tech should do or a story of what they did.
_ASK = re.compile(
    r"^\s*(?:hey\s+\w+[,.]?\s+|ok(?:ay)?[,.]?\s+|so[,.]?\s+)?(?:please\s+)?"
    r"(?:(?:can|could|would|will)\s+(?:you|we|the\s+office|someone)\s+(?:please\s+)?(?:go\s+ahead\s+and\s+)?"
    r"(?:remotely\s+)?(?:\w+\s+)?"
    r"|go\s+ahead\s+and\s+|i\s+need\s+(?:you|the\s+office)\s+to\s+|i\s+want\s+(?:you|the\s+office)\s+to\s+"
    r"|(?:let'?s|lets)\s+|(?:please\s+)?(?:remotely\s+)?(?=(?:reset|stop|start|ack|acknowledge|shut|turn|kick|clear)\b"
    r"(?:\s+(?:it|that|this|them|the|pumps?|alarms?|booster|system|station|everything|all|at|on|off|down|fault|"
    r"(?-i:[A-Z])\w*)\b)))",
    re.I)
_TO_OFFICE = re.compile(
    r"\b(?:request|ask\s+(?:the\s+)?office|have\s+(?:the\s+)?office|send\s+(?:a\s+|the\s+)?(?:request|it)|get\s+(?:the\s+)?"
    r"office|ask\s+simon|have\s+simon|office\s+approval)\b|\b(?:remotely|in\s+argos|through\s+argos|via\s+argos|"
    r"from\s+argos|on\s+argos|from\s+scada|through\s+scada|in\s+scada|from\s+the\s+office|in\s+netbiter|"
    r"from\s+netbiter|from\s+the\s+app)\b", re.I)
_QUESTION_ABOUT_SELF = re.compile(
    r"^\s*(?:how\s+(?:do|can|should)\s+i|should\s+i|do\s+i|can\s+i|did\s+(?:you|they|it)|why|when|what|i\s+(?:just\s+)?"
    r"(?:reset|stopped|started|acknowledged|acked|turned|shut)|it\s+|we\s+(?:just\s+)?(?:reset|stopped|started))\b",
    re.I)
_STATION = re.compile(
    r"\b(?:at|for|on)\s+(?:the\s+)?(?!argos\b|scada\b|the\s+office\b|it\b|this\b|that\b|site\b|station\b)"
    r"([A-Za-z0-9][\w'&/.\- ]{1,80}?)"
    r"(?:\s+(?:pump\s+station|lift\s+station|station|site|pumps?|please|now|remotely|right\s+now|for\s+me|"
    r"in\s+argos|through\s+argos|via\s+argos|on\s+argos|from\s+argos))*\s*(?:[,.?!;]|$)",
    re.I)
_NAMED = re.compile(r"\b(?i:reset|stop|start|ack|acknowledge)\s+([A-Z][\w'&/.-]*(?:\s+[A-Z0-9][\w'&/.-]*){0,5})")
_FILLER = re.compile(r"^(?:the\s+)?(?:pump|pumps|alarm|alarms|system|station|booster|it)$", re.I)


# A report of what a setting is ("cut-in pressure is set at 40 psi", "the setpoint's 65"), not a request to change it.
_REPORT = re.compile(r"\b(?:is|was|are|were|it'?s|they'?re|currently|already|been|sits?|sitting|reads?|shows?|"
                     r"showing|says)\s+(?:\w+\s+){0,2}?(?:set\b|at\s+\d|\d)|\bset\s*-?\s*point(?:'s|\s+is|\s+was)\b|"
                     r"\b(?:cut[\s-]?(?:in|out))(?:'s|\s+is|\s+was|\s+at)\b|\bset\s+(?:at|for)\s+\d", re.I)
_REQUEST = re.compile(r"^\s*(?:hey\s+\w+[,.]?\s+|ok(?:ay)?[,.]?\s+|so[,.]?\s+)?(?:please\s+)?(?:change|set|raise|lower|"
                      r"bump|adjust|increase|decrease|drop|move|put|make|update|override|tweak|tune|reset)\b|"
                      r"\b(?:can|could|would|will)\s+(?:you|we|someone|the\s+office)\b|\bplease\b|"
                      r"\b(?:i|we)\s+(?:need|want)\s+(?:you\s+|the\s+office\s+|it\s+|that\s+)?(?:to\s+)?(?:change|set|"
                      r"raise|lower|bump|adjust|override)|\b(?:remotely|from\s+(?:scada|argos|the\s+office|the\s+app|"
                      r"there|your\s+end)|through\s+(?:scada|argos)|in\s+(?:scada|argos))\b", re.I)

_SELF_DONE = re.compile(r"\b(?:i|we)\s+(?:just\s+|already\s+)?(?:\w+ed|set|put|made)\b", re.I)


def wants_setpoint_change(question: str) -> bool:
    """A setpoint / PID / pressure-setting / speed / override change, asked of us. These are always refused.
    A question about a setting ("what's the setpoint at Corsa?") or a report of one ("cut-in is set at 40 psi")
    is not a change."""
    text = " ".join(straight(question).split())
    if not text or not _SETPOINT.search(text):
        return False
    if (_REPORT.search(text) or _SELF_DONE.search(text)) and not _REQUEST.search(text):
        return False
    if not _REQUEST.search(text) and not re.search(r"\bto\s+\d", text):
        return False
    return bool(_CHANGE.search(text) or re.search(r"\bto\s+\d", text) or any(p.search(text) for p, _ in _VERBS))


_CLAUSE = re.compile(r"\s+(?:so|while|because|since|and|but|until|yet|when|if|then|i|i'm|im|we|they|it|before|after)\b.*$",
                     re.I)
_NOT_A_STATION = re.compile(r"^(?:me|you|us|him|her|them|now|once|all|least|home|work|the\s+moment|panel|drive|keypad|"
                            r"disconnect|starter|controller|vfd|shop|house|truck|office|site|station)\b", re.I)


def _station(text: str) -> str:
    for m in list(_STATION.finditer(text)) + list(_NAMED.finditer(text)):
        name = _CLAUSE.sub("", m.group(1)).strip(" .,'-")
        if _NOT_A_STATION.match(name):
            continue
        name = re.sub(r"\s+(?:pump\s+station|lift\s+station|station|site|pumps?)$", "", name, flags=re.I).strip()
        if name and not _FILLER.match(name) and not re.fullmatch(r"\d+", name):
            return name[:120]
    return ""


# "Shut it off and listened", "Shut it off. Watched the gauge.": what they did, not a request ("shut" and "reset" read
# the same in the past tense, so the rest of the message tells).
_DID_NEXT = re.compile(
    r"\b(?:and|then)\s+(?:then\s+|i\s+|we\s+|just\s+)?(?!proceed\b|exceed\b|speed\b)(?:\w{3,}ed|heard|saw|took|went|found|felt)\b|"
    r"[.!;:,\u2014-]\s*(?:then\s+|i\s+|we\s+)?(?:listened|watched|waited|checked|looked|measured|clamped|opened|closed|noticed|"
    r"heard|saw|took|found|felt)\b", re.I)
_PLAINLY_ASKED = re.compile(r"\bplease\b|\b(?:can|could|would|will)\s+(?:you|we|someone|the\s+office)\b|\bi\s+(?:need|want)\s+"
                            r"(?:you|the\s+office)\b", re.I)


def reports_what_they_did(text: str) -> bool:
    return bool(_DID_NEXT.search(text)) and not _PLAINLY_ASKED.search(text) and not _TO_OFFICE.search(text)


def wants_argos_action(question: str) -> dict | None:
    """{"action", "station"} when the tech asks for an acknowledge/reset/start/stop at a station; else None.
    station is "" when none was named."""
    text = " ".join(straight(question).split())
    if not text or len(text) > 400 or _SETPOINT.search(text):
        return None  # anything about setpoints, PID, pressure settings or overrides is never filed
    action = None
    for pattern, name in _VERBS:
        if pattern.search(text):
            action = name
            break
    if not action:
        return None
    if _LOCAL.search(text) and not _TO_OFFICE.search(text):
        return None
    if _QUESTION_ABOUT_SELF.search(text) and not _TO_OFFICE.search(text):
        return None
    if not (_ASK.search(text) or _TO_OFFICE.search(text)) or reports_what_they_did(text):
        return None
    return {"action": action, "station": _station(text)}


def label(action: str) -> str:
    return ACTION_LABELS.get(action, action)


def filed_reply(action: str, station: str, existing: bool, again: bool = False) -> str:
    """What the tech hears. Never says it was done, never gives an id. again: another request was already filed on this
    visit, so the read-only part isn't said a second time."""
    what = label(action)
    if existing:
        return f"That {what} at {station} is already waiting for office approval."
    if again:
        return (f"{what[0].upper() + what[1:]} at {station}: I've sent that to the office for approval too. Nothing changes "
                "until Simon approves it.")
    return (f"SCADA is read-only from here, so I can't do it myself. {what[0].upper() + what[1:]} at {station}: "
            "I've sent that to the office for approval. Nothing changes until Simon approves it.")


SETPOINT_REPLY = ("SCADA is read-only from here, so I can't change a setpoint. Do it at the panel. Only acknowledge, "
                  "reset, start or stop can go to the office for approval.")
WHICH_STATION = "Which station should I ask the office to {what}?"
