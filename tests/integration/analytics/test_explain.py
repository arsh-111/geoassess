"""Explainable behaviour output (analytics-methods 7): departure matrix, findings in physics
terms, summary and track record, on the dam development seed 7."""

import copy

import pandas as pd

from sensorsense.analytics import alerts, behaviour, explain
from sensorsense.contracts.schemas import BehaviourAssessment, BehaviourFinding, TrackRecord
from sensorsense.validation.analytics import early_warning_eval, explain_eval


def test_output_validates_against_contract(dam_behaviour):
    model = BehaviourAssessment.model_validate(dam_behaviour)
    assert model.summary is not None and model.departure is not None
    assert model.track_record is not None and model.findings
    for f in dam_behaviour["findings"]:
        BehaviourFinding.model_validate(f)


def test_departure_matrix_shape_matches_windows(dam_behaviour):
    dep = dam_behaviour["departure"]
    n_windows = len(dam_behaviour["windows"])
    assert len(dep["sensors"]) == len(dep["zones"]) == len(dep["scores"])
    assert set(dep["sensors"]) == set(dam_behaviour["mspc"]["variables"])
    assert all(len(row) == n_windows for row in dep["scores"])
    assert dep["threshold"] > 0
    # grouped by zone for the heat map
    assert dep["zones"] == sorted(dep["zones"])
    # reconstructed windows of the faulty PZ-05 (offset from 2026-08-25) are not scored
    ends = pd.to_datetime(dam_behaviour["windows"]).tz_convert(None)
    row = dep["scores"][dep["sensors"].index("PZ-05")]
    late = [v for t, v in zip(ends, row, strict=True) if t >= pd.Timestamp("2026-09-10")]
    assert late and all(v is None for v in late)


def test_feature_changes_have_units(dam, dam_behaviour):
    ad, _ = dam
    changes = [c for f in dam_behaviour["findings"] for c in f["changes"]]
    assert changes
    for c in changes:
        unit = ad.spec(c["sensor_code"]).unit
        expected = {"level": unit, "noise": unit, "trend": f"{unit}/month",
                    "response_lag": "days", "autocorrelation": "", "driver_correlation": ""}
        if c["feature"] == "driver_sensitivity":
            assert c["unit"].startswith(f"{unit}/") and c["driver"]
        else:
            assert c["unit"] == expected[c["feature"]], c
        assert c["label"] and c["before"] is not None and c["after"] is not None


def test_findings_name_the_right_zone_for_each_dam_event(dam, dam_behaviour):
    ad, _ = dam
    ev = explain_eval(ad, dam_behaviour)
    assert {r["event"] for r in ev["rows"]} == {"EV-DRAIN", "EV-EROSION"}
    for row in ev["rows"]:
        assert row["found"] and row["zone_ok"], row
    drain = next(f for f in dam_behaviour["findings"] if {"PZ-03", "SW-01"} <= set(f["sensors"]))
    assert drain["zone"] in {"downstream_toe", "downstream_shell"}
    assert "PZ-06" not in drain["sensors"] and "SM-03" not in drain["sensors"]
    erosion = next(f for f in dam_behaviour["findings"]
                   if {"SM-03", "SW-02"} & set(f["sensors"]))
    assert erosion["zone"] == "right_contact"


def test_drain_finding_reports_the_drain_physics(dam_behaviour):
    """Drain blockage: pore pressure in the downstream shell up, drain flow down (or no longer
    following the reservoir)."""
    drain = next(f for f in dam_behaviour["findings"] if {"PZ-03", "SW-01"} <= set(f["sensors"]))
    by = {(c["sensor_code"], c["feature"]): c for c in drain["changes"]}
    assert any(s == "PZ-03" and feat in ("level", "trend") and c["z"] > 0
               for (s, feat), c in by.items())
    assert any(s == "SW-01" and ((feat in ("level", "trend") and c["z"] < 0)
                                 or (feat in ("driver_sensitivity", "driver_correlation")
                                     and abs(c["after"]) < abs(c["before"])))
               for (s, feat), c in by.items())
    assert "pore pressure" in drain["headline"] and "seepage" in drain["headline"]
    assert drain["warning_id"] in {w["id"] for w in dam_behaviour["warnings"]}
    assert drain["related_alert_ids"]
    assert any(c.startswith("drain_blockage") for c in drain["suggested_checks"])
    assert drain["confidence_reasons"]


