"""Bridge between the stored raw data and ``sensorsense.reduction`` (ml-engineer; pure, no
I/O). This module only converts database rows to its inputs and its outputs to contract
shapes; all reduction math lives in the reduction package.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from ...analytics.accessor import SUMMED_KINDS, clean_frame
from ...reduction import REDUCTION_VERSION
from ...reduction import series as red_series
from ...reduction.provenance import make_provenance


@dataclass
class Reduced:
    """One instrument reduced: scalar frame, provenance, known changes, profile (if any)."""

    frame: pd.DataFrame                                   # timestamp, value (UTC-naive)
    provenance: dict
    known_changes: list[dict] = field(default_factory=list)
    gaps: list = field(default_factory=list)
    profile: dict | None = None
    metric: str = "value"
    flags: dict = field(default_factory=dict)
    raw_frame: pd.DataFrame | None = None      # stored frame where the analytics see another
    plain: bool = False                        # untouched logger instrument (no meta needed)

    def meta(self) -> dict:
        """``AssetData(reduction_meta=...)`` entry (same keys as ``reduce_generated``)."""
        return {"provenance": self.provenance, "metric": self.metric, "gaps": self.gaps,
                "raw_frame": self.raw_frame, "profile": self.profile, "flags": self.flags}


def _naive(t):
    if t is None:
        return None
    t = pd.Timestamp(t)
    return t.tz_convert("UTC").tz_localize(None) if t.tzinfo else t


def cert_dicts(rows) -> list[dict]:
    """Calibration rows -> CalibrationCreate-shaped dicts (+ id), UTC-naive bounds."""
    return [{"id": r.id, "serial": r.serial, "method": r.method,
             "coefficients": list(r.coefficients or []), "zero_reading": r.zero_reading,
             "thermal_factor": r.thermal_factor, "zero_temperature_c": r.zero_temperature_c,
             "zero_barometric_kpa": r.zero_barometric_kpa, "valid_from": _naive(r.valid_from),
             "valid_to": _naive(r.valid_to), "source": r.source} for r in rows]


def survey_dicts(rows) -> list[dict]:
    """Profile rows -> ProfileSurvey-shaped dicts."""
    return [{"timestamp": pd.Timestamp(int(r.ts), unit="s"), "probe_serial": r.probe_serial,
             "reader_id": r.reader_id, "notes": r.notes,
             "depths": [float(x) for x in r.depths], "a0": [float(x) for x in r.a0],
             "a180": [float(x) for x in r.a180], "b0": [float(x) for x in r.b0],
             "b180": [float(x) for x in r.b180]} for r in rows]


def reduce(code: str, data_type: str, *, readings: pd.DataFrame | None = None,
           surveys: list[dict] | None = None, raw_units: pd.DataFrame | None = None,
           calibrations: list[dict] | None = None, barometer: pd.DataFrame | None = None,
           barometer_code: str | None = None, manual: pd.DataFrame | None = None) -> Reduced:
    out = red_series.reduce_sensor(code, data_type, readings=readings, surveys=surveys,
                                   raw_units=raw_units, calibrations=calibrations,
                                   barometer=barometer, barometer_code=barometer_code,
                                   manual=manual)
    return Reduced(clean_frame(out["frame"]), dict(out["provenance"]),
                   list(out["known_changes"]), list(out.get("gaps") or []), out.get("profile"),
                   out.get("metric", "value"), dict(out.get("flags") or {}), readings)


def identity(code: str) -> dict:
    from ...reduction.provenance import identity_provenance

    return dict(identity_provenance(code))


def raw_provenance(code: str, parameters: dict, notes: list[str]) -> dict:
    return make_provenance("raw", "stored", parameters, [code],
                           ["raw readings as stored (never modified)", *notes])


def to_series(code: str, unit: str, kind: str, frame: pd.DataFrame, freq: str, layer: str,
              provenance: dict, gaps: list | None, start, end) -> dict:
    """``schemas.Series`` dict through the reduction package (bin means, no interpolation,
    gap mask); rainfall-like drivers keep daily *sums* as before."""
    out = red_series.to_series(code, unit, frame, freq, layer, provenance, gaps,
                               start=start, end=end)
    if kind in SUMMED_KINDS and out["timestamps"] and frame is not None and len(frame):
        f = frame[["timestamp", "value"]].dropna()
        ser = f.set_index("timestamp")["value"].astype(float)
        sums = ser.resample(freq).sum().where(ser.resample(freq).count() > 0)
        sums = sums.reindex(pd.DatetimeIndex([_naive(t) for t in out["timestamps"]]))
        out["values"] = [None if np.isnan(v) else round(float(v), 6) for v in sums.to_numpy()]
        out["provenance"] = {**out["provenance"], "parameters": {
            **out["provenance"].get("parameters", {}), "aggregation": "sum"}}
    return out


__all__ = ["REDUCTION_VERSION", "Reduced", "cert_dicts", "raw_provenance", "reduce",
           "survey_dicts", "to_series"]
