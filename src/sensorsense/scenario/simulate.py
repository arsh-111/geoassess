"""Assemble the full scenario: drivers -> instrument responses -> noise -> events."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
import pandas as pd
from scipy.signal import lfilter

from .drivers import Drivers, simulate_drivers
from .events import Event, apply_events, build_events
from .layout import SENSOR_LOCATIONS
from .sensors import SENSORS, respond

SCENARIO_END = pd.Timestamp("2026-10-01 00:00")
SCENARIO_DAYS = 730
SEED = 7


@dataclass(frozen=True)
class Scenario:
    drivers: Drivers
    series: dict[str, np.ndarray]   # hourly values per instrument (NaN = missing)
    events: list[Event]

    @property
    def index(self) -> pd.DatetimeIndex:
        return self.drivers.index

    def frame(self, sensor_id: str) -> pd.DataFrame:
        """``timestamp,value`` frame with missing readings dropped, like a real logger export."""
        df = pd.DataFrame({"timestamp": self.index, "value": self.series[sensor_id]})
        return df.dropna().reset_index(drop=True)

    def true_lag_hours(self, sensor_id: str, driver: str) -> int | None:
        """Ground-truth lag of an instrument behind a driver ('reservoir', 'rainfall', ...)."""
        resp = getattr(SENSORS[sensor_id], driver, None)
        return None if resp is None else resp.delay_h


def _measurement_noise(n: int, std: float, rng: np.random.Generator) -> np.ndarray:
    """White noise plus a slow AR(1) wander (logger temperature effects, cable drift)."""
    if std == 0:
        return np.zeros(n)
    white = rng.normal(0, std, n)
    wander = lfilter([1.0], [1.0, -0.999], rng.normal(0, 0.05 * std, n))  # AR(1)
    return white + wander


def build_scenario(end: pd.Timestamp = SCENARIO_END, days: int = SCENARIO_DAYS,
                   seed: int = SEED) -> Scenario:
    rng = np.random.default_rng(seed)
    index = pd.date_range(end=end, periods=days * 24, freq="h")
    events = build_events(end)
    storm = next(e for e in events if e.event_id == "EV-STORM")
    drivers = simulate_drivers(index, rng, extreme_storm_at=storm.start)

    clean: dict[str, np.ndarray] = {
        "RG-01": drivers.rainfall,
        "RL-01": drivers.reservoir + rng.normal(0, 0.005, len(index)),
        "AT-01": drivers.air_temp,
    }
    for sid, spec in SENSORS.items():
        if spec.role != "driver":
            clean[sid] = respond(spec, drivers) + _measurement_noise(len(index), spec.noise, rng)

    series = apply_events(clean, drivers, events)
    for sid, spec in SENSORS.items():  # physical limits (soil moisture saturates, etc.)
        if spec.limits:
            series[sid] = np.clip(series[sid], *spec.limits)
    for sid in series:
        series[sid] = np.round(series[sid], 3)

    missing = set(SENSORS) ^ set(SENSOR_LOCATIONS)
    assert not missing, f"layout and catalogue disagree on: {missing}"
    return Scenario(drivers=drivers, series=series, events=events)


@lru_cache(maxsize=1)
def get_scenario() -> Scenario:
    """The default scenario, built once per process. SENSORSENSE_SEED selects another random
    realisation (same incidents, different weather and noise) for robustness checks."""
    return build_scenario(seed=int(os.getenv("SENSORSENSE_SEED", SEED)))
