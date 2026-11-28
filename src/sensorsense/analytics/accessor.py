"""Per-asset data accessor: the only way analytics see sensor data.

An ``AssetData`` holds one asset's instruments and hourly readings at one data version. Every
analysis takes it as its first argument, so there are no module-level globals and nothing is
specific to dams: which drivers exist (rainfall, water level, temperature, excavation,
traffic) and which instrument measures each one comes from the asset itself.

Computed results are memoised on the instance (``memo``). The services keep one instance per
(asset, data version), so a write to the asset's sensors or readings - which bumps the version -
invalidates every cached analysis at once.
"""

from __future__ import annotations

import math
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from ..contracts.catalog import DRIVERS

# Instrument kind that measures each driver.
DRIVER_KINDS: dict[str, str] = {"rain_gauge": "rainfall", "water_level": "water_level",
                                "air_temperature": "temperature",
                                "excavation_progress": "excavation", "traffic_load": "traffic"}
# Drivers aggregated by summing when resampled (intensities); the rest are averaged.
SUMMED_KINDS = {"rain_gauge"}


@dataclass(frozen=True)
class SensorInfo:
    code: str
    kind: str
    unit: str
    role: str                                   # driver | response
    description: str = ""
    position: tuple[float, float, float] = (0.0, 0.0, 0.0)
    zone: str = ""
    host_element: str | None = None
    drivers: tuple[str, ...] = ()
    alert_level: float | None = None
    limits: tuple[float, float] | None = None


@dataclass
class TruthEvent:
    event_id: str
    category: str
    start: pd.Timestamp
    description: str
    expected_cause: dict[str, str] = field(default_factory=dict)
    # when each affected instrument starts to deviate (empty = from ``start``)
    sensor_onsets: dict[str, pd.Timestamp] = field(default_factory=dict)


