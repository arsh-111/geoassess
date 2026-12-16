"""v0.6 Phase 2 scenario data: design envelopes, TARP plans and TARP truth (tarp-escalation
skill), plus the guarantee that nothing generated before Phase 2 changed."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from sensorsense.contracts.catalog import ASSET_TYPES
from sensorsense.contracts.schemas import DesignEnvelopeCreate, TarpPlanCreate
from sensorsense.scenario import tarp
from sensorsense.scenario.registry import get_template

from .scenario_helpers import SEED, generated
from .snapshot_tool import SNAPSHOT_FILE, asset_snapshot

H = pd.Timedelta(hours=1)
D = pd.Timedelta(days=1)
LEVEL_ORDER = ["Green", "Amber", "Red", "Black"]
STORM_WINDOW = (-1, 14)      # days around the environmental extreme with no crossing allowed
_INPUTS: dict[str, dict] = {}


def inputs(asset_type: str) -> dict:
    if asset_type not in _INPUTS:
        _INPUTS[asset_type] = get_template(asset_type).tarp_inputs(SEED)
    return _INPUTS[asset_type]


def _structural(asset):
    return [e for e in asset.events if e.category == "structural"]


def _affected(asset) -> set[str]:
    return {c for e in _structural(asset) for c in e.expected_cause}


def _load(asset_type: str, envelope: dict, inp: dict, design: bool = False):
    if envelope["basis"] != "load":
        return None
    return inp["design_loads" if design else "loads"][envelope["load_driver"]]


# =========================================================================== evaluator
def _hours(n: int) -> pd.DatetimeIndex:
    return pd.date_range("2026-01-01", periods=n, freq="h")


def _plan(*levels) -> dict:
    out = [{"name": "Green", "rank": 0, "triggers": []}]
    for rank, trig in enumerate(levels, start=1):
        out.append({"name": LEVEL_ORDER[rank], "rank": rank, "triggers": trig})
    return {"levels": out}


def _value(op: str, thr: float, p: float = 0.0, basis: str = "reading") -> dict:
    return {"kind": "value", "basis": basis, "operator": op, "threshold": thr,
            "window_days": None, "persistence_hours": p}


def test_ls_rate_is_the_least_squares_slope_over_the_inclusive_window():
    t = _hours(24 * 5)
    rng = np.random.default_rng(0)
    y = 0.5 * np.arange(len(t)) / 24 + rng.normal(0, 0.1, len(t))
    rate = tarp.ls_rate(t, y, 2.0)
    assert np.isnan(rate[:48]).all() and np.isfinite(rate[48:]).all()   # window fully covered
    for k in (48, 70, len(t) - 1):
        days = np.arange(k - 48, k + 1) / 24.0                            # 49 readings
        assert rate[k] == pytest.approx(np.polyfit(days, y[k - 48:k + 1], 1)[0], abs=1e-9)


def test_ls_rate_irregular_readings_and_minimum_count():
    t = pd.DatetimeIndex(["2026-01-01", "2026-01-11", "2026-01-31", "2026-02-10", "2026-03-12"])
    y = np.array([0.0, 1.0, 3.0, 4.0, 6.0])
    rate = tarp.ls_rate(t, y, 30.0)
    assert np.isnan(rate[:2]).all()                 # window not covered yet
    days = np.array([0.0, 10.0, 30.0])
    assert rate[2] == pytest.approx(np.polyfit(days, y[:3], 1)[0])
    assert np.isnan(rate[4])                        # only 2 readings in [t - 30 d, t]


def test_persistence_counts_hours_from_the_start_of_the_run():
    t = _hours(20)
    v = np.zeros(20)
    v[3:8] = 10.0          # 5 readings = 4 h
    v[10:17] = 10.0        # 7 readings = 6 h
    _, cr = tarp.evaluate_plan(_plan([_value(">=", 5.0, p=6)]), t, v)
    assert [(c["at"], c["to_level"]) for c in cr][0] == (t[16], "Amber")
    _, cr0 = tarp.evaluate_plan(_plan([_value(">=", 5.0, p=0)]), t, v)
    assert cr0[0]["at"] == t[3]


def test_escalation_skips_levels_and_de_escalation_has_hysteresis():
    t = _hours(40)
    v = np.zeros(40)
    v[5:20] = 30.0                         # both levels at once
    v[20:22] = 0.0
    v[22:24] = 30.0                        # brief relapse: clear run restarts
    plan = _plan([_value(">=", 10.0, p=2)], [_value(">=", 20.0, p=2)])
    level, cr = tarp.evaluate_plan(plan, t, v)
    steps = [(c["at"], c["from_level"], c["to_level"]) for c in cr]
    assert steps[0] == (t[7], "Green", "Red")                   # one crossing, Amber skipped
    # clear from t[24]: Red needs 2 h clear -> t[26]; Amber is then also clear -> Green
    assert steps[1] == (t[26], "Red", "Green")
    assert level[25] == 2 and level[26] == 0


def test_envelope_margin_interpolates_and_is_not_covered_outside():
    t = _hours(48)
    env = {"basis": "time", "points": [
        {"x": t[0], "expected": 0.0, "lower": -1.0, "upper": 1.0},
        {"x": t[24], "expected": 10.0, "lower": 9.0, "upper": 11.0}]}
    v = np.full(48, 5.0)
    m = tarp.envelope_margin(env, t, v)
    assert m[12] == pytest.approx(1.0)      # expected 5 at t[12], band +-1
    assert m[0] == pytest.approx(-4.0)      # 5 is 4 above upper=1
    assert np.isnan(m[25:]).all()           # beyond the last point: not covered
    load_env = {"basis": "load", "points": [
        {"x": 0.0, "expected": 0.0, "lower": -1.0, "upper": 1.0},
        {"x": 10.0, "expected": 10.0, "lower": 9.0, "upper": 11.0}]}
    ml = tarp.envelope_margin(load_env, t[:3], np.array([3.0, 3.0, 3.0]),
                              load=np.array([3.0, 8.0, 12.0]))
    assert ml[0] == pytest.approx(1.0) and ml[1] == pytest.approx(-4.0) and np.isnan(ml[2])
    plan = _plan([_value("<=", -2.0, basis="envelope_margin")])
    _, cr = tarp.evaluate_plan(plan, t, v, envelope=env)
    assert cr[0]["at"] == t[0] and cr[-1]["to_level"] == "Green"


# =========================================================================== plans
@pytest.mark.parametrize("asset_type", ASSET_TYPES)
def test_plans_and_envelopes_validate_and_cover_the_incidents(asset_type):
    asset, _ = generated(asset_type)
    plans, envs, truth = asset.tarp_plans, asset.design_envelopes, asset.tarp_truth
    assert len(plans) >= 3 and set(plans) == set(envs) == set(truth)
    codes = {s.code for s in asset.sensors}
    assert set(plans) <= codes
    assert _affected(asset) <= set(plans), "every instrument of a structural incident"
    controls = set(plans) - _affected(asset)
    assert controls, "at least one negative control"
    rate = 0
    for code, plan in plans.items():
        TarpPlanCreate.model_validate(plan)
        DesignEnvelopeCreate.model_validate(envs[code])
        names = [lv["name"] for lv in sorted(plan["levels"], key=lambda lv: lv["rank"])]
        assert names == LEVEL_ORDER[:len(names)] and len(names) >= 3
        assert [lv["rank"] for lv in plan["levels"]] == list(range(len(names)))
        for lv in plan["levels"][1:]:
            assert lv["triggers"] and lv["required_actions"] and lv["responsible_role"]
            assert lv["response_time_h"] and lv["escalation_chain"]
            for trig in lv["triggers"]:
                if trig["kind"] == "rate":
                    rate += 1
                    assert trig["window_days"] > 0
        times = sorted(_xs(envs[code]))
        assert times == _xs(envs[code])
        for p in envs[code]["points"]:
            assert p["lower"] <= p["expected"] <= p["upper"]
    assert rate >= 1, "at least one rate trigger per asset"
    if asset_type == "dam":
        assert any(e["basis"] == "load" and e["load_driver"] == "water_level"
                   for e in envs.values())


def _xs(env):
    return [tarp._x(p["x"]) for p in env["points"]]


@pytest.mark.parametrize("asset_type", ASSET_TYPES)
def test_truth_matches_reference_evaluation_of_the_true_signal(asset_type):
    asset, _ = generated(asset_type)
    inp = inputs(asset_type)
    for code, plan in asset.tarp_plans.items():
        env = asset.design_envelopes[code]
        _, cr = tarp.evaluate_plan(plan, inp["times"][code], inp["true"][code], env,
                                   _load(asset_type, env, inp))
        got = [(c["at"], c["from_level"], c["to_level"]) for c in asset.tarp_truth[code]]
        assert got == [(c["at"], c["from_level"], c["to_level"]) for c in cr], code


@pytest.mark.parametrize("asset_type", ASSET_TYPES)
def test_truth_escalations_hold_independently(asset_type):
    """Independent check of each escalation: the firing trigger's raw condition holds at
    every reading of its persistence window, and not yet one reading earlier."""
    asset, _ = generated(asset_type)
    inp = inputs(asset_type)
    order = {n: i for i, n in enumerate(LEVEL_ORDER)}
    for code, crossings in asset.tarp_truth.items():
        ts, true = inp["times"][code], np.asarray(inp["true"][code])
        env = asset.design_envelopes[code]
        load = _load(asset_type, env, inp)
        levels = {lv["name"]: lv for lv in asset.tarp_plans[code]["levels"]}
        for c in crossings:
            if order[c["to_level"]] <= order[c["from_level"]]:
                continue
            k = int(ts.get_loc(c["at"]))
            assert c["value"] == pytest.approx(true[k], abs=1e-3)
            ok = False
            for trig in levels[c["to_level"]]["triggers"]:
                p = float(trig["persistence_hours"])
                win = np.flatnonzero((ts >= c["at"] - p * H) & (ts <= c["at"]))
                if all(_raw(trig, ts, true, j, env, load) for j in win) and \
                        (ts[win[0]] - ts[0]) >= p * H and \
                        not (k > 0 and _held(trig, ts, true, k - 1, env, load)):
                    ok = True
            assert ok, (code, c)


def _raw(trig, ts, v, j, env, load) -> bool:
    if trig["kind"] == "rate":
        w = trig["window_days"]
        sel = (ts >= ts[j] - w * D) & (ts <= ts[j])
        if ts[j] - w * D < ts[0] or sel.sum() < 3:
            return False
        days = np.asarray((ts[sel] - ts[0]) / D, dtype=float)
        x = np.polyfit(days, v[sel], 1)[0]
    elif trig["basis"] == "envelope_margin":
        x = tarp.envelope_margin(env, ts[j:j + 1], v[j:j + 1],
                                 None if load is None else load[j:j + 1])[0]
        if np.isnan(x):
            return False
    else:
        x = v[j]
    return bool(x >= trig["threshold"] if trig["operator"] == ">=" else x <= trig["threshold"])


def _held(trig, ts, v, k, env, load) -> bool:
    p = float(trig["persistence_hours"])
    win = np.flatnonzero((ts >= ts[k] - p * H) & (ts <= ts[k]))
    return (ts[k] - ts[0]) >= p * H and all(_raw(trig, ts, v, j, env, load) for j in win)


@pytest.mark.parametrize("asset_type", ASSET_TYPES)
def test_truth_is_attributed_after_the_incident_onset(asset_type):
    asset, _ = generated(asset_type)
    events = {e.event_id: e for e in _structural(asset)}
    affected = _affected(asset)
    crossed = set()
    for code, crossings in asset.tarp_truth.items():
        assert [c["at"] for c in crossings] == sorted(c["at"] for c in crossings)
        for c in crossings:
            assert c["event_id"] in events, (code, c)
            ev = events[c["event_id"]]
            assert c["at"] >= ev.sensor_onsets.get(code, ev.start)
            crossed.add(code)
    assert len(crossed & affected) >= 3


# =========================================================================== storm control
@pytest.mark.parametrize("asset_type", ASSET_TYPES)
def test_storm_produces_no_crossing(asset_type):
    asset, _ = generated(asset_type)
    inp = inputs(asset_type)
    # 1. the design case (same loads, extreme storm included, no incident) stays Green
    for code, plan in asset.tarp_plans.items():
        env = asset.design_envelopes[code]
        level, cr = tarp.evaluate_plan(plan, inp["times"][code], inp["design"][code], env,
                                       _load(asset_type, env, inp, design=True))
        assert cr == [] and not level.any(), code
    # 2. negative controls stay Green (recorded as empty truth)
    for code in set(asset.tarp_plans) - _affected(asset):
        assert asset.tarp_truth[code] == [], code
    # 3. no crossing at all around the environmental extreme
    storms = [e for e in asset.events if e.category == "environmental"]
    assert storms
    for ev in storms:
        lo, hi = ev.start + STORM_WINDOW[0] * D, ev.start + STORM_WINDOW[1] * D
        hits = [(code, c["at"]) for code, cr in asset.tarp_truth.items() for c in cr
                if lo <= c["at"] <= hi]
        assert hits == [], hits


# =========================================================================== determinism
def test_tarp_data_deterministic_per_seed():
    for asset_type in ("dam", "mine"):
        asset, _ = generated(asset_type)
        again = get_template(asset_type).generate(name="", origin=None, seed=SEED)
        assert again.tarp_plans == asset.tarp_plans
        assert again.design_envelopes == asset.design_envelopes
        assert again.tarp_truth == asset.tarp_truth
    other = get_template("dam").generate(name="", origin=None, seed=SEED + 1)
    assert other.design_envelopes != generated("dam")[0].design_envelopes


# =========================================================================== no regression
@pytest.mark.parametrize("asset_type", ASSET_TYPES)
def test_everything_generated_before_phase_2_is_unchanged(asset_type):
    """Readings, sensors, events, lags, reduction data and BIM hash exactly as before the
    TARP data was added (snapshot taken from the committed Phase 1 code, seed 7)."""
    snaps = json.loads(SNAPSHOT_FILE.read_text())
    if asset_type not in snaps:
        pytest.skip(f"{asset_type} was added after the snapshot (v0.8); nothing to compare")
    asset, _ = generated(asset_type)
    snap = snaps[asset_type]
    now = asset_snapshot(asset)
    assert {k: now.get(k) for k in snap} == snap
