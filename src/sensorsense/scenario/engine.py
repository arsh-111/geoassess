"""Generic asset-template engine.

A concrete template (``scenario/templates/<type>.py``) declares:

* ``instruments()``   ``Instrument`` specs (drivers and responses, with explicit lag kernels)
* ``build_drivers()`` hourly driver frame from the shared process models in ``loads.py``
* ``build_events()``  ground-truth incidents (``GroundTruthEvent`` + a function applying it)
* ``build_bim()``     BIM element model (``sensorsense.bim.<type>``)
* ``ground_level()``, ``features``, ``references``: geometry and load references used by
  ``simulate_sensor`` to place a new instrument anywhere on the asset.

``BaseTemplate`` turns that into ``AssetTemplate.generate()`` and ``simulate_sensor()`` exactly
as typed in ``contracts/domain.py``.
"""

from __future__ import annotations

import math
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from ..contracts.catalog import DRIVERS, RCA_HYPOTHESES, SENSOR_KINDS
from ..contracts.domain import GeneratedAsset, GroundTruthEvent, SensorDefinition
from . import loads, tarp, tarp_plans
from .physics import Response, driven, measurement_noise
from .tarp import TarpSpec

DEFAULT_END = pd.Timestamp("2026-10-01 00:00")   # fixed so a seed always gives the same data
DEFAULT_DAYS = 730
TARP_SALT = 2606     # random stream of the TARP truth (kept apart from the readings' stream)
REFERENCE_DAYS = 365  # design envelopes: load transfer fitted on the first year

KIND_TO_DRIVER = {"rain_gauge": "rainfall", "water_level": "water_level",
                  "air_temperature": "temperature", "excavation_progress": "excavation",
                  "traffic_load": "traffic", "barometer": "barometric_pressure"}
DRIVER_TO_KIND = {v: k for k, v in KIND_TO_DRIVER.items()}
DRIVER_PREFIX = {"rainfall": "RG", "water_level": "WL", "temperature": "AT",
                 "excavation": "EX", "traffic": "TL", "barometric_pressure": "BP"}


@dataclass(frozen=True)
class Instrument:
    code: str
    kind: str
    description: str
    position: tuple[float, float, float]
    zone: str
    host_element: str | None
    base: float = 0.0
    noise: float = 0.0
    responses: dict[str, Response] = field(default_factory=dict)
    creep_per_day: float = 0.0
    limits: tuple[float, float] | None = None
    alert_level: float | None = None
    # responses to auxiliary (non-catalogue) loads the template keeps internally, e.g. pit
    # dewatering drawdown; not reported as drivers.
    aux_responses: dict[str, Response] = field(default_factory=dict)

    @property
    def role(self) -> str:
        return SENSOR_KINDS[self.kind]["role"]

    def definition(self) -> SensorDefinition:
        drivers = tuple(d for d in DRIVERS if d in self.responses)
        return SensorDefinition(code=self.code, kind=self.kind,
                                unit=SENSOR_KINDS[self.kind]["unit"], role=self.role,
                                description=self.description,
                                position=tuple(float(v) for v in self.position),
                                zone=self.zone, host_element=self.host_element,
                                drivers=drivers, alert_level=self.alert_level,
                                limits=self.limits)


@dataclass
class EventContext:
    """What an incident needs to modify the clean series in place."""

    index: pd.DatetimeIndex
    series: dict[str, np.ndarray]
    drivers: pd.DataFrame
    aux: dict[str, np.ndarray]
    rng: np.random.Generator

    def at(self, ts: pd.Timestamp) -> int:
        return int(self.index.get_indexer([ts], method="nearest")[0])

    def after(self, ts: pd.Timestamp) -> np.ndarray:
        return self.index >= ts

    def days_since(self, ts: pd.Timestamp) -> np.ndarray:
        return np.clip(np.asarray((self.index - ts) / pd.Timedelta(days=1), dtype=float), 0,
                       None)


@dataclass(frozen=True)
class Incident:
    event: GroundTruthEvent
    apply: Callable[[EventContext], None] | None = None


