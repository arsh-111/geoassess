"""Report narrative, numbers guard, assistant rewrite (fake client) and PDF rendering."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from sensorsense.reports import llm, narrative, pdf
from sensorsense.services.reports.service import next_run

REPORT = {
    "asset_name": "Dam A", "asset_id": "dam-a", "generated_at": "2026-10-01T00:00:00Z",
    "data_origin": "synthetic", "source_ref": "", "audit_events": 12, "cause_counts": {},
    "verifications": [],
    "sensors": [
        {"code": "PZ-01", "zone": "core", "role": "response", "statistical_signal": "ALERT",
         "design_level": "Red", "design_rank": 2, "early_warning": True},
        {"code": "PZ-02", "zone": "core", "role": "response", "statistical_signal": "OK",
         "design_level": "Green", "design_rank": 0, "early_warning": False},
        {"code": "RG-01", "zone": None, "role": "driver", "statistical_signal": "OK",
         "design_level": None, "design_rank": None, "early_warning": False}],
    "open_escalations": [{"sensor_code": "PZ-01", "level": "Red",
                          "triggered_at": "2026-09-30T10:00:00Z", "status": "open",
                          "assignee_role": "Dam engineer", "historical": False}],
}
ZONES = [{"zone": "core", "statistical_signal": "ALERT", "design_level": "Red",
          "max_abs_z": 3.6, "early_warning": ["PZ-01"], "criticality": 70.3,
          "criticality_band": "high"}]


def sections():
    return narrative.status_sections(REPORT, ZONES)


def test_narrative_states_the_facts():
    text = {s["heading"]: s["text"] for s in sections()}
    assert "2 response instruments" in text["Summary"]       # driver excluded
    assert "1 ALERT" in text["Summary"] and "Highest TARP level: Red on PZ-01" in text["Summary"]
    assert "criticality 70 (high)" in text["Zones"] and "3.6 sigma" in text["Zones"]
    assert "1 escalation(s) open" in text["Escalations"]
    assert narrative.REVIEW_NOTE in text["Data and review"]


def test_numbers_guard():
    assert narrative.foreign_numbers("PZ-01 at 3.60 sigma", "PZ-01 3.6 sigma") == set()
    assert narrative.foreign_numbers("4 alarms, 3.7 sigma", "3.6 sigma") == {"4", "3.7"}


class Fake:
    def __init__(self, text, stop="end_turn"):
        self.messages = SimpleNamespace(create=lambda **kw: SimpleNamespace(
            stop_reason=stop, content=[SimpleNamespace(type="text", text=text)]))


def _as_text(secs, change=None):
    out = []
    for s in secs:
        t = s["text"] if change is None else change(s["text"])
        out.append(f"### {s['heading']}\n{t}")
    return "\n".join(out)


def test_rewrite_kept_only_when_it_passes_the_guard():
    secs = sections()
    ok, author, note = llm.rewrite(secs, Fake(_as_text(secs, lambda t: "In short: " + t)))
    assert author == "assistant" and ok[0]["text"].startswith("In short:") and "checked" in note
    bad, author, note = llm.rewrite(secs, Fake(_as_text(secs, lambda t: t + " About 99 more.")))
    assert author == "template" and bad == secs and "99" in note
    _, author, note = llm.rewrite(secs, Fake("### Summary\nonly one"))
    assert author == "template" and "sections" in note
    _, author, note = llm.rewrite(secs, Fake("", stop="refusal"))
    assert author == "template" and "declined" in note


def test_pdf_renders():
    data = pdf.render("Dam A — status report", "generated now", sections(),
                      [("Zones", [["Zone", "Band"], ["core", "high"]])], "review it")
    assert data.startswith(b"%PDF") and len(data) > 1500


def test_next_run_cadences():
    t = datetime(2026, 12, 16, 7, 30, tzinfo=UTC)                # a Wednesday
    assert next_run("daily", 6, t) == datetime(2026, 12, 17, 6, tzinfo=UTC)
    assert next_run("daily", 8, t) == datetime(2026, 12, 16, 8, tzinfo=UTC)
    assert next_run("weekly", 6, t) == datetime(2026, 12, 21, 6, tzinfo=UTC)   # Monday
    assert next_run("monthly", 6, t) == datetime(2027, 1, 1, 6, tzinfo=UTC)
