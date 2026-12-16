"""Synthetic traversing-inclinometer and vibrating-wire fixtures with known truth (used until,
and alongside, the scenario's IP-01 / VW-01)."""

from __future__ import annotations

import numpy as np
import pandas as pd

K = 25000.0
L = 0.5


def surveys_with_slip(n_surveys: int = 12, depth_m: float = 30.0, slip_depth: float = 12.5,
                      rate_mm_per_survey: float = 0.8, noise_units: float = 0.5,
                      bias_units: dict | None = None, rotation_deg: dict | None = None,
                      probe_change_at: int | None = None, seed: int = 0):
    """Surveys every 30 days. The casing has a fixed random shape; from survey 1 the interval at
    ``slip_depth`` tilts by ``rate`` mm per survey in A (and half that in B).
    ``bias_units``: {survey index: units added to every R0 of A and B (not R180)} -> a bias
    shift of L*e/(2K) per interval. ``rotation_deg``: {survey index: degrees} probe axis rotation
    from that survey on (the readings mix the axes by that angle, as in the scenario).
    Returns (surveys, truth)."""
    rng = np.random.default_rng(seed)
    depths = np.round(np.arange(L, depth_m + 1e-9, L), 3)
    shape_a = rng.normal(0, 2.0, len(depths))          # mm per interval, casing shape
    shape_b = rng.normal(0, 2.0, len(depths))
    slip = int(np.argmin(np.abs(depths - slip_depth)))
    t0 = pd.Timestamp("2024-01-01")
    surveys, true_cum_a, true_cum_b = [], [], []
    delta = 0.0
    serial = "P-100"
    for k in range(n_surveys):
        mv_a = np.zeros(len(depths))
        mv_b = np.zeros(len(depths))
        mv_a[slip] = rate_mm_per_survey * k
        mv_b[slip] = 0.5 * rate_mm_per_survey * k
        da = shape_a + mv_a
        db = shape_b + mv_b
        if rotation_deg and k in rotation_deg:
            delta = rotation_deg[k]
        if probe_change_at is not None and k >= probe_change_at:
            serial = "P-200"
        # what the rotated probe sees: A' = A cos d + B sin d, B' = -A sin d + B cos d
        d = np.deg2rad(delta)
        ra = da * np.cos(d) + db * np.sin(d)
        rb = -da * np.sin(d) + db * np.cos(d)
        # R0 - R180 = 2K d / (1000 L); zero offset z0 on both
        diff_a = 2 * K * ra / (1000 * L)
        diff_b = 2 * K * rb / (1000 * L)
        z0 = 12.0
        e = (bias_units or {}).get(k, 0.0)
        na = rng.normal(0, noise_units, (2, len(depths)))
        nb = rng.normal(0, noise_units, (2, len(depths)))
        a0 = z0 + diff_a / 2 + e + na[0]
        a180 = z0 - diff_a / 2 + na[1]
        b0 = z0 + diff_b / 2 + e + nb[0]
        b180 = z0 - diff_b / 2 + nb[1]
        surveys.append({"timestamp": t0 + pd.Timedelta(days=30 * k), "probe_serial": serial,
                        "depths": depths.tolist(), "a0": a0.tolist(), "a180": a180.tolist(),
                        "b0": b0.tolist(), "b180": b180.tolist()})
        true_cum_a.append(mv_a[::-1].cumsum()[::-1])
        true_cum_b.append(mv_b[::-1].cumsum()[::-1])
    truth = {"shear_zone_depth_m": float(depths[slip]), "cum_a": np.array(true_cum_a),
             "cum_b": np.array(true_cum_b), "depths": depths}
    return surveys, truth
