"""Every published entry point returns a dict that validates against its contract model."""

import json

from sensorsense.analytics import alerts, conformal, hysteresis, lag, synthesis
from sensorsense.contracts import schemas as s


def _roundtrip(obj):
    """Results must be plain JSON (what the backend stores and serves)."""
    return json.loads(json.dumps(obj))


def test_lag_result_contract(dam):
    ad, _ = dam
    r = lag.analyze_lag(ad, "PZ-02", "water_level")
    m = s.LagResult.model_validate(_roundtrip(r))
    assert m.confidence in ("high", "medium", "low", "none")
    assert m.correlogram is not None and len(m.correlogram.values) == len(m.correlogram.lags_hours)
    for meth in m.methods.values():
        assert meth.ci_low_hours <= meth.lag_hours <= meth.ci_high_hours
    if m.accepted:
        lo, hi = m.consensus_ci_hours
        assert lo <= m.lag_hours <= hi


def test_hysteresis_result_contract(dam):
    ad, _ = dam
    r = hysteresis.analyze_hysteresis(ad, "CM-01", "temperature")
    m = s.HysteresisResult.model_validate(_roundtrip(r))
    assert set(m.indices) == {"lloyd_hi", "zuecco_ratio", "normalized_area"}
    assert m.consensus is not None and m.consensus.direction in (
        "clockwise", "anticlockwise", "none", "mixed")


def test_forecast_contract(dam):
    ad, _ = dam
    r = conformal.forecast(ad, "PZ-01", 72)
    m = s.Forecast.model_validate(_roundtrip(r))
    assert len(m.points) == 12 and {x.name for x in m.members} == {
        "persistence", "seasonal_naive", "hst_baseline", "lightgbm"}
    for p in m.points:
        q = [p.quantiles[k] for k in ("0.05", "0.25", "0.50", "0.75", "0.95")]
        assert q == sorted(q) and p.lower == q[0] and p.upper == q[-1] and p.yhat == q[2]
    ev = m.evaluation
    assert 0.8 <= ev.coverage <= 1.0 and abs(sum(ev.pit_histogram) - 1) < 1e-6


def test_synthesis_contract(dam):
    ad, _ = dam
    r = synthesis.synthesize(ad, "PZ-02")
    m = s.AnalysisSynthesis.model_validate(_roundtrip(r))
    assert {c.check for c in m.checks} == {"lag_vs_hysteresis_phase",
                                            "lag_confidence_vs_forecast", "residual_whiteness",
                                            "forecast_calibration", "hysteresis_vs_model"}
    failed = sum(c.passed is False for c in m.checks)
    assert m.confidence == ("high" if failed == 0 else "medium" if failed == 1 else "low")


def test_alert_history_contract(dam):
    ad, _ = dam
    episodes = alerts.alert_history(ad)
    assert episodes
    ids = [s.AlertEpisode.model_validate(_roundtrip(e)).id for e in episodes]
    assert len(ids) == len(set(ids))
    assert all("acknowledged" not in e for e in episodes)
    sources = {e["source"] for e in episodes}
    assert {"health", "behaviour"} <= sources


def test_behaviour_contract(dam_behaviour):
    m = s.BehaviourAssessment.model_validate(_roundtrip(dam_behaviour))
    assert m.mspc.n_components >= 1 and len(m.mspc.t2) == len(m.mspc.timestamps)
    assert m.embeddings["pca"] and m.embeddings["umap"]
    assert len(m.tracks) == len(m.mspc.variables)
    assert all(len(t.clusters) == len(m.windows) for t in m.tracks)
