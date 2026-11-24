"""Mesh helpers and the BimModel envelope shared by every asset's BIM generator.

All coordinates are local East-North-Up metres around the asset origin; ``up = 0`` is the
asset's ``datum_level``. Output dicts validate against ``contracts.schemas.BimModel``.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Callable, Iterable

import numpy as np

IFC_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$"
GUID_NAMESPACE = uuid.UUID("6f1c3b52-9d0e-4a57-8a3e-1d2b5c7e9f10")
SCHEMA_NAME = "IFC4X3-style element model (JSON)"


def ifc_guid(name: str) -> str:
    """Deterministic IFC GlobalId: a UUID encoded in IFC's 22-character base-64 form."""
    number = uuid.uuid5(GUID_NAMESPACE, name).int
    chars = []
    for _ in range(22):
        number, digit = divmod(number, 64)
        chars.append(IFC_ALPHABET[digit])
    return "".join(reversed(chars))


class Mesh:
    def __init__(self) -> None:
        self.positions: list[list[float]] = []
        self.indices: list[int] = []

    def vertex(self, p: list[float]) -> int:
        self.positions.append(p)
        return len(self.positions) - 1

    def quad(self, a: int, b: int, c: int, d: int) -> None:
        self.indices += [a, b, c, a, c, d]

    def tri(self, a: int, b: int, c: int) -> None:
        self.indices += [a, b, c]

    def merge(self, other: Mesh) -> Mesh:
        offset = len(self.positions)
        self.positions += other.positions
        self.indices += [i + offset for i in other.indices]
        return self

    @property
    def triangles(self) -> int:
        return len(self.indices) // 3

    def to_json(self) -> dict:
        flat = [round(v, 3) for p in self.positions for v in p]
        return {"positions": flat, "indices": list(self.indices)}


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


def oriented_box(center: tuple[float, float], length: float, width: float, u0: float,
                 u1: float, heading_deg: float = 0.0) -> Mesh:
    """Box of ``length`` along ``heading`` (degrees from east, counter-clockwise)."""
    mesh = box(-length / 2, length / 2, -width / 2, width / 2, u0, u1)
    c, s = math.cos(math.radians(heading_deg)), math.sin(math.radians(heading_deg))
    mesh.positions = [[center[0] + c * e - s * n, center[1] + s * e + c * n, u]
                      for e, n, u in mesh.positions]
    return mesh


def cylinder(center: tuple[float, float], radius: float, u0: float, u1: float,
             segments: int = 12) -> Mesh:
    """Vertical prism approximating a cylinder (towers, shafts, wells)."""
    ring = [(center[0] + radius * math.cos(2 * math.pi * k / segments),
             center[1] + radius * math.sin(2 * math.pi * k / segments)) for k in range(segments)]
    return prism(ring, u0, u1)


def prism(polygon: list[tuple[float, float]], u0: float, u1: float) -> Mesh:
    """Vertical extrusion of a convex (or star-shaped) polygon with fan-triangulated caps."""
    mesh = Mesh()
    bottom = [mesh.vertex([e, n, u0]) for e, n in polygon]
    top = [mesh.vertex([e, n, u1]) for e, n in polygon]
    k = len(polygon)
    for i in range(k):
        j = (i + 1) % k
        mesh.quad(bottom[i], bottom[j], top[j], top[i])
    for i in range(1, k - 1):
        mesh.tri(top[0], top[i], top[i + 1])
        mesh.tri(bottom[0], bottom[i + 1], bottom[i])
    return mesh


def tube(path: list[tuple[float, float, float]], radius: float, segments: int = 8) -> Mesh:
    """Horizontal-ish tube along a polyline (tunnels, pipes); cross-section in the vertical
    plane perpendicular to each segment."""
    sections = []
    for i, p in enumerate(path):
        q = path[min(i + 1, len(path) - 1)] if i < len(path) - 1 else p
        r = path[i - 1] if i > 0 else p
        de, dn = (q[0] - r[0]), (q[1] - r[1])
        norm = math.hypot(de, dn) or 1.0
        se, sn = -dn / norm, de / norm   # sideways unit vector
        sec = []
        for k in range(segments):
            a = 2 * math.pi * k / segments
            sec.append([p[0] + radius * math.cos(a) * se, p[1] + radius * math.cos(a) * sn,
                        p[2] + radius * math.sin(a)])
        sections.append(sec)
    return loft(sections)


def grid_surface(height: Callable[[float, float], float], e_range: tuple[float, float],
                 n_range: tuple[float, float], step: float) -> Mesh:
    """Height-field surface (terrain, pavement top) sampled on a regular grid."""
    es = np.arange(e_range[0], e_range[1] + step / 2, step)
    ns = np.arange(n_range[0], n_range[1] + step / 2, step)
    mesh = Mesh()
    grid = [[mesh.vertex([float(e), float(n), round(float(height(e, n)), 2)]) for e in es]
            for n in ns]
    for r in range(len(ns) - 1):
        for c in range(len(es) - 1):
            mesh.quad(grid[r][c], grid[r][c + 1], grid[r + 1][c + 1], grid[r + 1][c])
    return mesh


def element(element_id: str, name: str, ifc_class: str, mesh: Mesh | None, color: str,
            opacity: float, properties: dict, pickable: bool = True,
            water_surface: dict | None = None) -> dict:
    return {"id": element_id, "global_id": ifc_guid(element_id), "ifc_class": ifc_class,
            "name": name, "color": color, "opacity": opacity, "pickable": pickable,
            "properties": properties,
            "mesh": mesh.to_json() if mesh is not None else None,
            "water_surface": water_surface}


def water_element(element_id: str, name: str, polygon: Iterable[tuple[float, float]],
                  level_sensor: str, datum_level: float, properties: dict,
                  color: str = "#3d7fb8", opacity: float = 0.6) -> dict:
    return element(element_id, name, "IfcGeographicElement", None, color, opacity,
                   {"PredefinedType": "WATERBODY"} | properties, pickable=False,
                   water_surface={"polygon": [(round(e, 2), round(n, 2)) for e, n in polygon],
                                  "level_sensor": level_sensor, "datum_level": datum_level})


def bim_model(project_name: str, asset_key: str, origin: tuple[float, float, float],
              datum_level: float, elements: list[dict]) -> dict:
    lon, lat, height = origin
    return {"project": {"name": project_name, "global_id": ifc_guid(f"project:{asset_key}"),
                        "schema_name": SCHEMA_NAME},
            "site": {"origin": {"longitude": lon, "latitude": lat, "height": height},
                     "datum_level": datum_level, "frame": "local-enu-m"},
            "elements": elements}


def model_extent(model: dict) -> dict[str, tuple[float, float]]:
    """Bounding box of every mesh vertex and water-surface polygon (local metres)."""
    es, ns, us = [], [], []
    for el in model["elements"]:
        if el.get("mesh"):
            pos = el["mesh"]["positions"]
            es += pos[0::3]
            ns += pos[1::3]
            us += pos[2::3]
        if el.get("water_surface"):
            for e, n in el["water_surface"]["polygon"]:
                es.append(e)
                ns.append(n)
    return {"east": (min(es), max(es)), "north": (min(ns), max(ns)), "up": (min(us), max(us))}


def triangle_count(model: dict) -> int:
    return sum(len(el["mesh"]["indices"]) // 3 for el in model["elements"] if el.get("mesh"))
