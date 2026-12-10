from pathlib import Path

from pump_assistant.library_index import Library
from pump_assistant.prompt import build_instructions
from pump_assistant.tools import keyterms

FIXTURE = Path(__file__).parent / "fixtures" / "library"


def test_index_search_fault_and_site(tmp_path):
    library = Library(str(FIXTURE), tmp_path / "library.sqlite")
    status = library.rebuild(force=True)
    assert status["docs"] > 0
    again = library.rebuild()
    assert again["skipped"] is True

    fault = library.fault_code("lop", brand="yaskawa")
    assert fault["results"]
    assert fault["results"][0]["page"] == 257
    assert "pdf p257" in fault["results"][0]["citation"]

    missing = library.fault_code("ZZZ")
    assert missing["results"] == []
    assert "unsure" in missing["note"].lower()

    valve = library.search("check valve")
    assert any(row["page"] == 2 for row in valve["results"])

    site = library.site_equipment("Autumn Woods")
    assert any("iQpump1000" in row["excerpt"] for row in site["results"])


def test_prompt_includes_safety_and_prefers_the_volume(tmp_path):
    prompts = Path(__file__).resolve().parents[1] / "prompts"
    text = build_instructions(None, prompts)
    assert "Lockout/tagout" in text or "lock out" in text.lower()
    assert "five minutes" in text.lower()
    assert "WetTech" in text
    assert "Naples Electric" in text
    assert "well driller" in text.lower()
    assert "unsure" in text.lower()
    assert "station_live" in text
    volume = tmp_path / "troubleshooting"
    volume.mkdir()
    (volume / "SAFETY.md").write_text("VOLUME SAFETY MARKER unique-loto-phrase")
    (volume / "QUICK-TRIAGE.md").write_text("VOLUME TRIAGE")
    overridden = build_instructions(str(tmp_path), prompts)
    assert "unique-loto-phrase" in overridden
    assert len(keyterms()) <= 100
    assert all(len(term) <= 50 for term in keyterms())
    assert "iQpump1000" in keyterms()
