"""Reduction code version and ``Provenance`` builders (contracts ``schemas.Provenance``).

Raw readings are never modified. Every reduced value is a pure function of raw readings,
calibration certificates and drivers; the provenance record names the method, this code version,
the parameters and the inputs, so a reduced value can always be reproduced or audited.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

# Bump when any reduction changes its numbers (cached reduced series are keyed on it).
REDUCTION_VERSION = "0.6.0-r1"


def _clean(value: Any) -> Any:
    """JSON-friendly parameters: tuples -> lists, numpy scalars -> Python, timestamps -> ISO."""
    if isinstance(value, dict):
        return {str(k): _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if hasattr(value, "item") and not isinstance(value, (str, bytes)):
        try:
            return value.item()
        except (TypeError, ValueError):
            return value
    return value


def make_provenance(layer: str, method: str, parameters: dict | None = None,
                    inputs: list[str] | None = None, notes: list[str] | None = None,
                    computed_at: datetime | None = None) -> dict:
    """A dict that validates against ``schemas.Provenance``. ``computed_at`` stays None unless
    the caller (the service, which owns the clock) passes it: reduction is pure."""
    return {"layer": layer, "method": method, "version": REDUCTION_VERSION,
            "parameters": _clean(dict(parameters or {})), "computed_at": computed_at,
            "inputs": [str(i) for i in (inputs or [])], "notes": [str(n) for n in (notes or [])]}


def raw_provenance(sensor_code: str, notes: list[str] | None = None) -> dict:
    """Provenance of the raw layer: stored values, unchanged."""
    return make_provenance("raw", "identity", {}, [sensor_code], notes)


def identity_provenance(sensor_code: str) -> dict:
    """Reduced layer of a scalar instrument without calibration: reduced == raw."""
    return make_provenance("reduced", "identity", {}, [sensor_code],
                           ["scalar instrument without a calibration: reduced equals raw"])
