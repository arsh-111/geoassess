"""Instrument and telemetry data-quality checks on raw (hourly) readings.

Before blaming the structure, rule out the instrument. Each check returns a finding or nothing:

    gaps        stretches of missing readings
    flatline    the value stops changing (stuck sensor, frozen logger)
    spikes      isolated readings that jump and immediately return (telemetry corruption)
    step        a sudden permanent offset (re-zeroing, logger swap, damaged cable)
    range       values outside the instrument's physical range
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .accessor import AssetData

FLATLINE_HOURS = 24
STEP_SIGMAS = 6.0       # a step must exceed this many hourly-difference noise units
# (6 sigma keeps survey-grade instruments, whose offsets are only ~7-10 sigma of their
# hourly noise; the persistence test below rejects spikes and noise bursts)
SPIKE_SIGMAS = 10.0
GAP_HOURS = 6


def _diff_sigma(values: np.ndarray) -> float:
    d = np.diff(values)
    return float(max(1.4826 * np.median(np.abs(d - np.median(d))), 1e-9))


def find_gaps(df: pd.DataFrame) -> list[dict]:
    dt = df["timestamp"].diff() / pd.Timedelta(hours=1)
    out = []
    for i in np.flatnonzero(dt.to_numpy() > GAP_HOURS):
        out.append({"start": df["timestamp"].iloc[i - 1].isoformat(),
                    "end": df["timestamp"].iloc[i].isoformat(),
                    "missing_hours": int(dt.iloc[i] - 1)})
    return out


def find_flatline(df: pd.DataFrame) -> dict | None:
    """Longest current run of identical readings at the end of the record."""
    v = df["value"].to_numpy()
    run = 1
    while run < len(v) and v[-run - 1] == v[-1]:
        run += 1
    if run < FLATLINE_HOURS:
        return None
    return {"since": df["timestamp"].iloc[-run].isoformat(), "hours": int(run),
            "value": float(v[-1])}


def find_spikes(df: pd.DataFrame) -> list[dict]:
    """Single readings far from *both* neighbours, in opposite directions."""
    v = df["value"].to_numpy()
    if len(v) < 3:
        return []
    sigma = _diff_sigma(v)
    jump_in = v[1:-1] - v[:-2]
    jump_out = v[2:] - v[1:-1]
    is_spike = ((np.abs(jump_in) > SPIKE_SIGMAS * sigma) & (np.abs(jump_out) > SPIKE_SIGMAS * sigma)
                & (np.sign(jump_in) != np.sign(jump_out)))
    return [{"timestamp": df["timestamp"].iloc[i + 1].isoformat(),
             "value": float(v[i + 1]), "jump": round(float(jump_in[i]), 3)}
            for i in np.flatnonzero(is_spike)]


def find_step(df: pd.DataFrame, window: int = 48) -> dict | None:
    """Largest abrupt hour-to-hour jump that persists (the level stays shifted afterwards)."""
    v = df["value"].to_numpy()
    if len(v) < 2 * window + 2:
        return None
    sigma = _diff_sigma(v)
    d = np.diff(v)
    candidates = np.flatnonzero(np.abs(d) > STEP_SIGMAS * sigma)
    best = None
    for i in candidates:
        if i < window or i + 1 + window > len(v):
            continue
        before = np.median(v[i - window + 1 : i + 1])
        after = np.median(v[i + 1 : i + 1 + window])
        persistent = abs((after - before) - d[i]) < 0.5 * abs(d[i])
        if persistent and (best is None or abs(d[i]) > abs(best["size"])):
            best = {"timestamp": df["timestamp"].iloc[i + 1].isoformat(),
                    "size": round(float(d[i]), 3), "noise_sigma": round(sigma, 4)}
    return best


def find_out_of_range(df: pd.DataFrame, limits: tuple[float, float] | None) -> dict | None:
    if not limits:
        return None
    lo, hi = limits
    bad = (df["value"] < lo) | (df["value"] > hi)
    return {"count": int(bad.sum()), "limits": list(limits)} if bad.any() else None


# Checks that make no sense for an instrument type: a rain gauge reads zero for days in the dry
# season (not a flatline) and its readings are naturally spiky.
SKIPPED_CHECKS = {"rain_gauge": {"flatline", "spikes", "step"},
                  # progress stalls on non-working days and jumps when a bench is blasted
                  "excavation_progress": {"flatline", "spikes", "step"},
                  # traffic is zero at night and bursty by nature
                  "traffic_load": {"flatline", "spikes", "step"},
                  # vibration is impulsive by nature: bursts are the signal, not telemetry faults
                  "vibration": {"spikes"}}


def check_quality(ad: AssetData, code: str, recent_days: int | None = 60) -> dict:
    """Run all applicable checks, optionally on the most recent ``recent_days`` only."""
    return ad.memo(("quality", code, recent_days), lambda: _check(ad, code, recent_days))


def _check(ad: AssetData, code: str, recent_days: int | None) -> dict:
    df = ad.get_series(code)
    spec = ad.spec(code)
    if df.empty:
        return {"code": code, "sensor_id": code, "window_days": recent_days,
                "issues": ["no_data"], "gaps": [], "flatline": None, "spikes": [],
                "step": None, "out_of_range": None}
    if recent_days:
        df = df[df["timestamp"] > df["timestamp"].iloc[-1] - pd.Timedelta(days=recent_days)]
        df = df.reset_index(drop=True)
    checks = {"gaps": lambda: find_gaps(df), "flatline": lambda: find_flatline(df),
              "spikes": lambda: find_spikes(df), "step": lambda: find_step(df),
              "out_of_range": lambda: find_out_of_range(df, spec.limits)}
    skipped = SKIPPED_CHECKS.get(spec.kind, set())
    findings = {name: (None if name in skipped else run()) for name, run in checks.items()}
    issues = [k for k, v in findings.items() if v]
    return {"code": code, "sensor_id": code, "window_days": recent_days, "issues": issues,
            **findings}