def test_related_alert_ids_exist_in_alert_history(dam, dam_behaviour):
    ids = {e["id"] for e in alerts.alert_history(dam[0])}
    for f in dam_behaviour["findings"]:
        assert set(f["related_alert_ids"]) <= ids


def test_summary(dam_behaviour):
    s = dam_behaviour["summary"]
    assert s["status"] in ("changing", "abnormal")
    # 15 pre-v0.6 response instruments + VW-01 (v0.6); IP-01 is surveyed monthly (sparse) and
    # stays out of the daily behaviour model
    assert 0 < s["sensors_departed"] <= s["sensors_total"] == 16
    assert s["since"] is not None and s["headline"].endswith(".")


def test_track_record_counts_are_consistent(dam, dam_behaviour):
    ad, _ = dam
    tr = TrackRecord.model_validate(dam_behaviour["track_record"]).model_dump()
    ew = early_warning_eval(ad, beh=dam_behaviour)
    assert tr["basis"] == "ground_truth"
    assert tr["confirmed"] + tr["false_alarms"] == tr["warnings"] == ew["n_episodes"]
    assert tr["false_alarms"] == ew["false_warnings"]
    assert tr["missed"] == ew["n_events"] - ew["detected"]
    assert tr["median_lead_days_vs_onset"] is not None and tr["median_lead_days_vs_onset"] <= 0


def test_track_record_from_analyst_verdicts(dam, dam_behaviour):
    ad = copy.copy(dam[0])
    ad.events = []                         # an asset without ground truth (shares the memo)
    ws = sorted(dam_behaviour["warnings"], key=lambda w: w["raised_at"])
    first_ep = alerts._hid("asset", "behaviour", ws[0]["id"])
    other = next(w for w in ws if set(w["sensors"]) != set(ws[0]["sensors"]))
    verdicts = {first_ep: "confirmed", other["id"]: "false_alarm"}
    tr = explain.track_record(ad, dam_behaviour, verdicts)
    assert tr["basis"] == "analyst_verdicts"
    assert (tr["confirmed"], tr["false_alarms"], tr["missed"]) == (1, 1, 0)
    assert any("not reviewed" in n for n in tr["notes"])
    none = explain.track_record(ad, dam_behaviour)
    assert none["basis"] == "none" and none["warnings"] == tr["warnings"]
    # through the entry point: verdicts change only the track record, without recomputing
    out = behaviour.assess(ad, verdicts=verdicts)
    assert out["track_record"]["basis"] == "analyst_verdicts"
    assert out["findings"] == dam_behaviour["findings"]
    BehaviourAssessment.model_validate(out)


# ---------------------------------------------------------------- R-review-9 .. 11
def test_policy_text_names_the_score_combiner_in_use(dam_behaviour):
    import numpy as np

    text = dam_behaviour["departure_policy"]["text"]
    assert explain.SCORE_COMBINER in text and "geometric mean" in text and "RMS" not in text
    z = np.array([4.0, -9.0, 1.0, 0.5])
    assert explain._score(z) == np.sqrt(9.0 * 4.0)


def test_each_finding_has_its_own_verdict_target(dam, dam_behaviour):
    finds = [f for f in dam_behaviour["findings"] if f["warning_id"]]
    assert len({f["warning_id"] for f in finds}) == len(finds)
    eps = {e["id"]: e for e in alerts.alert_history(dam[0])}
    seen: set[str] = set()
    for f in dam_behaviour["findings"]:
        beh = {i for i in f["related_alert_ids"] if eps[i]["source"] == "behaviour"}
        assert not beh & seen, f["id"]
        seen |= beh
        if f["warning_id"]:
            assert alerts._hid("asset", "behaviour", f["warning_id"]) in beh