class AssetData:
    def __init__(self, asset_id: str, asset_type: str, sensors: Iterable[SensorInfo],
                 frames: dict[str, pd.DataFrame], version: int = 0,
                 events: Iterable[TruthEvent] = (),
                 true_lag_hours: dict[tuple[str, str], float] | None = None):
        self.asset_id = asset_id
        self.asset_type = asset_type
        self.version = version
        self.sensors: dict[str, SensorInfo] = {s.code: s for s in sensors}
        self._frames = frames
        self.events = list(events)
        self.true_lag_hours = dict(true_lag_hours or {})
        self.driver_sensors: dict[str, str] = {}
        for code in sorted(self.sensors):
            s = self.sensors[code]
            drv = DRIVER_KINDS.get(s.kind)
            if s.role == "driver" and drv and drv not in self.driver_sensors \
                    and len(self._frames.get(code, ())) > 0:
                self.driver_sensors[drv] = code
        self._memo: dict[Any, Any] = {}
        # optional ``store.ModelStoreProtocol``: fitted models (baseline, behaviour and
        # departure references) are loaded from it instead of refitted; None = fit in memory
        self.model_store: Any = None
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ construction
    @classmethod
    def from_generated(cls, gen, asset_id: str = "generated", version: int = 0) -> AssetData:
        """From a ``contracts.domain.GeneratedAsset`` (validation and tests)."""
        sensors = [SensorInfo(code=d.code, kind=d.kind, unit=d.unit, role=d.role,
                              description=d.description, position=tuple(d.position),
                              zone=d.zone, host_element=d.host_element,
                              drivers=tuple(d.drivers), alert_level=d.alert_level,
                              limits=tuple(d.limits) if d.limits else None)
                   for d in gen.sensors]
        frames = {code: clean_frame(df) for code, df in gen.readings.items()}
        events = [TruthEvent(e.event_id, e.category, pd.Timestamp(e.start), e.description,
                             dict(e.expected_cause),
                             {c: pd.Timestamp(t)
                              for c, t in (getattr(e, "sensor_onsets", None) or {}).items()})
                  for e in gen.events]
        return cls(asset_id, gen.asset_type, sensors, frames, version, events,
                   gen.true_lag_hours)

    # ------------------------------------------------------------------ memo
    def memo(self, key: Any, fn: Callable[[], Any]) -> Any:
        with self._lock:
            if key in self._memo:
                return self._memo[key]
        value = fn()
        with self._lock:
            self._memo.setdefault(key, value)
            return self._memo[key]

    # ------------------------------------------------------------------ metadata
    def spec(self, code: str) -> SensorInfo:
        if code not in self.sensors:
            raise KeyError(f"Unknown sensor '{code}'")
        return self.sensors[code]

    def has(self, code: str) -> bool:
        return code in self.sensors

    @property
    def drivers(self) -> list[str]:
        """Drivers measured on this asset, in catalogue order."""
        return [d for d in DRIVERS if d in self.driver_sensors]

    def list_codes(self, include_drivers: bool = True) -> list[str]:
        return sorted(c for c, s in self.sensors.items()
                      if include_drivers or s.role != "driver")

    def drivers_of(self, code: str) -> list[str]:
        """Drivers an instrument is expected to respond to that the asset actually measures."""
        s = self.spec(code)
        if s.role == "driver":
            return []
        return [d for d in DRIVERS if d in s.drivers and d in self.driver_sensors]

    def neighbours(self, code: str, radius_m: float = 80.0) -> list[str]:
        """Response instruments in the same zone or within ``radius_m``, nearest first."""
        me = self.spec(code)
        found = []
        for other, s in self.sensors.items():
            if other == code or s.role == "driver":
                continue
            dist = math.dist(me.position, s.position)
            if (me.zone and s.zone == me.zone) or dist <= radius_m:
                found.append((dist, other))
        return [c for _, c in sorted(found)]

    # ------------------------------------------------------------------ series
    def has_data(self, code: str) -> bool:
        return len(self._frames.get(code, ())) > 0

    def get_series(self, code: str) -> pd.DataFrame:
        """Hourly ``timestamp,value`` frame; missing readings are absent rows."""
        self.spec(code)
        df = self._frames.get(code)
        if df is None:
            return pd.DataFrame({"timestamp": pd.to_datetime([]), "value": []})
        return df

    def as_series(self, code: str, freq: str = "h") -> pd.Series:
        """Values on a regular grid (sums for rainfall-like drivers, means otherwise)."""
        def build() -> pd.Series:
            df = self.get_series(code)
            if df.empty:
                return pd.Series(dtype=float, name=code)
            s = df.set_index("timestamp")["value"]
            how = "sum" if self.spec(code).kind in SUMMED_KINDS else "mean"
            out = s.resample(freq).agg(how)
            if how == "mean":
                out = out.interpolate(limit=48, limit_direction="both")
            return out.rename(code)
        return self.memo(("series", code, freq), build)

    def driver_frame(self, freq: str = "h") -> pd.DataFrame:
        """All drivers of the asset on one time grid (columns = driver names)."""
        def build() -> pd.DataFrame:
            if not self.driver_sensors:
                return pd.DataFrame()
            return pd.concat({d: self.as_series(self.driver_sensors[d], freq)
                              for d in self.drivers}, axis=1)
        return self.memo(("drivers", freq), build)

    def driver_series(self, driver: str, freq: str) -> pd.Series:
        if driver not in self.driver_sensors:
            raise ValueError(f"asset {self.asset_id} has no {driver} driver")
        return self.as_series(self.driver_sensors[driver], freq)

    def data_range(self) -> tuple[pd.Timestamp | None, pd.Timestamp | None]:
        starts = [df["timestamp"].iloc[0] for df in self._frames.values() if len(df)]
        ends = [df["timestamp"].iloc[-1] for df in self._frames.values() if len(df)]
        return (min(starts) if starts else None, max(ends) if ends else None)


def clean_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Normalise a reading frame: [timestamp, value], tz-naive UTC, sorted, no NaN."""
    if "timestamp" not in df.columns:
        df = df.reset_index().rename(columns={df.index.name or "index": "timestamp"})
    ts = pd.to_datetime(df["timestamp"])
    if getattr(ts.dt, "tz", None) is not None:
        ts = ts.dt.tz_convert("UTC").dt.tz_localize(None)
    out = pd.DataFrame({"timestamp": ts.astype("datetime64[ns]"),
                        "value": pd.to_numeric(df["value"], errors="coerce").astype(float)})
    out = out.dropna().sort_values("timestamp").drop_duplicates("timestamp", keep="last")
    return out.reset_index(drop=True)


def frame_from_arrays(ts_seconds: np.ndarray, values: np.ndarray) -> pd.DataFrame:
    """Reading frame from UNIX-second timestamps (as stored in the database)."""
    ts = pd.to_datetime(np.asarray(ts_seconds, dtype="int64"), unit="s")
    return pd.DataFrame({"timestamp": ts.astype("datetime64[ns]"),
                         "value": np.asarray(values, dtype=float)})
