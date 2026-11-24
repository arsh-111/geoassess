"""The catalog has no tables: its data is the shared vocabulary in contracts.catalog."""

from __future__ import annotations

from ...contracts.catalog import ASSET_TYPE_INFO, SENSOR_KINDS


def asset_types() -> dict[str, dict]:
    return ASSET_TYPE_INFO


def sensor_kinds() -> dict[str, dict]:
    return SENSOR_KINDS
