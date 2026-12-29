"""Resolve a scene config into the explicit spec the Blender realiser builds.

    config (what to build)  +  adapter Site (engineering truth of the template)
        -> spec.json + binary rasters (heights, masks, strata) + scatter rows

The spec is plain data: no Blender code decides where anything goes, so placement is
deterministic, reviewable and unit-tested here.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import numpy as np
from scipy import ndimage

from . import prims as P
from .adapters import Site, get_adapter
from .config import SceneConfig
from .noise import fbm
from .sources import SOURCES
from .terrain import (
    Grid,
    carve_channel,
    distance_to,
    inside_polygon,
    resample,
    road_corridor,
    sample,
    slope_deg,
    smoothstep,
)

SPEC_VERSION = 1


def terrain(cfg: SceneConfig, site: Site) -> tuple[Grid, np.ndarray, dict]:
    """Heights (ny, nx) and the weights of channels/roads/cuts, in build order:
    natural ground -> ranges -> faded detail -> channels and cuts -> roads."""
    t = cfg.terrain
    grid = Grid.covering(cfg.extent.east, cfg.extent.north, t.step_m)
    e, n = grid.mesh()
    natural = site.natural(e, n)
    h = natural.copy()
    dist = distance_to(grid, site.protected, site.protected_points)
    fade = smoothstep(t.detail.fade_inner_m, t.detail.fade_outer_m, dist)
    if t.ranges:
        r = t.ranges
        ridge = fbm(e, n, seed=t.detail.seed + 7, wavelength=r.wavelength_m, ridged=True)
        h += fade * r.height_m * smoothstep(r.start_m, r.end_m, np.abs(e)) * (0.45 + 0.55 * ridge)
    d = t.detail
    # Flatter on the valley floor (no islands in the reservoir), full relief on the slopes.
    relief = 0.12 + 0.88 * smoothstep(4.0, 36.0, natural + 0.004 * n)
    noise = (d.amplitude_m * fbm(e, n, seed=d.seed, wavelength=d.wavelength_m)
             + d.ridge_amplitude_m * (fbm(e, n, seed=d.seed + 3, wavelength=d.ridge_wavelength_m,
                                          ridged=True) - 0.4))
    h += noise * fade * relief
    weights: dict[str, np.ndarray] = {}
    for ch in site.channels:
        h, w = carve_channel(h, grid, ch["line"], bed=ch["bed"], half_width=ch["half_width"],
                             bank=ch["bank"])
        weights[ch["id"]] = w
    roads = {}
    for rd in site.roads:
        levels = None
        if rd.get("start_level") is not None:
            # pin the first vertex (where the road leaves the crest), follow the ground after
            pts = np.asarray(rd["line"], float)
            levels = list(sample(h, grid, pts[:, 0], pts[:, 1]))
            levels[0] = rd["start_level"]
        h, w, centre = road_corridor(h, grid, rd["line"], half_width=rd["half_width"],
                                     shoulder=rd["shoulder"], levels=levels)
        weights[rd["id"]] = w
        roads[rd["id"]] = centre
    return grid, h, {"weights": weights, "roads": roads, "natural": natural, "fade": fade}


def masks(cfg: SceneConfig, site: Site, grid: Grid, h: np.ndarray, extra: dict) -> np.ndarray:
    """RGBA uint8 per node: R drawdown band, G permanently submerged, B channel bed,
    A disturbed ground (roads, cuts, platforms)."""
    e, n = grid.mesh()
    lv = site.levels
    region = inside_polygon(e, n, site.reservoir_region) if site.reservoir_region else \
        np.zeros(h.shape, bool)
    lo, hi = lv.get("min_operating", 0.0), lv.get("full_supply", 0.0)
    wet = smoothstep(lo - 3.0, lo, h)
    drawdown = region * wet * (1 - smoothstep(hi + 0.8, hi + 2.2, h))
    submerged = region * (1 - wet)
    w = extra["weights"]
    kinds = {c["id"]: c.get("kind", "channel") for c in site.channels}
    channel = np.zeros(h.shape)
    disturbed = np.zeros(h.shape)
    for cid, wt in w.items():
        if kinds.get(cid) == "channel":
            channel = np.maximum(channel, wt)
        else:                                   # roads and excavations
            disturbed = np.maximum(disturbed, wt)
    if site.disturbed:
        d = distance_to(grid, site.disturbed)
        disturbed = np.maximum(disturbed, 1 - smoothstep(0.0, 6.0, d))
    rgba = np.stack([drawdown, submerged, channel, disturbed], axis=-1)
    return np.round(np.clip(rgba, 0, 1) * 255).astype(np.uint8)


def strata_depths(cfg: SceneConfig, grid: Grid, h: np.ndarray) -> np.ndarray:
    """Cumulative depth below the surface of each stratum boundary, (ny, nx, k) float32.
    Thinner soils on steep ground, thickness varying smoothly across the site."""
    e, n = grid.mesh()
    slope = slope_deg(h, grid)
    thin = 1 - 0.65 * smoothstep(20.0, 45.0, slope)
    out, total = [], np.zeros(h.shape)
    for k, s in enumerate(cfg.terrain.strata[:-1]):
        vary = 1 + s.variation * fbm(e, n, seed=cfg.terrain.detail.seed + 31 + k, wavelength=260)
        total = total + max(s.depth_m or 0.0, 0.05) * vary * (thin if k < 2 else 1.0)
        out.append(total.copy())
    return np.stack(out, axis=-1).astype(np.float32) if out else np.zeros((*h.shape, 0), np.float32)


def scatter_rows(cfg: SceneConfig, site: Site, grid: Grid, h: np.ndarray, rgba: np.ndarray,
                 extra: dict) -> dict[str, np.ndarray]:
    """Instances per scatter entry: rows [e, n, u, rx, ry, rz, scale, model_index]."""
    out = {}
    e_all, n_all = grid.mesh()
    slope = slope_deg(h, grid)
    excluded = np.zeros(h.shape, bool)
    for poly in site.exclusion:
        excluded |= inside_polygon(e_all, n_all, poly)
    excluded = ndimage.binary_dilation(excluded, iterations=3)
    lv = site.levels
    region = inside_polygon(e_all, n_all, site.reservoir_region) if site.reservoir_region else \
        np.zeros(h.shape, bool)
    flooded = region & (h < lv.get("full_supply", -1e9) + 1.5)
    chan = rgba[..., 2] > 100
    near_chan = ndimage.distance_transform_edt(~chan) * grid.step if chan.any() else \
        np.full(h.shape, np.inf)
    blocked = excluded | flooded | (rgba[..., 3] > 25)
    for sc in cfg.scatter:
        rng = np.random.default_rng(sc.seed)
        if sc.placement == "adapter:riprap":
            rows = np.asarray(site.surface_rows, float).reshape(-1, 7)
            idx = rng.integers(0, len(sc.models), len(rows))
            out[sc.id] = np.column_stack([rows, idx]).astype(np.float32)
            continue
        cell = math.sqrt(10000.0 / sc.density_per_ha)
        xs = np.arange(cfg.extent.east[0] + cell / 2, cfg.extent.east[1], cell)
        ys = np.arange(cfg.extent.north[0] + cell / 2, cfg.extent.north[1], cell)
        pe, pn = (a.ravel() for a in np.meshgrid(xs, ys))
        pe = pe + rng.uniform(-0.5, 0.5, pe.size) * cell
        pn = pn + rng.uniform(-0.5, 0.5, pn.size) * cell
        margin = 6.0
        keep = ((pe > cfg.extent.east[0] + margin) & (pe < cfg.extent.east[1] - margin)
                & (pn > cfg.extent.north[0] + margin) & (pn < cfg.extent.north[1] - margin))
        pe, pn = pe[keep], pn[keep]
        ix = np.clip(np.round((pe - grid.east0) / grid.step).astype(int), 0, grid.nx - 1)
        iy = np.clip(np.round((pn - grid.north0) / grid.step).astype(int), 0, grid.ny - 1)
        ok = ~blocked[iy, ix] & (slope[iy, ix] >= sc.slope_deg[0]) & \
            (slope[iy, ix] <= sc.slope_deg[1]) & (rgba[iy, ix, 2] < 60)
        u = sample(h, grid, pe, pn)
        if sc.up_range:
            ok &= (u >= sc.up_range[0]) & (u <= sc.up_range[1])
        if sc.riparian:
            ok &= rng.uniform(0, 1, pe.size) < 1 - smoothstep(6.0, 45.0, near_chan[iy, ix])
        # clumping: thin out by a low-frequency noise so plants form patches, not a lattice
        ok &= fbm(pe, pn, seed=sc.seed + 5, wavelength=140, octaves=3) > -0.15
        pe, pn, u = pe[ok], pn[ok], u[ok]
        k = pe.size
        tilt = math.radians(sc.tilt_deg)
        rows = np.column_stack([
            pe, pn, u - sc.embed_m, rng.normal(0, tilt, k), rng.normal(0, tilt, k),
            rng.uniform(0, 2 * math.pi, k), rng.uniform(*sc.scale, k),
            rng.integers(0, len(sc.models), k)])
        out[sc.id] = rows.astype(np.float32)
    return out


def static_water(site: Site, grid: Grid, h: np.ndarray, extra: dict) -> list[dict]:
    """Shallow static water along channels (river): a ribbon wider than the flat bed so its
    edges meet the banks."""
    out = []
    lines = {c["id"]: c for c in site.channels}
    for sw in site.static_water:
        ch = lines[sw["channel"]]
        pts = resample(ch["line"], 4.0)
        line = np.asarray(ch["line"], float)
        s_ctrl = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(line, axis=0).T))])
        s = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(pts, axis=0).T))])
        bed = np.interp(s, s_ctrl, np.asarray(ch["bed"], float))
        width = sw.get("width_m", 2 * (ch["half_width"] + 0.4 * ch["bank"]))
        out.append(P.ribbon(sw["id"], [(x, y, b + sw.get("depth_m", 0.3))
                                       for (x, y), b in zip(pts, bed, strict=True)],
                            width, "water_static", group="river"))
    return out


def build(cfg: SceneConfig, out: Path) -> dict:
    """Write spec.json and its rasters into ``out``; returns the spec."""
    site = get_adapter(cfg.asset_type)(cfg.model_dump())
    grid, h, extra = terrain(cfg, site)
    rgba = masks(cfg, site, grid, h, extra)
    strata = strata_depths(cfg, grid, h)
    rows = scatter_rows(cfg, site, grid, h, rgba, extra)
    out.mkdir(parents=True, exist_ok=True)
    files = {"heights": "heights.f32", "masks": "masks.u8", "strata": "strata.f32"}
    h.astype("<f4").tofile(out / files["heights"])
    rgba.tofile(out / files["masks"])
    strata.astype("<f4").tofile(out / files["strata"])
    scatter = []
    for sc in cfg.scatter:
        name = f"scatter_{sc.id}.f32"
        rows[sc.id].astype("<f4").tofile(out / name)
        scatter.append({"id": sc.id, "layer": sc.layer, "models": sc.models, "file": name,
                        "count": int(len(rows[sc.id])), "target_triangles": sc.target_triangles,
                        "model_size_m": sc.model_size_m})
    # ribbons sit 12 cm above the flattened corridor (no z-fighting)
    road_prims = [P.ribbon(rid, [(x, y, z + 0.12) for x, y, z in pts[:, :3]],
                           2 * next(r["half_width"] for r in site.roads if r["id"] == rid) - 0.4,
                           "road", group="roads", uv_scale=4.0)
                  for rid, pts in extra["roads"].items()]
    used = {m.source for m in cfg.materials.values() if m.source}
    used |= {mid for sc in cfg.scatter for mid in sc.models}
    if cfg.lighting.hdri:
        used.add(cfg.lighting.hdri)
    spec = {
        "spec_version": SPEC_VERSION,
        "id": cfg.id,
        "asset_type": cfg.asset_type,
        "name": cfg.name,
        "provenance": cfg.provenance,
        "extent": {"east": list(cfg.extent.east), "north": list(cfg.extent.north)},
        "terrain": {
            "grid": grid.to_json(), "files": files, "base_up": cfg.terrain.base_up,
            "strata": [s.model_dump() for s in cfg.terrain.strata],
            "surface": cfg.terrain.surface.model_dump(),
            "tiles": cfg.terrain.tiles.model_dump(),
            "range_up": [float(h.min()), float(h.max())],
        },
        "materials": {k: v.model_dump() for k, v in cfg.materials.items()},
        "sources": {sid: {"kind": SOURCES[sid].kind,
                          "dir": f"{SOURCES[sid].kind}/{SOURCES[sid].asset}"}
                    for sid in sorted(used)},
        "primitives": site.primitives + road_prims + static_water(site, grid, h, extra),
        "scatter": scatter,
        "water": site.water,
        "lighting": cfg.lighting.model_dump(),
        "output": cfg.output.model_dump(),
    }
    (out / "spec.json").write_text(json.dumps(spec, separators=(",", ":")), "utf-8")
    return spec


def digest(out: Path) -> str:
    """Content hash of a written spec (spec.json + rasters + scatter), the scene version."""
    hsh = hashlib.sha256()
    for p in sorted(out.iterdir()):
        if p.is_file() and p.suffix in {".json", ".f32", ".u8"}:
            hsh.update(p.name.encode())
            hsh.update(p.read_bytes())
    return hsh.hexdigest()[:16]