# --------------------------------------------------------------------------- incident helpers
def add_offset(ctx: EventContext, code: str, start: pd.Timestamp, delta: float) -> None:
    ctx.series[code][ctx.after(start)] += delta


def make_stuck(ctx: EventContext, code: str, start: pd.Timestamp) -> None:
    stuck = np.flatnonzero(ctx.after(start))
    if len(stuck) and stuck[0] > 0:
        ctx.series[code][stuck] = ctx.series[code][stuck[0] - 1]


def add_spikes(ctx: EventContext, code: str, start: pd.Timestamp,
               spikes: tuple[tuple[int, float], ...]) -> None:
    for hours, jump in spikes:
        ts = start + pd.Timedelta(hours=hours)
        if ctx.index[0] <= ts <= ctx.index[-1]:
            ctx.series[code][ctx.at(ts)] += jump


def make_gap(ctx: EventContext, code: str, start: pd.Timestamp, days: float) -> None:
    mask = (ctx.index >= start) & (ctx.index < start + pd.Timedelta(days=days))
    ctx.series[code][mask] = np.nan


def accelerating_creep(ctx: EventContext, start: pd.Timestamp, days_to_failure: float,
                       v0_mm_day: float) -> np.ndarray:
    """Inverse-velocity (Fukuzono) displacement: v = v0 / (1 - t / tf), mm.

    Truncated at 97 % of tf so the series stays finite (failure has not happened yet)."""
    t = ctx.days_since(start)
    frac = np.clip(t / days_to_failure, 0.0, 0.97)
    return -v0_mm_day * days_to_failure * np.log(1.0 - frac)


# --------------------------------------------------------------------------- kind defaults
# For simulate_sensor: base value, noise, creep and, per driver, (gain, delay_h, tau_h,
# transform, play) in instrument units per driver unit. Driver units: rainfall mm/h,
# water_level m, temperature degC, excavation m, traffic movements/h.
KIND_MODELS: dict[str, dict] = {
    "piezometer": {"base": 80.0, "noise": 0.4, "creep": 0.0, "responses": {
        "rainfall": (0.5, 12, 24), "water_level": (5.0, 48, 72),
        "excavation": (-0.8, 24, 72), "traffic": (0.01, 1, 6)}},
    "standpipe": {"base": 0.0, "noise": 0.01, "creep": 0.0, "responses": {
        "rainfall": (0.06, 24, 48), "water_level": (0.8, 24, 72),
        "excavation": (-0.05, 24, 96)}},
    "seepage_weir": {"base": 5.0, "noise": 0.12, "creep": 0.0, "limits": (0.0, 500.0),
                     "responses": {"rainfall": (0.1, 6, 12), "water_level": (0.4, 120, 96)}},
    "soil_moisture": {"base": 20.0, "noise": 0.2, "creep": 0.0, "limits": (5.0, 46.0),
                      "responses": {"rainfall": (1.4, 4, 36), "water_level": (0.3, 72, 96),
                                    "temperature": (-0.15, 24, 48)}},
    "inclinometer": {"base": 3.0, "noise": 0.04, "creep": 0.003, "responses": {
        "rainfall": (0.03, 30, 72), "water_level": (0.12, 24, 72),
        "temperature": (0.01, 12, 36), "excavation": (0.4, 6, 72),
        "traffic": (0.002, 1, 6)}},
    "gnss": {"base": 5.0, "noise": 0.6, "creep": 0.005, "responses": {
        "rainfall": (0.03, 30, 72), "water_level": (0.9, 48, 96, "level", 3.0),
        "temperature": (0.05, 6, 24), "excavation": (0.5, 6, 72)}},
    "prism": {"base": 0.0, "noise": 0.8, "creep": 0.004, "responses": {
        "rainfall": (0.05, 24, 72), "water_level": (0.3, 48, 96),
        "temperature": (0.08, 3, 12), "excavation": (0.6, 6, 72)}},
    "extensometer": {"base": 0.0, "noise": 0.05, "creep": 0.002, "responses": {
        "rainfall": (0.04, 36, 72), "water_level": (0.1, 48, 96),
        "temperature": (0.01, 12, 36), "excavation": (0.3, 6, 72)}},
    "settlement_point": {"base": 0.0, "noise": 0.3, "creep": -0.01, "responses": {
        "rainfall": (0.02, 24, 72), "water_level": (1.5, 72, 120),
        "temperature": (0.02, 6, 24), "excavation": (-0.4, 12, 96),
        "traffic": (-0.02, 1, 12)}},
    "tiltmeter": {"base": 0.0, "noise": 0.005, "creep": 0.0, "responses": {
        "water_level": (0.01, 72, 120), "temperature": (0.004, 3, 12, "level", 2.0),
        "excavation": (0.02, 12, 96), "traffic": (0.0005, 0, 2)}},
    "convergence": {"base": 0.0, "noise": 0.05, "creep": -0.002, "responses": {
        "water_level": (-0.05, 48, 96), "temperature": (0.01, 6, 24),
        "excavation": (-0.15, 12, 96), "traffic": (-0.004, 0, 2)}},
    "joint_meter": {"base": 2.0, "noise": 0.02, "creep": 0.0, "responses": {
        "water_level": (0.02, 48, 96), "temperature": (-0.06, 12, 36, "level", 1.5),
        "excavation": (0.01, 12, 72), "traffic": (0.001, 0, 2)}},
    "strain_gauge": {"base": 150.0, "noise": 2.0, "creep": 0.0, "responses": {
        "rainfall": (0.5, 12, 24), "water_level": (2.0, 24, 72),
        "temperature": (10.0, 6, 12), "excavation": (8.0, 6, 48), "traffic": (1.5, 0, 1)}},
    "vibration": {"base": 0.05, "noise": 0.02, "creep": 0.0, "limits": (0.0, 200.0),
                  "responses": {"excavation": (30.0, 0, 0.5, "rate"),
                                "traffic": (0.02, 0, 0.5)}},
}
# v0.6 kinds: the reduced (engineering) value behaves like its scalar sibling
KIND_MODELS["vw_piezometer"] = KIND_MODELS["piezometer"]
KIND_MODELS["inclinometer_profile"] = KIND_MODELS["inclinometer"]


