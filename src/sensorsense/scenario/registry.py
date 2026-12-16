"""Registry of asset templates - the only scenario module the backend imports.

    from sensorsense.scenario.registry import get_template, list_templates
    generated = get_template("mine").generate(name="North Pit", origin=None, seed=7)
    history = get_template("mine").simulate_sensor(drivers_hourly, sensor_def, seed=3)
"""

from __future__ import annotations

from importlib import import_module

from ..contracts.domain import AssetTemplate

_MODULES = {"dam": ("dam", "DamTemplate"), "mine": ("mine", "MineTemplate"),
            "lake": ("lake", "LakeTemplate"),
            "metro_station": ("metro_station", "MetroStationTemplate"),
            "airport": ("airport", "AirportTemplate"),
            "tailings": ("tailings", "TailingsTemplate")}
_CACHE: dict[str, AssetTemplate] = {}


def get_template(asset_type: str) -> AssetTemplate:
    """Template for an asset type (a key of ``catalog.ASSET_TYPES``); KeyError if unknown."""
    if asset_type not in _MODULES:
        raise KeyError(f"unknown asset type: {asset_type!r}")
    if asset_type not in _CACHE:
        module, cls = _MODULES[asset_type]
        _CACHE[asset_type] = getattr(import_module(f".templates.{module}", __package__), cls)()
    return _CACHE[asset_type]


def list_templates() -> list[AssetTemplate]:
    """Every available template, in ``catalog.ASSET_TYPES`` order."""
    out = []
    for asset_type in _MODULES:
        try:
            out.append(get_template(asset_type))
        except ModuleNotFoundError:  # template not implemented yet
            continue
    return out
