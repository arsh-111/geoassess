"""BIM model of an open-pit mine: benched elliptical pit (four wall sectors + floor), terrain
ring with a hole for the pit, waste dump, dewatering wells, plant and survey pillar.

Local ENU: origin at the pit centre on the original ground surface (``DATUM_LEVEL``).
"""

from __future__ import annotations

import math

from .geometry import Mesh, bim_model, box, cylinder, element, prism

DATUM_LEVEL = 400.0          # m, original ground surface at the pit centre
PIT_A = 320.0                # m, rim semi-axis east-west
PIT_B = 220.0                # m, rim semi-axis north-south
PIT_DEPTH = 130.0            # m, design floor depth below the rim
FLOOR_R = 0.3                # floor radius as a fraction of the rim ellipse
BENCH_H = 15.0               # m, bench height
TERRAIN_R = 2.6              # terrain ring outer radius (fraction of the rim ellipse)
ANGLES = 32
WALLS = {"east_wall": (-45.0, 45.0), "north_wall": (45.0, 135.0),
         "west_wall": (135.0, 225.0), "south_wall": (225.0, 315.0)}


def pit_up(r: float) -> float:
    """Local up of the pit surface at normalised elliptical radius ``r``."""
    if r >= 1.0:
        return 0.0
    if r <= FLOOR_R:
        return -PIT_DEPTH
    smooth = -PIT_DEPTH * (1.0 - r) / (1.0 - FLOOR_R)
    benched = -min(PIT_DEPTH, BENCH_H * math.ceil(-smooth / BENCH_H))
    return 0.75 * smooth + 0.25 * benched


def terrain_up(east: float, north: float) -> float:
    """Gently undulating plateau around the pit."""
    return 2.0 * math.sin(east / 180.0) * math.cos(north / 150.0) + 0.002 * east


def ground_up(east: float, north: float) -> float:
    r = math.hypot(east / PIT_A, north / PIT_B)
    return pit_up(r) if r < 1.0 else terrain_up(east, north)


def wall_point(angle_deg: float, r: float, depth_behind_face: float = 0.0
               ) -> tuple[float, float, float]:
    """Point on (or behind) the pit surface at polar angle (deg from east) and radius r."""
    a = math.radians(angle_deg)
    e, n = r * PIT_A * math.cos(a), r * PIT_B * math.sin(a)
    return (round(e, 2), round(n, 2), round(ground_up(e, n) - depth_behind_face, 2))


def _polar_mesh(a0: float, a1: float, radii: list[float], height) -> Mesh:
    steps = max(2, round((a1 - a0) / (360.0 / ANGLES)))
    angles = [math.radians(a0 + (a1 - a0) * k / steps) for k in range(steps + 1)]
    mesh = Mesh()
    rows = []
    for r in radii:
        row = []
        for a in angles:
            e, n = r * PIT_A * math.cos(a), r * PIT_B * math.sin(a)
            row.append(mesh.vertex([round(e, 2), round(n, 2), round(height(e, n, r), 2)]))
        rows.append(row)
    for r0, r1 in zip(rows[:-1], rows[1:], strict=True):
        for k in range(len(angles) - 1):
            mesh.quad(r0[k], r0[k + 1], r1[k + 1], r1[k])
    return mesh


def build(name: str, origin: tuple[float, float, float]) -> dict:
    wall_radii = [FLOOR_R + (1.0 - FLOOR_R) * k / 12 for k in range(13)]
    ring_radii = [1.0, 1.15, 1.35, 1.6, 1.9, 2.25, TERRAIN_R]
    on_pit = lambda e, n, r: pit_up(r)  # noqa: E731
    on_terrain = lambda e, n, r: terrain_up(e, n) if r > 1.0 else 0.0  # noqa: E731
    floor = [(FLOOR_R * PIT_A * math.cos(2 * math.pi * k / ANGLES),
              FLOOR_R * PIT_B * math.sin(2 * math.pi * k / ANGLES)) for k in range(ANGLES)]
    elements = [
        element("terrain", "Plateau terrain", "IfcGeographicElement",
                _polar_mesh(0.0, 360.0, ring_radii, on_terrain), "#b59f7b", 1.0,
                {"Description": "Original ground around the pit (synthetic)"}, pickable=False),
        element("pit_floor", "Pit floor", "IfcEarthworksCut",
                prism(floor, -PIT_DEPTH - 2.0, -PIT_DEPTH), "#8c7a66", 1.0,
                {"Depth_m": PIT_DEPTH, "Description": "Active mining floor and sump"}),
    ]
    for wall, (a0, a1) in WALLS.items():
        elements.append(element(
            wall, wall.replace("_", " ").capitalize(), "IfcEarthworksCut",
            _polar_mesh(a0, a1, wall_radii, on_pit), "#a8927a", 0.95,
            {"BenchHeight_m": BENCH_H, "Depth_m": PIT_DEPTH,
             "OverallSlope_deg": round(math.degrees(math.atan(
                 PIT_DEPTH / ((1 - FLOOR_R) * (PIT_B if "north" in wall or "south" in wall
                                                else PIT_A)))), 1),
             "Material": "Weathered schist over fresh rock"}))
    elements += [
        element("waste_dump", "Waste rock dump", "IfcEarthworksFill",
                prism([(380, -420), (620, -380), (660, -250), (450, -230), (360, -300)], 0.0,
                      35.0), "#9b8b74", 1.0, {"Height_m": 35.0, "Material": "Waste rock"}),
        element("dewatering_wells", "Dewatering wells", "IfcCivilElement",
                cylinder((-360.0, 40.0), 3.0, -140.0, 3.0, 8)
                .merge(cylinder((360.0, -40.0), 3.0, -140.0, 3.0, 8)), "#4a6f8c", 1.0,
                {"Description": "Perimeter dewatering bores with submersible pumps",
                 "DesignYield_Ls": 85.0}),
        element("monitoring_bore", "Regional groundwater bore", "IfcCivilElement",
                cylinder((600.0, -150.0), 1.5, -40.0, 2.0, 8), "#4a6f8c", 1.0,
                {"Description": "Background bore outside the dewatering cone"}),
        element("survey_pillar", "Robotic total station pillar", "IfcCivilElement",
                box(-6.0, -2.0, -300.0, -296.0, 0.0, 4.0), "#555555", 1.0,
                {"Description": "Robotic total station reading the wall prisms"}),
        element("site_office", "Site office and weather station", "IfcBuilding",
                box(-440.0, -400.0, 250.0, 280.0, 0.0, 6.0), "#d0d0d0", 1.0,
                {"Description": "Mine office with rain gauge and thermometer"}),
        element("plant", "Processing plant", "IfcBuilding",
                box(-470.0, -380.0, -60.0, 40.0, 0.0, 18.0), "#c0c4c8", 1.0,
                {"Description": "Crusher and processing plant"}),
    ]
    return bim_model(name, "mine", origin, DATUM_LEVEL, elements)
