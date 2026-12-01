"""Raw-unit instrument physics shared by the templates (v0.6 reduction layer).

Vibrating-wire (VW) piezometers report a frequency ``f`` (Hz), usually as digits
``R = f**2 / 1000``. A calibration certificate (a dict shaped like
``contracts.schemas.CalibrationCreate``) turns digits into pressure:

* ``linear``      ``P = G * (R - R0)``            coefficients ``[G]``, ``zero_reading`` = R0
* ``polynomial``  ``P = A * R**2 + B * R + C``    coefficients ``[A, B, C]``

followed by the thermal correction ``+ K * (T - T0)`` and, for an **unvented** (sealed) gauge,
the barometric compensation ``- (B - B0)``. A sealed gauge feels the absolute pressure, so the
certificate pressure it reports is ``P_true + (B - B0) - K * (T - T0)``.

The simulator works backwards: from the true pore pressure, the gauge temperature and the
barometric pressure it computes the certificate pressure and inverts the certificate to get
the digits a logger would record. ``reduce_digits`` is the forward reference (used by the
scenario tests to prove the round trip); the production reduction lives in
``sensorsense.reduction``.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def certificate_pressure(cert: dict, digits: np.ndarray) -> np.ndarray:
    """Pressure from digits by the certificate alone (no thermal / barometric terms)."""
    r = np.asarray(digits, dtype=float)
    coef = cert["coefficients"]
    if cert["method"] == "linear":
        return coef[0] * (r - float(cert["zero_reading"]))
    a, b, c = coef
    return a * r * r + b * r + c


def invert_certificate(cert: dict, pressure: np.ndarray) -> np.ndarray:
    """Digits that make ``certificate_pressure(cert, digits) == pressure``.

    Polynomial: the root of ``A R^2 + B R + (C - P) = 0`` on the certificate's working branch
    (the one closest to the zero reading), in the numerically stable form."""
    p = np.asarray(pressure, dtype=float)
    coef = cert["coefficients"]
    if cert["method"] == "linear":
        return float(cert["zero_reading"]) + p / coef[0]
    a, b, c = coef
    if a == 0:
        return (p - c) / b
    q = c - p
    disc = np.sqrt(b * b - 4 * a * q)
    # the two roots are (-b +- disc) / 2a; the working branch is the one near the zero reading
    with np.errstate(divide="ignore", invalid="ignore"):
        small = 2 * q / (-b + disc) if b < 0 else (-b - disc) / (2 * a)
        large = q / (a * small)
    r0 = cert.get("zero_reading")
    if r0 is None:
        return small
    return np.where(np.abs(small - r0) <= np.abs(large - r0), small, large)


def _corrections(cert: dict, temperature: np.ndarray | None,
                 barometer: np.ndarray | None) -> np.ndarray:
    """``K (T - T0) - (B - B0)``: what the reduction adds to the certificate pressure."""
    out = 0.0
    if temperature is not None and cert.get("thermal_factor") is not None:
        out = out + cert["thermal_factor"] * (np.asarray(temperature, dtype=float)
                                              - float(cert["zero_temperature_c"]))
    if barometer is not None and cert.get("zero_barometric_kpa") is not None:
        out = out - (np.asarray(barometer, dtype=float) - float(cert["zero_barometric_kpa"]))
    return out


def valid_masks(index: pd.DatetimeIndex, certs: list[dict]) -> list[np.ndarray]:
    """Per certificate, where ``valid_from <= t < valid_to``."""
    out = []
    for cert in certs:
        mask = index >= pd.Timestamp(cert["valid_from"])
        if cert.get("valid_to") is not None:
            mask &= index < pd.Timestamp(cert["valid_to"])
        out.append(np.asarray(mask))
    return out


def raw_digits(index: pd.DatetimeIndex, true_pressure: np.ndarray, temperature: np.ndarray,
               barometer: np.ndarray, certs: list[dict], unvented: bool = True) -> np.ndarray:
    """Noise-free digits of a VW gauge, each timestamp read through its valid certificate.
    NaN where no certificate is valid."""
    out = np.full(len(index), np.nan)
    for cert, mask in zip(certs, valid_masks(index, certs), strict=True):
        if not mask.any():
            continue
        baro = barometer[mask] if unvented else None
        p_cert = true_pressure[mask] - _corrections(cert, temperature[mask], baro)
        out[mask] = invert_certificate(cert, p_cert)
    return out


def reduce_digits(index: pd.DatetimeIndex, digits: np.ndarray, temperature: np.ndarray | None,
                  barometer: np.ndarray | None, certs: list[dict]) -> np.ndarray:
    """Reference reduction: certificate valid at each time + thermal + barometric terms."""
    out = np.full(len(index), np.nan)
    digits = np.asarray(digits, dtype=float)
    for cert, mask in zip(certs, valid_masks(index, certs), strict=True):
        if not mask.any():
            continue
        t = None if temperature is None else np.asarray(temperature, dtype=float)[mask]
        b = None if barometer is None else np.asarray(barometer, dtype=float)[mask]
        out[mask] = certificate_pressure(cert, digits[mask]) + _corrections(cert, t, b)
    return out


def frequency_hz(digits: np.ndarray) -> np.ndarray:
    """``f = sqrt(1000 R)``."""
    return np.sqrt(1000.0 * np.asarray(digits, dtype=float))


def manual_schedule(start: pd.Timestamp, end: pd.Timestamp, rng: np.random.Generator, *,
                    long_gaps_days: tuple[float, ...] = (45.0, 62.0)) -> list[pd.Timestamp]:
    """Irregular manual-reading times: weekly to monthly visits during working hours (not on
    the hour), plus the listed long gaps (> 30 days) spread over the record."""
    span = (end - start) / pd.Timedelta(days=1)
    gap_at = [start + pd.Timedelta(days=span * f)
              for f in np.linspace(0.3, 0.75, len(long_gaps_days))] if long_gaps_days else []
    pending = list(zip(gap_at, long_gaps_days, strict=True))
    out: list[pd.Timestamp] = []
    day = start.normalize() + pd.Timedelta(days=int(rng.integers(2, 6)))
    while day <= end:
        ts = day + pd.Timedelta(hours=int(rng.integers(8, 16)),
                                minutes=int(rng.integers(1, 60)))
        if start <= ts <= end:
            out.append(ts)
        step = float(rng.choice([7, 7, 10, 14, 14, 21, 28, 30, 35])) + float(
            rng.integers(-1, 2))
        if pending and day + pd.Timedelta(days=step) >= pending[0][0]:
            step = pending.pop(0)[1]
        day = day + pd.Timedelta(days=step)
    return out
