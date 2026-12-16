"""Assemble the dam scenario: drivers -> instrument responses -> noise -> events.

Used by ``templates/dam.py``; the backend reaches it only through ``scenario.registry``."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .drivers import Drivers, simulate_drivers
from .events import Event, apply_events, build_events
from .layout import SENSOR_LOCATIONS
from .physics import measurement_noise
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


_measurement_noise = measurement_noise


def build_scenario(end: pd.Timestamp = SCENARIO_END, days: int = SCENARIO_DAYS,
                   seed: int = SEED, with_incidents: bool = True) -> Scenario:
    """``with_incidents=False`` gives the clean series (tests compare against it)."""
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

    series = (apply_events(clean, drivers, events) if with_incidents
              else {k: v.astype(float).copy() for k, v in clean.items()})
    for sid, spec in SENSORS.items():  # physical limits (soil moisture saturates, etc.)
        if spec.limits:
            series[sid] = np.clip(series[sid], *spec.limits)
    for sid in series:
        series[sid] = np.round(series[sid], 3)

    missing = set(SENSORS) ^ set(SENSOR_LOCATIONS)
    assert not missing, f"layout and catalogue disagree on: {missing}"
    return Scenario(drivers=drivers, series=series, events=events)