def kind_response(kind: str, driver: str) -> Response | None:
    spec = KIND_MODELS.get(kind, {}).get("responses", {}).get(driver)
    if spec is None:
        return None
    gain, delay, tau, *rest = spec
    transform = rest[0] if rest else "level"
    play = rest[1] if len(rest) > 1 else 0.0
    return Response(gain, int(delay), float(tau), play_width=play, transform=transform)


# --------------------------------------------------------------------------- base template
class BaseTemplate:
    asset_type: str = ""
    label: str = ""
    description: str = ""
    default_origin: tuple[float, float, float] = (0.0, 0.0, 0.0)
    default_name: str = ""
    datum_level: float = 0.0
    # Reference value of each driver: responses are driven by (driver - reference).
    references: dict[str, float] = {}
    # e-folding distance (m) over which a new instrument's response weakens and slows.
    attenuation_m: dict[str, float] = {"rainfall": 15.0, "temperature": 6.0,
                                       "water_level": 150.0, "excavation": 80.0,
                                       "traffic": 60.0}
    # Feature each driver acts through (ENU points); rainfall / temperature act through depth.
    features: dict[str, list[tuple[float, float, float]]] = {}

    # ---- to implement per template
    def instruments(self) -> list[Instrument]:
        raise NotImplementedError

    def build_drivers(self, index: pd.DatetimeIndex, rng: np.random.Generator,
                      end: pd.Timestamp, incidents: bool = True
                      ) -> tuple[pd.DataFrame, dict[str, np.ndarray]]:
        """``incidents=False``: drivers without incident-driven loads (e.g. a pump failure)."""
        raise NotImplementedError

    def build_events(self, end: pd.Timestamp) -> list[Incident]:
        raise NotImplementedError

    def build_bim(self, name: str, origin: tuple[float, float, float]) -> dict:
        raise NotImplementedError

    def ground_level(self, east: float, north: float) -> float:
        return 0.0

    # ---- AssetTemplate protocol
    def generate(self, name: str, origin: tuple[float, float, float] | None, seed: int,
                 days: int = DEFAULT_DAYS, end: pd.Timestamp | None = None) -> GeneratedAsset:
        name = name or self.default_name
        origin = tuple(origin) if origin is not None else self.default_origin
        index, drivers, instruments, series, incidents, aux = self._simulate(seed, days, end,
                                                                             True)
        readings = {}
        for code, values in series.items():
            frame = pd.DataFrame({"timestamp": index, "value": np.round(values, 3)})
            readings[code] = frame.dropna().reset_index(drop=True)

        driver_sensors = {KIND_TO_DRIVER[i.kind]: i.code for i in instruments
                          if i.role == "driver"}
        true_lags = {(i.code, d): float(r.delay_h) for i in instruments
                     for d, r in i.responses.items()}
        events = [inc.event for inc in incidents]
        self._check_events(events)
        bundle = self.tarp_bundle(seed, index, drivers, aux, instruments, incidents, events,
                                  normalise_end(end))
        return GeneratedAsset(asset_type=self.asset_type, name=name,
                              description=self.description, origin=origin,
                              datum_level=self.datum_level, driver_sensors=driver_sensors,
                              sensors=[i.definition() for i in instruments],
                              readings=readings, bim_model=self.build_bim(name, origin),
                              events=events, true_lag_hours=true_lags,
                              design_envelopes=bundle.design_envelopes,
                              tarp_plans=bundle.tarp_plans, tarp_truth=bundle.tarp_truth)

    # ---- v0.6 Phase 2: design envelopes and TARP
    def tarp_specs(self) -> list[TarpSpec]:
        """TARP / envelope design per instrument (``scenario.tarp_plans``)."""
        return list(tarp_plans.BY_ASSET.get(self.asset_type, []))

    def true_signals(self, seed: int, index: pd.DatetimeIndex, drivers: pd.DataFrame,
                     aux: dict[str, np.ndarray], instruments: list[Instrument],
                     incidents: list[Incident], with_incidents: bool
                     ) -> dict[str, np.ndarray]:
        """Noise-free physical signal of every response instrument: the response to the
        drivers plus the STRUCTURAL incidents only (instrument and telemetry faults are not
        physics). Uses its own arrays and random stream, so the readings are untouched."""
        true = {i.code: self.respond(i, drivers, aux) for i in instruments
                if i.role != "driver"}
        if with_incidents:
            ctx = EventContext(index=index, series=true, drivers=drivers, aux=aux,
                               rng=np.random.default_rng([abs(int(seed)), TARP_SALT]))
            for inc in incidents:
                if inc.apply is not None and inc.event.category == "structural":
                    inc.apply(ctx)
        for ins in instruments:
            if ins.limits and ins.code in true:
                true[ins.code] = np.clip(true[ins.code], *ins.limits)
        return true

    def design_case(self, seed: int, index: pd.DatetimeIndex, end: pd.Timestamp,
                    instruments: list[Instrument]
                    ) -> tuple[pd.DataFrame, dict[str, np.ndarray]]:
        """The designer's load case: the same loads (extreme storm included) without any
        incident; drivers rebuilt from the seed (identical draws), responses noise-free."""
        drivers, aux = self.build_drivers(index, np.random.default_rng(seed), end,
                                          incidents=False)
        return drivers, self.true_signals(seed, index, drivers, aux, instruments, [], False)

    def tarp_inputs(self, seed: int, days: int = DEFAULT_DAYS,
                    end: pd.Timestamp | None = None) -> dict:
        """What the TARP truth is computed from (tests, validation): per TARP instrument the
        reading ``times``, the ``true`` and ``design`` values at those times, and the
        noise-free driver ``loads`` / ``design_loads`` on the hourly index."""
        index, drivers, instruments, _, incidents, aux = self._simulate(seed, days, end, True)
        true = self.true_signals(seed, index, drivers, aux, instruments, incidents, True)
        design_drivers, design = self.design_case(seed, index, normalise_end(end), instruments)
        codes = [s.code for s in self.tarp_specs()]
        return {"index": index, "times": {c: index for c in codes},
                "true": {c: true[c] for c in codes}, "design": {c: design[c] for c in codes},
                "loads": {c: drivers[c].to_numpy(dtype=float) for c in drivers.columns},
                "design_loads": {c: design_drivers[c].to_numpy(dtype=float)
                                 for c in design_drivers.columns}}

    def tarp_bundle(self, seed: int, index: pd.DatetimeIndex, drivers: pd.DataFrame,
                    aux: dict[str, np.ndarray], instruments: list[Instrument],
                    incidents: list[Incident], events: list[GroundTruthEvent],
                    end: pd.Timestamp) -> tarp.TarpBundle:
        specs = self.tarp_specs()
        if not specs:
            return tarp.TarpBundle()
        true = self.true_signals(seed, index, drivers, aux, instruments, incidents, True)
        design_drivers, design = self.design_case(seed, index, end, instruments)
        units = {i.code: SENSOR_KINDS[i.kind]["unit"] for i in instruments}
        return finish_bundle(self.label, specs, index, true, design, drivers, design_drivers,
                             units, events)

    def simulate_series(self, seed: int, days: int = DEFAULT_DAYS,
                        end: pd.Timestamp | None = None, with_incidents: bool = True
                        ) -> tuple[pd.DatetimeIndex, dict[str, np.ndarray]]:
        """Hourly values per instrument (NaN = missing) with or without the incidents; the
        clean run uses the same random draws, so the difference is the incidents alone."""
        index, _, _, series, _, _ = self._simulate(seed, days, end, with_incidents)
        return index, series

    def _simulate(self, seed: int, days: int, end: pd.Timestamp | None,
                  with_incidents: bool):
        end = normalise_end(end)
        rng = np.random.default_rng(seed)
        index = pd.date_range(end=end, periods=int(days) * 24, freq="h")
        drivers, aux = self.build_drivers(index, rng, end, incidents=with_incidents)
        instruments = self.instruments()

        series: dict[str, np.ndarray] = {}
        for ins in instruments:
            if ins.role == "driver":
                values = drivers[KIND_TO_DRIVER[ins.kind]].to_numpy(dtype=float)
                series[ins.code] = values + (rng.normal(0, ins.noise, len(index))
                                             if ins.noise else 0.0)
            else:
                series[ins.code] = (self.respond(ins, drivers, aux)
                                    + measurement_noise(len(index), ins.noise, rng))

        incidents = [i for i in self.build_events(end)
                     if index[0] <= i.event.start <= index[-1]]
        ctx = EventContext(index=index, series=series, drivers=drivers, aux=aux, rng=rng)
        for inc in incidents:
            if inc.apply is not None and with_incidents:
                inc.apply(ctx)

        for ins in instruments:
            if ins.limits:
                series[ins.code] = np.clip(series[ins.code], *ins.limits)
        return index, drivers, instruments, series, incidents, aux

    def simulate_sensor(self, drivers: pd.DataFrame, sensor: SensorDefinition,
                        seed: int) -> pd.DataFrame:
        frame = _driver_frame(drivers)
        index = frame.index
        rng = np.random.default_rng([abs(int(seed)), zlib.crc32(sensor.code.encode())])
        n = len(index)
        step_h = _step_hours(index)
        info = SENSOR_KINDS[sensor.kind]

        if info["role"] == "driver":
            driver = KIND_TO_DRIVER[sensor.kind]
            if driver in frame.columns:
                values = frame[driver].to_numpy(dtype=float).copy()
                noise = {"water_level": 0.005, "temperature": 0.1,
                         "barometric_pressure": 0.01}.get(driver, 0.0)
                values += rng.normal(0, noise, n) if noise else 0.0
                if driver in ("rainfall", "traffic"):
                    values = np.clip(values, 0, None)
            else:
                values = self.synthesize_driver(driver, index, rng)
        else:
            model = KIND_MODELS.get(sensor.kind, {"base": 0.0, "noise": 0.1, "creep": 0.0,
                                                  "responses": {}})
            wanted = list(sensor.drivers) or list(info["default_drivers"])
            values = np.full(n, self.base_value(sensor, model, frame), dtype=float)
            for driver in wanted:
                if driver not in frame.columns:
                    continue
                resp = kind_response(sensor.kind, driver)
                if resp is None:
                    continue
                att = self._attenuation(sensor.position, driver)
                scale = 1.0 + att
                resp = Response(gain=resp.gain * math.exp(-att),
                                delay_h=max(0, round(resp.delay_h * scale / step_h)),
                                tau_h=max(0.5, resp.tau_h * scale / step_h),
                                play_width=resp.play_width, transform=resp.transform)
                x = frame[driver].to_numpy(dtype=float)
                if resp.transform == "level":
                    x = x - self._reference(driver, x)
                values += driven(resp, x)
            hours = np.asarray((index - index[0]) / pd.Timedelta(hours=1), dtype=float)
            values += model.get("creep", 0.0) * hours / 24
            values += measurement_noise(n, model.get("noise", 0.0), rng)
            limits = sensor.limits or model.get("limits")
            if limits:
                values = np.clip(values, *limits)
        return pd.DataFrame({"timestamp": index, "value": np.round(values, 3)})

    # ---- helpers
    def respond(self, ins: Instrument, drivers: pd.DataFrame,
                aux: dict[str, np.ndarray] | None = None) -> np.ndarray:
        n = len(drivers)
        hours = np.arange(n, dtype=float)
        value = np.full(n, ins.base) + ins.creep_per_day * hours / 24
        for driver, resp in ins.responses.items():
            x = drivers[driver].to_numpy(dtype=float)
            if resp.transform == "level":
                x = x - self.references.get(driver, 0.0)
            value = value + driven(resp, x)
        for name, resp in ins.aux_responses.items():
            value = value + driven(resp, np.asarray((aux or {})[name], dtype=float))
        return value

    def base_value(self, sensor: SensorDefinition, model: dict, frame: pd.DataFrame) -> float:
        """Plausible absolute level at the instrument's position (hydrostatic for water)."""
        elevation = self.datum_level + sensor.position[2]
        wl = self.references.get("water_level")
        if wl is None and "water_level" in frame.columns:
            wl = float(np.nanmedian(frame["water_level"]))
        if sensor.kind in ("piezometer", "vw_piezometer") and wl is not None:
            return max(5.0, 9.81 * (wl - elevation)) if wl > elevation else 5.0
        if sensor.kind == "standpipe" and wl is not None:
            return wl
        return float(model.get("base", 0.0))

    def synthesize_driver(self, driver: str, index: pd.DatetimeIndex,
                          rng: np.random.Generator) -> np.ndarray:
        """Load an instrument measures although the asset has no such driver (e.g. a rain
        gauge on a metro station): drawn from the shared process models."""
        if driver == "rainfall":
            return loads.storm_rainfall(index, rng)
        if driver == "temperature":
            return loads.air_temperature(index, None, rng,
                                         mean=self.references.get("temperature", 15.0))
        if driver == "water_level":
            return loads.groundwater_level(index, None, rng,
                                           mean_level=self.datum_level - 3.0)
        if driver == "barometric_pressure":
            return loads.barometric_pressure(index, rng)
        if driver == "traffic":
            return loads.traffic_load(index, rng, profile="airport", peak=6.0)
        return np.zeros(len(index))  # no excavation on this asset

    def _reference(self, driver: str, x: np.ndarray) -> float:
        if driver in self.references:
            return self.references[driver]
        return float(np.nanmedian(x)) if driver != "rainfall" else 0.0

    def _attenuation(self, position: tuple[float, float, float], driver: str) -> float:
        """Distance to the feature the driver acts through, in e-folding lengths."""
        e, n, u = position
        length = self.attenuation_m.get(driver, 100.0)
        if driver in ("rainfall", "temperature") or not self.features.get(driver):
            depth = max(0.0, self.ground_level(e, n) - u)
            return min(depth / length, 4.0)
        dist = min(math.dist((e, n, u), p) for p in self.features[driver])
        return min(dist / length, 4.0)

    def _check_events(self, events: list[GroundTruthEvent]) -> None:
        check_events(self.asset_type, events)


