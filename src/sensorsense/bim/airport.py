"""BIM model of an airport airside on reclaimed coastal ground: runway (pavement courses over
a subgrade), parallel taxiway, apron of concrete slabs, terminal, met station and a soft clay
pocket under the eastern runway half.

Local ENU: up = 0 at the runway surface (``DATUM_LEVEL``); the runway runs east-west.
"""

from __future__ import annotations

import math

from .geometry import bim_model, box, cylinder, element, grid_surface

DATUM_LEVEL = 4.0
RUNWAY_HALF_LENGTH = 1500.0
RUNWAY_HALF_WIDTH = 22.5
TAXIWAY_N = 180.0
APRON = (-400.0, 200.0, 250.0, 400.0)
EXTENT = (-1700.0, 1700.0, -500.0, 600.0)
SOFT_CLAY_E = (300.0, 1500.0)


def ground_up(east: float, north: float) -> float:
    """Graded airfield: flat runway strip, very gentle cross-fall outside it."""
    if abs(north) <= 150.0:
        return 0.0
    return -0.003 * (abs(north) - 150.0) + 0.15 * math.sin(east / 400.0)


def build(name: str, origin: tuple[float, float, float]) -> dict:
    L, Wd = RUNWAY_HALF_LENGTH, RUNWAY_HALF_WIDTH
    a0, a1, an0, an1 = APRON
    terrain = grid_surface(lambda e, n: ground_up(e, n) - 0.05, EXTENT[:2], EXTENT[2:], 100.0)
    elements = [
        element("terrain", "Airfield grass and reclaimed land", "IfcGeographicElement", terrain,
                "#9db08a", 1.0, {"Description": "Graded reclaimed land (synthetic)"},
                pickable=False),
        element("soft_clay", "Soft clay pocket", "IfcGeotechnicalStratum",
                box(SOFT_CLAY_E[0], SOFT_CLAY_E[1], -120.0, 120.0, -20.0, -1.5), "#8d7b68",
                0.15, {"Material": "Soft estuarine clay, 18 m thick", "Cc": 0.45}),
        element("sand_fill", "Hydraulic sand fill", "IfcGeotechnicalStratum",
                box(-L - 100.0, SOFT_CLAY_E[0], -120.0, 120.0, -12.0, -1.5), "#c8b98f", 0.1,
                {"Material": "Dredged sand fill over stiff clay"}),
        element("runway_subgrade", "Runway subgrade", "IfcEarthworksFill",
                box(-L, L, -Wd - 7.5, Wd + 7.5, -1.5, -0.8), "#a58f6c", 0.6,
                {"Material": "Compacted granular subgrade", "CBR_percent": 12}),
        element("runway", "Runway 09/27", "IfcPavement",
                box(-L, L, -Wd, Wd, -0.8, 0.0), "#4d4d4d", 1.0,
                {"Length_m": 2 * L, "Width_m": 2 * Wd, "Surface": "Asphalt",
                 "PCN": "80/F/B/W/T"}),
        element("taxiway", "Parallel taxiway A", "IfcPavement",
                box(-L, L, TAXIWAY_N - 11.5, TAXIWAY_N + 11.5, -0.7, 0.0)
                .merge(box(-1200.0, -1177.0, Wd, TAXIWAY_N - 11.5, -0.7, 0.0))
                .merge(box(-100.0, -77.0, Wd, TAXIWAY_N - 11.5, -0.7, 0.0))
                .merge(box(1177.0, 1200.0, Wd, TAXIWAY_N - 11.5, -0.7, 0.0)),
                "#5a5a5a", 1.0, {"Width_m": 23.0, "Surface": "Asphalt"}),
        element("apron", "Apron (concrete slabs)", "IfcPavement",
                box(a0, a1, an0, an1, -0.45, 0.0), "#b9b9b4", 1.0,
                {"Surface": "Jointed plain concrete", "SlabSize_m": "5 x 5"}),
        element("terminal", "Terminal building", "IfcBuilding",
                box(a0, a1 - 100.0, an1 + 20.0, an1 + 80.0, 0.0, 15.0), "#dadfe3", 0.95,
                {"Storeys": 3}),
        element("met_station", "Met station (AWOS)", "IfcCivilElement",
                box(-605.0, -595.0, -125.0, -115.0, 0.0, 3.0), "#555555", 1.0,
                {"Description": "Automatic weather observing system"}),
        element("groundwater_bore", "Groundwater monitoring bore", "IfcCivilElement",
                cylinder((-200.0, -150.0), 1.0, -12.0, 0.8, 8), "#4a6f8c", 1.0,
                {"Description": "Regional groundwater / tidal influence bore"}),
    ]
    return bim_model(name, "airport", origin, DATUM_LEVEL, elements)
