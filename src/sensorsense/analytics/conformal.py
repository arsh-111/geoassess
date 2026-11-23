"""Forecast intervals with Conformalized Quantile Regression (CQR, Romano et al., 2019).

A quantile model alone gives intervals that *look* calibrated but often are not. CQR fixes that
with a held-out calibration set:

    1. fit lower / upper quantile models (LightGBM, alpha/2 and 1 - alpha/2) on training data
    2. on calibration data compute conformity scores  E = max(q_lo - y, y - q_hi)
    3. widen every interval by Q = the (1 - alpha)(1 + 1/n) empirical quantile of E

The guarantee (coverage >= 1 - alpha) holds when calibration and future data are exchangeable.
Scores are computed per forecast horizon ("Mondrian" CQR), since a 72 h forecast is less
certain than a 6 h one. Time series are not truly exchangeable, and a regime change (such as a
developing defect) breaks the guarantee; ``evaluate_cqr`` measures coverage on held-out data so
that this is visible instead of assumed.

Adaptive Conformal Inference (ACI, Gibbs & Candes, 2021) restores long-run coverage under
such shifts: after every outcome becomes known it nudges the working miscoverage level,
alpha_t+1 = alpha_t + gamma * (alpha - miss_t), and keeps a rolling window of recent scores.
Feedback is delayed realistically: the error of a 72 h forecast is only known 72 h later.

Forecast setup: from each origin time t predict y(t + h) - y(t) for h = 6..72 h, using the
current reading, its recent changes, antecedent rainfall, reservoir level and season. Future
rain is unknown at forecast time, so it is part of the uncertainty, as it would be in practice.
"""

from __future__ import annotations

import heapq

import numpy as np
import pandas as pd

from .. import data

STEP = "6h"
STEP_HOURS = 6
HORIZONS = tuple(range(1, 13))   # 1..12 steps = 6..72 hours
ALPHA = 0.1                      # 90 % intervals


def build_features(sensor_id: str) -> pd.DataFrame:
    """Features known at each origin time (no future information)."""
    y = data.as_series(sensor_id, STEP)
    drv = data.driver_frame(STEP)
    f = pd.DataFrame(index=y.index)
    f["y"] = y
    for k in (1, 4, 12):
        f[f"dy_{k}"] = y - y.shift(k)
    for k in (1, 4, 12, 28):  # rain over the last 6 h, 1 d, 3 d, 7 d
        f[f"rain_{k}"] = drv["rainfall"].rolling(k, min_periods=1).sum()
    f["level"] = drv["reservoir"]
    f["dlevel_4"] = drv["reservoir"] - drv["reservoir"].shift(4)
    f["temp"] = drv["temperature"]
    doy = 2 * np.pi * f.index.day_of_year.to_numpy() / 365.25
    f["season_sin"], f["season_cos"] = np.sin(doy), np.cos(doy)
    return f


def stack_horizons(features: pd.DataFrame) -> pd.DataFrame:
    """One row per (origin, horizon): target = y(t + h) - y(t)."""
    rows = []
    for h in HORIZONS:
        part = features.copy()
        part["horizon"] = h
        part["target"] = features["y"].shift(-h) - features["y"]
        rows.append(part)
    return pd.concat(rows).dropna()


def _quantile_model(alpha: float, seed: int = 0):
    import lightgbm as lgb

    return lgb.LGBMRegressor(objective="quantile", alpha=alpha, n_estimators=300,
                             learning_rate=0.05, num_leaves=15, min_child_samples=30,
                             random_state=seed, verbose=-1)


