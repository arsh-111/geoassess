"""Unit tests of the method building blocks on synthetic inputs (fast)."""

import numpy as np
import pandas as pd
import pytest

from sensorsense.analytics import alerts, behaviour, hysteresis, lag, qra, synthesis
from sensorsense.analytics.umap_lite import UMAPLite


def test_quantile_regression_recovers_quantiles():
    rng = np.random.default_rng(0)
    x = rng.uniform(0, 10, 400)
    y = 2 * x + rng.normal(0, 1, 400)
    X = np.column_stack([np.ones_like(x), x])
    for tau, z in ((0.5, 0.0), (0.95, 1.645)):
        b = qra.quantile_regression(X, y, tau)
        assert abs(np.mean(y <= X @ b) - tau) < 0.01          # defining property of the LP
        assert abs((b[0] + 5 * b[1]) - (10 + z)) < 0.3          # close to the true quantile


def test_pit_and_evaluation_of_a_calibrated_forecast():
    rng = np.random.default_rng(1)
    y = rng.normal(0, 1, 4000)
    q = np.tile([-1.645, -0.674, 0.0, 0.674, 1.645], (len(y), 1))
    ev = qra.evaluate(q, y, q[:, 0], q[:, 4])
    assert abs(ev["coverage"] - 0.9) < 0.02
    assert max(abs(v - 0.1) for v in ev["pit_histogram"]) < 0.03
    for nominal, observed in ev["reliability"]:
        assert abs(nominal - observed) < 0.03


def test_hysteresis_indices_clockwise_loop():
    t = np.linspace(0, 2 * np.pi, 200)
    load = -np.cos(t)                                   # min -> max -> min
    resp = -np.cos(t) + 0.4 * np.sin(t)                 # response leads: rising branch above
    p = int(np.argmax(load))
    hi, ratio = hysteresis._indices(load[: p + 1], resp[: p + 1], load[p:], resp[p:],
                                    load, resp)
    assert hi > 0.1 and ratio > 1.05
    c = hysteresis.consensus({"lloyd_hi": hi, "zuecco_ratio": ratio, "normalized_area": 0.2},
                             24.0)
    assert c["hysteretic"] is True and c["direction"] == "clockwise"
    c = hysteresis.consensus({"lloyd_hi": 0.0, "zuecco_ratio": 1.0, "normalized_area": 0.0},
                             None)
    assert c["hysteretic"] is False and c["direction"] == "none"


def test_lag_bootstrap_interval_contains_true_lag():
    rng = np.random.default_rng(2)
    x = rng.normal(size=1500)
    y = np.roll(x, 5) + 0.5 * rng.normal(size=1500)
    boots = lag.block_bootstrap(x, y, lambda a, b: lag.ccf_lag(a, b, 20)["lag"], 50,
                                np.random.default_rng(0), n_target=100)
    assert len(boots) == 100
    lo, hi = np.quantile(boots, [0.05, 0.95])
    assert lo <= 5 <= hi
    cg = lag.correlogram(x, y, 20, 1.0)
    assert int(np.argmax(cg["values"])) == 5 and cg["significance"] > 0


def test_lag_grade():
    v = {"accepted": True, "agreeing_methods": ["a", "b", "c", "d"]}
    assert lag.grade(v, (4, 5), 4) == "high"
    assert lag.grade({**v, "agreeing_methods": ["a", "b", "c"]}, (4, 7), 4) == "medium"
    assert lag.grade(v, (0, 20), 4) == "low"
    assert lag.grade({"accepted": False, "agreeing_methods": []}, None, 4) == "none"


def test_mspc_reconstruction_and_limits():
    rng = np.random.default_rng(3)
    latent = rng.normal(size=(600, 2))
    X = latent @ rng.normal(size=(2, 6)) + 0.1 * rng.normal(size=(600, 6))
    model = behaviour.fit_mspc([f"S{i}" for i in range(6)], X)
    t2, spe = model.stats(X)
    assert np.mean(spe > model.spe_limit) <= 0.02
    faulty = X[:50].copy()
    faulty[:, 2] += 5.0                               # sensor fault on S2
    rbc = model.rbc(faulty)
    assert (np.argmax(rbc, axis=1) == 2).mean() > 0.9
    fixed = model.reconstruct(faulty, [2])
    assert np.abs(fixed[:, 2] - X[:50, 2]).mean() < 1.0
    assert np.allclose(fixed[:, [0, 1, 3, 4, 5]], faulty[:, [0, 1, 3, 4, 5]])


def test_umap_lite_is_deterministic_and_separates_clusters():
    rng = np.random.default_rng(4)
    A = np.vstack([rng.normal(0, 0.3, (80, 5)), rng.normal(4, 0.3, (80, 5))])
    e1 = UMAPLite(random_state=0).fit(A).embedding_
    e2 = UMAPLite(random_state=0).fit(A).embedding_
    assert np.allclose(e1, e2)
    gap = np.linalg.norm(e1[:80].mean(0) - e1[80:].mean(0))
    spread = e1[:80].std(0).mean() + e1[80:].std(0).mean()
    assert gap > 2 * spread
    new = UMAPLite(random_state=0).fit(A).transform(A[:5] + 0.01)
    assert new.shape == (5, 2) and np.isfinite(new).all()


def test_segments_merge_short_dips_and_split_levels():
    lv = np.array([0, 1, 1, 0, 1, 2, 2, 0, 0, 0, 0, 1])
    segs = alerts.segments(lv, gap=2)
    assert segs[0] == (1, 4, 1) and segs[1] == (5, 6, 2) and segs[-1] == (11, 11, 1)


def test_ljung_box_white_noise_vs_ar1():
    rng = np.random.default_rng(5)
    e = rng.normal(size=500)
    assert synthesis.ljung_box(e)[1] > 0.01
    ar = pd.Series(e).ewm(alpha=0.1).mean().to_numpy()
    assert synthesis.ljung_box(ar)[1] < 1e-6


def test_granger_vectorised_matches_explicit_ols():
    rng = np.random.default_rng(5)
    x = rng.normal(size=800)
    y = 0.6 * np.roll(x, 4) + 0.3 * rng.normal(size=800)
    L, p = 12, 3
    r = lag.granger_lag(x, y, L, ar_order=p)
    start = max(L, p)
    target = y[start:]
    own = np.column_stack([np.ones(len(target))]
                          + [y[start - k : len(y) - k] for k in range(1, p + 1)])

    def rss(d):
        c, *_ = np.linalg.lstsq(d, target, rcond=None)
        e = target - d @ c
        return float(e @ e)

    r0, dof = rss(own), len(target) - own.shape[1] - 1
    f = [(r0 - (r1 := rss(np.column_stack([own, x[start - k : len(x) - k]])))) / (r1 / dof)
         for k in range(L + 1)]
    assert r["lag"] == int(np.argmax(f)) == 4
    assert r["f_stat"] == pytest.approx(max(f), rel=1e-6)


def test_lag_bootstrap_counts_are_fixed(dam):
    ad, _ = dam
    res = lag.analyze_lag(ad, "PZ-01", "water_level")
    counts = {m: v.get("n_bootstrap") for m, v in res["methods"].items()}
    assert counts == lag.BOOT_N
    assert counts["ccf"] >= 100 and counts["granger"] >= 100
    # reproducible: a fresh computation gives the same intervals
    again = lag._analyze(ad, "PZ-01", "water_level")
    assert again["methods"] == res["methods"]
    assert again["consensus_ci_hours"] == res["consensus_ci_hours"]
