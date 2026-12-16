"""Dam analytics validated against the scenario's ground truth (ported from the legacy
tests/test_analytics.py and tests/test_core.py to the asset-aware API).

Uses the real dam template from ``sensorsense.scenario.registry`` (seed 7, the development
seed): pure analytics on the generated asset, and tools/agent on the same asset stored in a
temporary database.
"""

from __future__ import annotations

import os

import numpy as np
import pandas as pd
import pytest

from sensorsense.analytics import changepoint, hysteresis, lag, quality
from sensorsense.analytics.accessor import AssetData
from sensorsense.analytics.conformal import evaluate_cqr
from sensorsense.analytics.health import assess
from sensorsense.analytics.rca import analyze_root_cause

registry = pytest.importorskip("sensorsense.scenario.registry")
DEV_SEED = 7


@pytest.fixture(scope="module")
def gen():
    return registry.get_template("dam").generate(name="Dam", origin=None, seed=DEV_SEED)


@pytest.fixture(scope="module")
def ad(gen):
    return AssetData.from_generated(gen, "dam")


@pytest.fixture(scope="module")
def expected(ad):
    return {c: h for e in ad.events for c, h in e.expected_cause.items()}


# ----------------------------------------------------------------------------- scenario
def test_dam_asset_shape(ad):
    assert ad.driver_sensors == {"rainfall": "RG-01", "water_level": "RL-01",
                                 "temperature": "AT-01"}
    # 15 since v0.4 (erosion precursor chain SM-03, SW-02, PZ-06; scenario-engineer R8)
    # 17 since v0.6 (reduction layer: VW-01 vibrating-wire gauge, IP-01 traversing
    # inclinometer); BP-01 is a driver instrument but not a load driver (compensation input)
    assert len(ad.list_codes(include_drivers=False)) == 17
    assert {"SM-03", "SW-02", "PZ-06", "VW-01", "IP-01", "BP-01"} <= set(ad.sensors)
    gap = ad.get_series("GN-01")
    assert len(gap) < len(ad.get_series("PZ-01"))            # EV-GAP: missing rows


# ----------------------------------------------------------------------------- lag
@pytest.mark.parametrize("code", ["PZ-03", "PZ-05", "SM-01", "SM-02"])
def test_rainfall_lag_recovered(ad, gen, code):
    res = lag.analyze_lag(ad, code, "rainfall")
    assert res["accepted"]
    assert res["lag_hours"] == pytest.approx(gen.true_lag_hours[(code, "rainfall")], abs=1.0)


@pytest.mark.parametrize("code", ["PZ-01", "PZ-02", "PZ-03", "SW-01"])
def test_water_level_lag_recovered_at_daily_resolution(ad, gen, code):
    truth = gen.true_lag_hours[(code, "water_level")]
    res = lag.analyze_lag(ad, code, "water_level")
    assert res["accepted"] and res["resolution"] == "D"
    assert abs(res["lag_hours"] - truth) <= max(24.0, 0.25 * truth) + 24.0


def test_weak_signal_is_reported_inconclusive(ad):
    """PZ-02 barely responds to rain; the methods disagree and no lag is claimed."""
    res = lag.analyze_lag(ad, "PZ-02", "rainfall")
    assert not res["accepted"] and res["lag_hours"] is None


def test_consensus_rule():
    assert lag.consensus({"a": 10, "b": 11, "c": 10, "d": 40})["accepted"]
    assert not lag.consensus({"a": 1, "b": 20, "c": 40, "d": 60})["accepted"]


def test_lag_rejects_unmeasured_driver(ad):
    with pytest.raises(ValueError, match="does not measure"):
        lag.analyze_lag(ad, "PZ-01", "traffic")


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


def test_calibration_step_located_in_residual(ad):
    offset = next(e for e in ad.events if e.event_id == "EV-OFFSET")
    from sensorsense.analytics.health import get_baseline

    fit = get_baseline(ad, "PZ-05")
    cps = changepoint.detect_changepoints(fit.frame["residual"], "level",
                                          sigma=fit.residual_sigma,
                                          rho=fit.residual_rho)["changepoints"]
    assert any(abs(pd.Timestamp(c) - offset.start.normalize()) <= pd.Timedelta(days=1)
               for c in cps)


# ----------------------------------------------------------------------------- hysteresis
def _play(x: np.ndarray, width: float) -> np.ndarray:
    """Backlash (play) operator: output follows input only once it moves width/2 away."""
    y = np.empty_like(x)
    y[0] = x[0]
    for i in range(1, len(x)):
        y[i] = min(max(y[i - 1], x[i] - width / 2), x[i] + width / 2)
    return y


def _loop_metrics(width: float) -> dict:
    t = np.arange(800)
    x = 5 * np.sin(2 * np.pi * t / 200)
    y = _play(x, width)
    idx = pd.date_range("2025-01-01", periods=len(t), freq="D")
    cycles = [hysteresis.cycle_metrics(x, y, idx, c) for c in
              hysteresis.split_cycles(hysteresis.turning_points(x, 1.0))]
    return hysteresis.summarize(pd.DataFrame(cycles), x, y, len(t), 8)


