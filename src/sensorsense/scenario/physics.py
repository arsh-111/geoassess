"""Shared instrument physics used by every asset template.

* ``lag_kernel`` / ``lagged``: a pure delay followed by exponential spreading. The delay is the
  ground-truth lag that the lag-analysis pipeline must recover.
* ``play_operator``: backlash hysteresis (output follows the input only once the gap closes).
* ``measurement_noise``: white noise plus a slow AR(1) wander (logger temperature, cable drift).
* ``s_ramp``: smooth 0 -> 1 progression used to grow incidents.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.signal import lfilter


@dataclass(frozen=True)
class Response:
    """Linear lagged response of an instrument to one driver."""

    gain: float          # instrument units per driver unit
    delay_h: int         # pure delay = ground-truth lag (hours)
    tau_h: float         # exponential spreading after the delay (hours)
    play_width: float = 0.0  # >0 adds hysteresis: backlash width in driver units
    transform: str = "level"  # "level" (driver - reference) | "rate" (positive increments)


def lag_kernel(delay_h: int, tau_h: float) -> np.ndarray:
    """Delayed exponential kernel, normalised to unit area. Its peak is at ``delay_h``."""
    tau_h = max(float(tau_h), 1e-3)
    length = int(delay_h) + int(6 * tau_h) + 1
    k = np.arange(length, dtype=float)
    kernel = np.where(k >= delay_h, np.exp(-(k - delay_h) / tau_h), 0.0)
    return kernel / kernel.sum()


def effective_lag_hours(resp: Response, step_hours: float) -> float:
    """Ground-truth lag as seen at an analysis resolution of ``step_hours``.

    Averaging hourly data into bins spreads each hour of the kernel over the two neighbouring
    bins (a triangular weight). The bin where the binned kernel peaks is the lag an ideal
    estimator should report at that resolution. At hourly resolution it equals ``delay_h``.
    """
    kernel = lag_kernel(resp.delay_h, resp.tau_h)
    hours = np.arange(len(kernel))
    n_bins = int(len(kernel) / step_hours) + 2
    binned = [np.sum(kernel * np.clip(1 - np.abs(hours - m * step_hours) / step_hours, 0, None))
              for m in range(n_bins)]
    return float(np.argmax(binned) * step_hours)


def lagged(x: np.ndarray, delay_h: int, tau_h: float) -> np.ndarray:
    """Causal convolution of a driver with the lag kernel (edge-padded to avoid start-up dips)."""
    kernel = lag_kernel(delay_h, tau_h)
    padded = np.concatenate([np.full(len(kernel), x[0]), x])
    return np.convolve(padded, kernel, mode="full")[len(kernel): len(kernel) + len(x)]


def play_operator(x: np.ndarray, width: float) -> np.ndarray:
    """Backlash (play) hysteresis: output only follows the input once the gap is closed."""
    if width <= 0:
        return x
    out = np.empty_like(x)
    half = width / 2
    prev = float(x[0])
    out[0] = prev
    for i, v in enumerate(x.tolist()[1:], start=1):
        lo, hi = v - half, v + half
        prev = lo if prev < lo else (hi if prev > hi else prev)
        out[i] = prev
    return out


def driven(resp: Response | None, driver: np.ndarray) -> np.ndarray:
    """Response of one instrument to one (already referenced) driver series."""
    if resp is None:
        return np.zeros_like(driver, dtype=float)
    x = driver
    if resp.transform == "rate":
        x = np.clip(np.diff(driver, prepend=driver[0]), 0.0, None)
    loaded = lagged(x, resp.delay_h, resp.tau_h)
    return resp.gain * play_operator(loaded, resp.play_width)


def measurement_noise(n: int, std: float, rng: np.random.Generator) -> np.ndarray:
    """White noise plus a slow AR(1) wander (logger temperature effects, cable drift)."""
    if std == 0:
        return np.zeros(n)
    white = rng.normal(0, std, n)
    wander = lfilter([1.0], [1.0, -0.999], rng.normal(0, 0.05 * std, n))  # AR(1)
    return white + wander


def ar1(n: int, phi: float, std: float, rng: np.random.Generator) -> np.ndarray:
    """AR(1) process (e.g. weather anomalies)."""
    return lfilter([1.0], [1.0, -phi], rng.normal(0, std, n))


def s_ramp(index: pd.DatetimeIndex, start: pd.Timestamp, days: float) -> np.ndarray:
    """Smooth 0 -> 1 progression starting at ``start`` (S-curve over ``days``)."""
    t = (index - start) / pd.Timedelta(days=1)
    x = np.clip(np.asarray(t, dtype=float) / days, 0.0, 1.0)
    return x * x * (3 - 2 * x)
