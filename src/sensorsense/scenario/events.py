"""Injected incidents and instrument faults: the scenario's ground truth.

Each event modifies the clean simulated series in place and records which root cause the RCA
engine is expected to report for each affected instrument. Real dams show exactly this mix:
a genuine structural issue hidden among weather effects and ordinary instrument faults.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .drivers import Drivers
from .physics import s_ramp
from .sensors import RESERVOIR_REFERENCE


@dataclass(frozen=True)
class Event:
    event_id: str
    category: str                     # structural | instrument | telemetry | environmental
    start: pd.Timestamp
    description: str
    expected_cause: dict[str, str]    # sensor_id -> RCA hypothesis id expected to rank first
    # when each affected instrument starts to deviate (precursor ordering, lead-time scoring)
    sensor_onsets: dict[str, pd.Timestamp] = field(default_factory=dict)


_ramp = s_ramp

D = pd.Timedelta(days=1)
DRAIN_START_DAYS = 170          # before the end of the record
DRAIN_RAMP_DAYS = 150
# Drain clogging: the weir flow falls first, then the shell head builds, the foundation
# echoes and finally the downstream slope creeps faster (days after the event start).
DRAIN_ONSETS = {"SW-01": 0, "PZ-03": 7, "PZ-04": 21, "IN-02": 30}
EROSION_START_DAYS = 56
# Internal erosion at the right-abutment contact: the downstream face gets wet first, then
# the contact drain flow (turbid) grows, then the shell piezometer, then the crest moves.
EROSION_ONSETS = {"SM-03": 0, "SW-02": 12, "PZ-06": 24, "GN-01": 35}


def build_events(end: pd.Timestamp) -> list[Event]:
    d = D
    drain = end - DRAIN_START_DAYS * d
    erosion = end - EROSION_START_DAYS * d
    return [
        Event("EV-STORM", "environmental", end - 73 * d,
              "Extreme ~180 mm / 24 h storm. Piezometers, soil moisture and seepage rise and "
              "then recover: an expected response, not a defect.",
              {}),
        Event("EV-DRAIN", "structural", drain,
              "Progressive clogging of the downstream toe drain. Measured seepage falls first "
              "(day 0), pore pressure then builds up in the downstream shell (day 7) with a weak "
              "echo in the foundation (day 21), and the downstream slope creeps faster "
              "(day 30).",
              {"PZ-03": "drain_blockage", "PZ-04": "drain_blockage",
               "SW-01": "drain_blockage", "IN-02": "pore_pressure_driven_movement"},
              {c: drain + k * d for c, k in DRAIN_ONSETS.items()}),
        Event("EV-EROSION", "structural", erosion,
              "Internal erosion (piping) along the right-abutment contact. A wet patch appears on "
              "the downstream face first (SM-03, day 0), the contact drain flow grows and turns "
              "turbid (SW-02, day 12), the nearby shell piezometer rises (PZ-06, day 24) and "
              "finally the crest starts to move downstream (GN-01, day 35). The reservoir level "
              "does not explain any of it.",
              {"SM-03": "internal_erosion", "SW-02": "internal_erosion",
               "PZ-06": "internal_erosion", "GN-01": "pore_pressure_driven_movement"},
              {c: erosion + k * d for c, k in EROSION_ONSETS.items()}),
        Event("EV-OFFSET", "instrument", end - 37 * d + pd.Timedelta(hours=10),
              "PZ-05 logger replaced with a wrong zero reading: a +6 kPa step on one "
              "instrument only.",
              {"PZ-05": "calibration_offset"}),
        Event("EV-STUCK", "instrument", end - 10 * d,
              "SM-02 probe stuck: it repeats its last value.",
              {"SM-02": "stuck_sensor"}),
        Event("EV-SPIKES", "telemetry", end - 7 * d,
              "Radio interference on IN-01: three isolated corrupt readings.",
              {"IN-01": "telemetry_spikes"}),
        Event("EV-GAP", "telemetry", end - 205 * d,
              "GN-01 receiver offline for 2 days (missing data).",
              {}),
    ]


def apply_events(series: dict[str, np.ndarray], drivers: Drivers,
                 events: list[Event]) -> dict[str, np.ndarray]:
    """Return a copy of ``series`` with every event applied. NaN marks missing data."""
    out = {k: v.astype(float).copy() for k, v in series.items()}
    index = drivers.index
    by_id = {e.event_id: e for e in events}

    # Drain clogging: excess head in the downstream shell grows over ~5 months and scales
    # with reservoir head (a blocked drain stops relieving the head that seeps through).
    ev = by_id["EV-DRAIN"]
    full = ev.start + DRAIN_RAMP_DAYS * D                   # clogging complete

    def clog(code: str) -> np.ndarray:
        onset = ev.sensor_onsets.get(code, ev.start)
        return _ramp(index, onset, days=(full - onset) / D)

    head_factor = 1.0 + 0.04 * (drivers.reservoir - RESERVOIR_REFERENCE)
    out["PZ-03"] += 22.0 * clog("PZ-03") * head_factor     # kPa
    out["PZ-04"] += 0.15 * 22.0 * clog("PZ-04") * head_factor   # weak echo in the foundation
    seepage_driven = out["SW-01"] - 4.0                     # part above the base flow
    c = clog("SW-01")
    out["SW-01"] -= 0.45 * c * np.clip(seepage_driven, 0, None) + 2.0 * c
    excess_in = 22.0 * clog("IN-02") * head_factor
    extra_creep_mm_per_h = 0.0006 * excess_in / 24          # mm/day per kPa
    out["IN-02"] += np.cumsum(extra_creep_mm_per_h)

    # Internal erosion: each instrument follows its own growth curve from its onset.
    ev = by_id.get("EV-EROSION")
    if ev is not None and "SM-03" in out:
        def since(code: str) -> np.ndarray:
            t = (index - ev.sensor_onsets[code]) / D
            return np.clip(np.asarray(t, dtype=float), 0.0, None)

        out["SM-03"] += 14.0 * (1.0 - np.exp(-since("SM-03") / 12.0))    # %VWC, saturating
        out["SW-02"] += 0.3 * np.expm1(since("SW-02") / 14.0)            # L/s, pipe widening
        out["PZ-06"] += 0.8 * np.expm1(since("PZ-06") / 10.0)            # kPa
        out["GN-01"] += 0.5 * np.expm1(since("GN-01") / 6.0)             # mm downstream

    # Instrument and telemetry faults.
    ev = by_id["EV-OFFSET"]
    out["PZ-05"][index >= ev.start] += 6.0

    ev = by_id["EV-STUCK"]
    stuck = np.flatnonzero(index >= ev.start)
    out["SM-02"][stuck] = out["SM-02"][stuck[0] - 1]

    ev = by_id["EV-SPIKES"]
    for hours, jump in ((3, 1.8), (29, -1.5), (52, 2.2)):
        out["IN-01"][index.get_loc(ev.start + pd.Timedelta(hours=hours))] += jump

    ev = by_id["EV-GAP"]
    out["GN-01"][(index >= ev.start) & (index < ev.start + pd.Timedelta(days=2))] = np.nan
    return out
