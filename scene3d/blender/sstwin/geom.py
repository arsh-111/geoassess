"""Spec primitives -> triangle/quad soups (numpy only, no bpy), with metric UVs.

Every builder returns ``Part(verts, faces, uv, mats)``: verts (n, 3) local ENU metres, faces a
list of vertex-index lists with outward winding, uv (n, 2) in metres (divided by the
material's ``scale_m`` when the Blender mesh is made) and one material name per face.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np


@dataclass
class Part:
    verts: list = field(default_factory=list)
    faces: list = field(default_factory=list)
    uv: list = field(default_factory=list)
    mats: list = field(default_factory=list)

    def add(self, verts, faces, uv, mat) -> None:
        base = sum(len(v) for v in self.verts)
        self.verts.append(np.asarray(verts, float).reshape(-1, 3))
        self.uv.append(np.asarray(uv, float).reshape(-1, 2))
        for k, f in enumerate(faces):
            self.faces.append([i + base for i in f])
            self.mats.append(mat if isinstance(mat, str) else mat[k])

    def extend(self, other: Part) -> None:
        if other.verts:
            self.add(np.concatenate(other.verts), other.faces, np.concatenate(other.uv), other.mats)

    @property
    def V(self) -> np.ndarray:
        return np.concatenate(self.verts) if self.verts else np.zeros((0, 3))

    @property
    def UV(self) -> np.ndarray:
        return np.concatenate(self.uv) if self.uv else np.zeros((0, 2))


def _frame(points: np.ndarray, frame: dict | None) -> np.ndarray:
    if not frame:
        return points
    a = math.radians(frame.get("rotation_deg", 0.0))
    c, s = math.cos(a), math.sin(a)
    rot = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])
    return points @ rot.T + np.asarray(frame["origin"], float)


def _signed_area(poly: np.ndarray) -> float:
    x, y = poly[:, 0], poly[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(np.roll(x, -1), y))


def _plane_uv(points: np.ndarray, normal: np.ndarray) -> np.ndarray:
    """Project onto the two axes most perpendicular to ``normal``."""
    k = int(np.argmax(np.abs(normal)))
    axes = [i for i in range(3) if i != k]
    return points[:, axes]


def _cap(part: Part, ring: np.ndarray, outward: np.ndarray, mat: str) -> None:
    n = np.cross(ring[1] - ring[0], ring[2] - ring[0]) if len(ring) >= 3 else outward
    newell = np.zeros(3)
    for p, q in zip(ring, np.roll(ring, -1, axis=0), strict=True):
        newell += np.cross(p, q)
    order = list(range(len(ring))) if np.dot(newell if np.any(newell) else n, outward) >= 0 \
        else list(range(len(ring)))[::-1]
    part.add(ring, [order], _plane_uv(ring, outward), mat)


def loft(p: dict) -> Part:
    rings = np.asarray(p["sections"], float)              # (S, R, 3)
    S, R = rings.shape[:2]
    mats = p["material"] if isinstance(p["material"], list) else [p["material"]] * R
    cent = rings.mean(axis=1)
    path = cent[-1] - cent[0]
    path /= np.linalg.norm(path) or 1.0
    s = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(cent, axis=0), axis=1))])
    newell = np.zeros(3)
    for a, b in zip(rings[0], np.roll(rings[0], -1, axis=0), strict=True):
        newell += np.cross(a, b)
    flip = np.dot(newell, path) > 0
    part = Part()
    run = np.zeros(S)                                       # distance around each ring so far
    for k in range(R):
        a, b = rings[:, k], rings[:, (k + 1) % R]
        seg = np.linalg.norm(b - a, axis=1)
        verts = np.concatenate([a, b])
        uv = np.concatenate([np.column_stack([s, run]), np.column_stack([s, run + seg])])
        faces = []
        for i in range(S - 1):
            q = [i, i + 1, S + i + 1, S + i]
            faces.append(q[::-1] if flip else q)
        part.add(verts, faces, uv, mats[k])
        run = run + seg
    cap = p.get("cap_material") or mats[-1]
    _cap(part, rings[0], -path, cap)
    _cap(part, rings[-1], path, cap)
    return part


def prism(p: dict) -> Part:
    poly = np.asarray(p["polygon"], float)
    if _signed_area(poly) < 0:
        poly = poly[::-1]
    z0, z1 = p["z"]
    n = len(poly)
    bottom = np.column_stack([poly, np.full(n, z0)])
    top = np.column_stack([poly, np.full(n, z1)])
    part = Part()
    part.add(top, [list(range(n))], poly, p["material"])
    part.add(bottom, [list(range(n))[::-1]], poly, p["material"])
    run = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(np.vstack([poly, poly[:1]]),
                                                                    axis=0), axis=1))])
    for k in range(n):
        a, b = poly[k], poly[(k + 1) % n]
        verts = [[*a, z0], [*b, z0], [*b, z1], [*a, z1]]
        uv = [[run[k], z0], [run[k + 1], z0], [run[k + 1], z1], [run[k], z1]]
        part.add(verts, [[0, 1, 2, 3]], uv, p["material"])
    return _framed(part, p)


def extrude(p: dict) -> Part:
    prof = np.asarray(p["profile"], float)                  # (y, z)
    if _signed_area(prof) < 0:
        prof = prof[::-1]
    x0, x1 = p["x"]
    n = len(prof)
    part = Part()
    end = np.column_stack([np.full(n, x1), prof])
    start = np.column_stack([np.full(n, x0), prof])
    part.add(end, [list(range(n))], prof, p["material"])
    part.add(start, [list(range(n))[::-1]], prof, p["material"])
    run = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(np.vstack([prof, prof[:1]]),
                                                                    axis=0), axis=1))])
    for k in range(n):
        a, b = prof[k], prof[(k + 1) % n]
        verts = [[x0, *a], [x0, *b], [x1, *b], [x1, *a]]
        uv = [[x0, run[k]], [x0, run[k + 1]], [x1, run[k + 1]], [x1, run[k]]]
        part.add(verts, [[0, 1, 2, 3]], uv, p["material"])
    return _framed(part, p)


_BOX_FACES = [  # (corner indices of the 8 box corners, uv axes)
    ([0, 3, 2, 1], (0, 1)), ([4, 5, 6, 7], (0, 1)),       # bottom, top
    ([0, 1, 5, 4], (0, 2)), ([2, 3, 7, 6], (0, 2)),       # south, north
    ([1, 2, 6, 5], (1, 2)), ([3, 0, 4, 7], (1, 2)),       # east, west
]


def box(p: dict) -> Part:
    lo, hi = np.asarray(p["min"], float), np.asarray(p["max"], float)
    c = np.array([[lo[0], lo[1], lo[2]], [hi[0], lo[1], lo[2]], [hi[0], hi[1], lo[2]],
                  [lo[0], hi[1], lo[2]], [lo[0], lo[1], hi[2]], [hi[0], lo[1], hi[2]],
                  [hi[0], hi[1], hi[2]], [lo[0], hi[1], hi[2]]])
    part = Part()
    for idx, axes in _BOX_FACES:
        v = c[idx]
        part.add(v, [[0, 1, 2, 3]], v[:, list(axes)], p["material"])
    return _framed(part, p)


def cylinder(p: dict) -> Part:
    seg = int(p.get("segments", 16))
    r, h = float(p["radius"]), float(p["height"])
    a = np.linspace(0, 2 * math.pi, seg + 1)
    ring = np.column_stack([r * np.cos(a), r * np.sin(a)])
    bottom = np.column_stack([ring, np.zeros(seg + 1)])
    top = np.column_stack([ring, np.full(seg + 1, h)])
    part = Part()
    verts = np.concatenate([bottom, top])
    uv = np.concatenate([np.column_stack([a * r, np.zeros(seg + 1)]),
                         np.column_stack([a * r, np.full(seg + 1, h)])])
    faces = [[i, i + 1, seg + 2 + i, seg + 1 + i] for i in range(seg)]
    part.add(verts, faces, uv, p["material"])
    part.add(top[:-1], [list(range(seg))], ring[:-1], p["material"])
    part.add(bottom[:-1], [list(range(seg))[::-1]], ring[:-1], p["material"])
    v = part.V
    if p.get("axis", "z") == "x":
        v = v[:, [2, 1, 0]] * [1, 1, 1]
        part = _replace_verts(part, v, flip=True)
    elif p.get("axis", "z") == "y":
        v = v[:, [0, 2, 1]]
        part = _replace_verts(part, v, flip=True)
    part = _replace_verts(part, part.V + np.asarray(p["base"], float))
    return _framed(part, p)


def ribbon(p: dict) -> Part:
    pts = np.asarray(p["points"], float)
    w = float(p["width"]) / 2
    d = np.gradient(pts[:, :2], axis=0)
    d /= np.linalg.norm(d, axis=1, keepdims=True) + 1e-12
    left = np.column_stack([-d[:, 1], d[:, 0]])
    L = np.column_stack([pts[:, :2] + w * left, pts[:, 2]])
    R = np.column_stack([pts[:, :2] - w * left, pts[:, 2]])
    s = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(pts[:, :2], axis=0), axis=1))])
    n = len(pts)
    verts = np.concatenate([L, R])
    uv = np.concatenate([np.column_stack([np.full(n, -w), s]), np.column_stack([np.full(n, w), s])])
    faces = [[i, n + i, n + i + 1, i + 1] for i in range(n - 1)]
    part = Part()
    part.add(verts, faces, uv, p["material"])
    return part


def _replace_verts(part: Part, verts: np.ndarray, flip: bool = False) -> Part:
    out = Part(verts=[verts], faces=[f[::-1] if flip else f for f in part.faces],
               uv=[part.UV], mats=list(part.mats))
    return out


def _framed(part: Part, p: dict) -> Part:
    if not p.get("frame"):
        return part
    return _replace_verts(part, _frame(part.V, p["frame"]))


BUILDERS = {"loft": loft, "prism": prism, "extrude": extrude, "box": box,
            "cylinder": cylinder, "ribbon": ribbon}


def build(p: dict) -> Part:
    return BUILDERS[p["type"]](p)


def instance_matrix(row) -> np.ndarray:
    """Row [e, n, u, rx, ry, rz, scale] -> 4x4: heading (rz) first, then tilts in the world
    frame, then translation."""
    e, n, u, rx, ry, rz, s = (float(v) for v in row[:7])
    cx, sx, cy, sy, cz, sz = math.cos(rx), math.sin(rx), math.cos(ry), math.sin(ry), \
        math.cos(rz), math.sin(rz)
    Rx = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    Ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    Rz = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
    M = np.eye(4)
    M[:3, :3] = Rx @ Ry @ Rz * s
    M[:3, 3] = (e, n, u)
    return M


def mesh(p: dict) -> Part:
    """Unshared triangles (flat faces) with box-projected metric UVs."""
    v = np.asarray(p["positions"], float).reshape(-1, 3)
    tri = np.asarray(p["indices"], int).reshape(-1, 3)
    corners = v[tri]                                        # (T, 3, 3)
    n = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    k = np.argmax(np.abs(n), axis=1)                        # dominant normal axis
    axes = np.array([[1, 2], [0, 2], [0, 1]])[k]            # project on the other two
    uv = np.take_along_axis(corners, axes[:, None, :].repeat(3, 1), axis=2)
    part = Part()
    part.add(corners.reshape(-1, 3), np.arange(len(tri) * 3).reshape(-1, 3).tolist(),
             uv.reshape(-1, 2), p["material"])
    return part


BUILDERS["mesh"] = mesh
