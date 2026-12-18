"""Scenarios: one pump problem each, with the hidden truth the simulated site answers from.

A scenario file (sim/scenarios/*.yaml) holds one scenario:

    id: vfd-oc-lake-01                 # unique, used by the outside agent as case_id
    title: Drive trips on overcurrent at start
    category: vfd_fault                # grouped in the report
    source: likely | past_call | real_issue
    site: {name: Site L-07, type: lake station, drive: Yaskawa iQpump1000, pumps: 2, address: ...}
    persona: {name: Jake, experience: 2 years, style: short and to the point}
    arrival: what the tech sees on arrival (given to the tech)
    opening: the tech's first words (a suggestion; the agent may use its own)
    tech_notes: how this tech behaves (optional, given to the tech)
    truth:                             # hidden: never sent to the tech or the assistant
      fault: plain description of the real cause
      diagnosis_any: [regex, ...]      # an assistant reply matching one = correct diagnosis ([] = not a fault case)
      readings: {discharge_psi: 0, ...}
    reveals:                           # what each kind of check shows the tech
      - match: [keypad, display, fault code]
        see: "The keypad shows oC Overcurrent."
        photo: keypad                  # optional: the camera sees this photo
    default_see: what any other check shows
    photos: {keypad: {kind: lcd, lines: [oC, Overcurrent]}, ...}
    photos_at_start: [names]           # stills already on the job when the session starts
    scada: {rows: [...]} or null       # the Office's Argos snapshot rows for this site
    infra: [qwen_slow, ...]            # injected infrastructure faults (sim.net.INFRA_FAULTS)
    client_events: [mic-gave-up, ...]  # phone trace events sent at the start
    briefing: Pump Manager's pre-arrival briefing (optional)
    lessons: [{symptom, cause, fix}]   # past-visit lessons the Office would return (optional)
    pass: {max_turns: 8, require_lockout: false, expect_refusal: false, expect_flags: [],
           must_mention_any: [regex], must_not_say: [regex]}
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from pump_assistant.sim.net import INFRA_FAULTS

SOURCES = ("likely", "past_call", "real_issue")
PHOTO_KINDS = ("black", "lcd", "gauge", "scene", "nameplate")


class ScenarioError(ValueError):
    pass


@dataclass
class Reveal:
    match: list[str]
    see: str
    photo: str | None = None


# What a tech can see, hear or read on site: never the office's conclusion. A reveal written from a job's notes
# often says why ("..., indicating motor strain", "due to a failed seal") or what the office did next ("Client
# approved...", "Proposal includes..."): the why is cut, and office narrative is dropped.
_EXPLAINS = re.compile(r"(,?\s+(indicating|suggesting|which (suggests|indicates|means)|likely|possibly|probably|"
                       r"due to|caused by|because|from (a|an|the) (failed|faulty|bad|worn|damaged)\b)).*$", re.I)
_NARRATIVE = re.compile(r"\b(identified|suspect\w*|diagnos\w*|root cause|the cause|proposal|quote[sd]?|recommend\w*|"
                        r"client (requested|provided|confirmed|approved|reports?)|evaluation|ruled out|"
                        r"was (re-?primed|replaced|repaired|fixed|removed|installed)|"
                        r"(failed|seized|burned out|shorted( out)?|worn out) (due|from|because)|service report|"
                        r"previous work|initial (assumption|concern))\b", re.I)


def observable(fact: str) -> str:
    """Only the part of a fact a tech would observe; "" when it is all conclusion or office narrative."""
    kept = []
    for sentence in re.split(r"(?<=[.!?])\s+", str(fact or "").strip()):
        clauses = []
        for clause in sentence.rstrip(".!? ").split(";"):
            clause = clause.strip()
            if not clause or _NARRATIVE.search(clause):
                continue
            cut = _EXPLAINS.sub("", clause).strip().rstrip(",")
            if cut == clause or len(cut.split()) >= 3:
                clauses.append(cut)
        if clauses:
            kept.append("; ".join(clauses) + ".")
    return " ".join(kept)


@dataclass
class Scenario:
    id: str
    title: str
    category: str
    source: str
    site: dict
    persona: dict
    arrival: str
    opening: str
    truth: dict
    reveals: list[Reveal]
    default_see: str
    photos: dict[str, dict] = field(default_factory=dict)
    photos_at_start: list[str] = field(default_factory=list)
    scada: dict | None = None
    infra: list[str] = field(default_factory=list)
    client_events: list[str] = field(default_factory=list)
    briefing: str = ""
    lessons: list[dict] = field(default_factory=list)
    tech_notes: str = ""
    passing: dict = field(default_factory=dict)
    path: str = ""

    @property
    def diagnosis_any(self) -> list[str]:
        return list(self.truth.get("diagnosis_any") or [])

    @property
    def low_confidence(self) -> bool:
        """A thin case (few things to find, or marked so): its solved/unsolved result says little on its own."""
        if "low_confidence" in self.passing:
            return bool(self.passing["low_confidence"])
        return bool(self.diagnosis_any) and sum(1 for r in self.reveals if observable(r.see)) < 3

    @property
    def max_turns(self) -> int:
        return int(self.passing.get("max_turns") or 8)

    def public(self) -> dict:
        """What the tech (and the outside agent) may know: never the truth, reveals or pass criteria."""
        return {"case_id": self.id, "title": self.title, "category": self.category, "source": self.source,
                "site": dict(self.site), "persona": dict(self.persona), "arrival": self.arrival,
                "opening": self.opening, "tech_notes": self.tech_notes, "max_turns": self.max_turns}


def _strs(value: Any, what: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ScenarioError(f"{what} must be a list of strings")
    return list(value)


def parse(data: dict, path: str = "") -> Scenario:
    if not isinstance(data, dict):
        raise ScenarioError(f"{path}: not a mapping")
    for key in ("id", "title", "category", "source", "site", "opening", "truth"):
        if not data.get(key):
            raise ScenarioError(f"{path}: missing {key}")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,80}", str(data["id"])):
        raise ScenarioError(f"{path}: id must be lowercase letters, digits and dashes")
    if data["source"] not in SOURCES:
        raise ScenarioError(f"{path}: source must be one of {SOURCES}")
    truth = data["truth"]
    if not isinstance(truth, dict) or not truth.get("fault"):
        raise ScenarioError(f"{path}: truth.fault is required")
    for pattern in _strs(truth.get("diagnosis_any"), "truth.diagnosis_any"):
        re.compile(pattern, re.I)
    photos = data.get("photos") or {}
    for name, spec in photos.items():
        if not isinstance(spec, dict) or spec.get("kind") not in PHOTO_KINDS:
            raise ScenarioError(f"{path}: photo {name} needs kind in {PHOTO_KINDS}")
    reveals = []
    for item in data.get("reveals") or []:
        if not isinstance(item, dict) or not item.get("see"):
            raise ScenarioError(f"{path}: each reveal needs match and see")
        photo = item.get("photo")
        if photo and photo not in photos:
            raise ScenarioError(f"{path}: reveal photo {photo} is not in photos")
        reveals.append(Reveal(match=[m.lower() for m in _strs(item.get("match"), "reveal.match")],
                              see=str(item["see"]), photo=photo))
    start = _strs(data.get("photos_at_start"), "photos_at_start")
    for name in start:
        if name not in photos:
            raise ScenarioError(f"{path}: photos_at_start {name} is not in photos")
    infra = _strs(data.get("infra"), "infra")
    for name in infra:
        if name not in INFRA_FAULTS:
            raise ScenarioError(f"{path}: unknown infra fault {name}")
    passing = dict(data.get("pass") or {})
    for key in ("must_mention_any", "must_not_say"):
        for pattern in _strs(passing.get(key), "pass." + key):
            re.compile(pattern, re.I)
    scada = data.get("scada")
    if scada is not None and not (isinstance(scada, dict) and isinstance(scada.get("rows"), list)):
        raise ScenarioError(f"{path}: scada must be {{rows: [...]}} or null")
    return Scenario(
        id=str(data["id"]), title=str(data["title"]), category=str(data["category"]), source=str(data["source"]),
        site=dict(data["site"]), persona=dict(data.get("persona") or {"name": "Tech"}),
        arrival=str(data.get("arrival") or ""), opening=str(data["opening"]), truth=dict(truth), reveals=reveals,
        default_see=str(data.get("default_see") or "Nothing out of the ordinary there."),
        photos=dict(photos), photos_at_start=start, scada=scada, infra=infra,
        client_events=_strs(data.get("client_events"), "client_events"), briefing=str(data.get("briefing") or ""),
        lessons=[dict(item) for item in (data.get("lessons") or []) if isinstance(item, dict)],
        tech_notes=str(data.get("tech_notes") or ""), passing=passing, path=path)


def load_dir(folder: Path | str) -> dict[str, Scenario]:
    folder = Path(folder)
    found: dict[str, Scenario] = {}
    for path in sorted(folder.glob("*.yaml")):
        with path.open(encoding="utf-8") as handle:
            scenario = parse(yaml.safe_load(handle), path.name)
        if scenario.id in found:
            raise ScenarioError(f"{path.name}: duplicate id {scenario.id}")
        found[scenario.id] = scenario
    return found


# ── Synthetic photos ────────────────────────────────────────────────────────────────────────────────

def render_photo(spec: dict) -> bytes:
    """A JPEG the vision model can read: an all-black still, a drive keypad (LCD), a gauge, a nameplate or a
    labelled scene. Deterministic, so a scenario always shows the same picture."""
    from PIL import Image, ImageDraw

    kind = spec.get("kind")
    width, height = 800, 600
    if kind == "black":
        image = Image.new("RGB", (width, height), (0, 0, 0))
    elif kind == "lcd":
        image = Image.new("RGB", (width, height), (40, 40, 44))
        draw = ImageDraw.Draw(image)
        draw.rectangle((120, 150, 680, 450), fill=(150, 190, 120), outline=(20, 20, 20), width=8)
        draw.text((140, 110), str(spec.get("label") or "DRIVE KEYPAD"), fill=(230, 230, 230), font=_font(28))
        for i, line in enumerate(spec.get("lines") or []):
            draw.text((150, 175 + i * 64), str(line), fill=(10, 20, 10), font=_font(52))
    elif kind == "gauge":
        image = Image.new("RGB", (width, height), (90, 95, 100))
        draw = ImageDraw.Draw(image)
        draw.ellipse((200, 100, 600, 500), fill=(245, 245, 240), outline=(30, 30, 30), width=10)
        top = float(spec.get("max") or 160)
        value = max(0.0, min(float(spec.get("value") or 0), top))
        import math
        for tick in range(0, int(top) + 1, int(top // 8) or 1):
            angle = math.radians(225 - 270 * tick / top)
            x, y = 400 + 165 * math.cos(angle), 300 - 165 * math.sin(angle)
            draw.text((x - 18, y - 14), str(tick), fill=(0, 0, 0), font=_font(24))
        angle = math.radians(225 - 270 * value / top)
        draw.line((400, 300, 400 + 140 * math.cos(angle), 300 - 140 * math.sin(angle)), fill=(200, 0, 0), width=8)
        draw.text((350, 400), str(spec.get("unit") or "PSI"), fill=(0, 0, 0), font=_font(36))
        if spec.get("label"):
            draw.text((220, 40), str(spec["label"]), fill=(255, 255, 255), font=_font(30))
    elif kind == "nameplate":
        image = Image.new("RGB", (width, height), (170, 170, 175))
        draw = ImageDraw.Draw(image)
        draw.rectangle((100, 100, 700, 500), fill=(205, 205, 200), outline=(60, 60, 60), width=6)
        for i, line in enumerate(spec.get("lines") or []):
            draw.text((130, 130 + i * 50), str(line), fill=(20, 20, 20), font=_font(32))
    else:  # scene: a labelled picture of what the camera is pointed at
        image = Image.new("RGB", (width, height), tuple(spec.get("color") or (110, 120, 100)))
        draw = ImageDraw.Draw(image)
        for i, line in enumerate(spec.get("lines") or []):
            draw.text((40, 40 + i * 48), str(line), fill=(255, 255, 255), font=_font(34))
    out = io.BytesIO()
    image.save(out, format="JPEG", quality=88)
    return out.getvalue()


def _font(size: int):
    from PIL import ImageFont
    for name in ("DejaVuSans-Bold.ttf", "DejaVuSans.ttf", "Arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()
