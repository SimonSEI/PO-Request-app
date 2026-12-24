"""Load a property (job, equipment notes, one read-only SCADA check) without the voice socket.

Used by GET /api/property, so picking Hodges Funeral Home or Corsa works over plain HTTPS
when xAI voice is off or down, and by the voice session, which puts the same text in its
instructions. Reads only: get_job / search_jobs (allowlisted), the local library, and
ScadaProvider.station_live (read-only by construction).
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from pump_assistant.library_index import Library
from pump_assistant.pumps_api import PumpsClient, PumpsError, UpstreamAuthError
from pump_assistant.scada import ScadaProvider


def clip(value: Any, limit: int = 2500) -> str:
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


def _job_card(job: dict, case_id: int) -> dict:
    """The few fields the phone shows and Photos mode needs."""
    return {
        "case_id": case_id,
        "client_name": str(job.get("client_name") or job.get("account_name") or ""),
        "pump_name": str(job.get("title") or job.get("pump_name") or ""),
        "address": str(job.get("site") or job.get("address") or ""),
        "status": str(job.get("status") or ""),
    }


async def load_property(
    pumps: PumpsClient,
    library: Library,
    scada: ScadaProvider,
    *,
    case_id: int | None = None,
    query: str = "",
) -> dict:
    query = (query or "").strip()
    parts: list[str] = []
    title = query or "this property"
    job_card: dict | None = None
    resolved: int | None = None
    error = ""
    prefetch = getattr(scada, "prefetch", None)
    scada_task = asyncio.ensure_future(prefetch()) if callable(prefetch) else None
    try:
        if case_id:
            job = await pumps.get_job(int(case_id))
            resolved = int(case_id)
            parts.append("Job:\n" + clip(job))
            body = (job or {}).get("job") or job or {}
            title = str(body.get("client_name") or body.get("site") or title)
            job_card = _job_card(body, resolved)
        elif query:
            jobs = await pumps.search_jobs(query)
            parts.append("Jobs:\n" + clip(jobs))
            listed = (jobs or {}).get("jobs") or []
            if len(listed) == 1:
                resolved = int(listed[0].get("id") or 0) or None
                title = str(listed[0].get("client_name") or listed[0].get("site") or title)
                if resolved:
                    job_card = _job_card(listed[0], resolved)
    except UpstreamAuthError:
        error = "Pumps rejected the key"
        parts.append("Pump history is unavailable because the Pumps key was rejected.")
    except PumpsError as exc:
        error = str(exc)[:200]
        parts.append("Pump history: " + error)
    name = title if title != "this property" else query
    equipment = library.site_equipment(name).get("results", []) if name else []
    if equipment:
        parts.append("Equipment:\n" + "\n".join(r["citation"] + " — " + r["excerpt"][:240] for r in equipment[:3]))
    scada_report: dict | None = None
    try:
        if scada_task is not None:
            await scada_task  # already in flight beside the job card; station_live reuses the cached payload
        scada_report = await scada.station_live(name)
        parts.append("SCADA at the start of this call (not a continuous feed):\n" + clip(scada_report))
    except Exception:
        if scada_task is not None and not scada_task.done():
            scada_task.cancel()
        parts.append("SCADA: unavailable. Do not invent a live reading.")
    return {
        "title": title,
        "case_id": resolved,
        "job": job_card,
        "equipment": [{"citation": r["citation"], "excerpt": r["excerpt"][:240]} for r in equipment[:3]],
        "scada": scada_report,
        "context": "\n\n".join(parts)[:8000],
        "error": error,
    }
