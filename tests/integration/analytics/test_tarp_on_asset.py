"""TARP evaluation on the synthetic dam: the statistical status and RCA scores are unchanged
by a plan."""

from __future__ import annotations

from sensorsense.analytics import health, rca, tarp
from sensorsense.analytics.accessor import AssetData
from sensorsense.contracts import schemas


def _copy(ad: AssetData, **kw) -> AssetData:
    return AssetData(ad.asset_id, ad.asset_type, ad.sensors.values(), ad._frames, ad.version,
                     ad.events, ad.true_lag_hours, known_changes=ad._known_changes,
                     reduction_meta=ad.reduction_meta, **kw)


def test_statistical_status_unchanged_by_a_plan(dam):
    dam, _gen = dam
    code = "PZ-03"
    s = dam.get_series(code)["value"]
    plan = tarp.default_plan(float(s.quantile(0.5)), float(s.max()) + 1, ">=", 24)
    env = {"basis": "time", "source": "test",
           "points": [{"x": str(dam.get_series(code)["timestamp"].iloc[0]), "expected": 0,
                       "lower": -1e6, "upper": 1e6},
                      {"x": str(dam.get_series(code)["timestamp"].iloc[-1]), "expected": 0,
                       "lower": -1e6, "upper": 1e6}]}
    plain, planned = _copy(dam), _copy(dam, tarp_plans={code: plan},
                                       design_envelopes={code: env})
    h0, h1 = health.assess(plain, code), health.assess(planned, code)
    assert h0["status"] == h1["status"] and h0["reasons"] == h1["reasons"]
    assert h0["residual_z_30d"] == h1["residual_z_30d"]
    design = tarp.design_signal(planned, code)
    assert tarp.design_signal(plain, code) is None
    assert design["level"] == "Amber" and design["envelope"] == "inside"
    merged = tarp.with_signals(h1, design)
    assert merged["statistical_signal"] == h0["status"] and merged["status"] == h0["status"]
    assert merged["design_signal"] is design
    schemas.Health.model_validate(merged)
    # RCA: the TARP crossing is an evidence line with no weights; scores are unchanged
    r0, r1 = rca.analyze_root_cause(plain, code), rca.analyze_root_cause(planned, code)
    assert [(h["hypothesis"], h["score"]) for h in r0["hypotheses"]] == \
        [(h["hypothesis"], h["score"]) for h in r1["hypotheses"]]
    lines = [e for e in r1["evidence"] if e["name"] == "design_tarp"]
    assert len(lines) == 1 and lines[0]["weights"] == {}
    assert lines[0]["finding"].startswith("Design TARP Amber since ")
    assert not [e for e in r0["evidence"] if e["name"] == "design_tarp"]
