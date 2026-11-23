"""Builds the BIM element model (see package docstring)."""

from __future__ import annotations

import uuid
from functools import lru_cache

import numpy as np

from .. import data
from ..scenario import layout
from ..scenario.drivers import FOUNDATION_LEVEL, FULL_SUPPLY_LEVEL, MIN_OPERATING_LEVEL

IFC_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$"
GUID_NAMESPACE = uuid.UUID("6f1c3b52-9d0e-4a57-8a3e-1d2b5c7e9f10")
CORE_CREST_WIDTH = 4.0
CORE_SLOPE = 0.4               # clay core side slopes (horizontal : vertical)
STATIONS = np.linspace(0.0, layout.CREST_LENGTH, 57)


def ifc_guid(name: str) -> str:
    """Deterministic IFC GlobalId: a UUID encoded in IFC's 22-character base-64 form."""
    number = uuid.uuid5(GUID_NAMESPACE, name).int
    chars = []
    for _ in range(22):
        number, digit = divmod(number, 64)
        chars.append(IFC_ALPHABET[digit])
    return "".join(reversed(chars))


def to_enu(station: float, offset: float, elevation: float) -> list[float]:
    return [round(station - layout.CREST_LENGTH / 2, 3), round(offset, 3),
            round(elevation - FOUNDATION_LEVEL, 3)]


# --------------------------------------------------------------------------- mesh helpers
class Mesh:
    def __init__(self) -> None:
        self.positions: list[list[float]] = []
        self.indices: list[int] = []

    def vertex(self, p: list[float]) -> int:
        self.positions.append(p)
        return len(self.positions) - 1

    def quad(self, a: int, b: int, c: int, d: int) -> None:
        self.indices += [a, b, c, a, c, d]

    def to_json(self) -> dict:
        flat = [round(v, 3) for p in self.positions for v in p]
        return {"positions": flat, "indices": self.indices}


def loft(sections: list[list[list[float]]], closed: bool = True) -> Mesh:
    """Skin a sequence of cross-sections (same vertex count) into a surface."""
    mesh = Mesh()
    ids = [[mesh.vertex(p) for p in sec] for sec in sections]
    n = len(sections[0])
    for a, b in zip(ids[:-1], ids[1:], strict=True):
        for k in range(n if closed else n - 1):
            k2 = (k + 1) % n
            mesh.quad(a[k], a[k2], b[k2], b[k])
    return mesh


def box(e0: float, e1: float, n0: float, n1: float, u0: float, u1: float) -> Mesh:
    """Axis-aligned box in ENU coordinates."""
    mesh = Mesh()
    v = [mesh.vertex([e, n, u]) for u in (u0, u1) for n in (n0, n1) for e in (e0, e1)]
    for a, b, c, d in ((0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4),
                       (1, 5, 7, 3)):
        mesh.quad(v[a], v[b], v[c], v[d])
    return mesh


def terrain_level(east: float, north: float) -> float:
    """Valley terrain (elevation, m): U-shaped across the axis, gently falling downstream."""
    u = abs(east) / layout.VALLEY_HALF_WIDTH
    rise = (layout.CREST_LEVEL - FOUNDATION_LEVEL) * u ** 2.2
    return FOUNDATION_LEVEL + min(rise, 75.0) - 0.004 * north


# --------------------------------------------------------------------------- elements
def _embankment_sections(crest_width: float, us_slope: float, ds_slope: float,
                         top: float) -> list[list[list[float]]]:
    sections = []
    for st in STATIONS:
        base = layout.foundation_level_at(st)
        h = max(top - base, 0.0)
        sections.append([to_enu(st, -(crest_width / 2 + us_slope * h), base),
                         to_enu(st, -crest_width / 2, base + h),
                         to_enu(st, crest_width / 2, base + h),
                         to_enu(st, crest_width / 2 + ds_slope * h, base)])
    return sections


def embankment_volume() -> float:
    """Fill volume (m3) by the average-end-area method."""
    areas = []
    for st in STATIONS:
        h = layout.CREST_LEVEL - layout.foundation_level_at(st)
        bottom = layout.CREST_WIDTH + (layout.UPSTREAM_SLOPE + layout.DOWNSTREAM_SLOPE) * h
        areas.append((layout.CREST_WIDTH + bottom) / 2 * h)
    return float(np.trapezoid(areas, STATIONS))


def terrain_mesh(extent_e: float = 450.0, n_min: float = -650.0, n_max: float = 500.0,
                 step: float = 25.0) -> Mesh:
    es = np.arange(-extent_e, extent_e + step, step)
    ns = np.arange(n_min, n_max + step, step)
    mesh = Mesh()
    grid = [[mesh.vertex([float(e), float(n), round(terrain_level(e, n) - FOUNDATION_LEVEL, 2)])
             for e in es] for n in ns]
    for r in range(len(ns) - 1):
        for c in range(len(es) - 1):
            mesh.quad(grid[r][c], grid[r][c + 1], grid[r + 1][c + 1], grid[r + 1][c])
    return mesh