def test_summary_leads_with_the_top_finding_and_its_date(dam_behaviour):
    s, finds = dam_behaviour["summary"], dam_behaviour["findings"]
    top = next(f for f in finds if f["headline"] in s["headline"])
    assert top["level"] == "ALERT" and top["confidence"] == "high"
    assert pd.Timestamp(s["since"]) == pd.Timestamp(top["started"])
    assert pd.Timestamp(s["since"]).strftime("%d %b %Y") in s["headline"]
    rank = {"high": 0, "medium": 1, "low": 2}
    assert all((f["level"] != "ALERT", rank[f["confidence"]])
               >= (top["level"] != "ALERT", rank[top["confidence"]]) for f in finds)


def test_instrument_with_quality_fault_is_not_evidence(dam_behaviour):
    """IN-01 (EV-SPIKES radio interference from 2026-09-24) departs only next to its fault."""
    finds = [f for f in dam_behaviour["findings"] if not explain.is_data_quality(f)]
    assert all("IN-01" not in f["sensors"] for f in finds)
    assert all(c["sensor_code"] != "IN-01" for f in finds for c in f["changes"])
    assert any("IN-01" in r and "quality checks flag a fault" in r
               for f in dam_behaviour["findings"] for r in f["confidence_reasons"])


def test_first_sign_of_an_event_is_merged_into_its_finding(dam_pre_v06_behaviour):
    """EV-EROSION: SM-03 departs first (10 Aug), SW-02 / PZ-06 later, GN-01 last: one finding
    (pre-v0.6 instruments; with VW-01 in the model the finding names SM-03, SW-02, IN-02 and
    PZ-06, see the analytics report)."""
    dam_behaviour = dam_pre_v06_behaviour
    erosion = [f for f in dam_behaviour["findings"] if {"SM-03", "SW-02"} & set(f["sensors"])
               and "storm" not in f["headline"]]
    assert len(erosion) == 1
    f = erosion[0]
    assert {"SM-03", "SW-02", "PZ-06", "GN-01"} <= set(f["sensors"])
    assert not any("instrument fault is as likely" in r for r in f["confidence_reasons"])
    assert all(g["sensors"] != ["SM-03"] and g["sensors"] != ["GN-01"]
               for g in dam_behaviour["findings"])


def test_storm_is_named_by_its_peak_day(dam, dam_behaviour):
    storm = next(f for f in dam_behaviour["findings"] if "storm" in f["headline"])
    ev = next(e for e in dam[0].events if e.event_id == "EV-STORM")
    peak = pd.Timestamp(storm["headline"].split("after the ")[1].split(" storm")[0] + " 2026")
    assert peak >= ev.start.tz_localize(None) if ev.start.tzinfo else peak >= ev.start
    assert storm["level"] == "WATCH" and storm["confidence"] == "low"


def test_scorer_uses_earliest_overlapping_finding_and_bounds_unexplained(dam):
    ad, _ = dam
    ev = next(e for e in ad.events if e.event_id == "EV-DRAIN")
    onset = min([ev.start, *ev.sensor_onsets.values()]).tz_localize(None) \
        if ev.start.tzinfo else min([ev.start, *ev.sensor_onsets.values()])

    def finding(fid, sensors, days, level="ALERT"):
        return {"id": fid, "level": level, "sensors": sensors, "confidence": "high",
                "started": (onset + pd.Timedelta(days=days)).tz_localize("UTC").isoformat(),
                "headline": fid, "changes": [], "confidence_reasons": []}

    beh = {"findings": [finding("late-top", ["PZ-03", "SW-01"], 40),
                        finding("early", ["PZ-03"], 5, "WATCH"),
                        finding("no-overlap", ["CM-01"], 1),
                        finding("year-later", ["PZ-03"], 300)]}
    out = explain_eval(ad, beh)
    row = next(r for r in out["rows"] if r["event"] == "EV-DRAIN")
    assert row["found"] and row["delay"] == 5 and row["level"] == "WATCH"
    assert row["found30"]
    assert any("CM-01" in u for u in out["unexplained"])
    assert any(u.startswith(str((onset + pd.Timedelta(days=300)).date()))
               for u in out["unexplained"])
