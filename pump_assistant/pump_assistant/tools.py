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
            "Read-only live SCADA for one station from Argos: current values (pressure, flow, amps, levels), "
            "online/offline, active alarms and recent alarms with times. "
            "Never starts, stops, resets, acknowledges, or changes a setpoint. If the result says there are no live readings, say so and do not invent numbers. "
            "If it lists candidates, ask the tech which station.",
            {"station": {"type": "string", "description": "Site or station name, for example Autumn Woods."}},
            ["station"],
        ),
        _fn(
            "scada_overview",
            "Read-only list of every Argos station with online/offline and alarm status, troubled ones first. "
            "Use it to find a station's exact name or to say which stations are down or alarming.",
            {},
            [],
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