def _element(name: str, ifc_class: str, mesh: Mesh, color: str, opacity: float,
             properties: dict) -> dict:
    return {"id": name, "global_id": ifc_guid(name), "ifc_class": ifc_class,
            "color": color, "opacity": opacity, "properties": properties,
            "mesh": mesh.to_json()}


def _elements() -> list[dict]:
    st_mid = layout.CREST_LENGTH / 2
    spill_st = 395.0
    spill_base = layout.foundation_level_at(spill_st)
    toe_off = layout.section_toes(st_mid)[1]
    return [
        _element("terrain", "IfcGeographicElement", terrain_mesh(), "#9aa77f", 1.0,
                 {"Description": "Valley terrain (synthetic)"}),
        _element("embankment", "IfcEarthworksFill",
                 loft(_embankment_sections(layout.CREST_WIDTH, layout.UPSTREAM_SLOPE,
                                           layout.DOWNSTREAM_SLOPE, layout.CREST_LEVEL)),
                 "#c9b58f", 0.55,
                 {"Material": "Rockfill shells", "CrestLevel_m": layout.CREST_LEVEL,
                  "CrestLength_m": layout.CREST_LENGTH, "CrestWidth_m": layout.CREST_WIDTH,
                  "UpstreamSlope_HV": layout.UPSTREAM_SLOPE,
                  "DownstreamSlope_HV": layout.DOWNSTREAM_SLOPE,
                  "Volume_m3": round(embankment_volume(), -2)}),
        _element("core", "IfcEarthworksFill",
                 loft(_embankment_sections(CORE_CREST_WIDTH, CORE_SLOPE, CORE_SLOPE,
                                           layout.CREST_LEVEL - 2.0)),
                 "#8a6a4a", 0.6, {"Material": "Compacted clay core"}),
        _element("toe_drain", "IfcPipeSegment",
                 box(*[v - st_mid for v in (110.0, 310.0)], toe_off - 6, toe_off - 2,
                     0.0, 1.5), "#5d7b93", 1.0,
                 {"Description": "Downstream toe drain (gravel filter + perforated pipe)"}),
        _element("seepage_weir", "IfcFlowMeter", box(5, 13, 116, 122, 0.0, 1.8), "#4a90c2", 1.0,
                 {"Description": "V-notch weir measuring toe drain outflow"}),
        _element("spillway", "IfcCivilElement",
                 box(spill_st - 8 - st_mid, spill_st + 8 - st_mid, -15, 70,
                     spill_base - FOUNDATION_LEVEL, FULL_SUPPLY_LEVEL - FOUNDATION_LEVEL),
                 "#b8b8b8", 1.0, {"Material": "Reinforced concrete",
                                  "CrestLevel_m": FULL_SUPPLY_LEVEL}),
        _element("intake_tower", "IfcCivilElement",
                 box(150 - 4 - st_mid, 150 + 4 - st_mid, -154, -146,
                     layout.foundation_level_at(150) - FOUNDATION_LEVEL,
                     layout.CREST_LEVEL + 3 - FOUNDATION_LEVEL), "#a0a0a0", 1.0,
                 {"Material": "Reinforced concrete"}),
        _element("weather_station", "IfcCivilElement",
                 box(379 - st_mid, 381 - st_mid, 2, 4, layout.CREST_LEVEL - FOUNDATION_LEVEL,
                     layout.CREST_LEVEL + 3.5 - FOUNDATION_LEVEL), "#555555", 1.0,
                 {"Description": "Rain gauge and air temperature mast"}),
    ]


def _instruments() -> list[dict]:
    out = []
    for sid in data.list_sensor_ids():
        meta = data.sensor_meta(sid)
        loc = meta["location"]
        out.append({"id": sid, "global_id": ifc_guid(f"sensor:{sid}"), "ifc_class": "IfcSensor",
                    "host_element": meta["host_element"],
                    "host_global_id": ifc_guid(meta["host_element"]),
                    "position": to_enu(loc["station"], loc["offset"], loc["elevation"]),
                    "properties": {k: meta[k] for k in ("kind", "unit", "role", "description",
                                                         "zone", "alert_level")}
                    | {"Station_m": loc["station"], "Offset_m": loc["offset"],
                       "Elevation_m": loc["elevation"]}})
    return out


@lru_cache(maxsize=1)
def build_bim_model() -> dict:
    return {
        "project": {"name": layout.DAM_NAME, "global_id": ifc_guid("project"),
                    "schema": "IFC4X3-style element model (JSON)"},
        "site": {"origin": {"longitude": layout.ORIGIN_LON, "latitude": layout.ORIGIN_LAT,
                            "height": 0.0},
                 "datum_level": FOUNDATION_LEVEL,
                 "full_supply_level": FULL_SUPPLY_LEVEL,
                 "min_operating_level": MIN_OPERATING_LEVEL,
                 "crest_level": layout.CREST_LEVEL,
                 "reservoir_extent": {"east": [-450.0, 450.0], "north": [-650.0, 0.0]},
                 "upstream_slope": layout.UPSTREAM_SLOPE,
                 "crest_width": layout.CREST_WIDTH,
                 "frame": "local ENU metres; up = elevation - datum_level"},
        "elements": _elements(),
        "instruments": _instruments(),
    }
