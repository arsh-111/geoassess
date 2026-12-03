"""Vibrating-wire piezometer reduction: frequency or digits (+ temperature, + barometer) to
pressure (kPa), with the calibration certificate valid at each reading.

    digits        R = f^2 / 1000                      (f in Hz)
    linear        P = G * (R - R0)                    coefficients [G], zero_reading R0
    polynomial    P = A*R^2 + B*R + C                 coefficients [A, B, C]
    thermal       P += K * (T - T0)                   thermal_factor K, zero_temperature_c T0
    barometric    P -= (B - B0)                       unvented gauge, barometer B (kPa) at the
                                                      reading time, zero_barometric_kpa B0

Certificate signs are used as given (many linear certificates have a negative G because the
frequency falls as pressure rises). A reading with no valid certificate is None and flagged.
Barometer values are linearly interpolated to the reading time when the nearest barometer
readings on both sides lie within ``BARO_MAX_GAP``; otherwise the reading cannot be compensated
and is None (an unvented gauge is wrong by the barometric swing without it).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .calibration import certificate_index, known_changes, sort_certificates, to_index, to_ts
from .provenance import make_provenance

BARO_MAX_GAP = pd.Timedelta(hours=6)


def digits_from_frequency(frequency_hz):
    """R = f^2 / 1000. Works on scalars and arrays."""
    f = np.asarray(frequency_hz, dtype=float)
    out = f * f / 1000.0
    return float(out) if out.ndim == 0 else out


def pressure_linear(digits, gauge_factor: float, zero_reading: float):
    r = np.asarray(digits, dtype=float)
    out = gauge_factor * (r - zero_reading)
    return float(out) if out.ndim == 0 else out


def pressure_polynomial(digits, a: float, b: float, c: float):
    r = np.asarray(digits, dtype=float)
    out = a * r * r + b * r + c
    return float(out) if out.ndim == 0 else out


def thermal_correction(temperature_c, thermal_factor: float, zero_temperature_c: float):
    """K * (T - T0), added to the pressure."""
    t = np.asarray(temperature_c, dtype=float)
    out = thermal_factor * (t - zero_temperature_c)
    return float(out) if out.ndim == 0 else out


def barometric_correction(barometer_kpa, zero_barometric_kpa: float):
    """B - B0, subtracted from the pressure."""
    b = np.asarray(barometer_kpa, dtype=float)
    out = b - zero_barometric_kpa
    return float(out) if out.ndim == 0 else out


def interpolate_barometer(barometer: pd.DataFrame | None, timestamps,
                          max_gap: pd.Timedelta = BARO_MAX_GAP) -> np.ndarray:
    """Barometer (kPa, frame [timestamp, value]) linearly interpolated to ``timestamps``; NaN
    where no barometer reading lies within ``max_gap`` on both sides (exact hits always count).
    """
    idx = to_index(timestamps)
    out = np.full(len(idx), np.nan)
    if barometer is None or len(barometer) == 0:
        return out
    b = barometer[["timestamp", "value"]].dropna().sort_values("timestamp")
    bt = to_index(b["timestamp"]).asi8.astype(float)
    bv = b["value"].to_numpy(dtype=float)
    t = idx.asi8.astype(float)
    pos = np.searchsorted(bt, t, side="left")
    gap = max_gap.value
    for i, (ti, p) in enumerate(zip(t, pos, strict=False)):
        if p < len(bt) and bt[p] == ti:
            out[i] = bv[p]
            continue
        if p == 0 or p >= len(bt):
            continue
        t0, t1 = bt[p - 1], bt[p]
        if ti - t0 > gap or t1 - ti > gap:
            continue
        w = (ti - t0) / (t1 - t0)
        out[i] = bv[p - 1] + w * (bv[p] - bv[p - 1])
    return out


def _raw_frame(raw) -> pd.DataFrame:
    """Raw readings (frame or list of RawUnitReading-shaped dicts) as a *new* frame with
    timestamp, digits, temperature_c, probe_serial; digits from frequency where missing."""
    df = pd.DataFrame(raw).copy() if not isinstance(raw, pd.DataFrame) else raw.copy()
    if df.empty:
        return pd.DataFrame({"timestamp": pd.to_datetime([]), "digits": [],
                             "temperature_c": [], "probe_serial": []})
    ts = to_index(df["timestamp"])
    digits = (pd.to_numeric(df["digits"], errors="coerce").to_numpy(dtype=float)
              if "digits" in df else np.full(len(df), np.nan))
    if "frequency_hz" in df:
        f = pd.to_numeric(df["frequency_hz"], errors="coerce").to_numpy(dtype=float)
        digits = np.where(np.isnan(digits), f * f / 1000.0, digits)
    temp = (pd.to_numeric(df["temperature_c"], errors="coerce").to_numpy(dtype=float)
            if "temperature_c" in df else np.full(len(df), np.nan))
    serial = df["probe_serial"].to_numpy(dtype=object) if "probe_serial" in df \
        else np.full(len(df), None, dtype=object)
    out = pd.DataFrame({"timestamp": ts, "digits": digits, "temperature_c": temp,
                        "probe_serial": serial})
    return out.sort_values("timestamp", kind="stable").reset_index(drop=True)


def reduce_vw(sensor_code: str, raw, certificates, barometer: pd.DataFrame | None = None, *,
              barometer_code: str | None = None, thermal: bool = True,
              barometric: bool = True, baro_max_gap: pd.Timedelta = BARO_MAX_GAP) -> dict:
    """Reduce vibrating-wire readings to pressure (kPa).

    Returns ``{"frame": DataFrame[timestamp, value] (value NaN where not reducible),
    "provenance": Provenance dict, "flags": {flag: count}, "known_changes": [...],
    "certificate": array of certificate positions per reading (-1 = none)}``.
    Inputs are not modified."""
    df = _raw_frame(raw)
    certs = sort_certificates(certificates or [])
    n = len(df)
    ci = certificate_index(certs, df["timestamp"]) if n else np.zeros(0, dtype=int)
    r = df["digits"].to_numpy(dtype=float)
    temp = df["temperature_c"].to_numpy(dtype=float)
    baro = interpolate_barometer(barometer, df["timestamp"], baro_max_gap) if n else np.zeros(0)
    p = np.full(n, np.nan)
    flags = {"no_calibration": int((ci < 0).sum()), "no_digits": int(np.isnan(r).sum()),
             "no_temperature": 0, "no_barometer": 0}
    notes: list[str] = []
    used_methods: set[str] = set()
    for k, c in enumerate(certs):
        sel = ci == k
        if not sel.any():
            continue
        coef = list(c["coefficients"])
        if c["method"] == "linear":
            p[sel] = pressure_linear(r[sel], coef[0], c.get("zero_reading") or 0.0)
            used_methods.add("linear")
        else:
            a, b, cc = ([0.0] * (3 - len(coef)) + coef)[-3:]
            p[sel] = pressure_polynomial(r[sel], a, b, cc)
            used_methods.add("polynomial")
        if thermal and c.get("thermal_factor"):
            t0 = c.get("zero_temperature_c")
            if t0 is None:
                notes.append(f"certificate {c.get('serial')}: no zero temperature, thermal "
                             "correction skipped")
            else:
                corr = thermal_correction(temp[sel], c["thermal_factor"], t0)
                missing = np.isnan(corr)
                flags["no_temperature"] += int(missing.sum())
                p[sel] = p[sel] + np.where(missing, 0.0, corr)
                used_methods.add("thermal")
        if barometric:
            # B0 is only given for unvented (sealed) gauges; a vented gauge needs no compensation
            b0 = c.get("zero_barometric_kpa")
            if b0 is None:
                notes.append(f"certificate {c.get('serial')}: no zero barometric pressure "
                             "(vented gauge): no barometric compensation")
            else:
                corr = barometric_correction(baro[sel], b0)
                flags["no_barometer"] += int(np.isnan(corr).sum())
                p[sel] = p[sel] - corr            # NaN where the barometer is missing
                used_methods.add("barometric")
    method = "vw_" + "+".join(m for m in ("linear", "polynomial", "thermal", "barometric")
                              if m in used_methods) if used_methods else "vw_none"
    changes = known_changes(certs, zip(df["timestamp"], df["probe_serial"], strict=False))
    if not barometric:
        notes.append("barometric compensation OFF")
    if flags["no_calibration"]:
        notes.append(f"{flags['no_calibration']} reading(s) outside every certificate: None")
    prov = make_provenance(
        "reduced", method,
        {"digits": "f^2/1000", "thermal": thermal, "barometric": barometric,
         "baro_max_gap_h": baro_max_gap / pd.Timedelta(hours=1),
         "certificates": [{"serial": c.get("serial"), "method": c["method"],
                           "valid_from": to_ts(c["valid_from"]),
                           "valid_to": None if c.get("valid_to") is None
                           else to_ts(c["valid_to"])} for c in certs]},
        [sensor_code] + [str(c.get("id") or c.get("source") or c.get("serial")) for c in certs]
        + ([barometer_code] if barometric and barometer_code else []), notes)
    frame = pd.DataFrame({"timestamp": df["timestamp"].to_numpy(), "value": p})
    return {"frame": frame, "provenance": prov, "flags": flags, "known_changes": changes,
            "certificate": ci}


def reduce_frame(raw: pd.DataFrame, certificates, barometer: pd.Series | None = None, *,
                 thermal: bool = True, barometric: bool = True) -> tuple[np.ndarray, dict]:
    """Service adapter: ``(pressure per raw row in the given row order (NaN = not reducible),
    meta)`` with ``meta = {"method", "flags", "notes", "known_changes", ...parameters}``.
    ``barometer`` is a Series indexed by timestamp (kPa). Inputs are not modified."""
    df = raw.reset_index(drop=True)
    baro = None
    if barometer is not None and len(barometer):
        baro = pd.DataFrame({"timestamp": barometer.index, "value": barometer.to_numpy()})
    out = reduce_vw("", df, certificates, baro, thermal=thermal, barometric=barometric)
    # reduce_vw sorts by time (stable); map back to the caller's row order
    order = np.argsort(to_index(df["timestamp"]).asi8, kind="stable")
    values = np.full(len(df), np.nan)
    values[order] = out["frame"]["value"].to_numpy(dtype=float)
    prov = out["provenance"]
    meta = {"method": prov["method"], **prov["parameters"], "flags": out["flags"],
            "notes": prov["notes"], "known_changes": out["known_changes"]}
    return values, meta
