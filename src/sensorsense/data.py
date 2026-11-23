"""Sensor data access.

By default every series comes from the synthetic dam scenario (``sensorsense.scenario``).
To use real data, set SENSOR_DATA_DIR to a folder of ``<SENSOR_ID>.csv`` files with
``timestamp,value`` columns; a file overrides the simulator for that instrument. The drivers
(rain gauge, reservoir level, air temperature) are instruments too, so they can be replaced the
same way.
"""

from __future__ import annotations

import math
import os
from functools import lru_cache
from pathlib import Path

import pandas as pd

from .scenario import get_scenario
from .scenario.layout import SENSOR_LOCATIONS
from .scenario.sensors import SENSORS, SensorSpec

# Which instrument measures each environmental driver.
DRIVER_SENSORS: dict[str, str] = {"rainfall": "RG-01", "reservoir": "RL-01",
                                  "temperature": "AT-01"}


def list_sensor_ids(include_drivers: bool = True) -> list[str]:
    return sorted(s for s, spec in SENSORS.items() if include_drivers or spec.role != "driver")


def spec(sensor_id: str) -> SensorSpec:
    return SENSORS[sensor_id]


def sensor_meta(sensor_id: str) -> dict:
    sp, loc = SENSORS[sensor_id], SENSOR_LOCATIONS[sensor_id]
    return {"sensor_id": sensor_id, "kind": sp.kind, "unit": sp.unit, "role": sp.role,
            "description": sp.description, "zone": loc.zone, "host_element": loc.host_element,
            "alert_level": sp.alert_level, "drivers": drivers_of(sensor_id),
            "location": {"station": loc.station, "offset": loc.offset,
                         "elevation": loc.elevation}}


def drivers_of(sensor_id: str) -> list[str]:
    """Drivers an instrument is physically expected to respond to (from its catalogue entry)."""
    sp = SENSORS[sensor_id]
    if sp.role == "driver":
        return []
    return [d for d in DRIVER_SENSORS if getattr(sp, d) is not None]


def neighbours(sensor_id: str, radius_m: float = 80.0) -> list[str]:
    """Non-driver instruments in the same zone or within ``radius_m``, nearest first."""
    me = SENSOR_LOCATIONS[sensor_id]
    found = []
    for sid, loc in SENSOR_LOCATIONS.items():
        if sid == sensor_id or SENSORS[sid].role == "driver":
            continue
        dist = math.dist((me.station, me.offset, me.elevation),
                         (loc.station, loc.offset, loc.elevation))
        if loc.zone == me.zone or dist <= radius_m:
            found.append((dist, sid))
    return [sid for _, sid in sorted(found)]


@lru_cache(maxsize=64)
def get_series(sensor_id: str) -> pd.DataFrame:
    """Hourly ``timestamp,value`` frame. Missing readings are absent rows, as in real exports."""
    if sensor_id not in SENSORS:
        raise KeyError(f"Unknown sensor '{sensor_id}'")
    data_dir = os.getenv("SENSOR_DATA_DIR")
    if data_dir:
        path = Path(data_dir) / f"{sensor_id}.csv"
        if path.exists():
            df = pd.read_csv(path, parse_dates=["timestamp"])
            return df.sort_values("timestamp").reset_index(drop=True)
    return get_scenario().frame(sensor_id)


def as_series(sensor_id: str, freq: str = "h") -> pd.Series:
    """Value series indexed by time on a regular grid (sums for rainfall, means otherwise)."""
    s = get_series(sensor_id).set_index("timestamp")["value"]
    how = "sum" if SENSORS[sensor_id].kind == "rain_gauge" else "mean"
    out = s.resample(freq).agg(how)
    if how == "mean":
        out = out.interpolate(limit=48, limit_direction="both")
    return out.rename(sensor_id)


def driver_frame(freq: str = "h") -> pd.DataFrame:
    """All drivers on one time grid: columns rainfall, reservoir, temperature."""
    return pd.concat({name: as_series(sid, freq) for name, sid in DRIVER_SENSORS.items()},
                     axis=1)
