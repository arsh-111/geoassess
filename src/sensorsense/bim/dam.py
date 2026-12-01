"""BIM model of the embankment dam (geometry from ``scenario.layout``, the simulator's source).

Local ENU: east = station - CREST_LENGTH / 2, north = offset (river flows north, reservoir to
the south), up = elevation - FOUNDATION_LEVEL.
"""

from __future__ import annotations

import numpy as np

from ..scenario import layout
from ..scenario.drivers import FOUNDATION_LEVEL, FULL_SUPPLY_LEVEL, MIN_OPERATING_LEVEL
from .geometry import Mesh, bim_model, box, element, grid_surface, loft, water_element

CORE_CREST_WIDTH = 4.0
CORE_SLOPE = 0.4
STATIONS = np.linspace(0.0, layout.CREST_LENGTH, 43)
HALF = layout.CREST_LENGTH / 2


def to_enu(station: float, offset: float, elevation: float) -> tuple[float, float, float]:
    return (round(station - HALF, 3), round(offset, 3), round(elevation - FOUNDATION_LEVEL, 3))


def terrain_up(east: float, north: float) -> float:
    """Valley terrain (local up, m): U-shaped across the axis, gently falling downstream."""
    u = abs(east) / layout.VALLEY_HALF_WIDTH
    rise = (layout.CREST_LEVEL - FOUNDATION_LEVEL) * u ** 2.2
    return min(rise, 75.0) - 0.004 * north


def embankment_up(east: float, north: float) -> float | None:
    """Embankment surface (local up) at a point, or None outside its footprint."""
    station = east + HALF
    if not 0.0 <= station <= layout.CREST_LENGTH:
        return None
    base = layout.foundation_level_at(station)
    crest = layout.CREST_LEVEL
    half = layout.CREST_WIDTH / 2
    if abs(north) <= half:
        level = crest
    elif north < 0:
        level = crest - (-north - half) / layout.UPSTREAM_SLOPE
    else:
        level = crest - (north - half) / layout.DOWNSTREAM_SLOPE
    return level - FOUNDATION_LEVEL if level > base else None


def ground_up(east: float, north: float) -> float:
    emb = embankment_up(east, north)
    terrain = terrain_up(east, north)
    return max(terrain, emb) if emb is not None else terrain


def _sections(crest_width: float, us: float, ds: float, top: float) -> list[list[list[float]]]:
    out = []
    for st in STATIONS:
        base = layout.foundation_level_at(st)
        h = max(top - base, 0.0)
        out.append([list(to_enu(st, -(crest_width / 2 + us * h), base)),
                    list(to_enu(st, -crest_width / 2, base + h)),
                    list(to_enu(st, crest_width / 2, base + h)),
                    list(to_enu(st, crest_width / 2 + ds * h, base))])
    return out


def embankment_volume() -> float:
    areas = []
    for st in STATIONS:
        h = layout.CREST_LEVEL - layout.foundation_level_at(st)
        bottom = layout.CREST_WIDTH + (layout.UPSTREAM_SLOPE + layout.DOWNSTREAM_SLOPE) * h
        areas.append((layout.CREST_WIDTH + bottom) / 2 * h)
    return float(np.trapezoid(areas, STATIONS))


def _ip01_casing() -> dict:
    """v0.6: the traversing-inclinometer casing IP-01 (vertical, 30 m, A0 groove downstream)."""
    from ..scenario import dam_reduction as dr

    e, n, top = to_enu(dr.IP_STATION, dr.IP_OFFSET, dr.IP_TOP_LEVEL)
    return element("ip01_casing", "Inclinometer casing IP-01", "IfcPipeSegment",
                   box(e - 0.2, e + 0.2, n - 0.2, n + 0.2, top - dr.IP_DEPTH_M, top + 0.5),
                   "#d9534f", 1.0,
                   {"Description": "Grooved ABS inclinometer casing, traversing probe surveys",
                    "Depth_m": dr.IP_DEPTH_M, "Interval_m": dr.IP_INTERVAL_M,
                    "A0GrooveAzimuth": "downstream (local north)",
                    "TopLevel_m": dr.IP_TOP_LEVEL})


