"""BIM model of a cut-and-cover metro station box in soft ground next to an operating
running tunnel, with an adjacent building on the north side.

Local ENU: up = 0 at the street surface (``DATUM_LEVEL``); the station box runs east-west.
"""

from __future__ import annotations

from .geometry import Mesh, bim_model, box, cylinder, element, tube

DATUM_LEVEL = 25.0
BOX_E = (-90.0, 90.0)
BOX_N = (-12.0, 12.0)
FORMATION_UP = -24.0        # final excavation level
WALL_TOE_UP = -40.0         # diaphragm wall toe
WALL_T = 1.0
STRUT_LEVELS = {"struts_level1": -3.0, "struts_level2": -10.0, "struts_level3": -17.0}
TUNNEL_N = -30.0
TUNNEL_UP = -18.0
TUNNEL_R = 3.1
BUILDING = (-40.0, 20.0, 25.0, 45.0, 0.0, 20.0)
EXTENT = (-260.0, 260.0, -160.0, 160.0)


def ground_up(east: float, north: float) -> float:
    """Street level everywhere (inside the box, the current excavation is not modelled)."""
    return 0.0


def _terrain() -> Mesh:
    e0, e1, n0, n1 = EXTENT
    (be0, be1), (bn0, bn1) = BOX_E, BOX_N
    m = box(e0, e1, bn1 + WALL_T, n1, -0.5, 0.0)
    m.merge(box(e0, e1, n0, bn0 - WALL_T, -0.5, 0.0))
    m.merge(box(e0, be0 - WALL_T, bn0 - WALL_T, bn1 + WALL_T, -0.5, 0.0))
    m.merge(box(be1 + WALL_T, e1, bn0 - WALL_T, bn1 + WALL_T, -0.5, 0.0))
    return m


def _struts(level: float) -> Mesh:
    m = Mesh()
    for k in range(9):
        e = BOX_E[0] + 10.0 + k * 20.0
        m.merge(box(e - 0.4, e + 0.4, BOX_N[0], BOX_N[1], level - 0.4, level + 0.4))
    return m


def build(name: str, origin: tuple[float, float, float]) -> dict:
    (be0, be1), (bn0, bn1) = BOX_E, BOX_N
    wall_props = {"Thickness_m": WALL_T, "ToeLevel_m": DATUM_LEVEL + WALL_TOE_UP,
                  "Material": "Reinforced concrete diaphragm wall panels"}
    tunnel_path = [(float(e), TUNNEL_N, TUNNEL_UP) for e in range(-260, 261, 40)]
    elements = [
        element("terrain", "Street level", "IfcGeographicElement", _terrain(), "#a9a9a0", 1.0,
                {"Description": "Street and pavements around the excavation"}, pickable=False),
        element("clay_stratum", "Soft clay over sand", "IfcGeotechnicalStratum",
                box(EXTENT[0], EXTENT[1], EXTENT[2], EXTENT[3], -45.0, -0.5), "#8d7b68", 0.08,
                {"Material": "Soft marine clay (0-20 m) over dense sand",
                 "Description": "Ground model hosting buried instruments"}),
        element("diaphragm_wall_north", "Diaphragm wall north", "IfcWall",
                box(be0 - WALL_T, be1 + WALL_T, bn1, bn1 + WALL_T, WALL_TOE_UP, 0.0),
                "#9e9e9e", 0.85, wall_props),
        element("diaphragm_wall_south", "Diaphragm wall south", "IfcWall",
                box(be0 - WALL_T, be1 + WALL_T, bn0 - WALL_T, bn0, WALL_TOE_UP, 0.0),
                "#9e9e9e", 0.85, wall_props),
        element("diaphragm_wall_ends", "Diaphragm end walls", "IfcWall",
                box(be0 - WALL_T, be0, bn0, bn1, WALL_TOE_UP, 0.0)
                .merge(box(be1, be1 + WALL_T, bn0, bn1, WALL_TOE_UP, 0.0)), "#9e9e9e", 0.85,
                wall_props),
        *[element(sid, f"Struts level {sid[-1]}", "IfcMember", _struts(level), "#c0712f", 1.0,
                  {"Level_m": DATUM_LEVEL + level, "Section": "Steel tube 813 x 16",
                   "Spacing_m": 20.0})
          for sid, level in STRUT_LEVELS.items()],
        element("base_slab", "Base slab", "IfcSlab",
                box(be0, be1, bn0, bn1, FORMATION_UP - 1.5, FORMATION_UP), "#b5b5b5", 1.0,
                {"Thickness_m": 1.5, "Level_m": DATUM_LEVEL + FORMATION_UP}),
        element("dewatering_wells", "Dewatering wells", "IfcCivilElement",
                cylinder((-45.0, 0.0), 0.6, -35.0, 0.5, 8)
                .merge(cylinder((45.0, 0.0), 0.6, -35.0, 0.5, 8)), "#4a6f8c", 1.0,
                {"Description": "Deep wells lowering the head below formation"}),
        element("running_tunnel", "Operating running tunnel", "IfcTunnel",
                tube(tunnel_path, TUNNEL_R, 10), "#7f8c8d", 0.9,
                {"Diameter_m": 2 * TUNNEL_R, "AxisLevel_m": DATUM_LEVEL + TUNNEL_UP,
                 "Lining": "Precast segments", "Operating": True}),
        element("adjacent_building", "Adjacent building", "IfcBuilding",
                box(*BUILDING), "#d8cfc4", 0.9,
                {"Storeys": 6, "Foundation": "Shallow raft", "Height_m": BUILDING[5]}),
        element("site_office", "Site office", "IfcBuilding", box(110.0, 130.0, 35.0, 45.0, 0.0,
                                                                  3.5),
                "#e0e0e0", 1.0, {"Description": "Contractor office with thermometer"}),
    ]
    return bim_model(name, "metro_station", origin, DATUM_LEVEL, elements)
