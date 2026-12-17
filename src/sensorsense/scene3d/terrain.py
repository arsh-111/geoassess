"""Terrain grids: synthesis helpers shared by every asset type.

A ``Grid`` is a regular raster in local ENU metres; heights are ``up`` (metres above the
asset datum), stored row-major ``[north index][east index]`` with row 0 at ``north0``.
Everything here is plain numpy/scipy so it is deterministic and testable without Blender.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import numpy as np
from scipy import ndimage

Point2 = tuple[float, float]


@dataclass(frozen=True)
class Grid:
    east0: float
    north0: float
    step: float
    nx: int
    ny: int

    @classmethod
    def covering(cls, east: Sequence[float], north: Sequence[float], step: float) -> Grid:
        nx = int(round((east[1] - east[0]) / step)) + 1
        ny = int(round((north[1] - north[0]) / step)) + 1
        return cls(float(east[0]), float(north[0]), float(step), nx, ny)

    @property
    def east(self) -> np.ndarray:
        return self.east0 + self.step * np.arange(self.nx)

    @property
    def north(self) -> np.ndarray:
        return self.north0 + self.step * np.arange(self.ny)

    def mesh(self) -> tuple[np.ndarray, np.ndarray]:
        """(E, N) arrays of shape (ny, nx)."""
        return np.meshgrid(self.east, self.north)

    def to_json(self) -> dict:
        return {"east0": self.east0, "north0": self.north0, "step": self.step,
                "nx": self.nx, "ny": self.ny}


def smoothstep(edge0: float, edge1: float, x: np.ndarray | float) -> np.ndarray:
    t = np.clip((np.asarray(x, float) - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def inside_polygon(e: np.ndarray, n: np.ndarray, polygon: Sequence[Point2]) -> np.ndarray:
    """Even-odd point-in-polygon test, vectorised over the points."""
    inside = np.zeros(np.broadcast(e, n).shape, dtype=bool)
    pts = list(polygon)
    for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1], strict=True):
        if y0 == y1:
            continue
        crosses = (y0 > n) != (y1 > n)
        x_at = x0 + (n - y0) * (x1 - x0) / (y1 - y0)
        inside ^= crosses & (e < x_at)
    return inside


def distance_to(grid: Grid, polygons: Iterable[Sequence[Point2]] = (),
                points: Iterable[tuple[float, float, float]] = ()) -> np.ndarray:
    """Distance (m) from every node to the union of polygons and discs (e, n, radius)."""
    e, n = grid.mesh()
    mask = np.zeros((grid.ny, grid.nx), dtype=bool)
    for poly in polygons:
        mask |= inside_polygon(e, n, poly)
    for pe, pn, r in points:
        mask |= (e - pe) ** 2 + (n - pn) ** 2 <= r * r
    if not mask.any():
        return np.full(mask.shape, np.inf)
    return ndimage.distance_transform_edt(~mask) * grid.step


def polyline_distance(e: np.ndarray, n: np.ndarray, line: Sequence[Point2]
                      ) -> tuple[np.ndarray, np.ndarray]:
    """(distance to the polyline, chainage of the nearest point) for every point."""
    best = np.full(np.broadcast(e, n).shape, np.inf)
    chain = np.zeros_like(best)
    run = 0.0
    for (x0, y0), (x1, y1) in zip(line[:-1], line[1:], strict=True):
        dx, dy = x1 - x0, y1 - y0
        length = math.hypot(dx, dy)
        t = np.clip(((e - x0) * dx + (n - y0) * dy) / (length * length), 0.0, 1.0)
        d = np.hypot(e - (x0 + t * dx), n - (y0 + t * dy))
        better = d < best
        best = np.where(better, d, best)
        chain = np.where(better, run + t * length, chain)
        run += length
    return best, chain


def resample(line: Sequence[Point2], spacing: float) -> np.ndarray:
    """Points every ``spacing`` metres along a polyline (ends kept)."""
    pts = np.asarray(line, float)
    seg = np.hypot(*np.diff(pts, axis=0).T)
    s = np.concatenate([[0.0], np.cumsum(seg)])
    count = max(2, int(math.ceil(s[-1] / spacing)) + 1)
    t = np.linspace(0.0, s[-1], count)
    return np.column_stack([np.interp(t, s, pts[:, 0]), np.interp(t, s, pts[:, 1])])


def sample(heights: np.ndarray, grid: Grid, e: np.ndarray | float, n: np.ndarray | float
           ) -> np.ndarray:
    """Bilinear height at arbitrary points (clamped to the grid)."""
    fx = np.clip((np.asarray(e, float) - grid.east0) / grid.step, 0, grid.nx - 1.000001)
    fy = np.clip((np.asarray(n, float) - grid.north0) / grid.step, 0, grid.ny - 1.000001)
    ix, iy = np.floor(fx).astype(int), np.floor(fy).astype(int)
    tx, ty = fx - ix, fy - iy
    h00, h10 = heights[iy, ix], heights[iy, ix + 1]
    h01, h11 = heights[iy + 1, ix], heights[iy + 1, ix + 1]
    return (h00 * (1 - tx) + h10 * tx) * (1 - ty) + (h01 * (1 - tx) + h11 * tx) * ty


def slope_deg(heights: np.ndarray, grid: Grid) -> np.ndarray:
    gy, gx = np.gradient(heights, grid.step)
    return np.degrees(np.arctan(np.hypot(gx, gy)))


def carve_channel(heights: np.ndarray, grid: Grid, line: Sequence[Point2], *, bed: Sequence[float],
                  half_width: float, bank: float) -> tuple[np.ndarray, np.ndarray]:
    """Cut a channel whose bed follows ``bed`` (one level per polyline vertex, linear between).

    Inside ``half_width`` the ground is lowered to the bed; across the ``bank`` it blends back
    to the natural surface. Ground already below the bed is left alone. Returns (heights,
    channel weight 0..1 for texturing).
    """
    e, n = grid.mesh()
    d, chain = polyline_distance(e, n, line)
    pts = np.asarray(line, float)
    s = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(pts, axis=0).T))])
    bed_at = np.interp(chain, s, np.asarray(bed, float))
    w = 1.0 - smoothstep(half_width, half_width + bank, d)
    carved = np.where(w > 0, np.minimum(heights, heights * (1 - w) + bed_at * w), heights)
    return carved, w


def road_corridor(heights: np.ndarray, grid: Grid, line: Sequence[Point2], *,
                  half_width: float, shoulder: float, max_grade: float = 0.12,
                  smooth_m: float = 40.0, levels: Sequence[float] | None = None
                  ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Fit a road to the terrain: a smoothed, grade-limited profile, with the corridor cut or
    filled to it and side slopes blended back over the shoulder.

    Returns (heights, road weight 0..1, centreline points [e, n, up] every 2 m).
    """
    pts = resample(line, 2.0)
    if levels is None:
        z = sample(heights, grid, pts[:, 0], pts[:, 1])
        k = max(1, int(smooth_m / 2.0))
        z = ndimage.uniform_filter1d(z, size=2 * k + 1, mode="nearest")
    else:
        s_ctrl = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(np.asarray(line), axis=0).T))])
        s = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(pts, axis=0).T))])
        z = np.interp(s, s_ctrl, np.asarray(levels, float))
    # Grade limit: relax forward and backward until no step exceeds max_grade * 2 m.
    lim = max_grade * 2.0
    for _ in range(4):
        for i in range(1, len(z)):
            z[i] = np.clip(z[i], z[i - 1] - lim, z[i - 1] + lim)
        for i in range(len(z) - 2, -1, -1):
            z[i] = np.clip(z[i], z[i + 1] - lim, z[i + 1] + lim)
    e, n = grid.mesh()
    d, chain = polyline_distance(e, n, [tuple(p) for p in pts])
    s = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(pts, axis=0).T))])
    road_z = np.interp(chain, s, z)
    w = 1.0 - smoothstep(half_width, half_width + shoulder, d)
    out = heights * (1 - w) + road_z * w
    return out, (d <= half_width + 0.5 * shoulder).astype(float) * w, np.column_stack([pts, z])
