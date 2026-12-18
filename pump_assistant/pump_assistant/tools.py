"""Function tools advertised on the voice session. Names here are the only ones executed."""

from __future__ import annotations

KEYTERMS = (
    "Yaskawa",
    "iQpump",
    "iQpump1000",
    "iQpump Micro",
    "P1000",
    "Franklin",
    "SubDrive",
    "MonoDrive",
    "Pumptec",
    "Grundfos",
    "CUE",
    "SQE",
    "Goulds",
    "Cycle Stop",
    "CSV",
    "Amtrol",
    "Well-X-Trol",
    "WetTech",
    "Wettech",
    "Naples Electric",
    "NEMW",
    "Gulfshore",
    "Danfoss",
    "FC 202",
    "ABB",
    "ACQ580",
    "Kasco",
    "Amiad",
    "bladder tank",
    "pressure switch",
    "check valve",
    "VFD",
    "LOP",
    "NMS",
    "lockout tagout",
    "Stahlman-England",
    "Netbiter",
    "Argos",
    "SCADA",
)


def keyterms() -> list[str]:
    terms = []
    for term in KEYTERMS:
        if not term or len(term) > 50:
            raise ValueError(f"keyterm too long: {term!r}")
        terms.append(term)
    if len(terms) > 100:
        raise ValueError("too many keyterms")
    return terms


def _fn(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {
        "type": "function",
        "name": name,
        "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required},
    }


def tool_defs() -> list[dict]:
    return [
        _fn(
            "look",
            "Look at the technician's camera once. Call this before describing anything visual. You cannot see without it.",
            {"question": {"type": "string", "description": "What to look for, in one sentence."}},
            ["question"],
        ),
        _fn(
            "search_manuals",
            "Search the pump library. Cite the manual and PDF page from the result. If there is no result, say you are unsure.",
            {"query": {"type": "string"}},
            ["query"],
        ),
        _fn(
            "get_fault_code",
            "Look up a VFD or drive fault code in the library. Do not guess.",
            {
                "code": {"type": "string", "description": "The code exactly as shown, such as LOP or F1."},
                "brand": {"type": "string", "description": "Optional: yaskawa, franklin, grundfos, abb, danfoss."},
            },
            ["code"],
        ),
        _fn(
            "site_equipment",
            "Known equipment at a site from the library notes.",
            {"site": {"type": "string"}},
            ["site"],
        ),
        _fn(
            "search_jobs",
            "Search open pump jobs by client or site name.",
            {"q": {"type": "string"}},
            ["q"],
        ),
        _fn(
            "get_job",
            "Read one pump job, including history.",
            {"case_id": {"type": "integer"}},
            ["case_id"],
        ),
        _fn(
            "get_maintenance",
            "Read maintenance visits for a month.",
            {"month": {"type": "string", "description": "YYYY-MM, optional."}},
            [],
        ),
        _fn(
            "get_scada",
            "Read the SCADA renewal list. This is not live pressure. Use station_live for a station reading.",
            {},
            [],
        ),
        _fn(
            "station_live",
            "Read-only SCADA for one station (pressure, flow, amps, Hz, alarms, faults, online, running) when the source has them. "
            "Readings are cached Argos snapshots, not real time: the result has captured_at, age_minutes and stale. "
            "Always say how old a reading is, and say so when stale is true. "
            "Never starts, stops, or changes a setpoint. If the result says there are no live readings, say so and do not invent numbers.",
            {"station": {"type": "string", "description": "Site or station name, for example Autumn Woods."}},
            ["station"],
        ),
        _fn(
            "request_argos_action",
            "Ask the office to acknowledge an alarm, reset, start or stop one station. This only files a request: "
            "nothing changes until Simon approves it, and you never do it yourself. Use it only when the tech asks for "
            "one of those four. Setpoint, PID, pressure-setting, speed and override changes cannot be requested: "
            "refuse them. Say the result's say text in your own words in 2 or 3 short sentences; never say it was done "
            "and never give a request number.",
            {
                "action": {"type": "string", "enum": ["acknowledge_alarm", "reset", "start", "stop"]},
                "station": {"type": "string", "description": "The station as the tech said it. Empty for this job's."},
                "reason": {"type": "string", "description": "Why, in the tech's words, one sentence."},
            },
            ["action"],
        ),
        _fn(
            "propose_note",
            "Propose a note on a job. The backend reads it back and saves it only after a separate yes. Do not say it was saved.",
            {
                "case_id": {"type": "integer"},
                "text": {"type": "string", "description": "The exact note, one or two sentences."},
            },
            ["case_id", "text"],
        ),
        _fn(
            "attach_photo",
            "Keep the current camera frame only if the tech asked. Same yes/confirm as a note. Does not file it on the job.",
            {
                "case_id": {"type": "integer"},
                "caption": {"type": "string"},
            },
            ["case_id", "caption"],
        ),
    ]


TOOL_NAMES = frozenset(tool["name"] for tool in tool_defs())
