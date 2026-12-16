"""Hysteresis analysis of load-response cycles.

Structures are loaded cyclically: a reservoir, lake or groundwater rises and falls, the air
warms and cools, traffic comes and goes. If the
response followed the load exactly, plotting response against load would trace a line. In
practice it traces *loops*: the unloading branch differs from the loading branch because of
friction, plasticity, consolidation and viscous lag. How those loops change over the years
(wider, flatter, drifting) is an early indicator of changing structural behaviour.

Pipeline
    1. turning points  zig-zag filter on the smoothed load: a reversal counts only after the
                       load moves ``min_amplitude`` away from the last extreme
    2. cycles          minimum -> maximum (loading branch) -> next minimum (unloading branch)
    3. metrics         per cycle, then summarised over the record (see METRIC_DESCRIPTIONS)
    4. indices         per cycle on load and response normalised to [0, 1] within the cycle,
                       aggregated as the median over cycles:
                         lloyd_hi         Lloyd et al. (2016): mean difference rising - falling
                                          branch response at load 5 %, 10 %, ..., 95 %; in
                                          [-1, 1], > 0 clockwise
                         zuecco_ratio     area-ratio form of Zuecco et al. (2016): area under the
                                          rising branch / area under the falling branch on the
                                          normalised axes; ~1 weak, > 1 clockwise, < 1
                                          anticlockwise (published variants differ; this is the
                                          area-difference definition expressed as a ratio)
                         normalized_area  loop area / (load range x response range) with sign,
                                          > 0 clockwise
    5. consensus       hysteretic when |HI| >= 0.05 AND |area| >= 0.02 AND |ratio - 1| >= 0.05;
                       not hysteretic when none passes, undecided (None) otherwise; direction from
                       the signs of the indices that pass (``mixed`` if they disagree); phase lag =
                       median load-peak -> response-peak delay in hours. Different loop shapes can
                       share an index value, so the loop itself is always returned as well.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .accessor import AssetData

LOAD_DRIVERS = ("water_level", "temperature", "rainfall", "excavation", "traffic")
HI_THRESHOLD = 0.05
AREA_THRESHOLD = 0.02
RATIO_THRESHOLD = 0.05
HI_GRID = np.linspace(0.05, 0.95, 19)

METRIC_DESCRIPTIONS: dict[str, str] = {
    # cycles and reversals
    "n_cycles": "complete load cycles (min -> max -> min)",
    "n_reversals": "load reversals passing the amplitude filter",
    "reversal_rate_per_30d": "load reversals per 30 days",
    "mean_load_range": "mean load amplitude per cycle",
    "mean_response_range": "mean response amplitude per cycle",
    # energy
    "loop_area_mean": "mean enclosed loop area (energy dissipated per cycle, load x response)",
    "loop_area_latest": "loop area of the most recent cycle",
    "loop_area_trend_pct_per_cycle": "change in loop area per cycle, % of the first cycle",
    "normalized_loop_area": "loop area / (load range x response range), shape-only measure",
    "loading_energy_mean": "area under the loading branch (energy put in per cycle)",
    "dissipation_ratio": "loop area / loading energy",
    # stiffness
    "secant_stiffness": "response range / load range (median over cycles)",
    "loading_stiffness": "slope of the loading branch",
    "unloading_stiffness": "slope of the unloading branch",
    "unloading_loading_ratio": "unloading / loading stiffness",
    "stiffness_change_pct_per_cycle": "trend of secant stiffness, % of the first cycle",
    # damping
    "equivalent_damping_ratio": "loop area / (4 pi x elastic energy), as for cyclic tests",
    "damping_trend_per_cycle": "change of the equivalent damping ratio per cycle",
    # loop shape
    "max_loop_width": "largest gap between branches at equal load",
    "mid_load_width": "gap between branches at mid-load",
    "pinching_index": "mid-load width / max width (low = pinched loop)",
    "max_width_position": "where along the load range (0-1) the loop is widest",
    "loop_orientation": "+1 counter-clockwise (response lags load), -1 clockwise",
    # permanent deformation
    "residual_per_cycle_mean": "response not recovered after a cycle (ratcheting)",
    "cumulative_residual": "total unrecovered response over all cycles",
    # backbone (envelope of cycle peaks)
    "backbone_slope": "slope of response vs load at the cycle peaks",
    "backbone_curvature": "quadratic coefficient of the backbone (softening < 0 < stiffening)",
    "backbone_r2": "fit quality of the linear backbone",
    # timing and linearity
    "phase_lag_days": "median time from load peak to response peak",
    "linearity_r2": "R2 of a straight line through all (load, response) points",
}


# --------------------------------------------------------------------------- cycles
def turning_points(load: np.ndarray, min_amplitude: float) -> list[tuple[int, str]]:
    """Zig-zag reversals as (index, 'max' | 'min').

    An extreme is confirmed only once the load has moved ``min_amplitude`` back from it, so
    noise and small wiggles never count as reversals.
    """
    points: list[tuple[int, str]] = []
    lo = hi = 0
    direction = 0          # 0 = not yet known, +1 = rising, -1 = falling
    extreme = 0            # index of the running extreme in the current direction
    for i in range(1, len(load)):
        if direction == 0:  # wait until the first swing is large enough to know the direction
            hi = i if load[i] > load[hi] else hi
            lo = i if load[i] < load[lo] else lo
            if load[hi] - load[lo] >= min_amplitude:
                if hi > lo:
                    points.append((lo, "min"))
                    direction, extreme = 1, hi
                else:
                    points.append((hi, "max"))
                    direction, extreme = -1, lo
        elif direction == 1:
            if load[i] > load[extreme]:
                extreme = i
            elif load[extreme] - load[i] >= min_amplitude:
                points.append((extreme, "max"))
                direction, extreme = -1, i
        else:
            if load[i] < load[extreme]:
                extreme = i
            elif load[i] - load[extreme] >= min_amplitude:
                points.append((extreme, "min"))
                direction, extreme = 1, i
    return points


def split_cycles(points: list[tuple[int, str]]) -> list[tuple[int, int, int]]:
    """(start_min, peak_max, end_min) index triples."""
    return [(a[0], b[0], c[0]) for a, b, c in zip(points, points[1:], points[2:], strict=False)
            if a[1] == "min" and b[1] == "max" and c[1] == "min"]


# --------------------------------------------------------------------------- per-cycle metrics
def _slope(x: np.ndarray, y: np.ndarray) -> float:
    return float(np.polyfit(x, y, 1)[0]) if len(x) > 2 and np.ptp(x) > 0 else np.nan


def _branch_on_grid(x: np.ndarray, y: np.ndarray, grid: np.ndarray) -> np.ndarray:
    order = np.argsort(x)
    return np.interp(grid, x[order], y[order])


def cycle_metrics(x: np.ndarray, y: np.ndarray, t: pd.DatetimeIndex,
                  cycle: tuple[int, int, int]) -> dict:
    s, p, e = cycle
    xl, yl = x[s : p + 1], y[s : p + 1]          # loading branch
    xu, yu = x[p : e + 1], y[p : e + 1]          # unloading branch
    xc, yc = x[s : e + 1], y[s : e + 1]

    # Shoelace area of the closed loop; sign gives orientation.
    signed_area = 0.5 * float(np.sum(xc * np.roll(yc, -1) - np.roll(xc, -1) * yc))
    area = abs(signed_area)
    load_range, resp_range = float(np.ptp(xc)), float(np.ptp(yc))
    loading_energy = abs(float(np.trapezoid(yl - yl[0], xl)))

    lo, hi = max(xl.min(), xu.min()), min(xl.max(), xu.max())
    widths, max_w, mid_w, max_pos = np.array([]), np.nan, np.nan, np.nan
    if hi > lo:
        grid = np.linspace(lo, hi, 50)
        widths = np.abs(_branch_on_grid(xl, yl, grid) - _branch_on_grid(xu, yu, grid))
        max_w, mid_w = float(widths.max()), float(widths[len(widths) // 2])
        max_pos = float((grid[np.argmax(widths)] - xc.min()) / (load_range or 1.0))

    lloyd, zuecco = _indices(xl, yl, xu, yu, xc, yc)
    elastic = 0.5 * (load_range / 2) * (resp_range / 2)
    peak_resp = s + int(np.argmax(np.abs(yc - yc[0])))
    return {
        "start": t[s].isoformat(), "end": t[e].isoformat(),
        "load_range": load_range, "response_range": resp_range,
        "loop_area": area, "orientation": float(np.sign(signed_area)),
        "normalized_area": area / (load_range * resp_range) if load_range * resp_range else 0.0,
        "loading_energy": loading_energy,
        "secant_stiffness": float((y[p] - y[s]) / (x[p] - x[s])) if x[p] != x[s] else np.nan,
        "loading_stiffness": _slope(xl, yl), "unloading_stiffness": _slope(xu, yu),
        "damping_ratio": area / (4 * np.pi * elastic) if elastic else 0.0,
        "max_width": max_w, "mid_width": mid_w, "max_width_position": max_pos,
        "residual": float(y[e] - y[s]),
        "peak_load": float(x[p]), "peak_response": float(y[p]),
        "phase_lag_days": float((t[peak_resp] - t[p]) / pd.Timedelta(days=1)),
        "lloyd_hi": lloyd, "zuecco_ratio": zuecco,
        "signed_normalized_area": -float(np.sign(signed_area)) * (
            area / (load_range * resp_range) if load_range * resp_range else 0.0),
    }


def _indices(xl, yl, xu, yu, xc, yc) -> tuple[float, float]:
    """Lloyd HI and Zuecco area ratio of one cycle on [0, 1]-normalised axes."""
    if np.ptp(xc) == 0 or np.ptp(yc) == 0 or len(xl) < 2 or len(xu) < 2:
        return np.nan, np.nan
    x0, xr, y0, yr = xc.min(), np.ptp(xc), yc.min(), np.ptp(yc)
    nxl, nyl = (xl - x0) / xr, (yl - y0) / yr
    nxu, nyu = (xu - x0) / xr, (yu - y0) / yr
    rise = _branch_on_grid(nxl, nyl, HI_GRID)
    fall = _branch_on_grid(nxu, nyu, HI_GRID)
    hi = float(np.mean(rise - fall))
    grid = np.linspace(0, 1, 21)
    a_rise = float(np.trapezoid(_branch_on_grid(nxl, nyl, grid), grid))
    a_fall = float(np.trapezoid(_branch_on_grid(nxu, nyu, grid), grid))
    ratio = a_rise / a_fall if a_fall > 1e-9 else np.nan
    return hi, ratio


def consensus(indices: dict[str, float | None], phase_lag_hours: float | None) -> dict:
    hi, ratio, area = (indices.get(k) for k in ("lloyd_hi", "zuecco_ratio", "normalized_area"))
    votes = []          # (present, sign) per available index; sign +1 = clockwise
    if hi is not None:
        votes.append((abs(hi) >= HI_THRESHOLD, np.sign(hi)))
    if area is not None:
        votes.append((abs(area) >= AREA_THRESHOLD, np.sign(area)))
    if ratio is not None:
        votes.append((abs(ratio - 1) >= RATIO_THRESHOLD, np.sign(ratio - 1)))
    present = [v for v in votes if v[0]]
    if not votes:
        hysteretic = None
    elif len(present) == len(votes):
        hysteretic = True
    elif not present:
        hysteretic = False
    else:
        hysteretic = None
    signs = {sg for _, sg in present if sg != 0}
    if not present:
        direction = "none"
    elif len(signs) == 1:
        direction = "clockwise" if signs.pop() > 0 else "anticlockwise"
    else:
        direction = "mixed"
    return {"hysteretic": hysteretic, "direction": direction,
            "agreement": f"{len(present)}/{len(votes)} indices",
            "phase_lag_hours": phase_lag_hours}


# --------------------------------------------------------------------------- summary
def _trend(values: np.ndarray) -> float:
    ok = np.isfinite(values)
    return float(np.polyfit(np.arange(len(values))[ok], values[ok], 1)[0]) if ok.sum() > 2 \
        else np.nan


def summarize(cycles: pd.DataFrame, x: np.ndarray, y: np.ndarray, days: float,
              n_reversals: int) -> dict[str, float]:
    c = cycles
    backbone = np.polyfit(c["peak_load"], c["peak_response"], 2) if len(c) >= 3 else [np.nan] * 3
    lin = np.polyfit(c["peak_load"], c["peak_response"], 1) if len(c) >= 2 else [np.nan] * 2
    bb_pred = np.polyval(lin, c["peak_load"]) if len(c) >= 2 else np.full(len(c), np.nan)
    bb_ss = float(((c["peak_response"] - c["peak_response"].mean()) ** 2).sum())
    fit = np.polyfit(x, y, 1)
    ss_tot = float(((y - y.mean()) ** 2).sum())
    first_area, first_k = c["loop_area"].iloc[0], c["secant_stiffness"].iloc[0]
    return {
        "n_cycles": len(c),
        "n_reversals": n_reversals,
        "reversal_rate_per_30d": n_reversals / days * 30,
        "mean_load_range": c["load_range"].mean(),
        "mean_response_range": c["response_range"].mean(),
        "loop_area_mean": c["loop_area"].mean(),
        "loop_area_latest": c["loop_area"].iloc[-1],
        "loop_area_trend_pct_per_cycle": 100 * _trend(c["loop_area"].to_numpy()) / first_area
        if first_area else np.nan,
        "normalized_loop_area": c["normalized_area"].median(),
        "loading_energy_mean": c["loading_energy"].mean(),
        "dissipation_ratio": c["loop_area"].sum() / c["loading_energy"].sum()
        if c["loading_energy"].sum() else np.nan,
        "secant_stiffness": c["secant_stiffness"].median(),
        "loading_stiffness": c["loading_stiffness"].median(),
        "unloading_stiffness": c["unloading_stiffness"].median(),
        "unloading_loading_ratio": c["unloading_stiffness"].median()
        / c["loading_stiffness"].median() if c["loading_stiffness"].median() else np.nan,
        "stiffness_change_pct_per_cycle": 100 * _trend(c["secant_stiffness"].to_numpy())
        / abs(first_k) if first_k else np.nan,
        "equivalent_damping_ratio": c["damping_ratio"].median(),
        "damping_trend_per_cycle": _trend(c["damping_ratio"].to_numpy()),
        "max_loop_width": c["max_width"].max(),
        "mid_load_width": c["mid_width"].median(),
        "pinching_index": (c["mid_width"] / c["max_width"]).median(),
        "max_width_position": c["max_width_position"].median(),
        "loop_orientation": float(np.sign(c["orientation"].sum())),
        "residual_per_cycle_mean": c["residual"].mean(),
        "cumulative_residual": c["residual"].sum(),
        "backbone_slope": float(lin[0]),
        "backbone_curvature": float(backbone[0]),
        "backbone_r2": 1 - float(((c["peak_response"] - bb_pred) ** 2).sum()) / bb_ss
        if bb_ss else np.nan,
        "phase_lag_days": c["phase_lag_days"].median(),
        "linearity_r2": 1 - float(((y - np.polyval(fit, x)) ** 2).sum()) / ss_tot
        if ss_tot else np.nan,
    }


def _clean(v: float) -> float | None:
    return None if v is None or not np.isfinite(v) else round(float(v), 4)


def analyze_hysteresis(ad: AssetData, code: str, load: str = "water_level",
                       min_amplitude: float | None = None, smooth_days: int = 3) -> dict:
    """Hysteresis metrics of ``code`` against a load driver measured on the asset."""
    if load not in LOAD_DRIVERS:
        raise ValueError(f"load must be one of {', '.join(LOAD_DRIVERS)}")
    if load not in ad.driver_sensors:
        raise ValueError(f"asset {ad.asset_id} does not measure {load} "
                         f"(drivers: {', '.join(ad.drivers) or 'none'})")
    if ad.spec(code).role == "driver":
        raise ValueError(f"{code} measures a driver; hysteresis applies to response "
                         f"instruments")
    key = ("hysteresis", code, load, min_amplitude, smooth_days)
    return ad.memo(key, lambda: _analyze(ad, code, load, min_amplitude, smooth_days))


def _analyze(ad: AssetData, code: str, load: str, min_amplitude: float | None,
             smooth_days: int) -> dict:
    frame = pd.concat({"x": ad.driver_series(load, "D"), "y": ad.as_series(code, "D")},
                      axis=1).dropna()
    result = {"code": code, "sensor_id": code, "load": load,
              "load_sensor": ad.driver_sensors[load]}
    if len(frame) < 10:
        return {**result, "metrics": {}, "n_cycles": 0, "cycles": [],
                "note": "not enough overlapping data"}
    frame["x"] = frame["x"].rolling(smooth_days, center=True, min_periods=1).mean()
    x, y, t = frame["x"].to_numpy(), frame["y"].to_numpy(), frame.index
    if min_amplitude is None:
        min_amplitude = 0.07 * float(np.ptp(x))   # ignore small wiggles by default
    if min_amplitude <= 0:
        return {**result, "metrics": {}, "n_cycles": 0, "cycles": [],
                "note": "the load does not vary"}

    points = turning_points(x, min_amplitude)
    cycles = [cycle_metrics(x, y, t, c) for c in split_cycles(points)]
    days = (t[-1] - t[0]) / pd.Timedelta(days=1)
    result.update({"min_amplitude": round(min_amplitude, 3), "n_turning_points": len(points)})
    if len(cycles) < 2:
        return {**result, "metrics": {}, "n_cycles": len(cycles), "cycles": cycles,
                "note": "fewer than 2 complete load cycles; lower min_amplitude or wait for "
                        "more data"}
    table = pd.DataFrame(cycles)
    metrics = summarize(table, x, y, days, len(points))
    indices = {"lloyd_hi": _clean(table["lloyd_hi"].median()),
               "zuecco_ratio": _clean(table["zuecco_ratio"].median()),
               "normalized_area": _clean(table["signed_normalized_area"].median())}
    lag_days = table["phase_lag_days"].median()
    phase_h = None if not np.isfinite(lag_days) else round(float(lag_days) * 24, 1)
    return {**result,
            "indices": indices,
            "consensus": consensus(indices, phase_h),
            "index_descriptions": {
                "lloyd_hi": "Lloyd et al. (2016) hysteresis index, [-1, 1], > 0 clockwise",
                "zuecco_ratio": "rising / falling branch area on normalised axes (Zuecco "
                                "et al. 2016, ratio form), ~1 weak, > 1 clockwise",
                "normalized_area": "signed loop area / (load range x response range), > 0 "
                                   "clockwise"},
            "metrics": {k: _clean(v) for k, v in metrics.items()},
            "n_cycles": len(cycles),
            "n_metrics": len(metrics),
            "descriptions": METRIC_DESCRIPTIONS,
            "cycles": [{k: (_clean(v) if isinstance(v, float) else v) for k, v in c.items()}
                       for c in cycles],
            "loop": {"load": np.round(x, 3).tolist(), "response": np.round(y, 3).tolist(),
                     "timestamps": [ts.isoformat() for ts in t]}}