def finish_bundle(label: str, specs: list[TarpSpec], index: pd.DatetimeIndex,
                  true: dict[str, np.ndarray], design: dict[str, np.ndarray],
                  drivers: pd.DataFrame, design_drivers: pd.DataFrame,
                  units: dict[str, str], events: list[GroundTruthEvent],
                  times: dict[str, pd.DatetimeIndex] | None = None) -> tarp.TarpBundle:
    """Build the bundle and refuse a design that would leave Green on the no-defect design
    case (the extreme storm included): thresholds must hold by physics, not by luck."""
    times = {s.code: index for s in specs} | dict(times or {})
    reference = np.asarray(index < index[0] + pd.Timedelta(days=REFERENCE_DAYS))
    loads_true = {c: drivers[c].to_numpy(dtype=float) for c in drivers.columns}
    loads_design = {c: design_drivers[c].to_numpy(dtype=float) for c in design_drivers.columns}
    bundle = tarp.build_bundle(specs, times, true, design, loads_true, reference, units,
                               events, label, design_loads=loads_design)
    bad = {c: x for c, x in bundle.design_case_crossings.items() if x}
    if bad:
        raise ValueError(f"TARP design leaves Green on the no-defect design case: {bad}")
    return bundle


def check_events(asset_type: str, events: list[GroundTruthEvent]) -> None:
    """Expected causes valid for the asset type; precursor onsets consistent."""
    for ev in events:
        for code, cause in ev.expected_cause.items():
            applies = RCA_HYPOTHESES[cause]["applies_to"]
            if "*" not in applies and asset_type not in applies:
                raise ValueError(f"{ev.event_id}: {cause} does not apply to "
                                 f"{asset_type} ({code})")
        for code, onset in ev.sensor_onsets.items():
            if code not in ev.expected_cause:
                raise ValueError(f"{ev.event_id}: onset for {code} without expected cause")
            if onset < ev.start:
                raise ValueError(f"{ev.event_id}: {code} onset before the event start")
        if ev.category == "structural" and ev.expected_cause:
            if len(ev.sensor_onsets) < 3 or len(set(ev.sensor_onsets.values())) < 2:
                raise ValueError(f"{ev.event_id}: a structural incident needs staggered "
                                 f"onsets on at least 3 instruments")


