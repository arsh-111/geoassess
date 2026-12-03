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
# Instrument kinds that measure a compensation input (reduction layer), not a load.
COMPENSATION_KINDS: dict[str, str] = {"barometer": "barometric_pressure"}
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
                 true_lag_hours: dict[tuple[str, str], float] | None = None,
                 known_changes: dict[str, list[dict]] | None = None,
                 reduction_meta: dict[str, dict] | None = None,
                 tarp_plans: dict[str, dict] | None = None,
                 design_envelopes: dict[str, dict] | None = None):
        """``frames`` are the series the analytics see: for profile / vibrating-wire / manual
        instruments the *reduced* scalar series (v0.6 reduction layer), raw for the rest.
        ``known_changes``: code -> known instrument changes (certificate boundaries, probe
        swaps; dicts with at least ``timestamp`` and ``label`` or ``description``).
        ``reduction_meta``: code -> ``{"provenance", "metric", "gaps": [(after, before)],
        "raw_frame"}`` (optional; gaps are never interpolated across in ``as_series``)."""
        self.asset_id = asset_id
        self.asset_type = asset_type
        self.version = version
        self.sensors: dict[str, SensorInfo] = {s.code: s for s in sensors}
        self._frames = frames
        self.events = list(events)
        self.true_lag_hours = dict(true_lag_hours or {})
        self._known_changes = {c: sorted(v, key=lambda m: pd.Timestamp(m["timestamp"]))
                               for c, v in (known_changes or {}).items() if v}
        self.reduction_meta: dict[str, dict] = dict(reduction_meta or {})
        # v0.6 Phase 2 design signal inputs (code -> TarpPlanCreate / DesignEnvelopeCreate
        # shaped dicts). Read only by ``tarp`` and the RCA evidence line; the statistical
        # analytics (health, baseline, behaviour, model fingerprints) never look at them
        self.tarp_plans: dict[str, dict] = dict(tarp_plans or {})
        self.design_envelopes: dict[str, dict] = dict(design_envelopes or {})
        self.driver_sensors: dict[str, str] = {}
        for code in sorted(self.sensors):
            s = self.sensors[code]
            drv = DRIVER_KINDS.get(s.kind)
            if s.role == "driver" and drv and drv not in self.driver_sensors \
                    and len(self._frames.get(code, ())) > 0:
                self.driver_sensors[drv] = code
        # compensation inputs (v0.6): measured, but not structural loads. A barometer feeds the
        # vibrating-wire barometric compensation only; it is deliberately *not* in
        # ``driver_sensors`` so no load model, driver frame, lag or model fingerprint changes
        self.compensation_sensors: dict[str, str] = {}
        for code in sorted(self.sensors):
            s = self.sensors[code]
            if s.kind in COMPENSATION_KINDS and len(self._frames.get(code, ())) > 0:
                self.compensation_sensors.setdefault(COMPENSATION_KINDS[s.kind], code)
        self._memo: dict[Any, Any] = {}
        # optional ``store.ModelStoreProtocol``: fitted models (baseline, behaviour and
        # departure references) are loaded from it instead of refitted; None = fit in memory
        self.model_store: Any = None
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ construction
    @classmethod
    def from_generated(cls, gen, asset_id: str = "generated", version: int = 0,
                       reduction_options: dict[str, dict] | None = None) -> AssetData:
        """From a ``contracts.domain.GeneratedAsset`` (validation and tests). Profile,
        vibrating-wire and manual instruments are reduced here (``reduce_generated``);
        ``reduction_options``: code -> options of ``reduction.series.reduce_sensor`` (plus
        ``calibrations`` to override the certificates, ``known_changes`` to add markers)."""
        sensors = [SensorInfo(code=d.code, kind=d.kind, unit=d.unit, role=d.role,
                              description=d.description, position=tuple(d.position),
                              zone=d.zone, host_element=d.host_element,
                              drivers=tuple(d.drivers), alert_level=d.alert_level,
                              limits=tuple(d.limits) if d.limits else None)
                   for d in gen.sensors]
        frames = {code: clean_frame(df) for code, df in gen.readings.items()}
        reduced, changes, meta = reduce_generated(gen, frames, reduction_options)
        frames.update(reduced)
        events = [TruthEvent(e.event_id, e.category, pd.Timestamp(e.start), e.description,
                             dict(e.expected_cause),
                             {c: pd.Timestamp(t)
                              for c, t in (getattr(e, "sensor_onsets", None) or {}).items()})
                  for e in gen.events]
        return cls(asset_id, gen.asset_type, sensors, frames, version, events,
                   gen.true_lag_hours, known_changes=changes, reduction_meta=meta,
                   tarp_plans=getattr(gen, "tarp_plans", None),
                   design_envelopes=getattr(gen, "design_envelopes", None))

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

    # ------------------------------------------------------------------ reduction layer
    def known_changes(self, code: str) -> list[dict]:
        """Known instrument changes of ``code`` (oldest first; empty for most instruments)."""
        return self._known_changes.get(code, [])

    def known_change_near(self, code: str, timestamp,
                          tolerance: pd.Timedelta | None = None) -> dict | None:
        """The known change of ``code`` closest to ``timestamp`` within ``tolerance``
        (default 2 days)."""
        tolerance = pd.Timedelta(days=2) if tolerance is None else tolerance
        t = pd.Timestamp(timestamp)
        if t.tzinfo is not None:
            t = t.tz_convert("UTC").tz_localize(None)
        best = None
        for m in self.known_changes(code):
            d = abs(pd.Timestamp(m["timestamp"]) - t)
            if d <= tolerance and (best is None or d < best[0]):
                best = (d, m)
        return best[1] if best else None

    def is_sparse(self, code: str) -> bool:
        """An instrument read less than daily (median spacing > 1 day: profile surveys, manual
        readings): it has no daily residual, so daily multivariate models (behaviour MSPC) leave
        it out. Every scenario instrument before v0.6 is hourly, so none of them is sparse."""
        def build() -> bool:
            ts = self.get_series(code)["timestamp"]
            if len(ts) < 2:
                return True
            return bool(ts.diff().median() > pd.Timedelta(days=1))
        return self.memo(("sparse", code), build)

    def raw_frame(self, code: str) -> pd.DataFrame:
        """The stored (raw-layer) frame where the analytics see a reduced one, else the same
        frame as ``get_series``."""
        raw = (self.reduction_meta.get(code) or {}).get("raw_frame")
        return raw if raw is not None else self.get_series(code)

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
            gaps = (self.reduction_meta.get(code) or {}).get("gaps") or ()
            if gaps:            # never interpolate across a long gap (reduction layer)
                idx = out.index
                inside = np.zeros(len(idx), dtype=bool)
                for a, b in gaps:
                    inside |= np.asarray((idx > pd.Timestamp(a)) & (idx < pd.Timestamp(b)))
                observed = s.resample(freq).count().reindex(idx).fillna(0).to_numpy() > 0
                out = out.where(~(inside & ~observed))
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


