"""Lake site: shoreline embankment piezometers, seepage, crest settlement, a landside
standpipe and soil moisture, plus a natural shoreline slope with inclinometers, GNSS and a
deep piezometer.

Drivers: rainfall (autumn/winter storms), water_level (lake water balance over an outlet
weir) and temperature.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ...bim import lake as geo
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

LAKE_REFERENCE = 203.5
W = 9.81
D = pd.Timedelta(days=1)
# Precursor onsets, days after the event start (round 2).
SLOPE_ONSETS = {"PZ-05": 0, "IN-02": 10, "IN-01": 16, "GN-01": 24}
EROSION_ONSETS = {"SW-01": 0, "PZ-03": 10, "SP-01": 20}


def _event_times(end: pd.Timestamp) -> dict[str, pd.Timestamp]:
    return {"flood": end - 200 * D, "slope": end - 120 * D, "erosion": end - 75 * D,
            "offset": end - 45 * D + pd.Timedelta(hours=9), "stuck": end - 14 * D,
            "spikes": end - 5 * D, "gap": end - 260 * D}


def _on_ground(east: float, north: float, below: float = 0.0) -> tuple[float, float, float]:
    return (east, north, round(geo.ground_up(east, north) - below, 2))


class LakeTemplate(BaseTemplate):
    asset_type = "lake"
    label = ASSET_TYPE_INFO["lake"]["label"]
    description = ASSET_TYPE_INFO["lake"]["description"]
    default_name = "Silver Lake Shoreline (synthetic)"
    default_origin = (24.5200, 61.2100, 0.0)
    datum_level = geo.DATUM_LEVEL
    references = {"rainfall": 0.0, "temperature": 12.0, "water_level": LAKE_REFERENCE}
    attenuation_m = {"rainfall": 10.0, "temperature": 5.0, "water_level": 40.0,
                     "excavation": 80.0, "traffic": 60.0}
    features = {"water_level": [(float(e), -30.0, 0.0) for e in range(-540, 560, 40)]}

    def ground_level(self, east: float, north: float) -> float:
        return geo.ground_up(east, north)

    def instruments(self) -> list[Instrument]:
        g = _on_ground
        return [
            Instrument("RG-01", "rain_gauge", "Rain gauge on the pump station mast",
                       (207.0, 62.0, 5.5), "site", "pump_station"),
            Instrument("AT-01", "air_temperature", "Air temperature at the pump station",
                       (207.0, 60.0, 5.0), "site", "pump_station", noise=0.05),
            Instrument("WL-01", "water_level", "Lake level radar at the outlet weir",
                       (320.0, -20.0, 8.0), "lake", "outlet_structure", noise=0.004),
            # --- shoreline embankment
            Instrument("PZ-01", "piezometer", "Embankment core, below the crest",
                       (0.0, 0.0, 1.0), "embankment_core", "embankment", base=18.0, noise=0.3,
                       responses={"water_level": R(0.6 * W, 48, 72),
                                  "rainfall": R(0.2, 12, 24)}, alert_level=45.0),
            Instrument("PZ-02", "piezometer", "Landside shell, mid-height",
                       (20.0, 10.0, 0.8), "embankment_landside", "embankment", base=10.0,
                       noise=0.3,
                       responses={"water_level": R(0.35 * W, 120, 96),
                                  "rainfall": R(0.3, 18, 24)}, alert_level=30.0),
            Instrument("PZ-03", "piezometer", "Landside toe, above the toe drain",
                       (-20.0, 22.0, -1.5), "landside_toe", "embankment", base=15.0,
                       noise=0.25,
                       responses={"water_level": R(0.2 * W, 200, 120),
                                  "rainfall": R(0.5, 12, 18)}, alert_level=30.0),
            Instrument("PZ-04", "piezometer", "Foundation clay below the embankment",
                       (0.0, 5.0, -8.0), "foundation", "foundation", base=70.0, noise=0.4,
                       responses={"water_level": R(0.5 * W, 48, 72)}, alert_level=100.0),
            Instrument("SW-01", "seepage_weir", "V-notch weir on the landside toe drain",
                       (40.0, 30.0, 1.0), "landside_toe", "seepage_weir", base=2.5, noise=0.06,
                       responses={"water_level": R(0.6, 96, 72), "rainfall": R(0.08, 6, 12)},
                       limits=(0.0, 200.0), alert_level=8.0),
            Instrument("SM-01", "soil_moisture", "Landside slope, 0.3 m depth",
                       g(60.0, 12.0, 0.3), "embankment_landside", "embankment", base=22.0,
                       noise=0.2,
                       responses={"rainfall": R(1.5, 3, 30), "temperature": R(-0.15, 24, 48)},
                       limits=(5.0, 45.0)),
            Instrument("ST-01", "settlement_point", "Crest settlement point, west",
                       (-150.0, 0.0, geo.CREST_UP), "crest", "embankment", noise=0.25,
                       responses={"water_level": R(0.8, 72, 120),
                                  "temperature": R(0.02, 6, 24)},
                       creep_per_day=-0.006, alert_level=-30.0),
            Instrument("ST-02", "settlement_point", "Crest settlement point, east",
                       (150.0, 0.0, geo.CREST_UP), "crest", "embankment", noise=0.25,
                       responses={"water_level": R(0.8, 72, 120),
                                  "temperature": R(0.02, 6, 24)},
                       creep_per_day=-0.007, alert_level=-30.0),
            Instrument("SP-01", "standpipe", "Landside standpipe, groundwater level",
                       (0.0, 60.0, 0.6), "landside", "terrain", base=199.0, noise=0.01,
                       responses={"water_level": R(0.3, 168, 120),
                                  "rainfall": R(0.04, 24, 48)}, alert_level=200.5),
            # --- west shoreline slope
            Instrument("IN-01", "inclinometer", "Upper west slope, displacement at 12 m",
                       g(-380.0, -40.0), "west_slope", "west_slope", base=2.0, noise=0.04,
                       responses={"water_level": R(-0.3, 96, 120),
                                  "rainfall": R(0.05, 48, 96)},
                       creep_per_day=0.003, alert_level=25.0),
            Instrument("IN-02", "inclinometer", "Mid west slope, displacement at 9 m",
                       g(-360.0, -80.0), "west_slope", "west_slope", base=3.0, noise=0.04,
                       responses={"water_level": R(-0.4, 96, 120),
                                  "rainfall": R(0.06, 40, 96)},
                       creep_per_day=0.004, alert_level=25.0),
            Instrument("GN-01", "gnss", "West slope crest GNSS, downslope displacement",
                       g(-400.0, 0.0), "west_slope", "west_slope", base=4.0, noise=0.6,
                       responses={"water_level": R(-0.5, 96, 120, play_width=0.3),
                                  "rainfall": R(0.06, 48, 96)},
                       creep_per_day=0.005, alert_level=40.0),
            Instrument("PZ-05", "piezometer", "West slope piezometer at the slip surface (12 m)",
                       g(-370.0, -60.0, 12.0), "west_slope", "west_slope", base=60.0,
                       noise=0.4,
                       responses={"rainfall": R(1.2, 36, 72),
                                  "water_level": R(0.4 * W, 72, 120)}, alert_level=110.0),
        ]

    def build_drivers(self, index: pd.DatetimeIndex, rng: np.random.Generator,
                      end: pd.Timestamp, incidents: bool = True
                      ) -> tuple[pd.DataFrame, dict[str, np.ndarray]]:
        t = _event_times(end)
        rain = loads.storm_rainfall(index, rng, t["flood"], base_rate=0.004, wet_rate=0.02,
                                    wet_peak_doy=320, wet_width_days=70, mean_peak_mm_h=3.5,
                                    extreme_total_mm=160.0)
        temp = loads.air_temperature(index, rain, rng, mean=12.0, amplitude=9.0,
                                     warmest_doy=200, diurnal=4.0)
        level = loads.lake_level(index, rain, temp, rng, sill_level=geo.SILL_LEVEL,
                                 start_level=LAKE_REFERENCE, catchment_m2=45e6,
                                 surface_m2=3.0e6, runoff_coefficient=0.35, routing_days=6.0,
                                 weir_coefficient=12.0, abstraction_m3s=0.35)
        frame = pd.DataFrame({"rainfall": rain, "temperature": temp, "water_level": level},
                             index=index)
        return frame, {}

    def build_events(self, end: pd.Timestamp) -> list[Incident]:
        t = _event_times(end)

        slope_on = staggered(t["slope"], SLOPE_ONSETS)
        erosion_on = staggered(t["erosion"], EROSION_ONSETS)

        def slope(ctx: EventContext) -> None:
            excess = 35.0 * s_ramp(ctx.index, slope_on["PZ-05"], days=60)     # kPa
            ctx.series["PZ-05"] += excess
            rate = 0.0025 * excess / 24                                        # mm/h
            # movement starts once the slip surface has softened enough (later downslope)
            for code, share in (("IN-02", 1.0), ("IN-01", 0.7), ("GN-01", 0.8)):
                ctx.series[code] += share * np.cumsum(np.where(ctx.after(slope_on[code]),
                                                               rate, 0.0))

        def erosion(ctx: EventContext) -> None:
            grow = s_ramp(ctx.index, erosion_on["SW-01"], days=50)
            ctx.series["SW-01"] += grow * (0.8 * np.clip(ctx.series["SW-01"], 0, None) + 3.0)
            ctx.series["PZ-03"] += 8.0 * s_ramp(ctx.index, erosion_on["PZ-03"], days=45)
            ctx.series["SP-01"] += 0.9 * s_ramp(ctx.index, erosion_on["SP-01"], days=40)

        return [
            Incident(E("EV-FLOOD", "environmental", t["flood"],
                       "~160 mm late-winter storm: the lake rises over the outlet sill, embankment "
                       "piezometers and seepage respond and recover. Expected, not a defect.",
                       {})),
            Incident(E("EV-SLOPE", "structural", t["slope"],
                       "A leaking water main upslope recharges the west slope: pore pressure at "
                       "the slip surface rises ~35 kPa first (PZ-05, day 0), then the slope "
                       "creeps faster - mid slope (IN-02, day 10), upper slope (IN-01, day 16), "
                       "crest GNSS (GN-01, day 24).",
                       {"PZ-05": "pore_pressure_driven_movement",
                        "IN-01": "pore_pressure_driven_movement",
                        "IN-02": "pore_pressure_driven_movement",
                        "GN-01": "pore_pressure_driven_movement"}, slope_on), slope),
            Incident(E("EV-EROSION", "structural", t["erosion"],
                       "Internal erosion along a root hole: seepage at the landside toe grows "
                       "and turns turbid first (SW-01, day 0), the toe piezometer rises (PZ-03, "
                       "day 10), then the landside groundwater (SP-01, day 20); the lake level "
                       "does not.",
                       {"SW-01": "internal_erosion", "PZ-03": "internal_erosion",
                        "SP-01": "internal_erosion"}, erosion_on), erosion),
            Incident(E("EV-OFFSET", "instrument", t["offset"],
                       "ST-02 re-surveyed from a new benchmark: -6 mm step on one point only.",
                       {"ST-02": "calibration_offset"}),
                     lambda ctx: add_offset(ctx, "ST-02", t["offset"], -6.0)),
            Incident(E("EV-STUCK", "instrument", t["stuck"],
                       "SM-01 probe stuck: it repeats its last value.",
                       {"SM-01": "stuck_sensor"}),
                     lambda ctx: make_stuck(ctx, "SM-01", t["stuck"])),
            Incident(E("EV-SPIKES", "telemetry", t["spikes"],
                       "Corrupt telemetry frames on PZ-02: three isolated spikes.",
                       {"PZ-02": "telemetry_spikes"}),
                     lambda ctx: add_spikes(ctx, "PZ-02", t["spikes"],
                                            ((4, 9.0), (30, -7.0), (49, 11.0)))),
            Incident(E("EV-GAP", "telemetry", t["gap"],
                       "SP-01 logger battery flat for 2 days (missing data).", {}),
                     lambda ctx: make_gap(ctx, "SP-01", t["gap"], 2)),
        ]

    def build_bim(self, name: str, origin: tuple[float, float, float]) -> dict:
        return geo.build(name, origin)
