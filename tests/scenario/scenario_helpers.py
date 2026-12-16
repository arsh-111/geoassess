"""Shared helpers for the scenario tests (generated assets are cached per session)."""

from __future__ import annotations

import time

import pandas as pd

from sensorsense.scenario.registry import get_template

SEED = 7
_CACHE: dict[str, tuple[object, float]] = {}


def generated(asset_type: str):
    """(GeneratedAsset, generation seconds), built once per test session."""
    if asset_type not in _CACHE:
        template = get_template(asset_type)   # module imports are not generation time
        start = time.perf_counter()
        asset = template.generate(name="", origin=None, seed=SEED)
        _CACHE[asset_type] = (asset, time.perf_counter() - start)
    return _CACHE[asset_type]


def driver_frame(asset) -> pd.DataFrame:
    return pd.DataFrame({driver: asset.readings[code].set_index("timestamp")["value"]
                         for driver, code in asset.driver_sensors.items()})