def staggered(start: pd.Timestamp, days: dict[str, float]) -> dict[str, pd.Timestamp]:
    """Precursor onsets ``start + days[code]`` (the ordering of a developing incident)."""
    return {code: start + pd.Timedelta(days=d) for code, d in days.items()}


def normalise_end(end: pd.Timestamp | None) -> pd.Timestamp:
    """Last timestamp of a generated history: naive UTC, on the hour (default fixed)."""
    if end is None:
        return DEFAULT_END
    end = pd.Timestamp(end)
    if end.tzinfo is not None:
        end = end.tz_convert("UTC").tz_localize(None)
    return end.floor("h")


def _driver_frame(drivers: pd.DataFrame) -> pd.DataFrame:
    frame = drivers.copy()
    if not isinstance(frame.index, pd.DatetimeIndex):
        if "timestamp" in frame.columns:
            frame = frame.set_index("timestamp")
        frame.index = pd.DatetimeIndex(frame.index)
    frame = frame.sort_index()
    cols = [c for c in frame.columns if c in DRIVERS]
    frame = frame[cols].apply(pd.to_numeric, errors="coerce")
    frame = frame.interpolate(limit_direction="both").ffill().bfill()
    return frame.dropna(axis=1, how="all")


def _step_hours(index: pd.DatetimeIndex) -> float:
    if len(index) < 2:
        return 1.0
    step = float(np.median(np.diff(index.to_numpy())) / np.timedelta64(1, "h"))
    return step if step > 0 else 1.0
