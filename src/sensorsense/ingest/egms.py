"""Copernicus European Ground Motion Service (EGMS) InSAR point time series -> an asset layer.

EGMS products (Sentinel-1 PSI; levels BASIC 2a, CALIBRATED 2b, ORTHO 3) are downloaded as CSV
from the EGMS Explorer (free, login required; the service "contains modified Copernicus
Sentinel data"). The column layout is detected, not hard-coded, because it was not verified
against the official product manual here:

- point id: ``pid`` (else ``id``);
- position: ``latitude`` / ``longitude`` (WGS84 degrees), else ``easting`` / ``northing`` in
  ETRS89-LAEA (EPSG:3035, the ORTHO grid), converted to latitude / longitude below;
- optional ``mean_velocity`` (mm/year; otherwise the least-squares slope of the series),
  ``mean_velocity_std``, ``temporal_coherence``, ``height``;
- displacement time series: one column per acquisition named ``YYYYMMDD`` (mm).

Check the first rows of your file (``--dry-run``) before importing. Only points within
``radius_m`` of the asset origin are kept (largest coherence first, at most ``max_points``),
and the file is read in chunks, so national-scale tiles do not need to fit in memory.
Displacement is line-of-sight for BASIC / CALIBRATED and vertical or east-west for ORTHO: the
``product`` label given at import says which.
"""

from __future__ import annotations

import csv
import math
import re
from pathlib import Path

import numpy as np
import pandas as pd

DATE = re.compile(r"^\d{8}$")
CHUNK_ROWS = 100_000

# GRS80 / ETRS89-LAEA (EPSG:3035): lat0 52 N, lon0 10 E, false easting / northing
_A, _F = 6378137.0, 1 / 298.257222101
_E2 = _F * (2 - _F)
_E = math.sqrt(_E2)
_LAT0, _LON0, _FE, _FN = math.radians(52.0), math.radians(10.0), 4321000.0, 3210000.0


def _q(phi: np.ndarray | float) -> np.ndarray | float:
    s = np.sin(phi)
    return (1 - _E2) * (s / (1 - _E2 * s * s)
                        - np.log((1 - _E * s) / (1 + _E * s)) / (2 * _E))


_QP = _q(math.pi / 2)
_B1 = math.asin(_q(_LAT0) / _QP)
_RQ = _A * math.sqrt(_QP / 2)
_D = _A * math.cos(_LAT0) / (math.sqrt(1 - _E2 * math.sin(_LAT0) ** 2) * _RQ * math.cos(_B1))


def laea_forward(lat_deg, lon_deg):
    """WGS84/ETRS89 degrees -> EPSG:3035 easting, northing (m). Snyder (1987), eq. 24-*."""
    phi, lam = np.radians(lat_deg), np.radians(lon_deg) - _LON0
    beta = np.arcsin(_q(phi) / _QP)
    b = _RQ * np.sqrt(2 / (1 + math.sin(_B1) * np.sin(beta)
                           + math.cos(_B1) * np.cos(beta) * np.cos(lam)))
    x = b * _D * np.cos(beta) * np.sin(lam)
    y = (b / _D) * (math.cos(_B1) * np.sin(beta) - math.sin(_B1) * np.cos(beta) * np.cos(lam))
    return _FE + x, _FN + y


def laea_inverse(easting, northing):
    """EPSG:3035 easting, northing (m) -> latitude, longitude (degrees)."""
    x, y = np.asarray(easting, float) - _FE, np.asarray(northing, float) - _FN
    rho = np.hypot(x / _D, _D * y)
    c = 2 * np.arcsin(np.clip(rho / (2 * _RQ), -1, 1))
    with np.errstate(invalid="ignore", divide="ignore"):
        q = _QP * (np.cos(c) * math.sin(_B1)
                   + np.where(rho > 0, _D * y * np.sin(c) * math.cos(_B1) / rho, 0.0))
    lam = _LON0 + np.arctan2(x * np.sin(c), _D * rho * math.cos(_B1) * np.cos(c)
                             - _D * _D * y * math.sin(_B1) * np.sin(c))
    beta = np.arcsin(np.clip(q / _QP, -1, 1))
    e4, e6 = _E2 ** 2, _E2 ** 3
    phi = (beta + (_E2 / 3 + 31 * e4 / 180 + 517 * e6 / 5040) * np.sin(2 * beta)
           + (23 * e4 / 360 + 251 * e6 / 3780) * np.sin(4 * beta)
           + (761 * e6 / 45360) * np.sin(6 * beta))
    return np.degrees(phi), np.degrees(lam)


