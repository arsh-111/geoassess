"""Zone criticality index (analytics/criticality.py)."""

import pytest

from sensorsense.analytics.criticality import WEIGHTS, band, zone_criticality


def test_weights_sum_to_one_and_bands():
    assert sum(WEIGHTS.values()) == pytest.approx(1.0)
    assert [band(x) for x in (0, 24.9, 25, 74.9, 75, 100)] == [
        "low", "low", "moderate", "high", "critical", "critical"]


def test_calm_and_worst_zones():
    calm = zone_criticality("OK", 0, 3, 0.4, 0, 4)
    assert calm["score"] == pytest.approx(100 * 0.2 * 0.4 / 6, abs=0.1) and calm["band"] == "low"
    worst = zone_criticality("ALERT", 3, 3, 9.0, 4, 4)
    assert worst["score"] == 100.0 and worst["band"] == "critical"
    assert worst["parts"] == {"design": 1.0, "statistical": 1.0, "departure": 1.0, "shift": 1.0}


def test_missing_inputs_count_as_no_evidence_not_errors():
    r = zone_criticality("UNKNOWN", None, None, None, 0, 0)
    assert r["score"] == pytest.approx(6.2) and r["parts"]["design"] == 0.0


def test_design_dominates_statistics():
    red_only = zone_criticality("OK", 2, 3, None, 0, 3)["score"]
    watch_only = zone_criticality("WATCH", 0, 3, None, 0, 3)["score"]
    assert red_only > watch_only
