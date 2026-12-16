"""Automated total station (ATS) prism exports -> displacement ``Channel``s.

Monitoring software exports prism coordinates as a long table, one row per prism per
measurement cycle. The JSON map names the columns and the prisms to import:

    {
      "point_column": "Point", "timestamp_column": "Time",
      "easting_column": "E", "northing_column": "N", "height_column": "H",
      "coordinate_unit": "m",                # m or mm
      "timezone": "UTC",
      "component": "3d",                     # default for every point: e, n, h or 3d
      "points": {
        "P101": {"code": "PR-01", "zone": "crest"},
        "P102": {"component": "h", "kind": "settlement_point", "zone": "toe"}
      }
    }

Each prism becomes one instrument whose value is its displacement in mm from its first
(reference) reading: along easting (``e``), northing (``n``), height (``h``) or the 3D vector
length (``3d``, always >= 0). The reference reading and the coordinates are kept in the notes.
Positions are the prisms' reference coordinates relative to their centroid (site grid metres),
so the instruments keep their true layout around the asset origin.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from .channels import Channel, to_hourly

COMPONENTS = ("e", "n", "h", "3d")
POINT_KEYS = {"code", "zone", "component", "kind", "description"}
KINDS = ("prism", "settlement_point", "gnss")


def parse(path: Path, cfg: dict) -> tuple[list[Channel], dict]:
    if not isinstance(cfg, dict) or not isinstance(cfg.get("points"), dict) or not cfg["points"]:
        raise ValueError("prism map needs a non-empty 'points' object")
    cols = {k: cfg.get(f"{k}_column", d) for k, d in
            (("point", "point"), ("timestamp", "timestamp"), ("easting", "easting"),
             ("northing", "northing"), ("height", "height"))}
    frame = pd.read_csv(path)
    missing = [c for c in cols.values() if c not in frame]
    if missing:
        raise ValueError(f"export has no column(s) {missing}")
    factor = {"m": 1000.0, "mm": 1.0}.get(cfg.get("coordinate_unit", "m"))
    if factor is None:
        raise ValueError("coordinate_unit must be 'm' or 'mm'")
    t = pd.DatetimeIndex(pd.to_datetime(frame[cols["timestamp"]], errors="raise"))
    if t.tz is None:
        t = t.tz_localize(cfg.get("timezone", "UTC"))
    frame = frame.assign(_t=t.tz_convert("UTC").tz_localize(None))
    frame["_p"] = frame[cols["point"]].astype(str).str.strip()
    xyz = [cols["easting"], cols["northing"], cols["height"]]
    for c in xyz:
        frame[c] = pd.to_numeric(frame[c], errors="coerce")
    unknown = sorted(set(cfg["points"]) - set(frame["_p"]))
    if unknown:
        raise ValueError(f"point(s) not in the export: {', '.join(unknown)}")

    refs, per_point = {}, {}
    for pid in cfg["points"]:
        g = frame[frame["_p"] == pid].dropna(subset=xyz).sort_values("_t")
        g = g[~g["_t"].duplicated(keep="last")]
        if len(g) < 2:
            raise ValueError(f"point {pid}: fewer than two valid readings")
        refs[pid] = g[xyz].iloc[0].to_numpy(dtype=float)
        per_point[pid] = g
    centroid = np.mean(list(refs.values()), axis=0)

    channels = []
    for pid, spec in cfg["points"].items():
        extra = set(spec) - POINT_KEYS
        if extra:
            raise ValueError(f"{pid}: unknown key(s) {sorted(extra)}")
        comp = spec.get("component", cfg.get("component", "3d"))
        if comp not in COMPONENTS:
            raise ValueError(f"{pid}: component must be one of {COMPONENTS}")
        kind = spec.get("kind", "prism")
        if kind not in KINDS:
            raise ValueError(f"{pid}: kind must be one of {KINDS}")
        g = per_point[pid]
        d = (g[xyz].to_numpy(dtype=float) - refs[pid]) * factor
        v = np.linalg.norm(d, axis=1) if comp == "3d" else d[:, "enh".index(comp)]
        series = pd.Series(v, index=pd.DatetimeIndex(g["_t"]))
        e, n, h = (refs[pid] - centroid) * factor / 1000.0
        ref_txt = ", ".join(f"{x:.4f}" for x in refs[pid])
        channels.append(Channel(
            kind=kind, series=to_hourly(series, kind), code=spec.get("code"),
            zone=spec.get("zone", ""), position=(float(e), float(n), float(h)),
            description=spec.get("description", f"prism {pid} ({comp} displacement)")[:200],
            notes=[f"prism '{pid}' of {Path(path).name}", f"{comp} displacement from the first "
                   f"reading {g['_t'].iloc[0]} at ({ref_txt}) {cfg.get('coordinate_unit', 'm')}"]))
    ignored = sorted(set(frame["_p"]) - set(cfg["points"]))
    return channels, {"ignored_columns": [f"point {p}" for p in ignored],
                      "source": cfg.get("source", "")}
