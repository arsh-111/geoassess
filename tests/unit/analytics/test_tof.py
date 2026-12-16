"""Inverse-velocity time of failure (analytics/tof.py) and its TARP trigger."""

import numpy as np
import pandas as pd
import pytest

from sensorsense.analytics import tarp, tof

T0 = pd.Timestamp("2025-01-01", tz="UTC")


def fukuzono(days: float, tf: float, v0: float = 0.5, noise: float = 0.0, seed: int = 0):
    """Hourly displacement with v = v0 / (1 - t/tf): inverse velocity is linear, zero at tf."""
    idx = pd.date_range(T0, periods=int(days * 24), freq="h")
    t = (idx - T0) / pd.Timedelta(days=1)
    disp = -v0 * tf * np.log(1.0 - np.asarray(t) / tf)
    disp += np.random.default_rng(seed).normal(0, noise, len(t)) if noise else 0
    return pd.Series(disp, index=idx)


def test_exact_fukuzono_predicts_the_failure_time():
    s = fukuzono(days=40, tf=50)
    r = tof.analyse(s)
    for w in r["windows"]:
        assert w["status"] == "accelerating"
        assert w["days_to_failure"] == pytest.approx(10.0, abs=0.6), w
        assert w["r2"] > 0.95
    assert r["spread_days"] is not None and r["spread_days"] < 1.0
    assert len(r["caveats"]) >= 4


def test_hindcast_uses_only_the_data_until_at():
    s = fukuzono(days=40, tf=50)
    r = tof.analyse(s, windows=(7,), at=T0 + pd.Timedelta(days=30))
    assert r["as_of"].startswith("2025-01-31")
    assert r["windows"][0]["days_to_failure"] == pytest.approx(20.0, abs=1.0)


def test_constant_velocity_and_noise_do_not_predict():
    idx = pd.date_range(T0, periods=40 * 24, freq="h")
    linear = pd.Series(0.5 * np.arange(len(idx)) / 24, index=idx)
    assert all(w["status"] != "accelerating" for w in tof.analyse(linear)["windows"])
    flat = pd.Series(np.random.default_rng(1).normal(0, 0.3, len(idx)), index=idx)
    days = tof.rolling_tof(idx.as_unit("ns").asi8.astype(float), flat.to_numpy(), 14)
    assert np.isfinite(days).mean() < 0.05


def test_short_record_is_insufficient():
    s = fukuzono(days=3, tf=50)
    r = tof.analyse(s, windows=(14,))
    assert r["windows"][0]["status"] == "insufficient_data"
    assert tof.analyse(pd.Series(dtype=float))["as_of"] is None


def test_tarp_tof_trigger_fires_before_failure():
    s = fukuzono(days=45, tf=50, noise=0.05)
    plan = {"levels": [{"name": "Green", "rank": 0, "triggers": []},
                       {"name": "Black", "rank": 3, "triggers": [
                           {"kind": "tof", "operator": "<=", "threshold": 10,
                            "window_days": 7, "persistence_hours": 6}]}]}
    st = tarp.evaluate_tarp(plan, s, unit="mm")["status"]
    assert st["level"] == "Black"
    up = st["crossings"][0]
    assert "time to failure <= 10 d" in up["trigger"] and "predicted" in up["trigger"]
    at_days = (pd.Timestamp(up["at"]) - T0.tz_convert(None)) / pd.Timedelta(days=1)
    assert 37 <= at_days <= 43, at_days          # ~10 days before tf = 50
