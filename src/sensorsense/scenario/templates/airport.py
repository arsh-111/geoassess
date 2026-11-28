"""Airport: runway settlement points, subgrade piezometers and a standpipe, pavement strain
gauges in the touchdown zones, apron slab joint meters and shoulder soil moisture.

Drivers: rainfall (tropical wet season), temperature, water_level (shallow groundwater in
reclaimed land) and traffic (aircraft movements per hour).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ...bim import airport as geo
from ...contracts.catalog import ASSET_TYPE_INFO
from ...contracts.domain import GroundTruthEvent as E
from .. import loads
from ..engine import (
    BaseTemplate,
    EventContext,
    Incident,
    Instrument,
    add_offset,
    add_spikes,
    make_gap,
    make_stuck,
    staggered,
)
from ..physics import Response as R
from ..physics import s_ramp

GW_REFERENCE = 2.8            # m elevation (1.2 m below the runway surface)
W = 9.81
D = pd.Timedelta(days=1)
# Precursor onsets, days after the event start (round 2).
SUBGRADE_ONSETS = {"PZ-02": 0, "ST-03": 7, "ST-04": 14}


def _event_times(end: pd.Timestamp) -> dict[str, pd.Timestamp]:
    return {"storm": end - 80 * D, "subgrade": end - 160 * D,
            "offset": end - 50 * D + pd.Timedelta(hours=8), "stuck": end - 11 * D,
            "spikes": end - 4 * D, "gap": end - 300 * D}


class AirportTemplate(BaseTemplate):
    asset_type = "airport"
    label = ASSET_TYPE_INFO["airport"]["label"]
    description = ASSET_TYPE_INFO["airport"]["description"]
    default_name = "Bayside International Airside (synthetic)"
    default_origin = (103.9900, 1.3600, 0.0)
    datum_level = geo.DATUM_LEVEL
    references = {"rainfall": 0.0, "temperature": 27.0, "water_level": GW_REFERENCE,
                  "traffic": 18.0}
    attenuation_m = {"rainfall": 4.0, "temperature": 1.5, "water_level": 400.0,
                     "excavation": 80.0, "traffic": 30.0}
    features = {"traffic": [(float(e), 0.0, 0.0) for e in range(-1500, 1501, 100)]
                + [(float(e), geo.TAXIWAY_N, 0.0) for e in range(-1500, 1501, 100)]}

    def ground_level(self, east: float, north: float) -> float:
        return geo.ground_up(east, north)

    def instruments(self) -> list[Instrument]:
        return [
            Instrument("RG-01", "rain_gauge", "AWOS rain gauge", (-600.0, -120.0, 3.0), "site",
                       "met_station"),
            Instrument("AT-01", "air_temperature", "AWOS air temperature",
                       (-600.0, -118.0, 2.5), "site", "met_station", noise=0.05),
            Instrument("WL-01", "water_level", "Groundwater level in the monitoring bore",
                       (-200.0, -150.0, -4.0), "regional", "groundwater_bore", noise=0.004),
            Instrument("TL-01", "traffic_load", "Aircraft movements per hour (ATC log)",
                       (-1400.0, 0.0, 0.0), "runway", "runway"),
            # --- runway settlement profile
            Instrument("ST-01", "settlement_point", "Runway centreline settlement, west",
                       (-900.0, 0.0, 0.0), "runway_west", "runway", noise=0.3,
                       responses={"water_level": R(1.0, 96, 168),
                                  "traffic": R(-0.01, 1, 24),
                                  "temperature": R(0.03, 6, 24)},
                       creep_per_day=-0.002, alert_level=-40.0),
            Instrument("ST-02", "settlement_point", "Runway centreline settlement, central",
                       (-200.0, 0.0, 0.0), "runway_central", "runway", noise=0.3,
                       responses={"water_level": R(1.2, 96, 168),
                                  "traffic": R(-0.012, 1, 24),
                                  "temperature": R(0.03, 6, 24)},
                       creep_per_day=-0.003, alert_level=-40.0),
            Instrument("ST-03", "settlement_point", "Runway centreline over soft clay",
                       (600.0, 0.0, 0.0), "runway_east", "runway", noise=0.3,
                       responses={"water_level": R(2.0, 120, 168),
                                  "traffic": R(-0.02, 1, 24),
                                  "temperature": R(0.03, 6, 24)},
                       creep_per_day=-0.008, alert_level=-40.0),
            Instrument("ST-04", "settlement_point", "Runway centreline over soft clay, east",
                       (1100.0, 0.0, 0.0), "runway_east", "runway", noise=0.3,
                       responses={"water_level": R(2.2, 120, 168),
                                  "traffic": R(-0.02, 1, 24),
                                  "temperature": R(0.03, 6, 24)},
                       creep_per_day=-0.01, alert_level=-40.0),
            # --- subgrade hydraulics
            Instrument("PZ-01", "piezometer", "Subgrade piezometer in sand fill, west",
                       (-900.0, 10.0, -6.0), "runway_west", "sand_fill", base=50.0, noise=0.3,
                       responses={"rainfall": R(0.4, 24, 72),
                                  "water_level": R(0.8 * W, 48, 120),
                                  "traffic": R(0.01, 1, 6)}, alert_level=90.0),
            Instrument("PZ-02", "piezometer", "Piezometer in the soft clay, east",
                       (850.0, 10.0, -8.0), "runway_east", "soft_clay", base=70.0, noise=0.3,
                       responses={"rainfall": R(0.5, 24, 72),
                                  "water_level": R(0.8 * W, 48, 120),
                                  "traffic": R(0.02, 1, 6)}, alert_level=110.0),
            Instrument("SP-01", "standpipe", "Runway edge standpipe, groundwater level",
                       (0.0, 40.0, 0.3), "runway_central", "runway_subgrade", base=GW_REFERENCE,
                       noise=0.008,
                       responses={"water_level": R(0.9, 12, 48), "rainfall": R(0.02, 24, 72)},
                       alert_level=3.6),
            Instrument("SM-01", "soil_moisture", "Runway shoulder, 0.3 m depth",
                       (-400.0, 30.0, -0.3), "runway_central", "runway_subgrade", base=25.0,
                       noise=0.2,
                       responses={"rainfall": R(1.3, 3, 36), "temperature": R(-0.12, 24, 48)},
                       limits=(5.0, 45.0)),
            # --- pavement structure
            Instrument("SG-01", "strain_gauge", "Asphalt base strain, touchdown zone west",
                       (-1200.0, 5.0, -0.2), "runway_west", "runway", base=50.0, noise=3.0,
                       responses={"temperature": R(6.0, 2, 4), "traffic": R(2.5, 0, 1)},
                       alert_level=400.0),
            Instrument("SG-02", "strain_gauge", "Asphalt base strain, touchdown zone east",
                       (1200.0, -5.0, -0.2), "runway_east", "runway", base=50.0, noise=3.0,
                       responses={"temperature": R(6.0, 2, 4), "traffic": R(2.0, 0, 1)},
                       alert_level=400.0),
            Instrument("CM-01", "joint_meter", "Apron slab joint opening, stand 4",
                       (-100.0, 300.0, 0.0), "apron", "apron", base=5.0, noise=0.02,
                       responses={"temperature": R(-0.08, 4, 12, play_width=1.0)},
                       alert_level=9.0),
            Instrument("CM-02", "joint_meter", "Apron slab joint opening, stand 7",
                       (50.0, 320.0, 0.0), "apron", "apron", base=4.5, noise=0.02,
                       responses={"temperature": R(-0.07, 4, 12, play_width=1.0)},
                       alert_level=9.0),
        ]

    def build_drivers(self, index: pd.DatetimeIndex, rng: np.random.Generator,
                      end: pd.Timestamp, incidents: bool = True
                      ) -> tuple[pd.DataFrame, dict[str, np.ndarray]]:
        t = _event_times(end)
        rain = loads.storm_rainfall(index, rng, t["storm"], base_rate=0.002, wet_rate=0.025,
                                    wet_peak_doy=330, wet_width_days=60, mean_peak_mm_h=6.0,
                                    extreme_total_mm=220.0)
        temp = loads.air_temperature(index, rain, rng, mean=27.0, amplitude=1.5,
                                     warmest_doy=130, diurnal=4.5)
        gw = loads.groundwater_level(index, rain, rng, mean_level=GW_REFERENCE,
                                     recharge_m_per_mm=0.0025, recession_days=12,
                                     seasonal_amplitude=0.3, wettest_doy=350)
        movements = loads.traffic_load(index, rng, profile="airport", peak=30.0,
                                       growth_per_year=0.04,
                                       holidays=loads.fixed_holidays(index))
        frame = pd.DataFrame({"rainfall": rain, "temperature": temp, "water_level": gw,
                              "traffic": movements}, index=index)
        return frame, {}

    def build_events(self, end: pd.Timestamp) -> list[Incident]:
        t = _event_times(end)

        sub_on = staggered(t["subgrade"], SUBGRADE_ONSETS)

        def subgrade(ctx: EventContext) -> None:
            # excess pore pressure builds in the clay first, then the runway settles over
            # the pocket centre, then toward its east edge
            ctx.series["PZ-02"] += 12.0 * s_ramp(ctx.index, sub_on["PZ-02"], days=60)
            traffic = ctx.drivers["traffic"].to_numpy()
            for code, gain in (("ST-03", 3.6e-4), ("ST-04", 2.8e-4)):
                on = ctx.after(sub_on[code])
                loading = np.cumsum(np.where(on, traffic, 0.0))
                ctx.series[code] -= gain * loading * s_ramp(ctx.index, sub_on[code], days=30)

        return [
            Incident(E("EV-STORM", "environmental", t["storm"],
                       "Tropical storm (~220 mm / 24 h): groundwater, piezometers and shoulder "
                       "moisture rise and recover. Expected, not a defect.", {})),
            Incident(E("EV-SUBGRADE", "structural", t["subgrade"],
                       "Subgrade softening over the soft clay pocket after the new heavy-aircraft "
                       "schedule: excess pore pressure builds in the clay first (PZ-02, day 0), "
                       "then settlement grows with cumulative movements at ST-03 (day 7) and "
                       "ST-04 (day 14).",
                       {"ST-03": "subgrade_settlement", "ST-04": "subgrade_settlement",
                        "PZ-02": "subgrade_settlement"}, sub_on), subgrade),
            Incident(E("EV-OFFSET", "instrument", t["offset"],
                       "ST-01 re-levelled from a disturbed benchmark: +5 mm step on one point.",
                       {"ST-01": "calibration_offset"}),
                     lambda ctx: add_offset(ctx, "ST-01", t["offset"], 5.0)),
            Incident(E("EV-STUCK", "instrument", t["stuck"],
                       "SG-02 data logger channel frozen: repeats its last value.",
                       {"SG-02": "stuck_sensor"}),
                     lambda ctx: make_stuck(ctx, "SG-02", t["stuck"])),
            Incident(E("EV-SPIKES", "telemetry", t["spikes"],
                       "Corrupt telemetry frames on CM-01: three isolated spikes.",
                       {"CM-01": "telemetry_spikes"}),
                     lambda ctx: add_spikes(ctx, "CM-01", t["spikes"],
                                            ((2, 1.2), (26, -0.9), (47, 1.5)))),
            Incident(E("EV-GAP", "telemetry", t["gap"],
                       "PZ-01 cable cut by grass cutting for 2 days (missing data).", {}),
                     lambda ctx: make_gap(ctx, "PZ-01", t["gap"], 2)),
        ]

    def build_bim(self, name: str, origin: tuple[float, float, float]) -> dict:
        return geo.build(name, origin)
