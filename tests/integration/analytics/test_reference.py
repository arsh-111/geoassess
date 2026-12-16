"""Round 3: cross-validated MSPC inputs / limits and the rolling guarded reference."""

import numpy as np
import pandas as pd
from scipy.signal import lfilter

from sensorsense.analytics import baseline, behaviour
from sensorsense.contracts import schemas


def _autocorrelated(n: int, p: int = 6, seed: int = 0, phi: float = 0.9) -> np.ndarray:
    """Two shared slow factors plus an independent slow wander per sensor (daily AR(1); the
    synthetic residuals have phi ~ 0.97, a ~40 day time constant)."""
    rng = np.random.default_rng(seed)
    latent = lfilter([1.0], [1.0, -phi], rng.normal(size=(n, 2)), axis=0)
    wander = lfilter([1.0], [1.0, -phi], rng.normal(0, 0.4, size=(n, p)), axis=0)
    return latent @ rng.normal(size=(2, p)) * 0.5 + wander + 0.2 * rng.normal(size=(n, p))


def _codes(p: int = 6) -> list[str]:
    return [f"S{i}" for i in range(p)]


def test_cv_limits_hold_out_of_sample_where_in_sample_limits_do_not():
    """The diagnosis in numbers: with autocorrelated residuals, in-sample PCA limits are far
    too tight for new data from the same process; cross-validated limits are not."""
    X = _autocorrelated(4000, seed=1, phi=0.97)
    ref, new = X[:365], X[365:]
    cv = behaviour.fit_mspc(_codes(), ref)
    ins = behaviour.fit_mspc(_codes(), ref, folds=0)
    t2, spe = cv.stats(new)
    t2_i, spe_i = ins.stats(new)
    out_cv = np.mean((t2 > cv.t2_limit) | (spe > cv.spe_limit))
    out_in = np.mean((t2_i > ins.t2_limit) | (spe_i > ins.spe_limit))
    assert cv.spe_limit > ins.spe_limit
    assert out_cv < out_in
    assert out_cv < 0.25


def test_cv_residuals_are_out_of_sample_inside_the_reference(dam):
    ad, _ = dam
    fit = baseline.fit_baseline(ad, "PZ-01")
    cv = baseline.cv_residuals(ad, "PZ-01")
    resid = fit.frame["residual"]
    after = resid.index > fit.reference_end
    assert np.allclose(cv[after], resid[after])           # live residuals unchanged
    inside = ~after
    rms = lambda v: float(np.sqrt(np.mean(np.square(v))))  # noqa: E731
    # in-sample residuals are optimistic; CV ones are closer to the live ones
    assert rms(cv[inside]) > 1.2 * rms(resid[inside])
    live = rms(resid[after])
    assert abs(np.log(live / rms(cv[inside]))) < abs(np.log(live / rms(resid[inside])))


def _rolling(X, cell_ok=None, day_known=None, **kw):
    n, p = X.shape
    cell_ok = np.ones((n, p), dtype=bool) if cell_ok is None else cell_ok
    day_known = np.full(n, np.inf) if day_known is None else day_known
    initial = behaviour.fit_mspc(_codes(p), X[:365])
    return behaviour.rolling_reference(_codes(p), X, cell_ok, day_known, initial, 365, **kw)


def test_guard_excludes_an_injected_alert_period_from_the_reference():
    X = _autocorrelated(900, seed=2)
    X[400:460, 2] += 8.0                              # an incident on S2 ...
    day_known = np.full(len(X), np.inf)
    day_known[400:460] = 470                          # ... warned about on day 470
    refits = _rolling(X, day_known=day_known, window=200, every=30, guard=30)
    after = [r for r in refits if r.status == "refit" and r.at > 470 and r.window[0] < 460]
    before = [r for r in refits if r.status == "refit" and r.at <= 470 and r.window[1] > 400]
    assert after and before
    for r in after:                                   # known by the refit -> excluded
        assert not np.isin(np.arange(400, 460), r.rows).any()
        assert r.days_excluded >= 1
    # causal: a refit before the warning was raised could not know about it
    assert any(np.isin(np.arange(400, 460), r.rows).any() for r in before)

    # cell-level guard (health ALERT on S2 only): the day stays, the S2 values do not count
    cell_ok = np.ones(X.shape, dtype=bool)
    cell_ok[400:460, 2] = False
    guarded = _rolling(X, cell_ok=cell_ok, window=200, every=30, guard=30)
    plain = _rolling(X, window=200, every=30, guard=30)
    g = next(r for r in guarded if r.status == "refit" and r.window[0] < 400 < r.window[1] - 60)
    p_ = next(r for r in plain if r.at == g.at)
    assert len(g.rows) == len(p_.rows) == 200
    assert g.cells_excluded == 60
    assert g.model.cov[2, 2] < 0.5 * p_.model.cov[2, 2]   # the +8 offset was not learnt


