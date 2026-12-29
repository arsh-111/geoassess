"""Contour slices of the demo sites for the landing page's 3D model.

    PYTHONPATH=src python frontend/scripts/build_site_contours.py

Reads the same terrain, BIM meshes and instrument positions as the app (scene3d and scenario
templates) and writes src/features/landing/sites.json: for each site a stack of closed SVG
paths, bottom to top. Rerun it when a template's geometry changes.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from sensorsense.scenario.registry import get_template
from sensorsense.scene3d import config, spec
from sensorsense.scene3d.adapters import get_adapter
from sensorsense.scene3d.terrain import Grid, sample

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "frontend/src/features/landing/sites.json"
SHEET = 1000          # drawing units along the longer side
SKIP = {"terrain", "foundation", "clay_stratum", "soft_clay", "sand_fill", "dewatering_wells",
        "monitoring_bore", "groundwater_bore", "ip01_casing", "running_tunnel"}

# extent [e0, e1, n0, n1] in m, lift = drawn height of the full stack, levels in m (local up)
SITES = {
    "dam": dict(box=(-420, 420, -400, 300), step=4, lift=260, water=36.0,
                levels=[-2, 6, 14, 22, 30, 38, 45, 54, 64, 76, 90]),
    "mine": dict(box=(-420, 420, -310, 310), step=4, lift=230,
                 levels=[-131, -118, -105, -92, -79, -66, -53, -40, -27, -14, -4]),
    "lake": dict(box=(-540, 380, -330, 180), step=4, lift=170, water=4.0,
                 levels=[-5.5, -3, -0.5, 2, 4.5, 6.5, 11, 16, 21]),
    "metro_station": dict(box=(-150, 150, -90, 90), step=1, lift=300,
                          levels=[-26, -21, -17, -13, -10, -7, -4, -1, 5, 10, 15, 19.9]),
    "airport": dict(box=(-1000, 1000, -330, 560), step=4, lift=110,
                    levels=[-6, -3, 1, 6, 11, 14.9]),
}


def rasterise(h: np.ndarray, grid: Grid, mesh: dict, op) -> None:
    """Combine the mesh's height into ``h`` in place (op: np.maximum or np.minimum)."""
    p = np.asarray(mesh["positions"], float).reshape(-1, 3)
    e, n = grid.mesh()
    for tri in np.asarray(mesh["indices"], int).reshape(-1, 3):
        a, b, c = p[tri]
        det = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
        if abs(det) < 1e-9:
            continue
        i0, j0 = np.floor((p[tri, :2].min(0) - (grid.east0, grid.north0)) / grid.step).astype(int)
        i1, j1 = np.ceil((p[tri, :2].max(0) - (grid.east0, grid.north0)) / grid.step).astype(int)
        s = np.s_[max(j0, 0):j1 + 1, max(i0, 0):i1 + 1]
        if j1 < 0 or i1 < 0 or not h[s].size:
            continue
        u = ((b[1] - c[1]) * (e[s] - c[0]) + (c[0] - b[0]) * (n[s] - c[1])) / det
        v = ((c[1] - a[1]) * (e[s] - c[0]) + (a[0] - c[0]) * (n[s] - c[1])) / det
        inside = (u >= -1e-9) & (v >= -1e-9) & (u + v <= 1 + 1e-9)
        z = u * a[2] + v * b[2] + (1 - u - v) * c[2]
        h[s] = np.where(inside, op(h[s], z), h[s])


def contours(f: np.ndarray) -> list[np.ndarray]:
    """Closed loops (k, 2) of f = 0 in grid indices (x, y); the sheet edge closes open ones."""
    f = np.pad(f, 1, constant_values=-1e-3)
    f = np.where(f == 0, 1e-9, f)
    nxt: dict[tuple, list[tuple]] = {}

    def cut(j0, i0, j1, i1):
        t = f[j0, i0] / (f[j0, i0] - f[j1, i1])
        return (round(i0 + t * (i1 - i0) - 1, 4), round(j0 + t * (j1 - j0) - 1, 4))

    pos = f > 0
    mixed = np.argwhere((pos[:-1, :-1] != pos[1:, 1:]) | (pos[:-1, 1:] != pos[1:, :-1])
                        | (pos[:-1, :-1] != pos[:-1, 1:]))
    for j, i in mixed:
        ring = [(j, i), (j, i + 1), (j + 1, i + 1), (j + 1, i)]
        # directed so that the positive side is always on the same hand
        enter, leave = [], []
        for k in range(4):
            p, q = ring[k], ring[(k + 1) % 4]
            if pos[p] and not pos[q]:
                leave.append(cut(*p, *q))
            elif pos[q] and not pos[p]:
                enter.append(cut(*q, *p))
        for a, b in zip(leave, enter if len(enter) < 2 else enter[::-1], strict=True):
            nxt.setdefault(a, []).append(b)
    loops = []
    while nxt:
        start = next(iter(nxt))
        loop, cur = [start], start
        while cur in nxt:
            follow = nxt[cur]
            step = follow.pop()
            if not follow:
                del nxt[cur]
            cur = step
            if cur == start:
                break
            loop.append(cur)
        loops.append(np.array(loop))
    return loops