def reduce_generated(gen, frames: dict[str, pd.DataFrame],
                     options: dict[str, dict] | None = None
                     ) -> tuple[dict[str, pd.DataFrame], dict[str, list[dict]], dict[str, dict]]:
    """Reduce the v0.6 instruments of a ``GeneratedAsset`` (profile surveys, vibrating-wire raw
    units, manual readings) with ``sensorsense.reduction``. Returns ``(frames to use for the
    analytics, known changes per code, reduction meta per code)``. Assets without such
    instruments give three empty dicts, so scalar instruments are untouched."""
    from ..contracts.catalog import SENSOR_KINDS
    from ..reduction.series import reduce_sensor

    surveys = getattr(gen, "profile_surveys", None) or {}
    raw_units = getattr(gen, "raw_units", None) or {}
    calibrations = getattr(gen, "calibrations", None) or {}
    manual = getattr(gen, "manual_readings", None) or {}
    codes = set(surveys) | set(raw_units) | set(manual)
    out: dict[str, pd.DataFrame] = {}
    changes: dict[str, list[dict]] = {}
    meta: dict[str, dict] = {}
    if not codes:
        return out, changes, meta
    kinds = {d.code: d.kind for d in gen.sensors}
    baro_code = next((c for c in sorted(kinds) if kinds[c] == "barometer"
                      and c in frames and len(frames[c])), None)
    baro = frames.get(baro_code) if baro_code else None
    for code in sorted(codes):
        if code not in kinds:
            continue
        opts = dict((options or {}).get(code) or {})
        certs = opts.pop("calibrations", calibrations.get(code))
        extra = list(opts.pop("known_changes", []))
        dtype = SENSOR_KINDS.get(kinds[code], {}).get("data_type", "scalar")
        red = reduce_sensor(code, dtype,
                            readings=frames.get(code) if dtype == "scalar" else None,
                            surveys=surveys.get(code), raw_units=raw_units.get(code),
                            calibrations=certs, barometer=baro, barometer_code=baro_code,
                            manual=manual.get(code), options=opts)
        if red["metric"] == "value" and not extra:
            continue        # scalar logger with manual check readings: analysed as stored
        out[code] = clean_frame(red["frame"])
        changes[code] = list(red["known_changes"]) + extra
        meta[code] = {"provenance": red["provenance"], "metric": red["metric"],
                      "gaps": red["gaps"], "raw_frame": frames.get(code),
                      "profile": red["profile"], "flags": red["flags"]}
    return out, changes, meta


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