def _ramp_flags(guard: int) -> tuple[float, list[dict]]:
    X = _autocorrelated(900, seed=3)
    sd = X[:365, 2].std()
    X[:, 2] += np.clip((np.arange(len(X)) - 500) / 200.0, 0, None) * 5 * sd   # 0 -> 5 sd
    refits = _rolling(X, window=365, every=30, guard=guard)
    row_sets = [frozenset()] * len(X)
    tr = behaviour._track(refits, X, row_sets, _codes())
    flagged = np.mean(tr["out"][600:800])
    days = pd.date_range("2024-01-01", periods=len(X), freq="D")
    drift = behaviour.slow_drift(_codes(), days, X, np.ones(X.shape, dtype=bool),
                                 np.arange(365), list(range(365, len(X), 30)))
    return float(flagged), drift


def test_guard_band_prevents_absorbing_a_slow_ramp_and_slow_drift_flags_it():
    with_band, drift = _ramp_flags(guard=60)
    no_band, _ = _ramp_flags(guard=0)
    # without the guard band the window learns the ramp as it happens (measured: 0.77 of
    # the ramp days 600-800 out of control with G = 60, 0.23 with G = 0)
    assert with_band > no_band + 0.3
    assert with_band >= 0.6
    # the frozen-reference drift indicator flags the ramping sensor, and only it
    assert [d["sensor_code"] for d in drift] == ["S2"]
    since = pd.Timestamp(drift[0]["since"]).tz_convert(None)
    days = pd.date_range("2024-01-01", periods=900, freq="D")
    assert days[500] < since < days[800]          # while the ramp is still going


def test_rolling_reference_is_deterministic():
    X = _autocorrelated(800, seed=4)
    cell_ok = np.ones(X.shape, dtype=bool)
    cell_ok[500:520, 1] = False
    a = _rolling(X, cell_ok=cell_ok)
    b = _rolling(X, cell_ok=cell_ok)
    assert [r.at for r in a] == [r.at for r in b]
    for ra, rb in zip(a, b, strict=True):
        assert ra.model.t2_limit == rb.model.t2_limit
        assert ra.model.spe_limit == rb.model.spe_limit
        assert np.array_equal(ra.model.loadings, rb.model.loadings)


def test_dam_rolling_reference_self_monitoring(dam, dam_behaviour):
    """Dev seed 7 (W 365, U 30, G 60): 10 refits, none falls back; the guard keeps the
    warning and ALERT periods out; MSPC in control on guard-clean days."""
    pol = dam_behaviour["reference_policy"]
    assert pol["policy"] == "rolling" and pol["refits"] == 10
    assert pol["refits_kept_previous"] == 0
    ex = pol["excluded_post_reference_days"]
    assert ex["early_warning"] > 100 and ex["health_alert"] > 100
    assert sum(h["days_excluded"] > 0 for h in pol["history"]) >= 3
    m = dam_behaviour["mspc_exceedance"]
    assert m["clean_days"] > 90
    assert m["clean_t2_share"] <= 0.05 and m["clean_spe_share"] <= 0.05
    assert m["frozen"]["clean_spe_share"] <= 0.05
    mh = dam_behaviour["model_health"]
    assert pd.Timestamp(mh["reference_start"]) == pd.Timestamp(pol["reference_start"])
    assert any("refits" in n for n in mh["notes"])
    # drain-blockage sensors drift away from the frozen first-year reference
    assert {"PZ-03", "SW-01"} <= {d["sensor_code"] for d in dam_behaviour["slow_drift"]}


def test_dam_behaviour_is_deterministic_and_frozen_policy_valid(dam_behaviour):
    from sensorsense.validation.analytics import generate

    ad, _ = generate("dam", 7)
    again = behaviour.assess(ad)
    for key in ("warnings", "reference_policy", "slow_drift", "mspc_exceedance",
                "model_health", "transitions"):
        assert again[key] == dam_behaviour[key], key
    frozen = behaviour.assess(ad, reference="frozen")
    schemas.BehaviourAssessment.model_validate(frozen)
    assert frozen["reference_policy"]["policy"] == "frozen"
    assert frozen["reference_policy"]["refits"] == 0