def test_hysteresis_separates_elastic_from_hysteretic():
    elastic, hysteretic = _loop_metrics(0.0), _loop_metrics(3.0)
    assert elastic["normalized_loop_area"] < 0.01
    assert hysteretic["normalized_loop_area"] > 0.2
    assert hysteretic["equivalent_damping_ratio"] > elastic["equivalent_damping_ratio"]


def test_hysteresis_reports_full_metric_set(ad):
    res = hysteresis.analyze_hysteresis(ad, "CM-01", "temperature")
    assert res["n_metrics"] == len(hysteresis.METRIC_DESCRIPTIONS) >= 27
    assert res["metrics"]["n_cycles"] >= 2


# ----------------------------------------------------------------------------- quality
def test_quality_checks_find_injected_faults(ad):
    assert quality.check_quality(ad, "SM-02")["flatline"]
    assert quality.check_quality(ad, "PZ-05")["step"]["size"] == pytest.approx(6.0, abs=1.5)
    assert len(quality.check_quality(ad, "IN-01")["spikes"]) == 3
    assert quality.check_quality(ad, "RG-01")["issues"] == []   # dry spells are not faults


# ----------------------------------------------------------------------------- health + RCA
def test_no_false_alarms_on_unaffected_instruments(ad, expected):
    for code in ad.list_codes(include_drivers=False):
        if code not in expected:
            assert assess(ad, code)["status"] == "OK", code


def test_rca_identifies_ground_truth_cause_for_every_instrument(ad, expected):
    wrong = {}
    for code in ad.list_codes(include_drivers=False):
        got = analyze_root_cause(ad, code)["most_likely"]
        if got != expected.get(code, "normal_load_response"):
            wrong[code] = got
    assert not wrong


def test_rca_explains_drain_blockage_with_seepage_evidence(ad):
    res = analyze_root_cause(ad, "PZ-03")
    assert res["status"] == "ALERT"
    assert any(e["name"] == "pressure_up_seepage_down" for e in res["evidence"])


# ----------------------------------------------------------------------------- conformal
def test_adaptive_cqr_reaches_target_coverage(ad):
    res = evaluate_cqr(ad, "PZ-03")
    assert res["cqr_adaptive"]["coverage"] >= 0.85
    assert res["cqr_adaptive"]["coverage"] > res["quantile_regression"]["coverage"]


# ----------------------------------------------------------------------------- tools + agent
@pytest.fixture(scope="module")
def dam_id(database):
    from sensorsense.contracts import schemas as s
    from sensorsense.services.assets import service as assets
    from sensorsense.services.assets import templates

    templates.set_provider(registry.get_template)
    old = os.environ.get("SENSORSENSE_DEMO_DAYS")
    os.environ["SENSORSENSE_DEMO_DAYS"] = "730"
    try:
        detail = assets.create_asset(s.AssetCreate(name="Ground Truth Dam", type="dam",
                                                   seed=DEV_SEED))
    finally:
        os.environ["SENSORSENSE_DEMO_DAYS"] = old or "420"
    return detail.id


def test_run_tool_rejects_unknown_tool_sensor_and_asset(dam_id):
    from sensorsense.assistant import tools

    assert "error" in tools.run_tool("rm_rf", {})
    assert "error" in tools.run_tool("health_check", {"asset_id": dam_id, "sensor_id": "XX-99"})
    assert "error" in tools.run_tool("health_check", {"asset_id": "nope", "sensor_id": "PZ-01"})
    assert "driver" in tools.run_tool("root_cause_analysis",
                                      {"asset_id": dam_id, "sensor_id": "RL-01"})["error"]
    assert "error" in tools.run_tool("analyze_lag", {"asset_id": dam_id, "sensor_id": "PZ-01",
                                                     "driver": "wind"})


def test_asset_status_tool_counts(dam_id, gen):
    from sensorsense.assistant import tools

    st = tools.run_tool("asset_status", {"asset_id": dam_id})
    assert sum(st["counts"].values()) == len(gen.sensors) and st["counts"]["ALERT"] >= 1


def test_agent_offline_routes_rca(dam_id, monkeypatch):
    from sensorsense.assistant import agent

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    out = agent.answer("Why is PZ-03 in alert?", asset_id=dam_id)
    assert out["mode"] == "offline"
    assert out["tool_calls"][0]["tool"] == "root_cause_analysis"
    assert "drain" in out["answer"].lower()


def test_agent_offline_routes_lag(dam_id, monkeypatch):
    from sensorsense.assistant import agent

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    out = agent.answer("How long does SM-02 lag rainfall?", asset_id=dam_id)
    assert out["tool_calls"][0] == {"tool": "analyze_lag",
                                   "args": {"asset_id": dam_id, "sensor_id": "SM-02",
                                            "driver": "rainfall"}}
    assert "20 h" in out["answer"]


def test_agent_offline_overview(dam_id, monkeypatch):
    from sensorsense.assistant import agent

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    out = agent.answer("Give me an overview of all sensors", asset_id=dam_id)
    assert out["tool_calls"][0]["tool"] == "asset_status"
    assert "ALERT" in out["answer"]


def test_rag_retrieves_relevant_doc():
    from sensorsense.research.rag import KnowledgeBase

    res = KnowledgeBase().search("what causes a slow rise in pore pressure drift")
    assert res and res[0]["source"] == "piezometer_guide.md"
