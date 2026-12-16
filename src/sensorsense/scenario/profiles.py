"""Traversing-inclinometer surveys (v0.6 reduction layer), shared by the templates.

Conventions (the reduction code and the docs use the same ones):

* depths ``z_i = L, 2L, ..., N*L`` metres below the casing top, ascending; the reading at
  ``z_i`` is taken with the probe's lower wheels at ``z_i`` and measures the interval
  ``[z_i - L, z_i]`` (``L`` = wheel base = 0.5 m by default);
* a reading is ``R = K * sin(theta) + zero_offset + noise`` with ``K`` = 25 000 units
  (metric probe constant) by default. The 180-degree pass reads ``-K sin(theta) + zero``;
* deviation of an interval ``d_i = L (R0 - R180) / (2K)`` (m); checksum ``R0 + R180`` is twice
  the probe's zero offset;
* displacement profiles are given per interval (``incremental``) in mm, positive along A+ / B+;
  ``cumulative`` at ``z_i`` sums the intervals at and below ``z_i`` (fixed bottom).

Faults (all optional, recorded by the caller as ground truth):

* **bias shift**: a constant error ``e`` (units) on one face of one axis in one survey, so
  the deviations of that survey carry ``L e / (2K)`` per interval;
* **rotation**: from a probe change on, the probe axes are rotated by ``delta`` relative to the
  casing grooves: ``A' = A cos d + B sin d``, ``B' = -A sin d + B cos d``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

DEFAULT_K = 25_000.0
DEFAULT_INTERVAL_M = 0.5


@dataclass(frozen=True)
class Probe:
    serial: str
    zero_a: float          # zero offset (units) on the A axis; checksum_A = 2 * zero_a
    zero_b: float
    rotation_deg: float = 0.0   # probe axes relative to the casing grooves


@dataclass(frozen=True)
class SurveyFault:
    axis: str              # "a" | "b"
    face: str              # "0" | "180"
    error_units: float


@dataclass
class Survey:
    timestamp: pd.Timestamp
    probe: Probe
    reader_id: str
    faults: list[SurveyFault] = field(default_factory=list)
    notes: str | None = None


def depths(depth_m: float = 30.0, interval_m: float = DEFAULT_INTERVAL_M) -> np.ndarray:
    n = int(round(depth_m / interval_m))
    return np.round(interval_m * np.arange(1, n + 1), 6)


def monthly_schedule(index: pd.DatetimeIndex, rng: np.random.Generator, *,
                     every_days: float = 30.4, jitter_days: int = 4,
                     first_after_days: float = 6.0) -> list[pd.Timestamp]:
    """Survey times: about monthly (+- ``jitter_days``), on the hour between 09:00 and 15:00."""
    out: list[pd.Timestamp] = []
    k = 0
    while True:
        day = (index[0] + pd.Timedelta(days=first_after_days + k * every_days)).normalize()
        if k:
            day += pd.Timedelta(days=int(rng.integers(-jitter_days, jitter_days + 1)))
        ts = day + pd.Timedelta(hours=int(rng.integers(9, 16)))
        if ts > index[-1]:
            break
        if ts >= index[0] and (not out or ts > out[-1]):
            out.append(ts)
        k += 1
    return out


def initial_casing(n: int, rng: np.random.Generator, *, lean_a: float = 0.006,
                   lean_b: float = -0.004, wander: float = 0.0015
                   ) -> tuple[np.ndarray, np.ndarray]:
    """As-installed sin(theta) per interval: an overall lean plus a smooth random wander."""
    def walk(mean: float) -> np.ndarray:
        x = np.zeros(n)
        e = rng.normal(0, wander, n)
        for i in range(n):
            x[i] = (0.85 * x[i - 1] if i else 0.0) + e[i]
        return mean + x
    return walk(lean_a), walk(lean_b)


def traverse(survey: Survey, sin_a: np.ndarray, sin_b: np.ndarray, rng: np.random.Generator,
             *, k: float = DEFAULT_K, noise_units: float = 1.0) -> dict[str, list[float]]:
    """A0/A180/B0/B180 readings (integer units, as a digital probe stores them)."""
    n = len(sin_a)
    d = np.radians(survey.probe.rotation_deg)
    pa = sin_a * np.cos(d) + sin_b * np.sin(d)
    pb = -sin_a * np.sin(d) + sin_b * np.cos(d)
    noise = rng.normal(0, noise_units, (4, n))
    out = {"a0": k * pa + survey.probe.zero_a + noise[0],
           "a180": -k * pa + survey.probe.zero_a + noise[1],
           "b0": k * pb + survey.probe.zero_b + noise[2],
           "b180": -k * pb + survey.probe.zero_b + noise[3]}
    for f in survey.faults:
        out[f"{f.axis}{f.face}"] = out[f"{f.axis}{f.face}"] + f.error_units
    return {key: [float(v) for v in np.round(val)] for key, val in out.items()}


def survey_dict(survey: Survey, depth_list: np.ndarray, readings: dict[str, list[float]]
                ) -> dict:
    """Shaped like ``contracts.schemas.ProfileSurvey``."""
    return {"timestamp": survey.timestamp, "probe_serial": survey.probe.serial,
            "reader_id": survey.reader_id, "depths": [float(z) for z in depth_list],
            "a0": readings["a0"], "a180": readings["a180"], "b0": readings["b0"],
            "b180": readings["b180"], "notes": survey.notes}


def cumulative_from_bottom(incremental: np.ndarray) -> np.ndarray:
    """``cum[i] = sum(incremental[i:])`` along the last axis (fixed bottom)."""
    return np.flip(np.cumsum(np.flip(incremental, axis=-1), axis=-1), axis=-1)


def bias_error_mm(error_units: float, *, k: float = DEFAULT_K,
                  interval_m: float = DEFAULT_INTERVAL_M) -> float:
    """Deviation error per interval (mm) caused by a bias shift of ``error_units`` on one
    face: ``L e / (2K)`` (the sign follows the face: + for 0, - for 180)."""
    return 1000.0 * interval_m * error_units / (2.0 * k)