def simplify(p: np.ndarray, tol: float) -> np.ndarray:
    """Douglas-Peucker on an open polyline."""
    if len(p) < 3:
        return p
    a, b = p[0], p[-1]
    d = b - a
    length = np.hypot(*d)
    off = (np.hypot(*(p - a).T) if length < 1e-9
           else np.abs(d[0] * (p[:, 1] - a[1]) - d[1] * (p[:, 0] - a[0])) / length)
    k = int(off.argmax())
    if off[k] <= tol:
        return np.array([a, b])
    return np.vstack([simplify(p[:k + 1], tol)[:-1], simplify(p[k:], tol)])


def path(f: np.ndarray, unit: float, height: float) -> str:
    out = []
    for loop in contours(f):
        q = np.clip(loop, 0, [f.shape[1] - 1, f.shape[0] - 1]) * unit
        q[:, 1] = height - q[:, 1]                    # north up on the sheet
        x, y = q.T
        if abs(np.dot(x, np.roll(y, 1)) - np.dot(y, np.roll(x, 1))) / 2 < 60:
            continue
        q = np.round(simplify(np.vstack([q, q[:1]]), 0.9)[:-1]).astype(int)
        if len(q) > 2:
            out.append("M" + "L".join(f"{a} {b}" for a, b in q) + "Z")
    return "".join(out)


def site(kind: str, box, step, lift, levels, water=None) -> dict:
    cfg = config.load(ROOT / f"scene3d/configs/{kind}.json")
    tpl = get_template(kind)
    model = tpl.build_bim(kind, (0.0, 0.0, 0.0))
    full, ground, _ = spec.terrain(cfg, get_adapter(kind)(cfg.model_dump()))
    grid = Grid.covering(box[:2], box[2:], step)
    e, n = grid.mesh()
    h = sample(ground, full, e, n)
    if kind == "metro_station":                       # the excavated station box is a void
        h[(np.abs(e) < 90) & (np.abs(n) < 12)] = -25.0
    if kind == "airport":                             # flat ground: drop the fine undulation
        h[:] = 0.0
    for el in model["elements"]:
        if el.get("mesh") and el["id"] not in SKIP and not el["id"].startswith(
                ("struts", "diaphragm")):
            mesh = el["mesh"]
            if el["ifc_class"] == "IfcPavement":      # flush with the ground: raise to show it
                mesh = {**mesh, "positions": np.asarray(mesh["positions"], float).reshape(-1, 3)
                        + (0, 0, 2)}
            rasterise(h, grid, mesh, np.maximum)
    unit = SHEET / (max(grid.nx, grid.ny) - 1)
    height = (grid.ny - 1) * unit
    lo, hi = levels[0], levels[-1]
    z_of = lambda up: round((up - lo) / (hi - lo) * lift, 1)     # noqa: E731
    # the running tunnel (n = -30 m, 21 to 15 m deep) cuts through the slices at its depth
    bored = (np.abs(n + 30) < 3) if kind == "metro_station" else np.zeros(h.shape, bool)
    layers = [{"z": z_of(lv), "d": path(np.where(bored & (-21 <= lv <= -15), -1.0, h - lv),
                                        unit, height)} for lv in levels]
    layers[0]["d"] = f"M0 0H{SHEET}V{round(height)}H0Z"           # the base sheet is whole
    if water is not None:
        poly = next(el["water_surface"]["polygon"] for el in model["elements"]
                    if el.get("water_surface"))
        n_max = max(p[1] for p in poly)
        wet = np.where(n < n_max, water - h, -1e-3)
        layers.append({"z": z_of(water), "d": path(wet, unit, height), "water": True})
    layers = sorted((ly for ly in layers if ly["d"]), key=lambda ly: ly["z"])
    pins = []
    # the dam template predates instruments()
    for s in (tpl.sensor_definitions() if kind == "dam" else tpl.instruments()):
        pe, pn, _ = s.position
        if box[0] <= pe <= box[1] and box[2] <= pn <= box[3]:
            # stand on the highest slice at or below the surface there
            surface = float(sample(h, grid, pe, pn))
            stand = max((lv for lv in levels if lv <= surface), default=lo)
            pins.append([round((pe - box[0]) / step * unit),
                         round(height - (pn - box[2]) / step * unit), z_of(stand)])
    return {"height": round(height), "lift": lift, "layers": layers, "pins": pins}


def main() -> None:
    data = {kind: site(kind, **kw) for kind, kw in SITES.items()}
    OUT.write_text(json.dumps(data, separators=(",", ":")) + "\n", "utf-8")
    for k, v in data.items():
        print(k, v["height"], len(v["layers"]), "layers", len(v["pins"]), "pins",
              sum(len(ly["d"]) for ly in v["layers"]), "chars")


if __name__ == "__main__":
    main()
