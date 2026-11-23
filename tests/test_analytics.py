"""Analytics validated against the synthetic scenario's known ground truth."""

import numpy as np
import pandas as pd
import pytest

from sensorsense import data
from sensorsense.analytics import changepoint, hysteresis, lag, quality
from sensorsense.analytics.conformal import evaluate_cqr
from sensorsense.analytics.health import assess
from sensorsense.analytics.rca import analyze_root_cause
from sensorsense.scenario import get_scenario
from sensorsense.scenario.sensors import SENSORS, effective_lag_hours, play_operator


# ----------------------------------------------------------------------------- scenario
def test_scenario_is_deterministic_and_has_gap():
    sc = get_scenario()
    assert len(sc.index) == 730 * 24
    assert np.isnan(sc.series["GN-01"]).sum() == 48            # EV-GAP: 2 days missing
    assert len(data.get_series("GN-01")) == len(sc.index) - 48


# ----------------------------------------------------------------------------- lag
@pytest.mark.parametrize("sid", ["PZ-03", "PZ-05", "SM-01", "SM-02"])
def test_rainfall_lag_recovered(sid):
    res = lag.analyze_lag(sid, "rainfall")
    assert res["accepted"]
    assert res["lag_hours"] == pytest.approx(SENSORS[sid].rainfall.delay_h, abs=1.0)


@pytest.mark.parametrize("sid", ["PZ-01", "PZ-02", "PZ-03", "SW-01"])
def test_reservoir_lag_recovered_at_daily_resolution(sid):
    truth = effective_lag_hours(SENSORS[sid].reservoir, 24.0)
    res = lag.analyze_lag(sid, "reservoir")
    assert res["accepted"]
    assert abs(res["lag_hours"] - truth) <= max(24.0, 0.25 * truth)


def test_weak_signal_is_reported_inconclusive():
    """PZ-02 barely responds to rain; the methods disagree and no lag is claimed."""
    res = lag.analyze_lag("PZ-02", "rainfall")
    assert not res["accepted"] and res["lag_hours"] is None


def test_consensus_rule():
    assert lag.consensus({"a": 10, "b": 11, "c": 10, "d": 40})["accepted"]
    assert not lag.consensus({"a": 1, "b": 20, "c": 40, "d": 60})["accepted"]


# ----------------------------------------------------------------------------- changepoints
def test_pelt_matches_exact_optimal_partitioning():
    rng = np.random.default_rng(3)
    x = np.concatenate([rng.normal(m, 1, 150) for m in (0, 4, 1, 5)])
    pen = changepoint.bic_penalty(x, 2.0)
    assert changepoint.pelt(x, pen, 5) == changepoint.optimal_partitioning(x, pen, 5)
    assert changepoint.pelt(x, pen, 5) == [150, 300, 450]


def test_rate_mode_avoids_staircase_on_a_ramp():
    rng = np.random.default_rng(1)
    idx = pd.date_range("2025-01-01", periods=400, freq="D")
    ramp = np.concatenate([0.02 * np.arange(250), 5 + 0.08 * np.arange(150)])
    s = pd.Series(ramp + rng.normal(0, 0.05, 400), idx)
    assert len(changepoint.detect_changepoints(s, "level")["changepoints"]) > 10
    rate = changepoint.detect_changepoints(s, "rate")["changepoints"]
    assert len(rate) == 1 and abs(pd.Timestamp(rate[0]) - idx[250]) <= pd.Timedelta(days=3)


def test_calibration_step_located_in_residual():
    from sensorsense.tools import detect_changepoints

    cps = detect_changepoints("PZ-05")["changepoints"]
    assert any(c.startswith("2026-08-25") for c in cps)


# ----------------------------------------------------------------------------- hysteresis
def _loop_metrics(width: float) -> dict:
    t = np.arange(800)
    load = 5 * np.sin(2 * np.pi * t / 200)
    resp = play_operator(load, width)
    x, y = load, resp
    idx = pd.date_range("2025-01-01", periods=len(t), freq="D")
    cycles = [hysteresis.cycle_metrics(x, y, idx, c) for c in
              hysteresis.split_cycles(hysteresis.turning_points(x, 1.0))]
    return hysteresis.summarize(pd.DataFrame(cycles), x, y, len(t), 8)


def test_hysteresis_separates_elastic_from_hysteretic():
    elastic, hysteretic = _loop_metrics(0.0), _loop_metrics(3.0)
    assert elastic["normalized_loop_area"] < 0.01
    assert hysteretic["normalized_loop_area"] > 0.2
    assert hysteretic["equivalent_damping_ratio"] > elastic["equivalent_damping_ratio"]


def test_hysteresis_reports_full_metric_set():
    res = hysteresis.analyze_hysteresis("CM-01", "temperature")
    assert res["n_metrics"] == len(hysteresis.METRIC_DESCRIPTIONS) >= 27
    assert res["metrics"]["n_cycles"] >= 2


# ----------------------------------------------------------------------------- quality
def test_quality_checks_find_injected_faults():
    assert quality.check_quality("SM-02")["flatline"]
    assert quality.check_quality("PZ-05")["step"]["size"] == pytest.approx(6.0, abs=1.5)
    assert len(quality.check_quality("IN-01")["spikes"]) == 3
    assert quality.check_quality("RG-01")["issues"] == []   # dry spells are not faults


# ----------------------------------------------------------------------------- health + RCA
EXPECTED_CAUSE = {s: h for e in get_scenario().events for s, h in e.expected_cause.items()}
RESPONSE_SENSORS = data.list_sensor_ids(include_drivers=False)


def test_no_false_alarms_on_unaffected_instruments():
    for sid in RESPONSE_SENSORS:
        if sid not in EXPECTED_CAUSE:
            assert assess(sid)["status"] == "OK", sid


@pytest.mark.parametrize("sid", RESPONSE_SENSORS)
def test_rca_identifies_ground_truth_cause(sid):
    res = analyze_root_cause(sid)
    assert res["most_likely"] == EXPECTED_CAUSE.get(sid, "normal_load_response")


def test_rca_explains_drain_blockage_with_seepage_evidence():
    res = analyze_root_cause("PZ-03")
    assert res["status"] == "ALERT"
    assert any(e["name"] == "pressure_up_seepage_down" for e in res["evidence"])


# ----------------------------------------------------------------------------- conformal
def test_adaptive_cqr_reaches_target_coverage():
    res = evaluate_cqr("PZ-03")
    assert res["cqr_adaptive"]["coverage"] >= 0.85
    assert res["cqr_adaptive"]["coverage"] > res["quantile_regression"]["coverage"]
