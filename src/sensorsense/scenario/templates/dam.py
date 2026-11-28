"""Embankment dam: the reference scenario (``drivers``/``sensors``/``events``/``layout``)
exposed as an ``AssetTemplate``. The reservoir level is the shared driver ``water_level``;
its instrument keeps the code RL-01."""

from __future__ import annotations

import pandas as pd

from ...bim import dam as dam_bim
from ...contracts.catalog import ASSET_TYPE_INFO
from ...contracts.domain import GeneratedAsset, GroundTruthEvent, SensorDefinition
from .. import layout
from ..drivers import FOUNDATION_LEVEL
from ..engine import DEFAULT_DAYS, BaseTemplate, normalise_end
from ..sensors import RESERVOIR_REFERENCE, SENSORS, TEMPERATURE_REFERENCE
from ..simulate import build_scenario

# legacy SensorSpec attribute -> shared driver name
ATTR_TO_DRIVER = {"rainfall": "rainfall", "reservoir": "water_level",
                  "temperature": "temperature"}
LEGACY_KIND = {"reservoir_level": "water_level"}
DRIVER_SENSORS = {"rainfall": "RG-01", "water_level": "RL-01", "temperature": "AT-01"}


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
        return out

    def build_bim(self, name: str, origin: tuple[float, float, float]) -> dict:
        return dam_bim.build(name, origin)

    def simulate_series(self, seed: int, days: int = DEFAULT_DAYS,
                        end: pd.Timestamp | None = None, with_incidents: bool = True):
        sc = build_scenario(end=normalise_end(end), days=int(days), seed=seed,
                            with_incidents=with_incidents)
        return sc.index, sc.series

    def generate(self, name: str, origin: tuple[float, float, float] | None, seed: int,
                 days: int = DEFAULT_DAYS, end: pd.Timestamp | None = None) -> GeneratedAsset:
        name = name or self.default_name
        origin = tuple(origin) if origin is not None else self.default_origin
        end = normalise_end(end)
        if days < 14:
            raise ValueError("the dam scenario needs at least 14 days")
        sc = build_scenario(end=end, days=int(days), seed=seed)
        readings = {code: sc.frame(code) for code in sc.series}
        events = [GroundTruthEvent(e.event_id, e.category, e.start, e.description,
                                   dict(e.expected_cause), dict(e.sensor_onsets))
                  for e in sc.events if sc.index[0] <= e.start <= sc.index[-1]]
        self._check_events(events)
        lags = {(code, ATTR_TO_DRIVER[a]): float(getattr(spec, a).delay_h)
                for code, spec in SENSORS.items()
                for a in ("rainfall", "reservoir", "temperature")
                if getattr(spec, a, None) is not None}
        return GeneratedAsset(asset_type="dam", name=name, description=self.description,
                              origin=origin, datum_level=self.datum_level,
                              driver_sensors=dict(DRIVER_SENSORS),
                              sensors=self.sensor_definitions(), readings=readings,
                              bim_model=self.build_bim(name, origin), events=events,
                              true_lag_hours=lags)
