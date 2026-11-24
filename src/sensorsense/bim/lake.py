"""BIM model of a lake site: retaining embankment along the north shore, a natural shoreline
slope rising to the west, outlet weir structure and the lake as a dynamic water surface.

Local ENU: up = 0 at the landside ground level behind the embankment (``DATUM_LEVEL``); the
lake lies to the south (north < 0).
"""

from __future__ import annotations

import numpy as np

from .geometry import bim_model, box, element, grid_surface, loft, water_element

DATUM_LEVEL = 200.0
SILL_LEVEL = 204.0           # m, outlet weir crest
CREST_UP = 7.0               # embankment crest (local up)
CREST_WIDTH = 6.0
LAKESIDE_SLOPE = 3.0
LANDSIDE_SLOPE = 2.5
LAKE_BED_UP = -6.0
EMB_EAST = (-250.0, 300.0)


def _smooth(x: float) -> float:
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


def hill_up(east: float, north: float) -> float:
    """West shoreline hill: 25 m high, facing south into the lake."""
    return 25.0 * _smooth((-250.0 - east) / 200.0) * _smooth((north + 120.0) / 120.0)


def terrain_up(east: float, north: float) -> float:
    if north < -40.0:
        base = LAKE_BED_UP
    elif north < 0.0:
        base = LAKE_BED_UP * (-north / 40.0)
    else:
        base = 0.01 * north
    return base + hill_up(east, north)


def embankment_up(east: float, north: float) -> float | None:
    if not EMB_EAST[0] <= east <= EMB_EAST[1]:
        return None
    half = CREST_WIDTH / 2
    if abs(north) <= half:
        level = CREST_UP
    elif north < 0:
        level = CREST_UP - (-north - half) / LAKESIDE_SLOPE
    else:
        level = CREST_UP - (north - half) / LANDSIDE_SLOPE
    ground = terrain_up(east, north)
    return level if level > ground else None


def ground_up(east: float, north: float) -> float:
    emb = embankment_up(east, north)
    return emb if emb is not None else terrain_up(east, north)


def _embankment_sections() -> list[list[list[float]]]:
    out = []
    for e in np.linspace(*EMB_EAST, 23):
        e = float(e)
        n_lake = -(CREST_WIDTH / 2 + LAKESIDE_SLOPE * (CREST_UP - LAKE_BED_UP * 0.6))
        n_land = CREST_WIDTH / 2 + LANDSIDE_SLOPE * CREST_UP
        out.append([[e, n_lake, terrain_up(e, n_lake)], [e, -CREST_WIDTH / 2, CREST_UP],
                    [e, CREST_WIDTH / 2, CREST_UP], [e, n_land, terrain_up(e, n_land)]])
    return out


def build(name: str, origin: tuple[float, float, float]) -> dict:
    slope = grid_surface(lambda e, n: terrain_up(e, n) + 0.3, (-520.0, -280.0), (-140.0, 20.0),
                         20.0)
    elements = [
        element("terrain", "Lake basin and shore terrain", "IfcGeographicElement",
                grid_surface(terrain_up, (-550.0, 550.0), (-500.0, 300.0), 25.0), "#93a77a",
                1.0, {"Description": "Lake bed and surrounding ground (synthetic)"},
                pickable=False),
        element("west_slope", "West shoreline slope", "IfcGeographicElement", slope,
                "#a3946b", 0.7, {"Description": "Natural slope of glacial till over clay",
                                 "Height_m": 25.0}),
        element("foundation", "Embankment foundation", "IfcGeotechnicalStratum",
                box(-260.0, 310.0, -30.0, 40.0, -15.0, -0.5), "#7d6b5d", 0.25,
                {"Material": "Soft lacustrine clay over sand"}),
        element("embankment", "Shoreline embankment", "IfcEarthworksFill",
                loft(_embankment_sections()), "#c9b58f", 0.6,
                {"CrestLevel_m": DATUM_LEVEL + CREST_UP, "CrestWidth_m": CREST_WIDTH,
                 "LakesideSlope_HV": LAKESIDE_SLOPE, "LandsideSlope_HV": LANDSIDE_SLOPE,
                 "Material": "Zoned clay embankment with rip-rap"}),
        element("toe_drain", "Landside toe drain", "IfcPipeSegment",
                box(-200.0, 250.0, 21.0, 24.0, -0.5, 0.8), "#5d7b93", 1.0,
                {"Description": "Gravel toe drain with perforated pipe"}),
        element("seepage_weir", "Seepage weir", "IfcFlowMeter", box(36.0, 44.0, 26.0, 34.0,
                                                                     -0.5, 1.8),
                "#4a90c2", 1.0, {"Description": "V-notch weir measuring toe drain outflow"}),
        element("outlet_structure", "Outlet weir", "IfcCivilElement",
                box(310.0, 330.0, -30.0, -8.0, LAKE_BED_UP, CREST_UP + 1.0), "#b8b8b8", 1.0,
                {"SillLevel_m": SILL_LEVEL, "Material": "Reinforced concrete"}),
        element("pump_station", "Pump station and weather mast", "IfcBuilding",
                box(200.0, 215.0, 55.0, 70.0, 0.5, 5.5), "#d0d0d0", 1.0,
                {"Description": "Water supply abstraction, rain gauge and thermometer"}),
        water_element("lake", "Lake", [(-550, -500), (550, -500), (550, -32), (300, -32),
                                       (250, -26), (-250, -26), (-300, -60), (-550, -140)],
                      "WL-01", DATUM_LEVEL, {"SillLevel_m": SILL_LEVEL}),
    ]
    return bim_model(name, "lake", origin, DATUM_LEVEL, elements)
