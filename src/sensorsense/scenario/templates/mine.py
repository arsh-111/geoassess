"""Open-pit mine: wall prisms / GNSS / extensometers / inclinometer, pit-wall piezometers,
dewatering standpipes and blast vibration.

Drivers: rainfall (summer storms), temperature, excavation (pit floor depth advancing at
bench blasts) and water_level (regional groundwater outside the dewatering cone). Pit
dewatering drawdown is an internal load (``aux["drawdown_west"]`` / ``aux["drawdown_east"]``,
one per rim well field) seen only near the pit.

Precursors (round 2): the north-wall failure is announced by pore pressure behind the wall
(PZ-03, depressurisation drains silting up), then the deep extensometer, then the prisms, crest
GNSS and inclinometer accelerate toward one common failure time (inverse velocity). The pump
failure cascades from the west to the east well field.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ...bim import mine as geo
from ...contracts.catalog import ASSET_TYPE_INFO
from ...contracts.domain import GroundTruthEvent as E
from .. import loads
from ..engine import (
    BaseTemplate,
    EventContext,
    Incident,
    Instrument,
    accelerating_creep,
    add_offset,
    add_spikes,
    make_gap,
    make_stuck,
    staggered,
)
from ..physics import Response as R
from ..physics import ar1, s_ramp

GW_REFERENCE = 372.0          # m, regional groundwater level
DEPTH_REFERENCE = 100.0       # m, pit depth when monitoring started
NOMINAL_DRAWDOWN = 45.0       # m, steady dewatering drawdown at the pit rim
W = 9.81
D = pd.Timedelta(days=1)


# Days after the event start at which each instrument starts to deviate.
SLOPE_ONSETS = {"PZ-03": 0, "EXT-01": 14, "PR-02": 20, "PR-01": 23, "GN-01": 27, "IN-01": 30}
SLOPE_SHARE = {"PR-01": 1.0, "PR-02": 0.7, "GN-01": 0.6, "EXT-01": 0.5, "IN-01": 0.4}
SLOPE_FAILURE_DAYS = 90          # common (extrapolated) failure time after the event start
EAST_FAILS_AFTER = 7 * D         # east well field trips a week after the west one
DEWATER_DAYS = 21


def _event_times(end: pd.Timestamp) -> dict[str, pd.Timestamp]:
    return {"storm": end - 95 * D, "slope": end - 75 * D, "dewater": end - 150 * D,
            "offset": end - 40 * D + pd.Timedelta(hours=10), "stuck": end - 12 * D,
            "spikes": end - 6 * D, "gap": end - 230 * D, "shutdown": end - 200 * D}


class MineTemplate(BaseTemplate):
    asset_type = "mine"
    label = ASSET_TYPE_INFO["mine"]["label"]
    description = ASSET_TYPE_INFO["mine"]["description"]
    default_name = "North Ridge Pit (synthetic)"
    default_origin = (121.4700, -30.7500, 0.0)
    datum_level = geo.DATUM_LEVEL
    references = {"rainfall": 0.0, "temperature": 21.0, "water_level": GW_REFERENCE,
                  "excavation": DEPTH_REFERENCE}
    attenuation_m = {"rainfall": 20.0, "temperature": 6.0, "water_level": 250.0,
                     "excavation": 120.0, "traffic": 60.0}
    features = {
        "excavation": [geo.wall_point(a, r) for a in range(0, 360, 30) for r in (0.35, 0.7)],
        "water_level": [geo.wall_point(a, 1.0, 40.0) for a in range(0, 360, 30)],
    }

    def ground_level(self, east: float, north: float) -> float:
        return geo.ground_up(east, north)

    def instruments(self) -> list[Instrument]:
        wp = geo.wall_point
        west, east = "drawdown_west", "drawdown_east"
        return [
            Instrument("RG-01", "rain_gauge", "Tipping-bucket rain gauge at the site office",
                       (-420.0, 265.0, 6.0), "site", "site_office"),
            Instrument("AT-01", "air_temperature", "Air temperature at the site office",
                       (-420.0, 262.0, 5.0), "site", "site_office", noise=0.05),
            Instrument("WL-01", "water_level",
                       "Regional groundwater level, background bore outside the cone",
                       (600.0, -150.0, -38.0), "regional", "monitoring_bore", noise=0.005),
            Instrument("EX-01", "excavation_progress",
                       "Pit floor depth below the rim (survey after each blast)",
                       (0.0, 0.0, -geo.PIT_DEPTH), "pit_floor", "pit_floor"),
            # --- north wall: the sector that develops the slope incident
            Instrument("PR-01", "prism", "North wall upper bench prism, displacement toward pit",
                       wp(90, 0.85), "north_wall", "north_wall", noise=0.8,
                       responses={"excavation": R(0.35, 12, 72),
                                  "rainfall": R(0.15, 36, 72),
                                  "temperature": R(0.05, 2, 6)},
                       creep_per_day=0.012, alert_level=60.0),
            Instrument("PR-02", "prism", "North wall mid-slope prism",
                       wp(100, 0.6), "north_wall", "north_wall", noise=0.8,
                       responses={"excavation": R(0.5, 10, 72), "rainfall": R(0.2, 30, 72),
                                  "temperature": R(0.05, 2, 6)},
                       creep_per_day=0.015, alert_level=60.0),
            Instrument("GN-01", "gnss", "North crest GNSS, horizontal displacement toward pit",
                       wp(85, 0.98), "north_wall", "north_wall", base=2.0, noise=1.0,
                       responses={"excavation": R(0.3, 12, 96), "rainfall": R(0.1, 36, 96),
                                  "temperature": R(0.04, 4, 12, play_width=4.0)},
                       creep_per_day=0.01, alert_level=60.0),
            Instrument("IN-01", "inclinometer", "North crest inclinometer, displacement at 25 m",
                       wp(95, 0.95), "north_wall", "north_wall", base=1.0, noise=0.05,
                       responses={"excavation": R(0.25, 18, 96), "rainfall": R(0.12, 40, 96)},
                       creep_per_day=0.008, alert_level=40.0),
            Instrument("EXT-01", "extensometer", "North wall borehole extensometer (0-30 m)",
                       wp(92, 0.7, 5.0), "north_wall", "north_wall", noise=0.05,
                       responses={"excavation": R(0.2, 12, 72), "rainfall": R(0.08, 36, 72)},
                       creep_per_day=0.006, alert_level=35.0),
            Instrument("PZ-01", "piezometer", "North wall VW piezometer, 30 m behind face",
                       wp(88, 0.75, 30.0), "north_wall", "north_wall", base=160.0, noise=0.5,
                       responses={"water_level": R(0.5 * W, 72, 120),
                                  "rainfall": R(0.9, 24, 48)},
                       aux_responses={west: R(-0.1 * W, 24, 72)}, alert_level=260.0),
            # --- other sectors
            Instrument("PR-03", "prism", "South wall prism", wp(270, 0.7), "south_wall",
                       "south_wall", noise=0.8,
                       responses={"excavation": R(0.25, 12, 72), "rainfall": R(0.1, 36, 72),
                                  "temperature": R(0.05, 2, 6)},
                       creep_per_day=0.006, alert_level=60.0),
            Instrument("PR-04", "prism", "East wall prism", wp(0, 0.7), "east_wall", "east_wall",
                       noise=0.8,
                       responses={"excavation": R(0.3, 12, 72), "rainfall": R(0.1, 36, 72),
                                  "temperature": R(0.05, 2, 6)},
                       creep_per_day=0.008, alert_level=60.0),
            Instrument("EXT-02", "extensometer", "East wall borehole extensometer (0-30 m)",
                       wp(2, 0.55, 5.0), "east_wall", "east_wall", noise=0.05,
                       responses={"excavation": R(0.2, 12, 72)}, creep_per_day=0.004,
                       alert_level=35.0),
            Instrument("PZ-02", "piezometer", "West wall piezometer, 30 m behind face",
                       wp(180, 0.7, 30.0), "west_wall", "west_wall", base=210.0, noise=0.5,
                       responses={"water_level": R(0.6 * W, 60, 120),
                                  "rainfall": R(0.7, 24, 48)},
                       aux_responses={west: R(-0.8 * W, 96, 72)}, alert_level=300.0),
            # --- dewatering and blasting
            Instrument("SP-01", "standpipe", "West rim dewatering standpipe (groundwater level)",
                       (-330.0, 120.0, 1.0), "dewatering", "dewatering_wells", base=331.0,
                       noise=0.02,
                       responses={"water_level": R(0.85, 24, 72), "rainfall": R(0.03, 30, 72)},
                       aux_responses={west: R(-0.9, 6, 24)}, alert_level=345.0),
            Instrument("SP-02", "standpipe", "East rim dewatering standpipe (groundwater level)",
                       (340.0, -120.0, 1.0), "dewatering", "dewatering_wells", base=329.0,
                       noise=0.02,
                       responses={"water_level": R(0.8, 24, 72), "rainfall": R(0.03, 30, 72)},
                       aux_responses={east: R(-0.85, 8, 24)}, alert_level=343.0),
            Instrument("VB-01", "vibration", "Peak particle velocity at the processing plant",
                       (-420.0, -10.0, 1.0), "plant", "plant", base=0.08, noise=0.03,
                       responses={"excavation": R(40.0, 0, 0.5, transform="rate")},
                       limits=(0.0, 100.0), alert_level=10.0),
            # appended last (round 2) so the random draws of the instruments above are kept
            Instrument("PZ-03", "piezometer",
                       "North wall VW piezometer, 45 m behind face (depressurisation drains)",
                       wp(96, 0.55, 45.0), "north_wall", "north_wall", base=180.0, noise=0.5,
                       responses={"water_level": R(0.45 * W, 96, 120),
                                  "rainfall": R(0.6, 36, 72)},
                       aux_responses={west: R(-0.15 * W, 48, 96)}, alert_level=250.0),
        ]

    def build_drivers(self, index: pd.DatetimeIndex, rng: np.random.Generator,
                      end: pd.Timestamp, incidents: bool = True
                      ) -> tuple[pd.DataFrame, dict[str, np.ndarray]]:
        t = _event_times(end)
        rain = loads.storm_rainfall(index, rng, t["storm"], base_rate=0.0015, wet_rate=0.03,
                                    wet_peak_doy=30, wet_width_days=50, mean_peak_mm_h=5.0,
                                    extreme_total_mm=150.0)
        temp = loads.air_temperature(index, rain, rng, mean=21.0, amplitude=9.0,
                                     warmest_doy=20, diurnal=7.0)
        depth = loads.bench_blasting(index, rng, start_depth=DEPTH_REFERENCE,
                                     metres_per_year=12.0,
                                     pause=(t["shutdown"], t["shutdown"] + 14 * D))
        gw = loads.groundwater_level(index, rain, rng, mean_level=GW_REFERENCE,
                                     recharge_m_per_mm=0.01, recession_days=40,
                                     seasonal_amplitude=0.8, wettest_doy=60)
        # Dewatering: pumps hold the drawdown; when they fail the head recovers (tau 25 d)
        # and is pulled back down after the restart (tau 4 d).
        # The west field fails first, the overloaded east field a week later; both restart
        # together. One pump-cycling draw is shared so the random stream is unchanged.
        cycling = ar1(len(index), 0.995, 0.03, rng)
        restart = t["dewater"] + DEWATER_DAYS * D
        aux = {}
        for field, failure in (("drawdown_west", t["dewater"]),
                               ("drawdown_east", t["dewater"] + EAST_FAILS_AFTER)):
            failed = (index >= failure) & (index < restart) & incidents
            target = np.where(failed, 0.0, NOMINAL_DRAWDOWN) + cycling
            drawdown = np.empty(len(index))
            h = NOMINAL_DRAWDOWN
            for i, (tgt, off) in enumerate(zip(target.tolist(), failed.tolist(), strict=True)):
                h += (tgt - h) / ((25.0 if off else 4.0) * 24)
                drawdown[i] = h
            aux[field] = drawdown - NOMINAL_DRAWDOWN
        frame = pd.DataFrame({"rainfall": rain, "temperature": temp, "excavation": depth,
                              "water_level": gw}, index=index)
        return frame, aux

    def build_events(self, end: pd.Timestamp) -> list[Incident]:
        t = _event_times(end)
        slope_onsets = staggered(t["slope"], SLOPE_ONSETS)
        failure = t["slope"] + SLOPE_FAILURE_DAYS * D
        dw = t["dewater"]
        dewater_onsets = {"SP-01": dw + pd.Timedelta(hours=6),
                          "PZ-02": dw + pd.Timedelta(hours=96),
                          "SP-02": dw + EAST_FAILS_AFTER + pd.Timedelta(hours=8)}

        def slope(ctx: EventContext) -> None:
            # pore pressure behind the wall builds as the depressurisation drains silt up
            ctx.series["PZ-03"] += 45.0 * s_ramp(ctx.index, slope_onsets["PZ-03"], days=35)
            # each displacement instrument accelerates from its onset toward one failure time
            for code, share in SLOPE_SHARE.items():
                onset = slope_onsets[code]
                ctx.series[code] += share * accelerating_creep(
                    ctx, onset, days_to_failure=(failure - onset) / D, v0_mm_day=0.25)

        return [
            Incident(E("EV-STORM", "environmental", t["storm"],
                       "Unseasonal ~150 mm / 24 h storm. Wall piezometers and prisms respond "
                       "and recover: an expected load response, not a defect.", {})),
            Incident(E("EV-SLOPE", "structural", t["slope"],
                       "Progressive failure developing in the north wall. The depressurisation "
                       "drains silt up and pore pressure 45 m behind the face rises first "
                       "(PZ-03, day 0); then the deep extensometer opens (day 14) and the "
                       "prisms, crest GNSS and inclinometer accelerate (days 20-30, inverse "
                       "velocity trending to zero) without a matching excavation or rainfall "
                       "load.",
                       {"PZ-03": "dewatering_failure",
                        "PR-01": "progressive_slope_failure",
                        "PR-02": "progressive_slope_failure",
                        "GN-01": "progressive_slope_failure",
                        "EXT-01": "progressive_slope_failure",
                        "IN-01": "progressive_slope_failure"}, slope_onsets), slope),
            Incident(E("EV-DEWATER", "structural", t["dewater"],
                       "Dewatering pumps fail: the west rim well field first (SP-01 recovers "
                       "within hours, the west wall piezometer PZ-02 about 4 days later), then "
                       "the overloaded east field a week later (SP-02); both restart on day 21. "
                       "The regional bore (WL-01) does not change.",
                       {"SP-01": "dewatering_failure", "SP-02": "dewatering_failure",
                        "PZ-02": "dewatering_failure"}, dewater_onsets)),
            Incident(E("EV-OFFSET", "instrument", t["offset"],
                       "PR-04 prism reset after being knocked by a haul truck: +8 mm step on "
                       "one instrument only.", {"PR-04": "calibration_offset"}),
                     lambda ctx: add_offset(ctx, "PR-04", t["offset"], 8.0)),
            Incident(E("EV-STUCK", "instrument", t["stuck"],
                       "EXT-02 logger frozen: it repeats its last value.",
                       {"EXT-02": "stuck_sensor"}),
                     lambda ctx: make_stuck(ctx, "EXT-02", t["stuck"])),
            Incident(E("EV-SPIKES", "telemetry", t["spikes"],
                       "Radio interference on PZ-01: three isolated corrupt readings.",
                       {"PZ-01": "telemetry_spikes"}),
                     lambda ctx: add_spikes(ctx, "PZ-01", t["spikes"],
                                            ((3, 25.0), (27, -18.0), (50, 30.0)))),
            Incident(E("EV-GAP", "telemetry", t["gap"],
                       "GN-01 receiver offline for 3 days (missing data).", {}),
                     lambda ctx: make_gap(ctx, "GN-01", t["gap"], 3)),
        ]

    def build_bim(self, name: str, origin: tuple[float, float, float]) -> dict:
        return geo.build(name, origin)
