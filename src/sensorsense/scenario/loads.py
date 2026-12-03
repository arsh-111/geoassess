"""Shared driver (load) process models used by every asset template.

Each driver comes from a process model rather than a sine wave:

* rainfall      Poisson storm arrivals with a seasonal rate, gamma durations, peaked profile
* temperature   seasonal + diurnal cycle, AR(1) weather anomalies, cooling during rain
* water_level   lake water balance with an outlet weir, or groundwater responding to rain
                recharge and pumping (the dam's reservoir balance lives in ``drivers.py``)
* excavation    staged progress (working hours, weekends, pauses) or bench blasting impulses
* traffic       daily / weekly cycles of trains or aircraft movements with holidays
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.signal import lfilter


def wet_season_weight(day_of_year: np.ndarray, peak_doy: float = 200.0,
                      width_days: float = 45.0) -> np.ndarray:
    """0..1 wet-season intensity, peaking on ``peak_doy`` (wraps around the year end)."""
    d = (day_of_year - peak_doy + 182.5) % 365.25 - 182.5
    return np.exp(-((d / width_days) ** 2))


def storm_rainfall(index: pd.DatetimeIndex, rng: np.random.Generator,
                   extreme_storm_at: pd.Timestamp | None = None, *,
                   base_rate: float = 0.002, wet_rate: float = 0.035,
                   wet_peak_doy: float = 200.0, wet_width_days: float = 45.0,
                   mean_peak_mm_h: float = 6.0, extreme_total_mm: float = 180.0) -> np.ndarray:
    """Storm-based hourly rainfall (mm/h): Poisson storm arrivals, gamma durations."""
    n = len(index)
    rain = np.zeros(n)
    doy = index.day_of_year.to_numpy()
    storm_rate = base_rate + wet_rate * wet_season_weight(doy, wet_peak_doy, wet_width_days)
    starts = np.flatnonzero(rng.random(n) < storm_rate)
    for s in starts:
        duration = max(2, int(rng.gamma(2.0, 4.0)))
        peak = rng.exponential(mean_peak_mm_h)
        profile = np.sin(np.linspace(0, np.pi, duration + 2)[1:-1])  # rises, peaks, decays
        end = min(n, s + duration)
        rain[s:end] += peak * profile[: end - s]

    if extreme_storm_at is not None and index[0] <= extreme_storm_at <= index[-1]:
        s = index.get_indexer([extreme_storm_at], method="nearest")[0]
        profile = np.sin(np.linspace(0, np.pi, 26)[1:-1])
        seg = rain[s: s + 24]
        seg += (extreme_total_mm * profile / profile.sum())[: len(seg)]
    return np.round(rain, 2)


def air_temperature(index: pd.DatetimeIndex, rainfall: np.ndarray | None,
                    rng: np.random.Generator, *, mean: float = 24.0, amplitude: float = 7.0,
                    warmest_doy: float = 201.3125, diurnal: float = 5.0,
                    heat_wave_at: pd.Timestamp | None = None,
                    heat_wave_days: float = 6.0, heat_wave_peak: float = 9.0) -> np.ndarray:
    """Seasonal + diurnal cycle, slow weather anomalies (AR(1)) and cooling during rain."""
    doy = index.day_of_year.to_numpy()
    hour = index.hour.to_numpy()
    seasonal = mean + amplitude * np.sin(2 * np.pi * (doy - (warmest_doy - 365.25 / 4)) / 365.25)
    daily = diurnal * np.sin(2 * np.pi * (hour - 9) / 24)

    anomaly = lfilter([1.0], [1.0, -0.995], rng.normal(0, 0.12, len(index)))  # AR(1) weather

    temp = seasonal + daily + anomaly
    if rainfall is not None:
        temp = temp - 0.6 * np.convolve(rainfall, np.ones(6) / 6, mode="full")[: len(index)]
    if heat_wave_at is not None:
        t = np.asarray((index - heat_wave_at) / pd.Timedelta(days=1), dtype=float)
        bump = np.where((t >= 0) & (t <= heat_wave_days), np.sin(np.pi * t / heat_wave_days), 0)
        temp = temp + heat_wave_peak * np.clip(bump, 0, None)
    return temp


def lake_level(index: pd.DatetimeIndex, rainfall: np.ndarray, air_temp: np.ndarray,
               rng: np.random.Generator, *, sill_level: float, start_level: float,
               catchment_m2: float, surface_m2: float, runoff_coefficient: float = 0.35,
               routing_days: float = 6.0, weir_coefficient: float = 60.0,
               abstraction_m3s: float = 0.4) -> np.ndarray:
    """Daily lake water balance with an uncontrolled outlet weir, interpolated to hourly."""
    daily_rain = pd.Series(rainfall, index=index).resample("D").sum()
    daily_temp = pd.Series(air_temp, index=index).resample("D").mean().to_numpy()
    days = daily_rain.index
    rain_mm = daily_rain.to_numpy()
    # Seasonal water abstraction campaigns (pumped water supply), switched by operators.
    abstraction = abstraction_m3s * (1.0 + 0.5 * (rng.random(len(days)) < 0.3))
    level = np.empty(len(days))
    h, routed = start_level, 0.0
    for d in range(len(days)):
        routed += rain_mm[d] / 1000.0 * catchment_m2 * runoff_coefficient
        inflow = routed / routing_days
        routed -= inflow
        outflow = weir_coefficient * max(0.0, h - sill_level) ** 1.5 + abstraction[d]
        evaporation = 0.00022 * max(daily_temp[d], 0.0)
        h += (inflow - outflow * 86400) / surface_m2 + rain_mm[d] / 1000.0 - evaporation
        level[d] = h
    return np.interp(index.asi8, (days + pd.Timedelta(hours=23)).asi8, level)


def groundwater_level(index: pd.DatetimeIndex, rainfall: np.ndarray | None,
                      rng: np.random.Generator, *, mean_level: float,
                      recharge_m_per_mm: float = 0.004, recession_days: float = 20.0,
                      seasonal_amplitude: float = 0.4, wettest_doy: float = 230.0,
                      drawdown: np.ndarray | None = None) -> np.ndarray:
    """Groundwater head (m): linear-reservoir recharge from rain, seasonal swing, pumping."""
    n = len(index)
    a = np.exp(-1.0 / (recession_days * 24))
    recharge = np.zeros(n)
    if rainfall is not None:
        recharge = lfilter([recharge_m_per_mm * (1 - a) * recession_days * 24], [1.0, -a],
                           rainfall)
        recharge -= np.median(recharge)
    doy = index.day_of_year.to_numpy()
    seasonal = seasonal_amplitude * np.cos(2 * np.pi * (doy - wettest_doy) / 365.25)
    wander = lfilter([1.0], [1.0, -0.999], rng.normal(0, 0.002, n))
    level = mean_level + seasonal + recharge + wander
    if drawdown is not None:
        level = level - drawdown
    return level


def staged_excavation(index: pd.DatetimeIndex, rng: np.random.Generator,
                      stages: list[tuple[pd.Timestamp, pd.Timestamp, float]],
                      work_hours: tuple[int, int] = (7, 19)) -> np.ndarray:
    """Cumulative excavation (m) advancing only in working hours on weekdays, by stages.

    ``stages`` = [(start, end, metres)]; between stages the works pause (struts, slabs).
    Random stoppages (breakdowns, inspections) of 1-4 days interrupt progress.
    """
    n = len(index)
    rate = np.zeros(n)
    hour = index.hour.to_numpy()
    weekday = index.day_of_week.to_numpy()
    working = (hour >= work_hours[0]) & (hour < work_hours[1]) & (weekday < 5)
    day_no = np.asarray((index - index[0]) / pd.Timedelta(days=1), dtype=int)
    stopped_days = set(np.flatnonzero(rng.random(day_no.max() + 5) < 0.04).tolist())
    stopped = np.isin(day_no, list(stopped_days))
    for start, end, metres in stages:
        active = working & ~stopped & (index >= start) & (index < end)
        # pro-rate stages that started before the window so totals stay consistent
        full_hours = _working_hours_between(start, end, work_hours)
        if full_hours > 0:
            rate[active] += metres / full_hours
    return np.cumsum(rate)


def _working_hours_between(start: pd.Timestamp, end: pd.Timestamp,
                           work_hours: tuple[int, int]) -> int:
    idx = pd.date_range(start, end, freq="h", inclusive="left")
    ok = (idx.hour >= work_hours[0]) & (idx.hour < work_hours[1]) & (idx.day_of_week < 5)
    return int(ok.sum() * 0.96)  # ~4 % stoppage days


def bench_blasting(index: pd.DatetimeIndex, rng: np.random.Generator, *,
                   start_depth: float, metres_per_year: float,
                   blasts_per_week: float = 2.0, blast_hour: int = 13,
                   pause: tuple[pd.Timestamp, pd.Timestamp] | None = None) -> np.ndarray:
    """Open-pit floor depth (m below rim): advances in steps at scheduled blasts (impulses)."""
    n = len(index)
    step = np.zeros(n)
    is_blast_hour = (index.hour == blast_hour) & (index.day_of_week < 5)
    candidates = np.flatnonzero(is_blast_hour)
    p = blasts_per_week / 5.0
    blasts = candidates[rng.random(len(candidates)) < p]
    if pause is not None:
        blasts = blasts[(index[blasts] < pause[0]) | (index[blasts] >= pause[1])]
    per_blast = metres_per_year / (52.0 * blasts_per_week)
    step[blasts] = per_blast * rng.uniform(0.7, 1.3, len(blasts))
    return start_depth + np.cumsum(step)


def traffic_load(index: pd.DatetimeIndex, rng: np.random.Generator, *, profile: str,
                 peak: float, growth_per_year: float = 0.03,
                 holidays: list[pd.Timestamp] | None = None) -> np.ndarray:
    """Hourly movements (trains or aircraft): daily profile x weekly factor x holidays."""
    hour = index.hour.to_numpy()
    weekday = index.day_of_week.to_numpy()
    if profile == "metro":
        shape = np.array([0.05, 0, 0, 0, 0, 0.3, 0.7, 1.0, 1.0, 0.8, 0.6, 0.6, 0.6, 0.6, 0.6,
                          0.7, 0.9, 1.0, 1.0, 0.8, 0.6, 0.5, 0.4, 0.2])
        week = np.where(weekday < 5, 1.0, 0.65)
    else:  # airport
        shape = np.array([0.1, 0.05, 0.05, 0.05, 0.1, 0.3, 0.7, 0.9, 1.0, 0.9, 0.8, 0.8, 0.8,
                          0.8, 0.8, 0.9, 1.0, 1.0, 0.9, 0.8, 0.7, 0.5, 0.3, 0.2])
        week = np.where(weekday < 5, 1.0, np.where(weekday == 5, 0.8, 0.9))
    years = np.asarray((index - index[0]) / pd.Timedelta(days=365.25), dtype=float)
    mean = peak * shape[hour] * week * (1 + growth_per_year * years)
    if holidays:
        day = index.normalize()
        mean = np.where(day.isin(pd.DatetimeIndex(holidays)), mean * 0.5, mean)
    return rng.poisson(np.clip(mean, 0, None)).astype(float)


def fixed_holidays(index: pd.DatetimeIndex) -> list[pd.Timestamp]:
    """Public holidays on fixed dates (synthetic calendar)."""
    out = []
    for year in range(index[0].year, index[-1].year + 1):
        for month, day in ((1, 1), (5, 1), (12, 25), (12, 26)):
            out.append(pd.Timestamp(year=year, month=month, day=day))
    return out


def barometric_pressure(index: pd.DatetimeIndex, rng: np.random.Generator,
                        rainfall: np.ndarray | None = None, *, mean: float = 101.0,
                        seasonal_amplitude: float = 0.45, highest_doy: float = 196.0,
                        synoptic_std: float = 0.9, synoptic_days: float = 3.5,
                        semidiurnal: float = 0.12, diurnal: float = 0.05,
                        storm_dip_kpa_per_mm: float = 0.02, storm_dip_max: float = 2.0
                        ) -> np.ndarray:
    """Station barometric pressure (kPa): seasonal term, synoptic weather systems, the
    atmospheric tide and a pressure dip around heavy rain.

    * seasonal: highest in (southern) winter, ``mean +- seasonal_amplitude``;
    * synoptic: two cascaded AR(1) filters (a smooth AR(2)-like process) with a few days'
      memory, scaled to ``synoptic_std`` (a highs-and-lows sequence of +-1-2 kPa over days);
    * atmospheric tide: semidiurnal (peaks ~10:00 and ~22:00) plus a weak diurnal wave;
    * storms: lows bring the rain, so a centred 48 h rain total lowers the pressure
      (``storm_dip_kpa_per_mm`` per mm, at most ``storm_dip_max``).
    """
    n = len(index)
    doy = index.day_of_year.to_numpy()
    hour = index.hour.to_numpy() + index.minute.to_numpy() / 60.0
    seasonal = seasonal_amplitude * np.cos(2 * np.pi * (doy - highest_doy) / 365.25)
    phi = float(np.exp(-1.0 / (synoptic_days * 24.0 / 2.0)))
    synoptic = lfilter([1.0], [1.0, -phi], lfilter([1.0], [1.0, -phi], rng.normal(0, 1, n)))
    burn = min(n, int(synoptic_days * 24 * 4))      # drop the filters' start-up transient
    std = float(np.std(synoptic[burn:])) if n - burn > 24 else float(np.std(synoptic)) or 1.0
    synoptic = (synoptic - float(np.mean(synoptic))) * (synoptic_std / max(std, 1e-9))
    tide = (semidiurnal * np.cos(2 * np.pi * (hour - 10.0) / 12.0)
            + diurnal * np.cos(2 * np.pi * (hour - 6.0) / 24.0))
    value = mean + seasonal + synoptic + tide
    if rainfall is not None:
        total_48h = np.convolve(np.asarray(rainfall, dtype=float), np.ones(48), mode="same")
        value = value - np.minimum(storm_dip_kpa_per_mm * total_48h, storm_dip_max)
    return value
