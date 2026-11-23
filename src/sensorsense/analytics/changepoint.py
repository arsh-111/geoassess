"""Changepoint detection with PELT (Killick, Fearnhead & Eckley, 2012).

Design choices
    * Cost: Gaussian mean-shift cost (sum of squared deviations). With cumulative sums of x and
      x^2 every segment cost is O(1), and PELT pruning makes the whole search close to linear.
    * Penalty: BIC-scaled, ``beta = bic_scale * sigma^2 * log(n)``. Sigma is estimated robustly
      from first differences (MAD), so the same setting works for any unit or noise level.
    * Cumulative signals (displacement, settlement, cumulative seepage) are ramps or random
      walks. A mean-shift model cuts a ramp into a staircase of many fake changepoints.
      For those signals ``mode="rate"`` runs the detector on first differences instead, so it
      finds changes in *rate*, which is what an engineer means by a change.
    * Post-processing: a minimum segment length, and weak changepoints are merged away unless
      the shift is statistically clear (t-test) and, for levels, larger than the noise.

``optimal_partitioning`` is the exact O(n^2) reference algorithm without pruning. It is kept
for the validation benchmark that checks PELT returns the same answer much faster.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


class _MeanShiftCost:
    """O(1) Gaussian segment cost from prefix sums: sum((x - mean)^2) over x[a:b]."""

    def __init__(self, x: np.ndarray):
        self.s1 = np.concatenate([[0.0], np.cumsum(x)])
        self.s2 = np.concatenate([[0.0], np.cumsum(x * x)])

    def __call__(self, a: int | np.ndarray, b: int) -> float | np.ndarray:
        n = np.maximum(b - a, 1)
        total = self.s1[b] - self.s1[a]
        return (self.s2[b] - self.s2[a]) - total * total / n


def robust_sigma(x: np.ndarray) -> float:
    """Noise std from first differences: insensitive to level shifts and trends."""
    d = np.diff(x)
    mad = np.median(np.abs(d - np.median(d)))
    return float(max(1.4826 * mad / np.sqrt(2), 1e-9))


def bic_penalty(x: np.ndarray, bic_scale: float = 1.0) -> float:
    return bic_scale * robust_sigma(x) ** 2 * np.log(len(x))


def _backtrack(last_change: np.ndarray) -> list[int]:
    changes, t = [], len(last_change) - 1
    while t > 0:
        t = int(last_change[t])
        if t > 0:
            changes.append(t)
    return sorted(changes)


def pelt(x: np.ndarray, penalty: float, min_size: int = 2) -> list[int]:
    """Return changepoint indices (start of each new segment), excluding 0 and len(x)."""
    n = len(x)
    cost = _MeanShiftCost(x)
    best = np.full(n + 1, np.inf)    # best[t] = optimal penalised cost of x[:t]
    best[0] = -penalty
    last_change = np.zeros(n + 1, dtype=int)
    candidates = np.array([0])

    for t in range(min_size, n + 1):
        long_enough = t - candidates >= min_size
        totals = best[candidates] + cost(candidates, t)
        valid_totals = np.where(long_enough, totals, np.inf)
        i = int(np.argmin(valid_totals))
        best[t] = valid_totals[i] + penalty
        last_change[t] = candidates[i]
        # Pruning: a start that is already worse than the optimum can never win later.
        keep = ~long_enough | (totals <= best[t])
        candidates = np.append(candidates[keep], t - min_size + 1)
    return _backtrack(last_change)


def optimal_partitioning(x: np.ndarray, penalty: float, min_size: int = 2) -> list[int]:
    """Exact O(n^2) dynamic programme (no pruning). Reference for benchmarking PELT."""
    n = len(x)
    cost = _MeanShiftCost(x)
    best = np.full(n + 1, np.inf)
    best[0] = -penalty
    last_change = np.zeros(n + 1, dtype=int)
    for t in range(min_size, n + 1):
        starts = np.arange(0, t - min_size + 1)
        totals = best[starts] + cost(starts, t) + penalty
        i = int(np.argmin(totals))
        best[t], last_change[t] = totals[i], starts[i]
    return _backtrack(last_change)


def _merge_weak_changes(x: np.ndarray, changes: list[int], sigma: float, min_t: float,
                        min_effect: float, rho: float = 0.0) -> list[int]:
    """Repeatedly drop the weakest changepoint until every remaining one is both
    statistically clear (two-sample t >= min_t) and practically relevant (|shift| >= min_effect).

    With autocorrelated noise (lag-1 correlation ``rho``) a segment mean is less certain than
    n independent samples suggest; the long-run std sigma*sqrt((1+rho)/(1-rho)) corrects that.
    """
    sigma = sigma * np.sqrt((1 + rho) / (1 - rho))
    while changes:
        bounds = [0, *changes, len(x)]
        segs = [x[bounds[i] : bounds[i + 1]] for i in range(len(bounds) - 1)]
        pairs = list(zip(segs[:-1], segs[1:], strict=True))
        shifts = np.array([abs(b.mean() - a.mean()) for a, b in pairs])
        t_stats = np.array([shift / (sigma * np.sqrt(1 / len(a) + 1 / len(b)))
                            for shift, (a, b) in zip(shifts, pairs, strict=True)])
        weak = (t_stats < min_t) | (shifts < min_effect)
        if not weak.any():
            break
        drop = int(np.argmin(np.where(weak, t_stats, np.inf)))
        changes = changes[:drop] + changes[drop + 1 :]
    return changes


def detect_changepoints(series: pd.Series, mode: str = "level", bic_scale: float = 2.0,
                        min_size: int = 14, min_t: float = 5.0,
                        min_shift_sigmas: float | None = None,
                        sigma: float | None = None, rho: float = 0.0) -> dict:
    """Changepoints of a regularly sampled series.

    mode: "level" finds shifts in the mean. "rate" finds shifts in the first difference and
          is the right choice for cumulative signals (see module docstring).
    min_shift_sigmas: smallest relevant shift in noise units. Defaults to 1 for levels; for
          rates the t-test alone decides, since small sustained rate changes matter.
    sigma: noise level of the signal, if known. Pass it for autocorrelated signals (such as
          model residuals): the difference-based estimate understates their level noise and
          the detector would then over-segment.
    rho: lag-1 autocorrelation of the noise, used to correct the significance test.
    """
    if mode not in ("level", "rate"):
        raise ValueError("mode must be 'level' or 'rate'")
    s = series.dropna()
    x = s.to_numpy(dtype=float)
    if len(x) < 3 * min_size:
        return {"mode": mode, "changepoints": [], "segments": []}

    signal = np.diff(x) if mode == "rate" else x
    sigma = sigma or robust_sigma(signal)
    penalty = bic_scale * sigma ** 2 * np.log(len(signal))
    changes = pelt(signal, penalty, min_size=min_size)
    if min_shift_sigmas is None:
        min_shift_sigmas = 1.0 if mode == "level" else 0.0
    changes = _merge_weak_changes(signal, changes, sigma, min_t, min_shift_sigmas * sigma, rho)
    offset = 1 if mode == "rate" else 0  # diff index i corresponds to x index i + 1

    bounds = [0, *[c + offset for c in changes], len(x)]
    segments = []
    for a, b in zip(bounds[:-1], bounds[1:], strict=True):
        seg = x[a:b]
        days = max((s.index[b - 1] - s.index[a]) / pd.Timedelta(days=1), 1.0)
        segments.append({"start": s.index[a].isoformat(), "end": s.index[b - 1].isoformat(),
                         "mean": round(float(seg.mean()), 3),
                         "rate_per_day": round(float((seg[-1] - seg[0]) / days), 4)})
    return {"mode": mode, "penalty": round(float(penalty), 4), "sigma": round(sigma, 6),
            "changepoints": [s.index[c + offset].isoformat() for c in changes],
            "segments": segments}
