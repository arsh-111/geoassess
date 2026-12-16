"""Adaptive scale + CUSUM early detection (analytics/adaptive.py) on hand-built residuals."""

import numpy as np
import pandas as pd

from sensorsense.analytics import adaptive

DAYS = pd.date_range("2025-01-01", periods=730, freq="D")


def _noise(seed=0, sigma=1.0):
    return pd.Series(np.random.default_rng(seed).normal(0, sigma, len(DAYS)), DAYS)


def test_quiet_series_never_alarms():
    f = adaptive.detect(_noise(), ref_sigma=1.0, start=DAYS[365])
    assert not f["alarm"].any()
    assert f["sigma"].between(0.8, 1.2).all()


def test_small_shift_detected_that_30_day_mean_rule_misses():
    r = _noise(1)
    onset = DAYS[500]
    r[r.index >= onset] += 1.5                         # 1.5 sigma persistent shift
    f = adaptive.detect(r, ref_sigma=1.0, start=DAYS[365])
    first = f.index[f["alarm"].to_numpy()][0]
    # a 1.5-sigma shift adds ~1.0 per day to the CUSUM (z - k): about H days to the alarm
    assert onset <= first <= onset + pd.Timedelta(days=adaptive.H + 10)
    # the health rule (30-day mean >= 3 sigma) never fires on a 1.5 sigma shift
    assert (r.rolling(30).mean().abs() < 3).loc[onset:].all()
    s = adaptive.summary(f, 1.0)
    assert s["alarm"] and s["direction"] == "up" and s["since"] is not None


def test_no_alarm_before_reference_end():
    r = _noise(2)
    r[:200] += 5
    f = adaptive.detect(r, ref_sigma=1.0, start=DAYS[365])
    assert not f.loc[:DAYS[365], "alarm"].any()


def test_scale_adapts_to_noisier_regime_out_of_sample():
    r = _noise(3)
    r[r.index >= DAYS[400]] *= 3                       # noise triples, no shift
    static_z = (r / 1.0).rolling(30).mean().abs()
    f = adaptive.detect(r, ref_sigma=1.0, start=DAYS[365])
    late = f.loc[DAYS[400] + pd.Timedelta(days=adaptive.WINDOW_DAYS + adaptive.GUARD_DAYS):]
    assert late["sigma"].between(2.4, 3.6).all()
    assert static_z.max() < 3                          # sanity: no static alarm either
    assert late["alarm"].sum() == 0


def test_reset_re_estimates_in_control_mean():
    r = _noise(4)
    end = DAYS[450]
    r[r.index >= end] += 4                             # regime offset after excavation ends
    no_reset = adaptive.detect(r, ref_sigma=1.0, start=DAYS[365])
    with_reset = adaptive.detect(r, ref_sigma=1.0, start=DAYS[365], resets=[end])
    assert no_reset["alarm"].any()
    assert not with_reset["alarm"].any()


def test_regime_resets_from_excavation():
    ex = pd.Series(np.r_[np.linspace(0, 30, 300), np.full(430, 30.0)], DAYS)
    resets = adaptive.regime_resets(pd.DataFrame({"excavation": ex}))
    assert len(resets) == 1 and DAYS[299] <= resets[0] <= DAYS[335]
    assert adaptive.regime_resets(pd.DataFrame({"rainfall": ex})) == []


def test_episodes_and_zone_support():
    a = pd.Series([False, True, True, False, True], pd.date_range("2025-01-01", periods=5))
    eps = adaptive.episodes(a)
    assert eps == [(a.index[1], a.index[2]), (a.index[4], None)]
    sup = adaptive.zone_support({"A": True, "B": True, "C": False, "D": True},
                                {"A": "crest", "B": "crest", "C": "crest", "D": ""})
    assert sup == {"A": ["B"], "B": ["A"], "C": ["A", "B"], "D": []}
