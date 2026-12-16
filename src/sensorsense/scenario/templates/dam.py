"""Embankment dam: the reference scenario (``drivers``/``sensors``/``events``/``layout``)
exposed as an ``AssetTemplate``. The reservoir level is the shared driver ``water_level``;
its instrument keeps the code RL-01.

v0.6: BP-01 (barometer), IP-01 (traversing inclinometer profile) and VW-01 (vibrating-wire
piezometer) plus manual readings on PZ-05 come from ``scenario.dam_reduction``, on a separate
random stream, so the reference instruments are unchanged."""

from __future__ import annotations

import numpy as np
import pandas as pd

from ...bim import dam as dam_bim
from ...contracts.catalog import ASSET_TYPE_INFO
from ...contracts.domain import GeneratedAsset, GroundTruthEvent, SensorDefinition
from .. import dam_reduction, layout, tarp
from ..drivers import FOUNDATION_LEVEL
from ..engine import DEFAULT_DAYS, BaseTemplate, finish_bundle, normalise_end
from ..events import apply_events
from ..sensors import RESERVOIR_REFERENCE, SENSORS, TEMPERATURE_REFERENCE, respond
from ..simulate import build_scenario

# legacy SensorSpec attribute -> shared driver name
ATTR_TO_DRIVER = {"rainfall": "rainfall", "reservoir": "water_level",
                  "temperature": "temperature"}
LEGACY_KIND = {"reservoir_level": "water_level"}
DRIVER_SENSORS = {"rainfall": "RG-01", "water_level": "RL-01", "temperature": "AT-01",
                  "barometric_pressure": "BP-01"}


