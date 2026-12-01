"""Instrument data reduction (v0.6): raw readings + calibration + drivers -> engineering values.

Pure functions, no I/O. Raw inputs are never modified; every output carries a ``Provenance``
dict (``schemas.Provenance``) with ``REDUCTION_VERSION``.

    inclinometer.reduce_profile(code, surveys, ...)        -> schemas.InclinometerProfile
    inclinometer.reduce_profile_full(code, surveys, ...)   -> profile + reduced scalar series
    vibrating_wire.reduce_vw(code, raw, certificates, barometer, ...) -> pressure frame + meta
    calibration.select_certificate / certificate_index / find_overlaps / known_changes
    irregular.resample_irregular / reduce_manual          -> binned series + gap mask
    series.reduced_series(...)                             -> schemas.Series (raw or reduced)
"""

from . import calibration, inclinometer, irregular, provenance, series, vibrating_wire
from .provenance import REDUCTION_VERSION

__all__ = ["REDUCTION_VERSION", "calibration", "inclinometer", "irregular", "provenance",
           "series", "vibrating_wire"]
