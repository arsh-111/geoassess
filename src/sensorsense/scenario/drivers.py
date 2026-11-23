"""Environmental drivers: rainfall, air temperature and reservoir level.

The reservoir level is not drawn from a formula; it comes from a daily water balance
(catchment runoff in, operating releases and spill out), so it rises after storms and is
drawn down in the dry season exactly as an operated reservoir would be.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.signal import lfilter

# --- Reservoir and catchment constants (orders of magnitude of a mid-size embankment dam) ---
FOUNDATION_LEVEL = 500.0      # m above datum, river bed at the dam axis
FULL_SUPPLY_LEVEL = 540.0     # m, normal maximum operating level (spillway crest)
MIN_OPERATING_LEVEL = 524.0   # m
CATCHMENT_AREA_M2 = 150e6     # 150 km2
RUNOFF_COEFFICIENT = 0.45
RUNOFF_ROUTING_DAYS = 4.0     # linear-reservoir time constant of the catchment
SURFACE_AREA_M2 = 2.5e6       # reservoir surface area near FSL
MIN_RELEASE_M3S = 1.0         # compensation flow
RELEASE_GAIN_M3S_PER_M = 25.0 # how hard operators push the level toward the rule curve
SPILL_GAIN_M3S_PER_M = 400.0  # uncontrolled spillway discharge above FSL


@dataclass(frozen=True)
class Drivers:
    """Hourly driver series aligned on one index."""

    index: pd.DatetimeIndex
    rainfall: np.ndarray       # mm/h
    air_temp: np.ndarray       # degC
    reservoir: np.ndarray      # m above datum


def _wet_season_weight(day_of_year: np.ndarray) -> np.ndarray:
    """0..1 monsoon intensity, peaking in mid-July."""
    return np.exp(-(((day_of_year - 200.0) / 45.0) ** 2))


def simulate_rainfall(index: pd.DatetimeIndex, rng: np.random.Generator,
                      extreme_storm_at: pd.Timestamp | None = None) -> np.ndarray:
    """Storm-based hourly rainfall: Poisson storm arrivals, gamma durations, peaked intensity."""
    n = len(index)
    rain = np.zeros(n)
    storm_rate = 0.002 + 0.035 * _wet_season_weight(index.day_of_year.to_numpy())
    starts = np.flatnonzero(rng.random(n) < storm_rate)
    for s in starts:
        duration = max(2, int(rng.gamma(2.0, 4.0)))
        peak = rng.exponential(6.0)
        profile = np.sin(np.linspace(0, np.pi, duration + 2)[1:-1])  # rises, peaks, decays
        end = min(n, s + duration)
        rain[s:end] += peak * profile[: end - s]

    if extreme_storm_at is not None:  # a ~180 mm, 24 h design-type storm
        s = index.get_indexer([extreme_storm_at], method="nearest")[0]
        profile = np.sin(np.linspace(0, np.pi, 26)[1:-1])
        rain[s : s + 24] += 180.0 * profile / profile.sum()
    return np.round(rain, 2)


def simulate_air_temperature(index: pd.DatetimeIndex, rainfall: np.ndarray,
                             rng: np.random.Generator) -> np.ndarray:
    """Seasonal + diurnal cycle, slow weather anomalies (AR(1)) and cooling during rain."""
    doy = index.day_of_year.to_numpy()
    hour = index.hour.to_numpy()
    seasonal = 24.0 + 7.0 * np.sin(2 * np.pi * (doy - 110) / 365.25)
    diurnal = 5.0 * np.sin(2 * np.pi * (hour - 9) / 24)

    anomaly = lfilter([1.0], [1.0, -0.995], rng.normal(0, 0.12, len(index)))  # AR(1) weather

    rain_cooling = -0.6 * np.convolve(rainfall, np.ones(6) / 6, mode="full")[: len(index)]
    return seasonal + diurnal + anomaly + rain_cooling


def _rule_curve(day_of_year: np.ndarray) -> np.ndarray:
    """Target level: hold FSL after the monsoon, draw down for irrigation until June."""
    phase = 2 * np.pi * (day_of_year - 300) / 365.25  # highest target around late October
    return MIN_OPERATING_LEVEL + 3.0 + (FULL_SUPPLY_LEVEL - MIN_OPERATING_LEVEL - 3.0) * (
        0.5 + 0.5 * np.cos(phase))


def irrigation_releases(days: pd.DatetimeIndex, rng: np.random.Generator) -> np.ndarray:
    """Dry-season canal release campaigns (m3/s): on for 5-14 days, then off for a while.

    Operators switch these on and off independently of the weather, which is what lets the
    reservoir's own effect on the instruments be told apart from the rain's.
    """
    release = np.zeros(len(days))
    dry = _wet_season_weight(days.day_of_year.to_numpy()) < 0.2
    d = 0
    while d < len(days):
        if dry[d] and rng.random() < 0.08:
            length = int(rng.integers(5, 15))
            release[d : d + length] = rng.uniform(3.0, 7.0)
            d += length + int(rng.integers(3, 10))  # canal closed between campaigns
        else:
            d += 1
    return release


def simulate_reservoir(index: pd.DatetimeIndex, rainfall: np.ndarray, air_temp: np.ndarray,
                       rng: np.random.Generator, start_level: float = 536.0) -> np.ndarray:
    """Daily water balance, then interpolated to hourly."""
    daily_rain_mm = pd.Series(rainfall, index=index).resample("D").sum()
    daily_temp = pd.Series(air_temp, index=index).resample("D").mean().to_numpy()
    days = daily_rain_mm.index
    target = _rule_curve(days.day_of_year.to_numpy())
    irrigation = irrigation_releases(days, rng)

    level = np.empty(len(days))
    h = start_level
    routed = 0.0  # catchment storage (m3) feeding the reservoir
    for d in range(len(days)):
        routed += daily_rain_mm.iloc[d] / 1000.0 * CATCHMENT_AREA_M2 * RUNOFF_COEFFICIENT
        inflow_m3 = routed / RUNOFF_ROUTING_DAYS
        routed -= inflow_m3

        release = MIN_RELEASE_M3S + RELEASE_GAIN_M3S_PER_M * max(0.0, h - target[d])
        if h > MIN_OPERATING_LEVEL + 2.0:
            release += irrigation[d]
        spill = SPILL_GAIN_M3S_PER_M * max(0.0, h - FULL_SUPPLY_LEVEL)
        evaporation_m = 0.0002 * max(daily_temp[d], 0.0)  # ~5 mm/day at 25 degC
        outflow_m3 = (release + spill) * 86400

        h += (inflow_m3 - outflow_m3) / SURFACE_AREA_M2 - evaporation_m
        h = float(np.clip(h, MIN_OPERATING_LEVEL - 2.0, FULL_SUPPLY_LEVEL + 1.5))
        level[d] = h

    # Daily levels are end-of-day values; interpolate smoothly to the hourly grid.
    daily_times = days + pd.Timedelta(hours=23)
    return np.interp(index.asi8, daily_times.asi8, level)


def simulate_drivers(index: pd.DatetimeIndex, rng: np.random.Generator,
                     extreme_storm_at: pd.Timestamp | None = None) -> Drivers:
    rainfall = simulate_rainfall(index, rng, extreme_storm_at)
    air_temp = simulate_air_temperature(index, rainfall, rng)
    reservoir = simulate_reservoir(index, rainfall, air_temp, rng)
    return Drivers(index=index, rainfall=rainfall, air_temp=air_temp, reservoir=reservoir)