class DamTemplate(BaseTemplate):
    asset_type = "dam"
    label = ASSET_TYPE_INFO["dam"]["label"]
    description = ASSET_TYPE_INFO["dam"]["description"]
    default_name = layout.DAM_NAME
    default_origin = (layout.ORIGIN_LON, layout.ORIGIN_LAT, 0.0)
    datum_level = FOUNDATION_LEVEL
    references = {"water_level": RESERVOIR_REFERENCE, "temperature": TEMPERATURE_REFERENCE,
                  "rainfall": 0.0}
    attenuation_m = {"rainfall": 12.0, "temperature": 5.0, "water_level": 90.0,
                     "excavation": 80.0, "traffic": 60.0}
    # the reservoir acts through the upstream face of the embankment
    features = {"water_level": [
        dam_bim.to_enu(st, layout.section_toes(st)[0] * 0.5,
                       (layout.foundation_level_at(st) + layout.CREST_LEVEL) / 2)
        for st in range(20, 420, 20)]}

    def ground_level(self, east: float, north: float) -> float:
        return dam_bim.ground_up(east, north)

    def sensor_definitions(self) -> list[SensorDefinition]:
        out = []
        for code, spec in SENSORS.items():
            loc = layout.SENSOR_LOCATIONS[code]
            drivers = tuple(ATTR_TO_DRIVER[a] for a in ("rainfall", "reservoir", "temperature")
                            if getattr(spec, a) is not None)
            out.append(SensorDefinition(
                code=code, kind=LEGACY_KIND.get(spec.kind, spec.kind), unit=spec.unit,
                role=spec.role, description=spec.description,
                position=dam_bim.to_enu(loc.station, loc.offset, loc.elevation),
                zone=loc.zone, host_element=loc.host_element, drivers=drivers,
                alert_level=spec.alert_level, limits=spec.limits))
        return out + dam_reduction.definitions()   # v0.6 instruments, appended last

    def build_bim(self, name: str, origin: tuple[float, float, float]) -> dict:
        return dam_bim.build(name, origin)

    def simulate_series(self, seed: int, days: int = DEFAULT_DAYS,
                        end: pd.Timestamp | None = None, with_incidents: bool = True):
        sc = build_scenario(end=normalise_end(end), days=int(days), seed=seed,
                            with_incidents=with_incidents)
        extra = dam_reduction.build(sc, seed, with_incidents=with_incidents)
        return sc.index, {**sc.series, **extra.series}

    def generate(self, name: str, origin: tuple[float, float, float] | None, seed: int,
                 days: int = DEFAULT_DAYS, end: pd.Timestamp | None = None) -> GeneratedAsset:
        name = name or self.default_name
        origin = tuple(origin) if origin is not None else self.default_origin
        end = normalise_end(end)
        if days < 14:
            raise ValueError("the dam scenario needs at least 14 days")
        sc = build_scenario(end=end, days=int(days), seed=seed)
        readings = {code: sc.frame(code) for code in sc.series}
        extra = dam_reduction.build(sc, seed)
        readings.update(extra.readings)
        events = []
        for e in sc.events:
            if not sc.index[0] <= e.start <= sc.index[-1]:
                continue
            cause, onsets = dict(e.expected_cause), dict(e.sensor_onsets)
            if e.event_id == "EV-DRAIN" and extra.ip_onset is not None:
                # the profile inclinometer's shear zone moves with the clogging drain
                cause[dam_reduction.IP] = "pore_pressure_driven_movement"
                onsets[dam_reduction.IP] = extra.ip_onset
            events.append(GroundTruthEvent(e.event_id, e.category, e.start, e.description,
                                           cause, onsets))
        if extra.swap_event is not None:
            events.append(extra.swap_event)
        self._check_events(events)
        lags = {(code, ATTR_TO_DRIVER[a]): float(getattr(spec, a).delay_h)
                for code, spec in SENSORS.items()
                for a in ("rainfall", "reservoir", "temperature")
                if getattr(spec, a, None) is not None}
        lags.update(dam_reduction.true_lags())
        bundle = self.tarp_bundle_dam(sc, readings, events)
        return GeneratedAsset(asset_type=self.asset_type, name=name,
                              description=self.description,
                              origin=origin, datum_level=self.datum_level,
                              driver_sensors=dict(DRIVER_SENSORS),
                              sensors=self.sensor_definitions(), readings=readings,
                              bim_model=self.build_bim(name, origin), events=events,
                              true_lag_hours=lags,
                              profile_surveys=extra.profile_surveys,
                              raw_units=extra.raw_units, calibrations=extra.calibrations,
                              manual_readings=extra.manual_readings,
                              reduction_truth=extra.reduction_truth,
                              design_envelopes=bundle.design_envelopes,
                              tarp_plans=bundle.tarp_plans, tarp_truth=bundle.tarp_truth)

    # ---- v0.6 Phase 2: design envelopes and TARP
    def tarp_signals(self, sc, readings: dict[str, pd.DataFrame]):
        """(true, design, reading times, driver frame) for the TARP instruments.

        True = noise-free response + the structural incidents (EV-DRAIN, EV-EROSION) only;
        design = the same loads (the 180 mm storm included) without any incident. Both are
        computed on new arrays from the deterministic response model, so no random draw and
        no reading changes. IP-01 is evaluated at its survey times."""
        drv = sc.drivers
        clean = {sid: respond(spec, drv) for sid, spec in SENSORS.items()
                 if spec.role != "driver"}
        hit = apply_events(clean, drv, sc.events)
        structural = {c for e in sc.events if e.category == "structural"
                      for c in e.expected_cause}
        true, design = {}, {}
        for code, value in clean.items():
            delta = np.zeros(len(value))
            if code in structural:   # a telemetry gap hides the process, it does not stop it
                delta = pd.Series(hit[code] - value).interpolate(
                    limit_direction="both").to_numpy()
            lim = SENSORS[code].limits
            true[code] = np.clip(value + delta, *lim) if lim else value + delta
            design[code] = np.clip(value, *lim) if lim else value.copy()
        times = {}
        ip_times = pd.DatetimeIndex(readings[dam_reduction.IP]["timestamp"])
        if len(ip_times):
            pos = sc.index.get_indexer(ip_times)
            events = {e.event_id: e for e in sc.events}
            for flag, out in ((True, true), (False, design)):
                shear, elastic, _ = dam_reduction.ip_motion(sc.index, drv, events, flag)
                out[dam_reduction.IP] = dam_reduction.ip_top_resultant(shear, elastic,
                                                                       int(pos[0]))[pos]
            times[dam_reduction.IP] = ip_times
        frame = pd.DataFrame({"rainfall": drv.rainfall, "water_level": drv.reservoir,
                              "temperature": drv.air_temp}, index=sc.index)
        return true, design, times, frame

    def tarp_inputs(self, seed: int, days: int = DEFAULT_DAYS,
                    end: pd.Timestamp | None = None) -> dict:
        """Same shape as ``BaseTemplate.tarp_inputs`` (IP-01 at its survey times)."""
        sc = build_scenario(end=normalise_end(end), days=int(days), seed=seed)
        readings = {code: sc.frame(code) for code in sc.series}
        readings.update(dam_reduction.build(sc, seed).readings)
        true, design, times, frame = self.tarp_signals(sc, readings)
        codes = [s.code for s in self.tarp_specs()]
        loads = {c: frame[c].to_numpy(dtype=float) for c in frame.columns}
        return {"index": sc.index, "times": {c: times.get(c, sc.index) for c in codes},
                "true": {c: true[c] for c in codes}, "design": {c: design[c] for c in codes},
                "loads": loads, "design_loads": loads}

    def tarp_bundle_dam(self, sc, readings: dict[str, pd.DataFrame],
                        events: list[GroundTruthEvent]):
        specs = self.tarp_specs()
        if not specs:
            return tarp.TarpBundle()
        true, design, times, frame = self.tarp_signals(sc, readings)
        units = {d.code: d.unit for d in self.sensor_definitions()}
        return finish_bundle(self.label, specs, sc.index, true, design, frame, frame, units,
                             events, times=times)
