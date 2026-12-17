"""Per-asset-type adapters: engineering geometry of a template -> site description.

An adapter turns a scenario template's design data (its layout module, the single source of
truth also used by the simulator and the BIM) into a ``Site``: the natural ground, what must
stay exactly as designed (``protected``), channels and roads to cut into the terrain, the
structures as parametric primitives and the water bodies. Adding an asset type = one adapter
plus one config in ``scene3d/configs``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

Polygon = list[tuple[float, float]]


@dataclass
class Site:
    natural: Callable[[np.ndarray, np.ndarray], np.ndarray]
    protected: list[Polygon]
    protected_points: list[tuple[float, float, float]]
    channels: list[dict]
    roads: list[dict]
    primitives: list[dict]
    water: list[dict]
    static_water: list[dict] = field(default_factory=list)
    reservoir_region: Polygon | None = None
    levels: dict = field(default_factory=dict)
    disturbed: list[Polygon] = field(default_factory=list)
    exclusion: list[Polygon] = field(default_factory=list)
    surface_rows: list[list[float]] = field(default_factory=list)


def get_adapter(asset_type: str) -> Callable[[dict], Site]:
    if asset_type in ("dam", "tailings"):          # tailings shares the dam layout
        from .dam import build
        return build
    if asset_type in ("mine", "lake", "metro_station", "airport"):
        from .bim import build
        return build
    raise KeyError(f"no scene adapter for asset type '{asset_type}' yet")