def local_enu(lat, lon, lat0: float, lon0: float):
    """Degrees -> east, north (m) from (lat0, lon0) with the WGS84 local radii (accurate to
    centimetres over a few kilometres)."""
    p0 = math.radians(lat0)
    w = 1 - _E2 * math.sin(p0) ** 2
    m_rad = _A * (1 - _E2) / w ** 1.5
    n_rad = _A / math.sqrt(w)
    east = np.radians(np.asarray(lon, float) - lon0) * n_rad * math.cos(p0)
    north = np.radians(np.asarray(lat, float) - lat0) * m_rad
    return east, north


def _columns(header: list[str]) -> dict:
    low = {h.strip().lower(): h for h in header}
    pid = low.get("pid") or low.get("id")
    if pid is None:
        raise ValueError("EGMS file has no 'pid' (or 'id') column")
    dates = [h for h in header if DATE.match(h.strip())]
    if len(dates) < 3:
        raise ValueError("EGMS file has fewer than three YYYYMMDD displacement columns")
    if "latitude" in low and "longitude" in low:
        pos = ("latlon", low["latitude"], low["longitude"])
    elif "easting" in low and "northing" in low:
        pos = ("laea", low["easting"], low["northing"])
    else:
        raise ValueError("EGMS file has neither latitude/longitude nor easting/northing")
    return {"pid": pid, "dates": dates, "pos": pos,
            "velocity": low.get("mean_velocity"), "velocity_std": low.get("mean_velocity_std"),
            "coherence": low.get("temporal_coherence"), "height": low.get("height")}


def _delimiter(path: Path) -> str:
    with open(path, encoding="utf-8-sig", newline="") as f:
        head = f.readline()
    return csv.Sniffer().sniff(head, delimiters=",;\t").delimiter


def read_points(path: Path, lat0: float, lon0: float, radius_m: float = 1000.0,
                max_points: int = 2000) -> tuple[list[dict], dict]:
    """Points within ``radius_m`` of (lat0, lon0) with their series; and a report."""
    if radius_m <= 0 or max_points <= 0:
        raise ValueError("radius_m and max_points must be positive")
    sep = _delimiter(path)
    header = list(pd.read_csv(path, sep=sep, nrows=0, encoding="utf-8-sig").columns)
    cols = _columns(header)
    dates = pd.to_datetime([d.strip() for d in cols["dates"]], format="%Y%m%d")
    years = ((dates - dates[0]).days / 365.25).to_numpy()
    kept, total = [], 0
    for chunk in pd.read_csv(path, sep=sep, chunksize=CHUNK_ROWS, encoding="utf-8-sig"):
        total += len(chunk)
        a, b = chunk[cols["pos"][1]].to_numpy(float), chunk[cols["pos"][2]].to_numpy(float)
        lat, lon = (a, b) if cols["pos"][0] == "latlon" else laea_inverse(a, b)
        east, north = local_enu(lat, lon, lat0, lon0)
        near = np.hypot(east, north) <= radius_m
        if not near.any():
            continue
        sub = chunk[near]
        series = sub[cols["dates"]].apply(pd.to_numeric, errors="coerce").to_numpy(float)
        latn, lonn, en, nn = lat[near], lon[near], east[near], north[near]
        for i, (_, row) in enumerate(sub.iterrows()):
            y = series[i]
            ok = np.isfinite(y)
            if ok.sum() < 3:
                continue
            vel = _num(row, cols["velocity"])
            if vel is None or not np.isfinite(vel):
                vel = float(np.polyfit(years[ok], y[ok], 1)[0])
            kept.append({
                "pid": str(row[cols["pid"]]).strip()[:64],
                "latitude": float(latn[i]), "longitude": float(lonn[i]),
                "east": float(en[i]), "north": float(nn[i]),
                "height": _num(row, cols["height"]),
                "mean_velocity": float(vel),
                "velocity_std": _num(row, cols["velocity_std"]),
                "coherence": _num(row, cols["coherence"]),
                "dates": [d.strftime("%Y-%m-%d") for d, k in zip(dates, ok, strict=True) if k],
                "values": [round(float(v), 3) for v in y[ok]]})
    if not kept:
        raise ValueError(f"no EGMS point within {radius_m:.0f} m of the asset "
                         f"({total} points in the file)")
    kept.sort(key=lambda p: (-(p["coherence"] if p["coherence"] is not None else 0.0),
                             math.hypot(p["east"], p["north"])))
    ids = [p["pid"] for p in kept]
    if len(set(ids)) != len(ids):
        raise ValueError("EGMS point ids are not unique within the selection")
    report = {"points_in_file": total, "within_radius": len(kept),
              "kept": min(len(kept), max_points), "epochs": len(dates),
              "first": str(dates[0].date()), "last": str(dates[-1].date()),
              "position_columns": cols["pos"][0],
              "velocity": "file column" if cols["velocity"] else "least-squares slope"}
    return kept[:max_points], report


def _num(row, col) -> float | None:
    if not col:
        return None
    v = pd.to_numeric(row[col], errors="coerce")
    return None if pd.isna(v) else float(v)