class CQR:
    """Conformalized quantile regression with per-horizon calibration."""

    def __init__(self, alpha: float = ALPHA):
        self.alpha = alpha
        self.lower = _quantile_model(alpha / 2)
        self.upper = _quantile_model(1 - alpha / 2)
        self.margin: dict[int, float] = {}
        self.scores: dict[int, np.ndarray] = {}

    def fit(self, train: pd.DataFrame, calibration: pd.DataFrame) -> CQR:
        cols = self.columns = [c for c in train.columns if c != "target"]
        self.lower.fit(train[cols], train["target"])
        self.upper.fit(train[cols], train["target"])
        scores = self.conformity_scores(calibration)
        for h, group in scores.groupby(calibration["horizon"]):
            n = len(group)
            level = min(1.0, np.ceil((n + 1) * (1 - self.alpha)) / n)
            self.margin[int(h)] = float(np.quantile(group, level, method="higher"))
            self.scores[int(h)] = group.to_numpy()
        return self

    def conformity_scores(self, frame: pd.DataFrame) -> pd.Series:
        lo, hi = self._raw(frame)
        return np.maximum(lo - frame["target"], frame["target"] - hi)

    def _raw(self, frame: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
        lo = pd.Series(self.lower.predict(frame[self.columns]), frame.index)
        hi = pd.Series(self.upper.predict(frame[self.columns]), frame.index)
        return np.minimum(lo, hi), np.maximum(lo, hi)

    def predict(self, frame: pd.DataFrame) -> tuple[pd.Series, pd.Series, pd.Series, pd.Series]:
        """Raw quantile interval and conformal interval (lo, hi, cqr_lo, cqr_hi)."""
        lo, hi = self._raw(frame)
        margin = frame["horizon"].map(self.margin).fillna(max(self.margin.values()))
        return lo, hi, lo - margin, hi + margin


class AdaptiveConformal:
    """ACI margins per horizon, with a rolling window of conformity scores."""

    def __init__(self, initial_scores: dict[int, np.ndarray], alpha: float = ALPHA,
                 gamma: float = 0.005, window: int = 400):
        self.alpha, self.gamma, self.window = alpha, gamma, window
        self.scores = {h: list(v[-window:]) for h, v in initial_scores.items()}
        self.alpha_t = {h: alpha for h in initial_scores}

    def margin(self, h: int) -> float:
        level = 1 - self.alpha_t[h]
        if level >= 1:  # alpha_t <= 0: be as conservative as the observed scores allow
            return float(max(self.scores[h]))
        return float(np.quantile(self.scores[h], max(level, 0.0)))

    def update(self, h: int, score: float, margin_used: float) -> None:
        missed = score > margin_used
        self.alpha_t[h] += self.gamma * (self.alpha - float(missed))
        self.scores[h].append(score)
        del self.scores[h][: -self.window]


def run_adaptive(model: CQR, frame: pd.DataFrame, aci: AdaptiveConformal
                 ) -> tuple[pd.Series, pd.Series]:
    """Walk forward through ``frame`` in time, issuing intervals and learning from each
    outcome only once it would have been observed. Returns the conformal (lower, upper)."""
    lo, hi = model._raw(frame)
    scores = np.maximum(lo - frame["target"], frame["target"] - hi)
    origins = frame.index.to_numpy()
    horizons = frame["horizon"].to_numpy().astype(int)
    lo_v, hi_v, sc_v = lo.to_numpy(), hi.to_numpy(), scores.to_numpy()
    lower, upper = np.empty(len(frame)), np.empty(len(frame))

    # Min-heap of outcomes not yet observed, ordered by the time they become known.
    pending: list[tuple[np.datetime64, int, int, float, float]] = []
    for i in np.lexsort((horizons, origins)):
        now = origins[i]
        while pending and pending[0][0] <= now:
            _, _, h, score, used = heapq.heappop(pending)
            aci.update(h, score, used)
        m = aci.margin(horizons[i])
        lower[i], upper[i] = lo_v[i] - m, hi_v[i] + m
        known_at = now + np.timedelta64(int(horizons[i]) * STEP_HOURS, "h")
        heapq.heappush(pending, (known_at, int(i), int(horizons[i]), float(sc_v[i]), m))
    return pd.Series(lower, frame.index), pd.Series(upper, frame.index)


def _chronological_split(stacked: pd.DataFrame, cuts: tuple[float, ...]) -> list[pd.DataFrame]:
    origins = stacked.index.unique().sort_values()
    bounds = [origins[0], *[origins[int(c * len(origins))] for c in cuts], origins[-1]]
    parts = []
    for i, (a, b) in enumerate(zip(bounds[:-1], bounds[1:], strict=True)):
        last = i == len(bounds) - 2
        mask = (stacked.index >= a) & ((stacked.index <= b) if last else (stacked.index < b))
        parts.append(stacked[mask])
    return parts


def _coverage(y: pd.Series, lo: pd.Series, hi: pd.Series) -> dict:
    return {"coverage": round(float(((y >= lo) & (y <= hi)).mean()), 3),
            "mean_width": round(float((hi - lo).mean()), 3)}


def evaluate_cqr(sensor_id: str, alpha: float = ALPHA) -> dict:
    """Train 60 % / calibrate 20 % / test 20 % (chronological); empirical test coverage of
    raw quantile regression, split CQR, and CQR with adaptive conformal inference."""
    stacked = stack_horizons(build_features(sensor_id))
    train, calib, test = _chronological_split(stacked, (0.6, 0.8))
    model = CQR(alpha).fit(train, calib)
    lo, hi, clo, chi = model.predict(test)
    alo, ahi = run_adaptive(model, test, AdaptiveConformal(model.scores, alpha))
    y = test["target"]
    return {"sensor_id": sensor_id, "target_coverage": 1 - alpha,
            "quantile_regression": _coverage(y, lo, hi),
            "cqr": _coverage(y, clo, chi),
            "cqr_adaptive": _coverage(y, alo, ahi),
            "test_start": test.index.min().isoformat(), "n_test": int(len(test))}


def forecast_cqr(sensor_id: str, horizon_hours: int = 72, alpha: float = ALPHA) -> dict:
    """Forecast from the latest reading with adaptive conformal intervals.

    Train on the first 60 %, calibrate on the next 20 %, then walk the adaptive state forward
    through the most recent 20 % so the margins reflect current behaviour.
    """
    features = build_features(sensor_id)
    stacked = stack_horizons(features)
    train, calib, recent = _chronological_split(stacked, (0.6, 0.8))
    model = CQR(alpha).fit(train, calib)
    aci = AdaptiveConformal(model.scores, alpha)
    run_adaptive(model, recent, aci)

    origin = features.dropna().iloc[[-1]]
    steps = [h for h in HORIZONS if h * STEP_HOURS <= max(STEP_HOURS, horizon_hours)]
    rows = pd.concat([origin.assign(horizon=h) for h in steps])
    lo, hi = model._raw(rows)
    now, t0 = float(origin["y"].iloc[0]), origin.index[0]
    points = []
    for i, h in enumerate(steps):
        m = aci.margin(h)
        points.append({"timestamp": (t0 + pd.Timedelta(hours=h * STEP_HOURS)).isoformat(),
                       "horizon_hours": h * STEP_HOURS,
                       "yhat": round(now + float((lo.iloc[i] + hi.iloc[i]) / 2), 3),
                       "lower": round(now + float(lo.iloc[i]) - m, 3),
                       "upper": round(now + float(hi.iloc[i]) + m, 3)})
    return {"sensor_id": sensor_id,
            "method": "CQR (LightGBM quantiles) + adaptive conformal calibration",
            "coverage_target": 1 - alpha, "origin": t0.isoformat(), "latest": round(now, 3),
            "points": points}
