"""Write confirmation. The model proposes; this state machine decides.

A note or photo is committed only after an explicit yes in the next user
turn, or an on-screen Confirm. Anything else, including silence past the
deadline, cancels it. The model does not get to decide that a write happened.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass


# The whole utterance has to be a clear yes. "yes but change it" does not match.
_YES = re.compile(
    r"^(?:"
    r"yes|yeah|yep|yup|affirmative|confirm|confirmed|correct|"
    r"go ahead|do it|save it|save that|"
    r"that(?:'s| is) right|"
    r"ok(?:ay)? save it"
    r")"
    r"(?:[,\s]+please|[,\s]+thanks|[,\s]+thank you)?"
    r"[.!]?\s*$",
    re.IGNORECASE,
)
_NO = re.compile(
    r"^(?:no|nope|nah|cancel|don'?t|do not|stop|wait|hold on|never mind|nevermind)\b",
    re.IGNORECASE,
)


@dataclass
class PendingWrite:
    key: str
    kind: str  # note | photo
    case_id: int
    text: str
    deadline: float


class Confirmation:
    def __init__(self, timeout_s: float = 45.0):
        self.timeout_s = timeout_s
        self.pending: PendingWrite | None = None
        self.dropped: PendingWrite | None = None

    def propose(self, *, kind: str, case_id: int, text: str, now: float) -> PendingWrite:
        text = (text or "").strip()
        if kind not in ("note", "photo"):
            raise ValueError("kind is note or photo")
        if not text:
            raise ValueError("The note text is empty")
        if len(text) > 1000:
            raise ValueError("The note is longer than 1000 characters")
        if int(case_id) <= 0:
            raise ValueError("case_id must be a job id")
        self.dropped = self.pending
        self.pending = PendingWrite(
            key=str(uuid.uuid4()),
            kind=kind,
            case_id=int(case_id),
            text=text,
            deadline=now + self.timeout_s,
        )
        return self.pending

    def _drop(self) -> PendingWrite | None:
        self.dropped = self.pending
        self.pending = None
        return self.dropped

    def decide(self, transcript: str, now: float) -> str:
        """Return yes, no, ambiguous, timeout, or none.

        Ambiguous speech cancels. A late yes after the deadline is a timeout,
        not a commit. A yes leaves the proposal in place until take_for_commit.
        """
        if self.pending is None:
            return "none"
        if now >= self.pending.deadline:
            self._drop()
            return "timeout"
        words = (transcript or "").strip()
        if _YES.match(words):
            return "yes"
        self._drop()
        if _NO.match(words):
            return "no"
        return "ambiguous"

    def screen_confirm(self, now: float) -> str:
        """An on-screen Confirm tap. Explicit yes, still subject to the deadline."""
        if self.pending is None:
            return "none"
        if now >= self.pending.deadline:
            self._drop()
            return "timeout"
        return "yes"

    def cancel(self) -> PendingWrite | None:
        if self.pending is None:
            return self.dropped
        return self._drop()

    def take_for_commit(self) -> PendingWrite | None:
        pending = self.pending
        self.pending = None
        return pending

    def tick(self, now: float) -> str:
        if self.pending is None:
            return "none"
        if now >= self.pending.deadline:
            self._drop()
            return "timeout"
        return "none"

    def readback(self, pending: PendingWrite | None = None) -> str:
        pending = pending or self.pending
        if pending is None:
            return ""
        if pending.kind == "photo":
            return (
                f"I will keep this photo for job {pending.case_id}, with these words: "
                f"{pending.text}. Say yes to keep it. I will not file it on the job yet."
            )
        return (
            f"Note for job {pending.case_id}. I will save these exact words: "
            f"{pending.text} Say yes to save it."
        )
