"""Fingerprints the store checks before reusing a model.

- code: ``services.common.fingerprint.analytics_fingerprint()`` (analytics sources + version).
- sensor set: the instruments a model depends on (code, kind, role, drivers) - for
  asset-level kinds every instrument of the asset, for per-sensor kinds the subject and the
  asset's driver instruments.
- data: sha256 of the readings of the model's input instruments *inside its training window*.
  Readings appended after the window do not change it.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable

import numpy as np
import pandas as pd

ASSET_SUBJECT = "asset"


def _h(*parts):
    h = hashlib.sha256()
    for p in parts:
        h.update(str(p).encode("utf-8") + b"\0")
    return h


def default_inputs(ad, kind: str, subject: str) -> list[str]:
    """Instruments a model of ``kind`` for ``subject`` is trained on (when the caller does
    not say): all of the asset's for asset-level models; else the subject sensor plus the
    asset's driver instruments."""
    if subject == ASSET_SUBJECT or not ad.has(subject.split("|", 1)[0]):
        return sorted(ad.sensors)
    code = subject.split("|", 1)[0]
    return sorted({code, *ad.driver_sensors.values()})


def sensor_set(ad, codes: Iterable[str]) -> str:
    """The analytics' sensor signature (``analytics.store.sensor_set``: kind, role, drivers,
    zone, position, alert level, limits) when available, else code/kind/role/drivers."""
    try:
        from ..analytics import store as ml_store
    except ImportError:
        ml_store = None
    fn = getattr(ml_store, "sensor_set", None)
    if fn is not None:
        return str(fn(ad, codes))
    h = _h("sensor-set-v1")
    for c in sorted(set(codes)):
        if not ad.has(c):
            h.update(f"{c}:missing\0".encode())
            continue
        s = ad.spec(c)
        h.update(f"{c}|{s.kind}|{s.role}|{','.join(s.drivers)}\0".encode())
    return h.hexdigest()[:32]


def _ns(t) -> int | None:
    if t is None:
        return None
    ts = pd.Timestamp(t)
    if ts.tzinfo is not None:
        ts = ts.tz_convert("UTC").tz_localize(None)
    return int(ts.value)


def window_bounds(train_start, train_end) -> tuple[int | None, int | None]:
    """[start, end) in ns. A midnight ``train_end`` is a day label: the whole day counts."""
    lo, hi = _ns(train_start), _ns(train_end)
    if hi is not None:
        day = 86_400 * 10**9
        hi = hi + day if hi % day == 0 else hi + 1
    return lo, hi


def data_fingerprint(ad, codes: Iterable[str], train_start=None, train_end=None) -> str:
    """sha256 of the readings of ``codes`` with timestamps inside the training window."""
    codes = sorted(set(codes))
    lo, hi = window_bounds(train_start, train_end)

    def build() -> str:
        h = _h("data-v1", lo, hi)
        for c in codes:
            h.update(c.encode() + b"\0")
            if not ad.has(c):
                continue
            df = ad.get_series(c)
            if df.empty:
                continue
            ts = df["timestamp"].to_numpy().astype("datetime64[ns]").astype(np.int64)
            a = 0 if lo is None else int(np.searchsorted(ts, lo, "left"))
            b = len(ts) if hi is None else int(np.searchsorted(ts, hi, "left"))
            h.update(np.ascontiguousarray(ts[a:b]).tobytes())
            h.update(np.ascontiguousarray(df["value"].to_numpy(dtype=float)[a:b]).tobytes())
        return h.hexdigest()[:32]

    return ad.memo(("modelstore.data_fp", tuple(codes), lo, hi), build)
