"""Convert analytics results to plain JSON types (contract-ready dicts)."""

from __future__ import annotations

import math
from datetime import datetime

import numpy as np
import pandas as pd


def iso(ts) -> str:
    """ISO-8601 UTC string for a (naive = UTC) timestamp."""
    t = pd.Timestamp(ts)
    if t.tzinfo is None:
        t = t.tz_localize("UTC")
    return t.tz_convert("UTC").isoformat()


def jsonable(obj):
    """numpy scalars -> python, NaN/inf -> None, timestamps -> ISO strings, tuples kept."""
    if isinstance(obj, dict):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, tuple):
        return tuple(jsonable(v) for v in obj)
    if isinstance(obj, list):
        return [jsonable(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return [jsonable(v) for v in obj.tolist()]
    if isinstance(obj, bool | np.bool_):
        return bool(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, float | np.floating):
        return float(obj) if math.isfinite(float(obj)) else None
    if isinstance(obj, pd.Timestamp | datetime | np.datetime64):
        return iso(obj)
    return obj


def rnd(v, digits: int = 4):
    """Round a float, None for missing / non-finite."""
    if v is None:
        return None
    v = float(v)
    return round(v, digits) if math.isfinite(v) else None
