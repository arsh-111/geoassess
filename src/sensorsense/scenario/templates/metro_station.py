"""Metro station: cut-and-cover box excavated in stages next to an operating running tunnel.

Instruments: diaphragm-wall inclinometers, strut strain gauges, running-tunnel convergence,
surface settlement points, a tiltmeter and a vibration monitor on the adjacent building,
standpipes outside the walls and a piezometer below formation level.

Drivers: water_level (regional groundwater, recharged by rain that is not itself monitored),
temperature, excavation (staged dig, pauses for strut installation) and traffic (trains per
hour in the running tunnel).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ...bim import metro_station as geo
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

GW_REFERENCE = 22.0           # m elevation (3 m below street level)
W = 9.81
D = pd.Timedelta(days=1)
# Precursor onsets, days after the event start (round 2).
OVERDIG_ONSETS = {"IN-01": 0, "SG-01": 3, "ST-01": 8}
LEAK_ONSETS = {"SP-01": 0, "ST-01": 5, "ST-02": 12, "TM-01": 20}


def _event_times(end: pd.Timestamp) -> dict[str, pd.Timestamp]:
    return {"heat": end - 90 * D, "overdig": end - 500 * D, "leak": end - 120 * D,
            "offset": end - 35 * D + pd.Timedelta(hours=11), "stuck": end - 16 * D,
            "spikes": end - 8 * D, "gap": end - 250 * D}


def _stages(end: pd.Timestamp) -> list[tuple[pd.Timestamp, pd.Timestamp, float]]:
    """Dig to 4, 11, 18 and 24 m; pauses between stages install the strut levels."""
    return [(end - 680 * D, end - 620 * D, 4.0), (end - 600 * D, end - 540 * D, 7.0),
            (end - 515 * D, end - 455 * D, 7.0), (end - 430 * D, end - 380 * D, 6.0)]


class MetroStationTemplate(BaseTemplate):
    asset_type = "metro_station"
    label = ASSET_TYPE_INFO["metro_station"]["label"]
    description = ASSET_TYPE_INFO["metro_station"]["description"]
    default_name = "Harbour Street Station (synthetic)"
    default_origin = (4.4800, 51.9200, 0.0)
    datum_level = geo.DATUM_LEVEL
    references = {"temperature": 11.0, "water_level": GW_REFERENCE, "excavation": 0.0,
                  "traffic": 12.0}
    attenuation_m = {"rainfall": 8.0, "temperature": 4.0, "water_level": 200.0,
                     "excavation": 25.0, "traffic": 15.0}
    features = {
        "excavation": [(float(e), float(n), u) for e in range(-90, 91, 30)
                       for n in (-12.0, 12.0) for u in (-6.0, -18.0)],
        "traffic": [(float(e), geo.TUNNEL_N, geo.TUNNEL_UP) for e in range(-260, 261, 20)],
    }

    def ground_level(self, east: float, north: float) -> float:
        return geo.ground_up(east, north)

    def instruments(self) -> list[Instrument]:
        tn, tu = geo.TUNNEL_N, geo.TUNNEL_UP
        return [
            Instrument("WL-01", "water_level", "Regional groundwater bore outside the works",
                       (150.0, 60.0, -10.0), "regional", "clay_stratum", noise=0.005),
            Instrument("AT-01", "air_temperature", "Air temperature at the site office",
                       (120.0, 40.0, 3.5), "site", "site_office", noise=0.05),
            Instrument("EX-01", "excavation_progress",
                       "Excavation depth below street level (daily survey)",
                       (0.0, 0.0, geo.FORMATION_UP), "box", "base_slab"),
            Instrument("TL-01", "traffic_load", "Trains per hour in the running tunnel",
                       (0.0, tn, tu - geo.TUNNEL_R + 0.5), "tunnel", "running_tunnel"),
            # --- retaining structure
            Instrument("IN-01", "inclinometer", "North diaphragm wall, max deflection",
                       (0.0, 12.5, 0.0), "north_wall", "diaphragm_wall_north", noise=0.05,
                       responses={"excavation": R(0.9, 6, 72), "temperature": R(0.05, 12, 36),
                                  "water_level": R(0.5, 48, 96)},
                       creep_per_day=0.003, alert_level=30.0),
            Instrument("IN-02", "inclinometer", "South diaphragm wall, max deflection",
                       (20.0, -12.5, 0.0), "south_wall", "diaphragm_wall_south", noise=0.05,
                       responses={"excavation": R(0.7, 6, 72), "temperature": R(0.05, 12, 36),
                                  "water_level": R(0.4, 48, 96)},
                       creep_per_day=0.002, alert_level=30.0),
            Instrument("SG-01", "strain_gauge", "Level 1 strut, axial strain",
                       (-30.0, 0.0, -3.0), "struts", "struts_level1", base=120.0, noise=2.0,
                       responses={"temperature": R(12.0, 4, 8), "excavation": R(9.0, 4, 48)},
                       alert_level=600.0),
            Instrument("SG-02", "strain_gauge", "Level 2 strut, axial strain",
                       (30.0, 0.0, -10.0), "struts", "struts_level2", base=80.0, noise=2.0,
                       responses={"temperature": R(10.0, 6, 12), "excavation": R(12.0, 4, 48)},
                       alert_level=600.0),
            Instrument("PZ-01", "piezometer", "Below formation level, centre of the box",
                       (0.0, 0.0, -30.0), "formation", "clay_stratum", base=265.0, noise=0.5,
                       responses={"water_level": R(0.7 * W, 48, 96),
                                  "excavation": R(-1.5, 6, 48)}, alert_level=320.0),
            # --- running tunnel
            Instrument("CV-01", "convergence", "Running tunnel diameter change opposite the box",
                       (0.0, tn + geo.TUNNEL_R - 0.3, tu), "tunnel", "running_tunnel",
                       noise=0.05,
                       responses={"excavation": R(-0.12, 12, 96), "traffic": R(-0.003, 0, 2),
                                  "temperature": R(0.01, 6, 24)},
                       creep_per_day=-0.001, alert_level=-8.0),
            Instrument("ST-03", "settlement_point", "Street above the running tunnel",
                       (0.0, -25.0, 0.0), "south_side", "terrain", noise=0.3,
                       responses={"excavation": R(-0.4, 12, 120), "traffic": R(-0.002, 0, 12),
                                  "water_level": R(1.5, 72, 120)},
                       creep_per_day=-0.003, alert_level=-25.0),
            Instrument("SP-02", "standpipe", "Outside the south wall, groundwater level",
                       (-60.0, -18.0, 0.5), "south_side", "clay_stratum", base=GW_REFERENCE,
                       noise=0.01,
                       responses={"water_level": R(0.85, 24, 72),
                                  "excavation": R(-0.025, 24, 96)}, alert_level=19.0),
            # --- north side and adjacent building
            Instrument("ST-01", "settlement_point", "Pavement next to the building, west",
                       (-10.0, 20.0, 0.0), "north_side", "terrain", noise=0.3,
                       responses={"excavation": R(-0.6, 12, 120),
                                  "water_level": R(2.0, 72, 120)},
                       creep_per_day=-0.004, alert_level=-25.0),
            Instrument("ST-02", "settlement_point", "Pavement north of the box, east",
                       (40.0, 20.0, 0.0), "north_side", "terrain", noise=0.3,
                       responses={"excavation": R(-0.5, 12, 120),
                                  "water_level": R(1.8, 72, 120)},
                       creep_per_day=-0.004, alert_level=-25.0),
            Instrument("TM-01", "tiltmeter", "Adjacent building south facade, tilt toward box",
                       (-10.0, 25.5, 6.0), "north_side", "adjacent_building", noise=0.005,
                       responses={"excavation": R(0.015, 24, 120),
                                  "temperature": R(0.004, 3, 12, play_width=2.0)},
                       alert_level=0.6),
            Instrument("SP-01", "standpipe", "Outside the north wall, groundwater level",
                       (60.0, 18.0, 0.5), "north_side", "clay_stratum", base=GW_REFERENCE,
                       noise=0.01,
                       responses={"water_level": R(0.9, 24, 72),
                                  "excavation": R(-0.03, 24, 96)}, alert_level=19.0),
            Instrument("VB-01", "vibration", "Adjacent building basement, PPV",
                       (0.0, 26.0, 0.5), "north_side", "adjacent_building", base=0.05,
                       noise=0.02,
                       responses={"traffic": R(0.02, 0, 0.5),
                                  "excavation": R(2.0, 0, 0.5, transform="rate")},
                       limits=(0.0, 50.0), alert_level=5.0),
        ]

    def build_drivers(self, index: pd.DatetimeIndex, rng: np.random.Generator,
                      end: pd.Timestamp, incidents: bool = True
                      ) -> tuple[pd.DataFrame, dict[str, np.ndarray]]:
        t = _event_times(end)
        recharge_rain = loads.storm_rainfall(index, rng, None, base_rate=0.006,
                                             wet_rate=0.015, wet_peak_doy=310,
                                             wet_width_days=80, mean_peak_mm_h=2.5)
        temp = loads.air_temperature(index, recharge_rain, rng, mean=11.0, amplitude=8.0,
                                     warmest_doy=200, diurnal=4.0, heat_wave_at=t["heat"])
        depth = loads.staged_excavation(index, rng, _stages(end))
        gw = loads.groundwater_level(index, recharge_rain, rng, mean_level=GW_REFERENCE,
                                     recharge_m_per_mm=0.004, recession_days=30,
                                     seasonal_amplitude=0.5, wettest_doy=40)
        trains = loads.traffic_load(index, rng, profile="metro", peak=24.0,
                                    holidays=loads.fixed_holidays(index))
        frame = pd.DataFrame({"water_level": gw, "temperature": temp, "excavation": depth,
                              "traffic": trains}, index=index)
        return frame, {}

    def build_events(self, end: pd.Timestamp) -> list[Incident]:
        t = _event_times(end)

        over_on = staggered(t["overdig"], OVERDIG_ONSETS)
        leak_on = staggered(t["leak"], LEAK_ONSETS)

        def overdig(ctx: EventContext) -> None:
            # the wall deflects first, the strut picks up load, then the ground behind settles
            ctx.series["IN-01"] += 12.0 * s_ramp(ctx.index, over_on["IN-01"], days=20)
            ctx.series["SG-01"] += 150.0 * s_ramp(ctx.index, over_on["SG-01"], days=18)
            ctx.series["ST-01"] -= 6.0 * s_ramp(ctx.index, over_on["ST-01"], days=20)

        def leak(ctx: EventContext) -> None:
            # drawdown outside the wall, then consolidation spreading away from the leak
            ctx.series["SP-01"] -= 3.0 * s_ramp(ctx.index, leak_on["SP-01"], days=30)
            ctx.series["ST-01"] -= 9.0 * s_ramp(ctx.index, leak_on["ST-01"], days=90)
            ctx.series["ST-02"] -= 6.0 * s_ramp(ctx.index, leak_on["ST-02"], days=85)
            ctx.series["TM-01"] += 0.25 * s_ramp(ctx.index, leak_on["TM-01"], days=80)

        return [
            Incident(E("EV-HEAT", "environmental", t["heat"],
                       "Six-day heat wave (+9 degC): strut strains rise with temperature and "
                       "fall back. An expected thermal response, not a defect.", {})),
            Incident(E("EV-OVERDIG", "structural", t["overdig"],
                       "Excavation taken 2.5 m below the level-2 struts before they were "
                       "installed: extra north wall deflection first (IN-01, day 0), then "
                       "level-1 strut load (SG-01, day 3) and settlement behind the wall "
                       "(ST-01, day 8).",
                       {"IN-01": "excavation_induced_movement",
                        "SG-01": "excavation_induced_movement",
                        "ST-01": "excavation_induced_movement"}, over_on), overdig),
            Incident(E("EV-LEAK", "structural", t["leak"],
                       "Leaking diaphragm wall joint on the north side: the standpipe outside "
                       "the wall drops 3 m (SP-01, day 0) while regional groundwater (WL-01) "
                       "does not, and the clay consolidates: settlement next to the building "
                       "(ST-01, day 5), north of the box (ST-02, day 12), then the building "
                       "tilts (TM-01, day 20).",
                       {"SP-01": "groundwater_drawdown_settlement",
                        "ST-01": "groundwater_drawdown_settlement",
                        "ST-02": "groundwater_drawdown_settlement",
                        "TM-01": "groundwater_drawdown_settlement"}, leak_on), leak),
            Incident(E("EV-OFFSET", "instrument", t["offset"],
                       "SG-02 logger replaced with a wrong zero: +40 microstrain step.",
                       {"SG-02": "calibration_offset"}),
                     lambda ctx: add_offset(ctx, "SG-02", t["offset"], 40.0)),
            Incident(E("EV-STUCK", "instrument", t["stuck"],
                       "PZ-01 vibrating-wire readout frozen: repeats its last value.",
                       {"PZ-01": "stuck_sensor"}),
                     lambda ctx: make_stuck(ctx, "PZ-01", t["stuck"])),
            Incident(E("EV-SPIKES", "telemetry", t["spikes"],
                       "Electrical interference from the traction supply on CV-01: three "
                       "isolated spikes.", {"CV-01": "telemetry_spikes"}),
                     lambda ctx: add_spikes(ctx, "CV-01", t["spikes"],
                                            ((5, 2.5), (31, -2.0), (54, 3.0)))),
            Incident(E("EV-GAP", "telemetry", t["gap"],
                       "ST-03 total station line of sight blocked for 2 days (missing data).",
                       {}),
                     lambda ctx: make_gap(ctx, "ST-03", t["gap"], 2)),
        ]

    def build_bim(self, name: str, origin: tuple[float, float, float]) -> dict:
        return geo.build(name, origin)
