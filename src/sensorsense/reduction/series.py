"""One entry point per instrument: raw inputs -> reduced scalar frame (+ provenance, known
changes, gaps), and the contract ``Series`` for either layer.

``reduce_sensor`` dispatches on the catalogue ``data_type``:
    profile          surveys -> shear-zone displacement (or top-of-casing resultant) per survey
    vibrating_wire   digits/frequency + temperature + barometer -> pressure (kPa)
    scalar           the stored frame as is (identity); with no stored frame but manual readings,
                     the manual readings resampled with a gap mask
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import inclinometer, irregular, vibrating_wire
from .calibration import to_index
from .provenance import identity_provenance, make_provenance, raw_provenance

FREQ_MAX_GAP = {"h": pd.Timedelta(hours=6), "6h": pd.Timedelta(hours=24),
                "D": pd.Timedelta(days=3)}


def _empty() -> pd.DataFrame:
    return pd.DataFrame({"timestamp": pd.to_datetime([]).astype("datetime64[ns]"),
                         "value": np.zeros(0)})


def _clean(frame: pd.DataFrame) -> pd.DataFrame:
    """[timestamp, value] float frame without NaN, sorted, new object."""
    if frame is None or len(frame) == 0:
        return _empty()
    out = pd.DataFrame({"timestamp": to_index(frame["timestamp"]),
                        "value": pd.to_numeric(frame["value"], errors="coerce").astype(float)})
    return out.dropna().sort_values("timestamp").drop_duplicates("timestamp", keep="last") \
        .reset_index(drop=True)


def reduce_sensor(sensor_code: str, data_type: str = "scalar", *,
                  readings: pd.DataFrame | None = None, surveys: list[dict] | None = None,
                  raw_units=None, calibrations: list[dict] | None = None,
                  barometer: pd.DataFrame | None = None, barometer_code: str | None = None,
                  manual=None, options: dict | None = None) -> dict:
    """Reduce one instrument. Returns ``{"frame": DataFrame[timestamp, value] (reduced, NaN
    dropped), "provenance": Provenance dict, "known_changes": [...], "gaps": [(after, before)],
    "metric": str, "profile": InclinometerProfile dict or None, "flags": {...}}``.

    ``options``: ``profile`` -> kwargs of ``inclinometer.reduce_profile_full``;
    ``vw`` -> ``{"thermal": bool, "barometric": bool}``; ``manual_max_gap`` (Timedelta).
    Inputs are not modified."""
    opts = dict(options or {})
    if data_type == "profile" and surveys:
        full = inclinometer.reduce_profile_full(sensor_code, surveys, **opts.get("profile", {}))
        return {"frame": _clean(full["series"]), "provenance": full["profile"]["provenance"],
                "known_changes": full["known_changes"], "gaps": [], "metric": full["metric"],
                "profile": full["profile"], "flags": {}}
    if data_type == "vibrating_wire" and raw_units is not None and len(raw_units):
        out = vibrating_wire.reduce_vw(sensor_code, raw_units, calibrations or [], barometer,
                                       barometer_code=barometer_code, **opts.get("vw", {}))
        return {"frame": _clean(out["frame"]), "provenance": out["provenance"],
                "known_changes": out["known_changes"], "gaps": [], "metric": "pressure",
                "profile": None, "flags": out["flags"]}
    frame = _clean(readings) if readings is not None else _empty()
    if frame.empty and manual is not None and len(manual):
        out = irregular.reduce_manual(sensor_code, manual,
                                      max_gap=opts.get("manual_max_gap",
                                                       irregular.DEFAULT_MAX_GAP))
        return {"frame": _clean(out["frame"]), "provenance": out["provenance"],
                "known_changes": out["known_changes"], "gaps": out["gaps"],
                "metric": "manual", "profile": None, "flags": {}}
    # an instrument with a logger *and* manual check readings: the logger series is analysed;
    # a change of the manual dip meter is not a change of the logger, so no marker here
    return {"frame": frame, "provenance": identity_provenance(sensor_code),
            "known_changes": [], "gaps": [], "metric": "value", "profile": None,
            "flags": {}}


def to_series(sensor_code: str, unit: str, frame: pd.DataFrame, freq: str = "D",
              layer: str = "reduced", provenance: dict | None = None,
              gaps: list | None = None, max_gap: pd.Timedelta | None = None,
              start=None, end=None) -> dict:
    """A ``schemas.Series`` dict: bin means at ``freq`` (no interpolation at all), None for
    empty bins, ``gap_mask`` True for bins inside a long gap (consecutive readings more than
    ``max_gap`` apart, default by freq, plus the given ``gaps``)."""
    f = _clean(frame)
    if start is not None:
        f = f[f["timestamp"] >= pd.Timestamp(start)]
    if end is not None:
        f = f[f["timestamp"] <= pd.Timestamp(end)]
    prov = provenance or (raw_provenance(sensor_code) if layer == "raw"
                          else identity_provenance(sensor_code))
    if f.empty:
        return {"sensor_code": sensor_code, "unit": unit, "freq": freq, "timestamps": [],
                "values": [], "layer": layer, "provenance": prov, "gap_mask": []}
    s = f.set_index("timestamp")["value"]
    binned = s.resample(freq).mean()
    gap_list = list(gaps or []) + irregular.gap_intervals(
        f["timestamp"], max_gap or FREQ_MAX_GAP.get(freq, pd.Timedelta(days=3)))
    mask = np.zeros(len(binned), dtype=bool)
    idx = binned.index
    for a, b in gap_list:
        mask |= np.asarray((idx > pd.Timestamp(a).floor(freq)) & (idx < pd.Timestamp(b)))
    mask &= binned.isna().to_numpy()
    return {"sensor_code": sensor_code, "unit": unit, "freq": freq,
            "timestamps": [t.to_pydatetime() for t in idx],
            "values": [None if np.isnan(v) else round(float(v), 6) for v in binned.to_numpy()],
            "layer": layer, "provenance": prov, "gap_mask": mask.tolist()}


__all__ = ["reduce_sensor", "to_series", "make_provenance"]
