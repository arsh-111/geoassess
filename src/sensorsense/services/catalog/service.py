"""Catalog use cases."""

from __future__ import annotations

from ...contracts import schemas as s
from ..common.errors import Invalid
from . import repository as repo


def list_asset_types() -> list[s.AssetTypeInfo]:
    return [s.AssetTypeInfo(type=t, label=i["label"], description=i["description"],
                            icon=i["icon"], drivers=list(i["drivers"]))
            for t, i in repo.asset_types().items()]


def list_sensor_kinds(asset_type: str | None = None) -> list[s.SensorKindInfo]:
    """All kinds, or those typical for ``asset_type``: driver kinds measuring one of its
    drivers and response kinds that respond to at least one of them."""
    kinds = repo.sensor_kinds()
    drivers: set[str] | None = None
    if asset_type is not None:
        types = repo.asset_types()
        if asset_type not in types:
            raise Invalid(f"asset_type must be one of {', '.join(types)}")
        drivers = set(types[asset_type]["drivers"])
    from ...analytics.accessor import DRIVER_KINDS

    out = []
    for kind, k in kinds.items():
        if drivers is not None:
            measured = DRIVER_KINDS.get(kind)
            # the barometer is a compensation input (vibrating-wire gauges) on any asset
            if k["role"] == "driver" and measured not in drivers and kind != "barometer":
                continue
            if k["role"] == "response" and not drivers & set(k["default_drivers"]):
                continue
        out.append(s.SensorKindInfo(kind=kind, label=k["label"], unit=k["unit"],
                                    category=k["category"], prefix=k["prefix"], role=k["role"],
                                    default_drivers=list(k["default_drivers"]),
                                    data_type=k.get("data_type", "scalar")))
    return out
