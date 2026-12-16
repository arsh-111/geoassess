"""GISTM monitoring evidence pack (reports/gistm.py) on the shipped requirement map."""

from __future__ import annotations

import pytest

from sensorsense.reports import gistm

FACTS = {
    "n_response": 6, "kinds": {"piezometer": 4, "inclinometer": 2}, "zones": ["core", "toe"],
    "completeness": {"PZ-01": 1.0, "PZ-02": 0.5}, "calibrations": 0, "n_envelope": 2,
    "n_tarp": 6, "scheduler": True, "last_evaluation": "2026-12-16T10:00",
    "esc_open": 1, "esc_closed": 3, "esc_overdue": 0, "report_schedules": 0,
    "last_report": None, "roles": ["Dam engineer"], "notifiers": ["log"],
    "audit_events": 40, "verifications": 2,
}


def test_shipped_map_is_flagged_and_every_check_is_known():
    req = gistm.load_map()
    assert "NOT VERIFIED" in req["status"]
    rows = gistm.evaluate(req, FACTS)                    # raises on an unknown check name
    assert len(rows) == len(req["requirements"]) >= 5


def test_statuses_are_the_worst_check_and_reviews_stay_organisational():
    rows = {r["id"]: r for r in gistm.evaluate(gistm.load_map(), FACTS)}
    assert rows["7.1"]["status"] == "evidence"
    assert rows["7.2"]["status"] == "partial" and "PZ-02" in rows["7.2"]["evidence"]
    assert rows["7.5"]["status"] == "gap"
    assert rows["13"]["status"] == "partial" and "log only" in rows["13"]["evidence"]
    assert rows["10"]["status"] == "organisational"


def test_sections_never_claim_conformance():
    req = gistm.load_map()
    secs = gistm.sections(req, gistm.evaluate(req, FACTS), "Ridge TSF")
    text = " ".join(s["text"] for s in secs).lower()
    assert "not a conformance assessment" in text
    assert "compliant" not in text and "certified" not in text
    assert secs[2]["heading"].endswith("gap")             # gaps first


def test_unknown_check_is_an_error():
    with pytest.raises(ValueError):
        gistm.evaluate({"requirements": [{"id": "x", "principle": "p", "paraphrase": "q",
                                          "checks": ["nope"]}]}, FACTS)
