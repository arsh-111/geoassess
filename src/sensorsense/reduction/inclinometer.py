"""Traversing-probe inclinometer reduction (standard formulation).

A survey reads the probe at depths ``z_i`` (equal interval ``L``, the probe wheel base) in two
orientations per axis: A0/A180 and B0/B180. A reading is ``R = K sin(theta)`` with ``K`` the
instrument constant (reading units per sin theta).

    checksum        CS_i = R0_i + R180_i                (about twice the probe zero offset)
    deviation       d_i = L (R0_i - R180_i) / (2K)      (m; x 1000 for mm; the zero cancels)
    rotation        a probe/casing rotation d mixes the axes of what the probe reads:
                    A' = A cos d + B sin d,  B' = -A sin d + B cos d; the correction applies the
                    inverse (rotation by -d) to the deviations. ``corrections["rotation_deg"]``
                    and the ``rotation_deg`` argument are d, the rotation of the probe axes
    incremental     inc_i = d_i(survey) - d_i(baseline survey)
    bias shift      a constant per survey and axis, estimated as the mean incremental deviation
                    on the stable lower section and subtracted from every interval
    cumulative      sum of incremental from the fixed bottom (deepest interval) upwards
    resultant       sqrt(cumA^2 + cumB^2)
    azimuth         atan2(cumB, cumA) in degrees in [0, 360): measured from A+ towards B+,
                    i.e. clockwise from A+ when B+ is 90 degrees clockwise of A+ in plan
                    (the usual casing convention: A+ downslope, B+ 90 degrees clockwise)
    shear zone      depth of the peak incremental resultant on the latest survey, +- 1 interval

Defaults (configurable per instrument): ``L = 0.5`` m (metric probe wheel base, or taken from the
survey depth spacing), ``K = 25000`` reading units per sin theta (the common digital-probe
constant: R0 - R180 = 50000 sin theta).

Assumptions stated: the deepest interval is fixed; the stable section (default: the deepest
quarter of the casing, at least 4 intervals) does not move unless its increments are clearly
non-uniform, in which case no bias correction is made and the survey is flagged
``stable_section_moving``; a rotation is only ever estimated at a known survey (probe change or a
documented casing/probe event), never fitted freely; flagged problems (checksum outliers,
missing depths, depth-count changes) are reported, not silently fixed.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pandas as pd

from .calibration import known_changes, to_ts
from .provenance import make_provenance

DEFAULT_INTERVAL_M = 0.5
DEFAULT_PROBE_CONSTANT = 25000.0
STABLE_FRACTION = 0.25          # default stable section: the deepest quarter ...
STABLE_MIN_INTERVALS = 4        # ... and at least this many intervals
BIAS_MIN_MM = 0.005             # smallest per-interval bias worth correcting (mm)
BIAS_SIGNIFICANCE = 3.0         # |mean| must exceed this many standard errors
MOVING_SPREAD = 8.0             # stable section "moving": peak deviation > 8 robust sigma ...
MOVING_MIN_MM = 0.25            # ... and > 0.25 mm on one interval
CHECKSUM_Z = 5.0                # robust z of a depth's checksum within its survey
CHECKSUM_FLOOR_UNITS = 2.0      # floor on the checksum spread (reading units)
SHEAR_MIN_MM = 0.3              # smallest incremental resultant that makes a shear zone
SHEAR_NOISE_FACTOR = 5.0        # ... and it must exceed 5 x the median interval resultant
RATE_WINDOW_DAYS = 90


# --------------------------------------------------------------------------- primitives
def checksums(r0, r180) -> np.ndarray:
    """CS_i = R0_i + R180_i."""
    return np.asarray(r0, dtype=float) + np.asarray(r180, dtype=float)


def deviations_mm(r0, r180, probe_constant: float = DEFAULT_PROBE_CONSTANT,
                  interval_m: float = DEFAULT_INTERVAL_M) -> np.ndarray:
    """d_i = L (R0 - R180) / (2K), in mm."""
    r0 = np.asarray(r0, dtype=float)
    r180 = np.asarray(r180, dtype=float)
    return 1000.0 * interval_m * (r0 - r180) / (2.0 * probe_constant)


def rotate(a, b, delta_deg: float) -> tuple[np.ndarray, np.ndarray]:
    """A' = A cos d + B sin d, B' = -A sin d + B cos d."""
    d = np.deg2rad(delta_deg)
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    return a * np.cos(d) + b * np.sin(d), -a * np.sin(d) + b * np.cos(d)


def estimate_rotation_deg(a, b, ref_a, ref_b) -> float:
    """The rotation d that best maps deviations (a, b) onto the reference (ref_a, ref_b) in least
    squares (2-D Procrustes): d = atan2(sum(p b - q a), sum(p a + q b)) with (p, q) = ref.
    Used only at a known survey. Intervals that moved between the two surveys would bias the
    angle, so after a first fit the intervals whose misfit exceeds 5 robust sigma (and 0.05 mm)
    are dropped and the angle is refitted once (trimmed Procrustes)."""
    a, b, p, q = (np.nan_to_num(np.asarray(x, dtype=float)) for x in (a, b, ref_a, ref_b))

    def fit(m):
        return float(np.arctan2(np.sum((p * b - q * a)[m]), np.sum((p * a + q * b)[m])))

    keep = np.ones(len(a), dtype=bool)
    d = fit(keep)
    ra, rb = rotate(a, b, np.rad2deg(d))
    misfit = np.hypot(ra - p, rb - q)
    med = float(np.median(misfit))
    thr = max(med + 5.0 * 1.4826 * float(np.median(np.abs(misfit - med))), 0.05)
    trimmed = misfit <= thr
    if 3 <= trimmed.sum() < len(a):
        d = fit(trimmed)
    return float(np.rad2deg(d))


def cumulative_from_bottom(incremental) -> np.ndarray:
    """cum_i = sum_{j >= i} inc_j (depths ascending, the deepest interval fixed)."""
    inc = np.nan_to_num(np.asarray(incremental, dtype=float))
    return inc[::-1].cumsum()[::-1]


def resultant(cum_a, cum_b) -> np.ndarray:
    return np.hypot(np.asarray(cum_a, dtype=float), np.asarray(cum_b, dtype=float))


def azimuth_deg(cum_a, cum_b) -> np.ndarray:
    """atan2(B, A) in degrees, in [0, 360)."""
    return np.mod(np.rad2deg(np.arctan2(np.asarray(cum_b, dtype=float),
                                        np.asarray(cum_a, dtype=float))), 360.0)


def stable_mask(depths, stable_depth_m: tuple[float, float] | None = None) -> np.ndarray:
    z = np.asarray(depths, dtype=float)
    if stable_depth_m is not None:
        lo, hi = stable_depth_m
        return (z >= lo) & (z <= hi)
    n = max(STABLE_MIN_INTERVALS, int(np.ceil(STABLE_FRACTION * len(z))))
    m = np.zeros(len(z), dtype=bool)
    m[np.argsort(z)[-min(n, len(z)):]] = True
    return m


def bias_shift(incremental, mask) -> tuple[float, str]:
    """Per-survey constant on the stable section: ``(estimate_mm, status)`` with status
    ``corrected`` | ``not_significant`` | ``moving``. Only ``corrected`` estimates are
    subtracted."""
    x = np.asarray(incremental, dtype=float)[np.asarray(mask, dtype=bool)]
    x = x[~np.isnan(x)]
    if len(x) < 2:
        return 0.0, "not_significant"
    med = float(np.median(x))
    spread = 1.4826 * float(np.median(np.abs(x - med)))
    if float(np.max(np.abs(x - med))) > max(MOVING_SPREAD * spread, MOVING_MIN_MM):
        return 0.0, "moving"
    mean = float(np.mean(x))
    se = float(np.std(x, ddof=1)) / np.sqrt(len(x))
    if abs(mean) < BIAS_MIN_MM or abs(mean) <= BIAS_SIGNIFICANCE * se:
        return mean, "not_significant"
    return mean, "corrected"


def checksum_outliers(cs) -> np.ndarray:
    """Depth positions whose checksum is a robust outlier within the survey."""
    cs = np.asarray(cs, dtype=float)
    ok = ~np.isnan(cs)
    if ok.sum() < 3:
        return np.zeros(0, dtype=int)
    med = np.median(cs[ok])
    spread = max(1.4826 * float(np.median(np.abs(cs[ok] - med))), CHECKSUM_FLOOR_UNITS)
    z = np.abs(cs - med) / spread
    return np.flatnonzero(ok & (z > CHECKSUM_Z))


# --------------------------------------------------------------------------- full reduction
def _align(survey: dict, depths: np.ndarray) -> tuple[dict, list[str]]:
    """Survey arrays on the baseline depth grid (NaN where a depth is missing) + flags."""
    flags = []
    z = np.round(np.asarray(survey["depths"], dtype=float), 3)
    arrays = {k: np.asarray(survey[k], dtype=float) for k in ("a0", "a180", "b0", "b180")}
    if any(len(v) != len(z) for v in arrays.values()):
        flags.append("array_length_mismatch")
        n = min(len(z), *(len(v) for v in arrays.values()))
        z = z[:n]
        arrays = {k: v[:n] for k, v in arrays.items()}
    if len(z) != len(depths):
        flags.append("depth_count_changed")
    pos = {d: i for i, d in enumerate(z)}
    out = {}
    for k, v in arrays.items():
        col = np.full(len(depths), np.nan)
        for j, d in enumerate(depths):
            i = pos.get(d)
            if i is not None:
                col[j] = v[i]
        out[k] = col
    if any(np.isnan(v).any() for v in out.values()):
        flags.append("missing_depths")
    return out, flags


def _thin(n: int, max_surveys: int | None) -> list[int]:
    if not max_surveys or n <= max_surveys:
        return list(range(n))
    picks = np.unique(np.round(np.linspace(0, n - 1, max_surveys)).astype(int))
    return [int(i) for i in picks]


def reduce_profile_full(sensor_code: str, surveys: Sequence[dict], *,
                        probe_constant: float = DEFAULT_PROBE_CONSTANT,
                        interval_m: float | None = None,
                        stable_depth_m: tuple[float, float] | None = None,
                        correct_bias: bool = True, correct_rotation: bool = True,
                        rotation_deg: dict | None = None,
                        rotation_surveys: Sequence | None = None,
                        start=None, end=None, max_surveys: int | None = None) -> dict:
    """Reduce every survey against the first (baseline) survey.

    ``rotation_deg``: documented probe-axis rotation d per survey timestamp (used as given, from
    that survey on; the readings are rotated back by -d). ``rotation_surveys``: further known
    surveys (besides probe-serial changes) at which a rotation is estimated against the
    previous survey. ``start`` / ``end`` / ``max_surveys`` only thin the returned
    ``profile``; the baseline, corrections and the shear zone always use the whole record.

    Returns ``{"profile": InclinometerProfile dict, "series": DataFrame[timestamp, value],
    "metric": "shear_zone_displacement" | "top_resultant", "known_changes": [...],
    "zone_window": [i0, i1] or None, "all_surveys": every ReducedSurvey dict}``.
    Inputs are not modified."""
    if not surveys:
        raise ValueError(f"{sensor_code}: no surveys to reduce")
    srt = sorted(surveys, key=lambda s: to_ts(s["timestamp"]))
    depths = np.round(np.asarray(srt[0]["depths"], dtype=float), 3)
    if interval_m is None:
        steps = np.diff(depths)
        interval_m = float(np.median(steps)) if len(steps) else DEFAULT_INTERVAL_M
    K, L = float(probe_constant), float(interval_m)
    times = [to_ts(s["timestamp"]) for s in srt]
    serials = [s.get("probe_serial") for s in srt]
    changes = known_changes((), zip(times, serials, strict=False))
    known_at = {to_ts(c["timestamp"]) for c in changes}
    known_at |= {to_ts(t) for t in (rotation_surveys or ())}
    documented = {to_ts(t): float(v) for t, v in (rotation_deg or {}).items()}
    mask = stable_mask(depths, stable_depth_m)

    n = len(srt)
    dev_a = np.zeros((n, len(depths)))
    dev_b = np.zeros((n, len(depths)))
    cs_a = np.zeros_like(dev_a)
    cs_b = np.zeros_like(dev_a)
    flags: list[list[str]] = []
    corrections: list[dict[str, float]] = []
    delta = 0.0
    for k, s in enumerate(srt):
        arr, fl = _align(s, depths)
        cs_a[k] = checksums(arr["a0"], arr["a180"])
        cs_b[k] = checksums(arr["b0"], arr["b180"])
        a = deviations_mm(arr["a0"], arr["a180"], K, L)
        b = deviations_mm(arr["b0"], arr["b180"], K, L)
        corr: dict[str, float] = {}
        if correct_rotation and k > 0 and (times[k] in documented or times[k] in known_at):
            if times[k] in documented:
                delta = documented[times[k]]
            else:       # the correction maps the new readings onto the previous survey
                delta = -estimate_rotation_deg(a, b, dev_a[k - 1], dev_b[k - 1])
        if correct_rotation and delta != 0.0:
            a, b = rotate(a, b, -delta)
            corr["rotation_deg"] = round(delta, 4)
            fl.append("rotation_corrected")
        n_out = len(checksum_outliers(cs_a[k])) + len(checksum_outliers(cs_b[k]))
        if n_out:
            fl.append("checksum_outlier")
            corr["checksum_outliers"] = float(n_out)
        dev_a[k], dev_b[k] = a, b
        flags.append(fl)
        corrections.append(corr)

    inc_a = dev_a - dev_a[0]
    inc_b = dev_b - dev_b[0]
    base_cs = (np.nanmedian(cs_a[0]), np.nanmedian(cs_b[0]))
    for k in range(1, n):
        for axis, inc, cs, b0 in (("a", inc_a, cs_a, base_cs[0]), ("b", inc_b, cs_b, base_cs[1])):
            shift = float(np.nanmedian(cs[k]) - b0)
            if np.isfinite(shift):
                corrections[k][f"checksum_change_{axis}"] = round(shift, 3)
            if not correct_bias:
                continue
            est, status = bias_shift(inc[k], mask)
            if status == "corrected":
                inc[k] = inc[k] - est
                corrections[k][f"bias_shift_{axis}"] = round(est, 5)
                if "bias_shift_corrected" not in flags[k]:
                    flags[k].append("bias_shift_corrected")
            elif status == "moving" and "stable_section_moving" not in flags[k]:
                flags[k].append("stable_section_moving")
    cum_a = np.vstack([cumulative_from_bottom(x) for x in inc_a])
    cum_b = np.vstack([cumulative_from_bottom(x) for x in inc_b])
    res = resultant(cum_a, cum_b)
    azi = azimuth_deg(cum_a, cum_b)

    def r(x) -> list[float]:
        return [round(float(v), 4) for v in np.nan_to_num(x)]

    reduced = [{"timestamp": times[k], "probe_serial": str(serials[k] or ""),
                "checksum_a": r(cs_a[k]), "checksum_b": r(cs_b[k]),
                "incremental_a": r(inc_a[k]), "incremental_b": r(inc_b[k]),
                "cumulative_a": r(cum_a[k]), "cumulative_b": r(cum_b[k]),
                "resultant": r(res[k]), "azimuth_deg": r(azi[k]),
                "corrections": corrections[k], "flags": flags[k]} for k in range(n)]

    zone, window, series, metric = _shear_zone(times, depths, L, inc_a, inc_b, res)
    keep = [k for k in range(n) if (start is None or times[k] >= to_ts(start))
            and (end is None or times[k] <= to_ts(end))]
    shown = [reduced[keep[i]] for i in _thin(len(keep), max_surveys)]
    prov = make_provenance(
        "reduced", "inclinometer_traversing",
        {"probe_constant": K, "interval_m": L, "units": "mm",
         "stable_depth_m": [float(depths[mask].min()), float(depths[mask].max())],
         "correct_bias": correct_bias, "correct_rotation": correct_rotation,
         "rotation_deg": {t.isoformat(): v for t, v in documented.items()},
         "azimuth": "atan2(B, A), degrees from A+ towards B+ (clockwise), [0, 360)",
         "fixed_bottom": float(depths.max()), "series_metric": metric},
        [sensor_code] + [str(s) for s in dict.fromkeys(x for x in serials if x)],
        [f"baseline survey {times[0].isoformat()}"]
        + [c["description"] + f" at {to_ts(c['timestamp']).isoformat()}" for c in changes])
    profile = {"sensor_code": sensor_code, "interval_m": L,
               "depths": [float(d) for d in depths], "baseline_timestamp": times[0],
               "surveys": shown, "shear_zone": zone, "provenance": prov}
    return {"profile": profile, "series": series, "metric": metric, "known_changes": changes,
            "zone_window": window, "all_surveys": reduced}


def reduce_profile(sensor_code: str, surveys: Sequence[dict], **kwargs) -> dict:
    """``InclinometerProfile``-shaped dict (see ``reduce_profile_full``)."""
    return reduce_profile_full(sensor_code, surveys, **kwargs)["profile"]


def _shear_zone(times, depths, L, inc_a, inc_b, res):
    """Shear zone on the latest survey and the reduced scalar series."""
    n = len(times)
    inc_res = np.hypot(np.nan_to_num(inc_a[-1]), np.nan_to_num(inc_b[-1]))
    p = int(np.argmax(inc_res)) if len(inc_res) else 0
    noise = float(np.median(inc_res)) if len(inc_res) else 0.0
    zone = None
    window = None
    if n > 1 and inc_res[p] >= max(SHEAR_MIN_MM, SHEAR_NOISE_FACTOR * noise):
        i0, i1 = max(p - 1, 0), min(p + 1, len(depths) - 1)
        window = [i0, i1]
        disp = np.hypot(np.nan_to_num(inc_a[:, i0:i1 + 1]).sum(axis=1),
                        np.nan_to_num(inc_b[:, i0:i1 + 1]).sum(axis=1))
        thr = max(SHEAR_MIN_MM, 3.0 * np.sqrt(3.0) * noise)
        above = disp >= thr
        since_k = None
        for k in range(n - 1, -1, -1):
            if not above[k]:
                break
            since_k = k
        t_days = np.array([(t - times[-1]) / pd.Timedelta(days=1) for t in times])
        recent = t_days >= -RATE_WINDOW_DAYS
        rate = None
        if recent.sum() >= 2 and np.ptp(t_days[recent]) > 0:
            rate = round(float(np.polyfit(t_days[recent], disp[recent], 1)[0]), 5)
        zone = {"depth_m": float(depths[p]), "depth_uncertainty_m": float(L),
                "displacement_mm": round(float(disp[-1]), 4), "rate_mm_per_day": rate,
                "since": times[since_k] if since_k is not None else None}
        series = pd.DataFrame({"timestamp": pd.DatetimeIndex(times), "value": disp})
        return zone, window, series, "shear_zone_displacement"
    series = pd.DataFrame({"timestamp": pd.DatetimeIndex(times), "value": res[:, 0]})
    return zone, window, series, "top_resultant"


def reduce_surveys(surveys: Sequence[dict], certificates=(), **kwargs) -> dict:
    """Service adapter: an ``InclinometerProfile`` dict without ``sensor_code`` / ``provenance``,
    plus ``method`` and ``parameters`` (the provenance parameters). ``certificates`` are unused
    (the probe constant is a kwarg); kept for the service's call signature."""
    full = reduce_profile_full("", surveys, **kwargs)
    prof = dict(full["profile"])
    prov = prof.pop("provenance")
    prof.pop("sensor_code")
    prof["method"] = prov["method"]
    prof["parameters"] = {**prov["parameters"], "notes": prov["notes"]}
    return prof


def profile_series(surveys: Sequence[dict], **kwargs) -> tuple[pd.DataFrame, str]:
    """The reduced scalar series of a profile instrument for the analytics, one value per
    survey: shear-zone displacement (mm, the incremental resultant summed over the shear zone
    +- 1 interval) when a shear zone is found, else the top-of-casing cumulative resultant.
    Returns ``(frame[timestamp, value], metric)``."""
    full = reduce_profile_full("", surveys, **kwargs)
    return full["series"], full["metric"]
