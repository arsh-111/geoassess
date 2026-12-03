"""TARP / design envelope evaluation (v0.6 Phase 2) with hand-computed cases."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from sensorsense.analytics import health, rca, tarp
from sensorsense.analytics.accessor import AssetData
from sensorsense.contracts import schemas

T0 = pd.Timestamp("2026-01-01")


def hourly(values) -> pd.Series:
    return pd.Series(np.asarray(values, dtype=float),
                     index=pd.date_range(T0, periods=len(values), freq="h"))


def value_plan(amber=10.0, red=20.0, op=">=", p=0.0) -> dict:
    return tarp.default_plan(amber, red, op, p)


def at(h: float) -> str:
    return (T0 + pd.Timedelta(hours=h)).isoformat()


# --------------------------------------------------------------------------- value triggers
def test_value_trigger_escalates_and_deescalates_without_persistence():
    s = hourly([0, 5, 11, 12, 25, 9, 0])
    out = tarp.evaluate_tarp(value_plan(), s, unit="mm", sensor_code="X")
    xs = out["status"]["crossings"]
    assert [(c["at"], c["from_level"], c["to_level"]) for c in xs] == [
        (at(2), "Green", "Amber"), (at(4), "Amber", "Red"), (at(5), "Red", "Green")]
    assert xs[0]["trigger"] == "reading >= 10 mm (reading 11 mm)"
    assert xs[1]["value"] == 25.0
    assert out["timeline"]["rank"].tolist() == [0, 0, 1, 1, 2, 0, 0]
    st = schemas.TarpStatus.model_validate(out["status"])
    assert st.level == "Green" and st.rank == 0 and st.levels == ["Green", "Amber", "Red"]


def test_lower_limit_operator():
    s = hourly([0, -3, -12, -4])
    plan = value_plan(-10, -20, "<=")
    xs = tarp.evaluate_tarp(plan, s)["status"]["crossings"]
    assert [(c["at"], c["to_level"]) for c in xs] == [(at(2), "Amber"), (at(3), "Green")]


def test_skip_level_is_one_crossing():
    xs = tarp.evaluate_tarp(value_plan(), hourly([0, 30]))["status"]["crossings"]
    assert [(c["from_level"], c["to_level"]) for c in xs] == [("Green", "Red")]


# --------------------------------------------------------------------------- persistence
def test_persistence_ignores_a_short_spike_and_fires_after_the_period():
    # 2 h above Amber (spike) -> nothing; then above from hour 6: holds 3 h at hour 9
    s = hourly([0, 15, 15, 0, 0, 0, 15, 15, 15, 15, 15])
    out = tarp.evaluate_tarp(value_plan(p=3), s, unit="mm")
    xs = out["status"]["crossings"]
    assert len(xs) == 1 and xs[0]["at"] == at(9) and xs[0]["to_level"] == "Amber"
    assert "for 3 h" in xs[0]["trigger"]
    # the same series with 0 h persistence fires on the spike too
    xs0 = tarp.evaluate_tarp(value_plan(p=0), s)["status"]["crossings"]
    assert [c["at"] for c in xs0] == [at(1), at(3), at(6)]


def test_hysteresis_deescalation_needs_clear_period():
    # Amber from hour 3 (p = 2 h: above from hour 1); dips below at 5..6 (2 readings, only 1 h
    # clear) -> stays Amber; clear from hour 9: drop at hour 11 (2 h clear)
    s = hourly([0, 12, 12, 12, 12, 0, 0, 12, 12, 0, 0, 0, 0])
    out = tarp.evaluate_tarp(value_plan(p=2), s)
    xs = out["status"]["crossings"]
    assert [(c["at"], c["to_level"]) for c in xs] == [(at(3), "Amber"), (at(11), "Green")]
    assert xs[1]["trigger"] == "Amber conditions clear for 2 h"
    assert out["timeline"]["rank"].tolist() == [0, 0, 0, 1, 1, 1, 1, 1, 1, 1, 1, 0, 0]
    assert out["segments"][1] == {"start": at(3), "end": at(10), "level": "Amber", "rank": 1}


def test_drop_goes_to_the_level_that_still_holds():
    s = hourly([0, 25, 25, 15, 15, 15, 15])
    xs = tarp.evaluate_tarp(value_plan(p=1), s)["status"]["crossings"]
    # Red holds 1 h at hour 2 -> Green to Red; Red clear from hour 3 -> drop at hour 4 to Amber
    # (the Amber condition has held since hour 1, so Amber is the persistent level)
    assert [(c["at"], c["from_level"], c["to_level"]) for c in xs] == [
        (at(2), "Green", "Red"), (at(4), "Red", "Amber")]


# --------------------------------------------------------------------------- rate triggers
def test_rolling_slope_is_least_squares():
    t = pd.date_range(T0, periods=5, freq="D")
    v = np.array([0.0, 1.0, 1.0, 3.0, 5.0])
    slope = tarp.rolling_slope(tarp._ns(t), v, window_days=4.0)
    # window [0, 4] inclusive, all 5 points: slope = sum((x-2)(v-2)) / sum((x-2)^2) = 12 / 10
    assert slope[-1] == pytest.approx(1.2)
    # before day 4 the 4-day window is not covered by the record -> undefined
    assert np.isnan(slope[:4]).all()
    # 2-day window at day 3: x = 1, 2, 3, v = 1, 1, 3 -> slope = (-1 * -2/3 + 1 * 4/3) / 2 = 1
    assert tarp.rolling_slope(tarp._ns(t), v, window_days=2.0)[3] == pytest.approx(1.0)


def test_rate_trigger():
    # 0.1 mm/h = 2.4 mm/day from hour 48 on; window 1 d, Amber at >= 2 mm/day
    v = np.r_[np.zeros(48), 0.1 * np.arange(1, 49)]
    plan = {"levels": [{"name": "Green", "rank": 0},
                       {"name": "Amber", "rank": 1, "triggers": [
                           {"kind": "rate", "operator": ">=", "threshold": 2.0,
                            "window_days": 1.0}]}]}
    out = tarp.evaluate_tarp(plan, hourly(v), unit="mm")
    xs = out["status"]["crossings"]
    assert len(xs) == 1 and xs[0]["to_level"] == "Amber"
    # the crossing is at the first reading whose LS slope over [t - 24 h, t] reaches 2 mm/day
    # (checked against numpy's polyfit on the same 25 readings)
    t_ns = tarp._ns(hourly(v).index)
    slope = tarp.rolling_slope(t_ns, v, 1.0)
    first = int(np.flatnonzero(slope >= 2.0)[0])
    x = np.arange(first - 24, first + 1) / 24.0         # [t - 24 h, t]: 25 readings
    y = v[first - 24: first + 1]
    assert np.polyfit(x, y, 1)[0] == pytest.approx(slope[first])
    assert xs[0]["at"] == at(first)
    assert "rate >= 2 mm/day over 1 d" in xs[0]["trigger"]
    assert xs[0]["value"] == pytest.approx(slope[first], abs=1e-6)


# --------------------------------------------------------------------------- envelope
ENV_TIME = {"basis": "time", "source": "FEM run A",
            "points": [{"x": "2026-01-01", "expected": 0, "lower": -1, "upper": 1},
                       {"x": "2026-01-03", "expected": 10, "lower": 8, "upper": 12}]}


def test_envelope_interpolation_and_margins():
    # midday on day 2 = 3/4 of the way: expected 7.5, lower -1 + 0.75 * 9 = 5.75,
    # upper 1 + 0.75 * 11 = 9.25, half-width 1.75; 10.125 is 0.875 above = -0.5 half-widths
    e = tarp.evaluate_envelope(ENV_TIME, "2026-01-02T12:00", 10.125)
    assert e["covered"] and e["position"] == "above"
    assert e["expected"] == pytest.approx(7.5)
    assert e["lower"] == pytest.approx(5.75) and e["upper"] == pytest.approx(9.25)
    assert e["margin"] == pytest.approx(-0.875)
    assert e["margin_frac"] == pytest.approx(-0.5)
    inside = tarp.evaluate_envelope(ENV_TIME, "2026-01-02T00:00", 4.0)
    assert inside["position"] == "inside" and inside["margin"] == pytest.approx(0.5)


def test_envelope_not_covered_outside_range():
    e = tarp.evaluate_envelope(ENV_TIME, "2026-01-04", 50.0)
    assert not e["covered"] and e["position"] == "not_covered" and e["margin"] is None
    assert e["expected"] is None


def test_load_basis_envelope_and_margin_trigger():
    env = {"basis": "load", "load_driver": "water_level", "source": "FEM",
           "points": [{"x": 100, "expected": 10, "lower": 8, "upper": 12},
                      {"x": 110, "expected": 20, "lower": 18, "upper": 22}]}
    load = hourly([100, 105, 110, 115])
    vals = hourly([10, 16.5, 23, 30])
    frame = tarp.envelope_series(env, vals, load)
    assert frame["position"].tolist() == ["inside", "inside", "above", "not_covered"]
    # load 105 -> band 13..17: margin min(17 - 16.5, 16.5 - 13) = 0.5
    assert frame["margin"].iloc[1] == pytest.approx(0.5)
    plan = {"levels": [{"name": "Green", "rank": 0},
                       {"name": "Amber", "rank": 1, "triggers": [
                           {"kind": "value", "basis": "envelope_margin", "operator": "<=",
                            "threshold": 0.0}]}]}
    out = tarp.evaluate_tarp(plan, vals, envelope=env, load=load, unit="kPa")
    xs = out["status"]["crossings"]
    # hour 2 outside (margin -1) -> Amber; hour 3 not covered never fires -> back to Green
    assert [(c["at"], c["to_level"]) for c in xs] == [(at(2), "Amber"), (at(3), "Green")]
    assert xs[0]["value"] == pytest.approx(-1.0)
    st = out["status"]
    assert st["envelope"] == "not_covered" and st["envelope_margin"] is None
    schemas.TarpStatus.model_validate(st)
    schemas.DesignEnvelopeCreate.model_validate(env)


# --------------------------------------------------------------------------- data quality
def test_caveat_flag_and_crossing_never_suppressed():
    s = hourly([0, 0, 0, 15, 15, 0, 0, 0, 0, 15])
    faults = [(at(3), at(3), "spikes")]
    xs = tarp.evaluate_tarp(value_plan(), s, faults=faults)["status"]["crossings"]
    assert [c["at"] for c in xs] == [at(3), at(5), at(9)]        # all kept
    assert [c["data_quality_caveat"] for c in xs] == [True, False, False]


def test_step_fault_caveat_is_limited_to_two_days():
    s = hourly(np.r_[np.zeros(10), np.full(5, 15.0), np.zeros(70), np.full(3, 15.0)])
    faults = [{"kind": "step", "start": at(9), "end": None}]
    xs = tarp.evaluate_tarp(value_plan(), s, faults=faults)["status"]["crossings"]
    assert xs[0]["data_quality_caveat"] is True
    assert xs[-1]["at"] == at(85) and xs[-1]["data_quality_caveat"] is False


# --------------------------------------------------------------------------- plan helpers
def test_with_persistence_and_contract_models_accepted():
    plan = schemas.TarpPlanCreate.model_validate(value_plan(p=6))
    zero = tarp.with_persistence(plan, 0)
    assert all(t["persistence_hours"] == 0 for lv in zero["levels"] for t in lv["triggers"])
    out = tarp.evaluate_tarp(plan, hourly([0, 12]))
    assert out["status"]["crossings"] == []                   # 6 h persistence not reached


# --------------------------------------------------------------------------- asset level
def _copy(ad: AssetData, **kw) -> AssetData:
    return AssetData(ad.asset_id, ad.asset_type, ad.sensors.values(), ad._frames, ad.version,
                     ad.events, ad.true_lag_hours, known_changes=ad._known_changes,
                     reduction_meta=ad.reduction_meta, **kw)


def test_statistical_status_unchanged_by_a_plan(dam):
    dam, _gen = dam
    code = "PZ-03"
    s = dam.get_series(code)["value"]
    plan = value_plan(float(s.quantile(0.5)), float(s.max()) + 1, p=24)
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


def test_evidence_line_base_level():
    st = tarp.evaluate_tarp(value_plan(), hourly([0, 12, 0]))["status"]
    line = tarp.evidence_line(st, "mm")
    assert line.startswith("Design TARP Green (base level). 1 escalation(s)")
    assert tarp.evidence_line(None) is None


def test_n_of_m_persistence_tolerates_one_noisy_reading():
    # p = 4 h, above from hour 1 except hour 3. Strict: the run restarts at hour 4 and holds at
    # hour 8. 80 % of the 5 readings in [t - 4 h, t]: hour 4 has 3/5 (1, 2, 4), hour 5 has 4/5
    s = hourly([0, 12, 12, 0, 12, 12, 12, 12, 12, 12])
    strict = tarp.evaluate_tarp(value_plan(p=4), s)["status"]["crossings"]
    assert [c["at"] for c in strict] == [at(8)]
    loose = tarp.evaluate_tarp(value_plan(p=4), s, persistence_fraction=0.8)["status"]
    assert [c["at"] for c in loose["crossings"]] == [at(5)]
