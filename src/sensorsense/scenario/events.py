"""Injected incidents and instrument faults: the scenario's ground truth.

Each event modifies the clean simulated series in place and records which root cause the RCA
engine is expected to report for each affected instrument. Real dams show exactly this mix:
a genuine structural issue hidden among weather effects and ordinary instrument faults.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .drivers import Drivers
from .sensors import RESERVOIR_REFERENCE


@dataclass(frozen=True)
class Event:
    event_id: str
    category: str                     # structural | instrument | telemetry | environmental
    start: pd.Timestamp
    description: str
    expected_cause: dict[str, str]    # sensor_id -> RCA hypothesis id expected to rank first


def _ramp(index: pd.DatetimeIndex, start: pd.Timestamp, days: float) -> np.ndarray:
    """Smooth 0 -> 1 progression starting at ``start`` (S-curve over ``days``)."""
    t = (index - start) / pd.Timedelta(days=1)
    x = np.clip(np.asarray(t, dtype=float) / days, 0.0, 1.0)
    return x * x * (3 - 2 * x)


def build_events(end: pd.Timestamp) -> list[Event]:
    d = pd.Timedelta(days=1)
    return [
        Event("EV-STORM", "environmental", end - 73 * d,
              "Extreme ~180 mm / 24 h storm. Piezometers, soil moisture and seepage rise and "
              "then recover: an expected response, not a defect.",
              {}),
        Event("EV-DRAIN", "structural", end - 170 * d,
              "Progressive clogging of the downstream toe drain. Pore pressure builds up in the "
              "downstream shell (with a weak echo in the foundation) while measured seepage "
              "falls, and the downstream slope creeps faster.",
              {"PZ-03": "drain_blockage", "PZ-04": "drain_blockage",
               "SW-01": "drain_blockage", "IN-02": "pore_pressure_driven_movement"}),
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
    clog = _ramp(index, ev.start, days=150)
    head_factor = 1.0 + 0.04 * (drivers.reservoir - RESERVOIR_REFERENCE)
    excess = 22.0 * clog * head_factor                      # kPa
    out["PZ-03"] += excess
    out["PZ-04"] += 0.15 * excess                           # weak echo in the foundation
    seepage_driven = out["SW-01"] - 4.0                     # part above the base flow
    out["SW-01"] -= 0.45 * clog * np.clip(seepage_driven, 0, None) + 2.0 * clog
    extra_creep_mm_per_h = 0.0005 * excess / 24             # 0.0005 mm/day per kPa
    out["IN-02"] += np.cumsum(extra_creep_mm_per_h)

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
