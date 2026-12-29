"""The scene spec's parametric primitives (JSON dicts the Blender realiser understands).

Coordinates are local ENU metres (x = east, y = north, z = up above the asset datum). A
primitive may carry ``frame`` = {"origin": [e, n, u], "rotation_deg": a} (counter-clockwise
about up): its coordinates are then in that frame. ``layer`` is the output tileset
(``structure`` or ``vegetation``); ``material`` names an entry of the spec's material table.

    loft       closed rings of points along a path (embankment zones, walls)
    prism      a polygon in the x-y plane extruded between z0 and z1 (slabs, walls, rooms)
    extrude    a polygon in the y-z plane extruded along x between x0 and x1 (profiles)
    box        axis-aligned box (min, max)
    cylinder   vertical (or x/y) cylinder
    ribbon     a strip along a 3D polyline (roads, river water), optional thickness
    instances  copies of one shape or source model: rows [e, n, u, rx, ry, rz, scale]
"""

from __future__ import annotations

from collections.abc import Sequence

Vec3 = Sequence[float]


def _base(kind: str, pid: str, material: str | Sequence[str], layer: str, frame: dict | None,
          **extra) -> dict:
    out = {"type": kind, "id": pid, "material": material, "layer": layer, **extra}
    if frame:
        out["frame"] = frame
    return out


def frame(origin: Vec3, rotation_deg: float = 0.0) -> dict:
    return {"origin": [round(float(v), 3) for v in origin], "rotation_deg": rotation_deg}


def loft(pid: str, sections: Sequence[Sequence[Vec3]], material: str | Sequence[str], *,
         cap_material: str | None = None, layer: str = "structure", group: str | None = None
         ) -> dict:
    """``material`` may be a list: one per ring edge (edge i joins ring points i and i+1)."""
    return _base("loft", pid, material, layer, None,
                 sections=[[[round(float(v), 3) for v in p] for p in ring] for ring in sections],
                 cap_material=cap_material or (material if isinstance(material, str)
                                               else material[-1]),
                 group=group or pid)


def prism(pid: str, polygon: Sequence[Sequence[float]], z0: float, z1: float, material: str, *,
          layer: str = "structure", frame: dict | None = None, group: str | None = None) -> dict:
    return _base("prism", pid, material, layer, frame,
                 polygon=[[round(float(x), 3), round(float(y), 3)] for x, y in polygon],
                 z=[round(float(z0), 3), round(float(z1), 3)], group=group or pid)


def extrude(pid: str, profile: Sequence[Sequence[float]], x0: float, x1: float, material: str, *,
            layer: str = "structure", frame: dict | None = None, group: str | None = None
            ) -> dict:
    """``profile`` is a closed polygon of (y, z) points, extruded along x."""
    return _base("extrude", pid, material, layer, frame,
                 profile=[[round(float(y), 3), round(float(z), 3)] for y, z in profile],
                 x=[round(float(x0), 3), round(float(x1), 3)], group=group or pid)


def box(pid: str, lo: Vec3, hi: Vec3, material: str, *, layer: str = "structure",
        frame: dict | None = None, group: str | None = None, bevel: float = 0.0) -> dict:
    return _base("box", pid, material, layer, frame,
                 min=[round(float(v), 3) for v in lo], max=[round(float(v), 3) for v in hi],
                 bevel=bevel, group=group or pid)


def cylinder(pid: str, base: Vec3, radius: float, height: float, material: str, *,
             axis: str = "z", segments: int = 16, layer: str = "structure",
             frame: dict | None = None, group: str | None = None) -> dict:
    return _base("cylinder", pid, material, layer, frame,
                 base=[round(float(v), 3) for v in base], radius=radius, height=height,
                 axis=axis, segments=segments, group=group or pid)


def ribbon(pid: str, points: Sequence[Vec3], width: float, material: str, *,
           thickness: float = 0.0, layer: str = "structure", group: str | None = None,
           uv_scale: float | None = None) -> dict:
    return _base("ribbon", pid, material, layer, None,
                 points=[[round(float(v), 3) for v in p] for p in points], width=width,
                 thickness=thickness, group=group or pid, uv_scale=uv_scale)


def instances(pid: str, shape: dict | str, rows: Sequence[Sequence[float]], *,
              layer: str = "structure", group: str | None = None) -> dict:
    """``shape``: a primitive dict (built once at the origin) or a source model id."""
    return {"type": "instances", "id": pid, "layer": layer, "group": group or pid,
            "shape": shape,
            "rows": [[round(float(v), 4) for v in r] for r in rows]}


def mesh(pid: str, positions: Sequence[float], indices: Sequence[int], material: str, *,
         layer: str = "structure", group: str | None = None) -> dict:
    """A triangle mesh taken as-is (design geometry from a BIM element)."""
    return {"type": "mesh", "id": pid, "material": material, "layer": layer,
            "group": group or pid, "positions": [round(float(v), 3) for v in positions],
            "indices": [int(i) for i in indices]}