def build(name: str, origin: tuple[float, float, float]) -> dict:
    up = lambda level: level - FOUNDATION_LEVEL  # noqa: E731
    spill_st = 395.0
    toe_off = layout.section_toes(HALF)[1]
    terrain: Mesh = grid_surface(terrain_up, (-450.0, 450.0), (-650.0, 500.0), 30.0)
    elements = [
        element("terrain", "Valley terrain", "IfcGeographicElement", terrain, "#9aa77f", 1.0,
                {"Description": "Valley terrain (synthetic)"}, pickable=False),
        element("foundation", "Foundation rock", "IfcGeotechnicalStratum",
                box(-120, 120, -60, 120, -25, 0), "#7d6b5d", 0.25,
                {"Material": "Weathered sandstone", "Description": "Foundation below the core"}),
        element("embankment", "Embankment", "IfcEarthworksFill",
                loft(_sections(layout.CREST_WIDTH, layout.UPSTREAM_SLOPE,
                               layout.DOWNSTREAM_SLOPE, layout.CREST_LEVEL)),
                "#c9b58f", 0.55,
                {"Material": "Rockfill shells", "CrestLevel_m": layout.CREST_LEVEL,
                 "CrestLength_m": layout.CREST_LENGTH, "CrestWidth_m": layout.CREST_WIDTH,
                 "UpstreamSlope_HV": layout.UPSTREAM_SLOPE,
                 "DownstreamSlope_HV": layout.DOWNSTREAM_SLOPE,
                 "Volume_m3": round(embankment_volume(), -2)}),
        element("core", "Clay core", "IfcEarthworksFill",
                loft(_sections(CORE_CREST_WIDTH, CORE_SLOPE, CORE_SLOPE,
                               layout.CREST_LEVEL - 2.0)),
                "#8a6a4a", 0.6, {"Material": "Compacted clay core"}),
        element("toe_drain", "Toe drain", "IfcPipeSegment",
                box(110.0 - HALF, 310.0 - HALF, toe_off - 6, toe_off - 2, 0.0, 1.5),
                "#5d7b93", 1.0,
                {"Description": "Downstream toe drain (gravel filter + perforated pipe)"}),
        element("seepage_weir", "Seepage weir", "IfcFlowMeter",
                box(5, 13, 112, 122, 0.0, 1.8), "#4a90c2", 1.0,
                {"Description": "V-notch weir measuring toe drain outflow"}),
        element("spillway", "Spillway", "IfcCivilElement",
                box(spill_st - 8 - HALF, spill_st + 8 - HALF, -15, 70,
                    up(layout.foundation_level_at(spill_st)), up(FULL_SUPPLY_LEVEL)),
                "#b8b8b8", 1.0, {"Material": "Reinforced concrete",
                                 "CrestLevel_m": FULL_SUPPLY_LEVEL}),
        element("intake_tower", "Intake tower", "IfcCivilElement",
                box(150 - 4 - HALF, 150 + 4 - HALF, -154, -146,
                    up(layout.foundation_level_at(150)), up(layout.CREST_LEVEL + 3)),
                "#a0a0a0", 1.0, {"Material": "Reinforced concrete"}),
        element("weather_station", "Weather station", "IfcCivilElement",
                box(379 - HALF, 381 - HALF, 2, 4, up(layout.CREST_LEVEL),
                    up(layout.CREST_LEVEL + 3.5)), "#555555", 1.0,
                {"Description": "Rain gauge and air temperature mast"}),
        _ip01_casing(),
        water_element("reservoir", "Reservoir", [(-330, -650), (330, -650), (230, -15),
                                                  (-230, -15)],
                      "RL-01", FOUNDATION_LEVEL,
                      {"FullSupplyLevel_m": FULL_SUPPLY_LEVEL,
                       "MinOperatingLevel_m": MIN_OPERATING_LEVEL}),
    ]
    return bim_model(name, "dam", origin, FOUNDATION_LEVEL, elements)
