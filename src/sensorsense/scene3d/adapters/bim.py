"""Generic adapter: any template's BIM design geometry -> scene site.

The template's BIM generator is the engineering truth: its ground function becomes the DEM
(exact near structures and instruments), its structural elements become textured mesh
primitives, and its water surfaces keep following their level sensors. Classes that describe
ground (terrain, excavated faces, geotechnical strata) are not meshed again: the DEM and the
geology layer represent them. Per-type look (materials, scatter) lives in the config:

    "terrain": {"valley": {"module": "sensorsense.bim.mine", "ground": "ground_up"}}
    "components": {"materials_by_class": {"IfcWall": "concrete", ...},
                   "materials_by_id": {"waste_dump": "rockfill"}, "default_material": "concrete"}
"""

from __future__ import annotations

import importlib

import numpy as np

from ...scenario.registry import get_template
from .. import prims as P
from . import Site

GROUND_CLASSES = {"IfcGeographicElement", "IfcGeotechnicalStratum", "IfcEarthworksCut"}
MARGIN = 10.0            # m around structures where the design ground is kept exact


def _rect(xy: np.ndarray, pad: float) -> list[tuple[float, float]]:
    (e0, n0), (e1, n1) = xy.min(0) - pad, xy.max(0) + pad
    return [(e0, n0), (e1, n0), (e1, n1), (e0, n1)]


def build(cfg: dict) -> Site:
    tpl = get_template(cfg["asset_type"])
    model = tpl.build_bim("scene", (0.0, 0.0, 0.0))
    valley = cfg.get("terrain", {}).get("valley", {})
    ground = getattr(importlib.import_module(valley["module"]), valley.get("ground", "ground_up"))
    vground = np.vectorize(ground, otypes=[float])
    comps = cfg.get("components", {})
    by_class, by_id = comps.get("materials_by_class", {}), comps.get("materials_by_id", {})
    default = comps.get("default_material", "concrete")

    prims, protected, disturbed, water = [], [], [], []
    for el in model["elements"]:
        ws, mesh = el.get("water_surface"), el.get("mesh")
        if ws:
            poly = [tuple(p) for p in ws["polygon"]]
            xy = np.asarray(poly)
            water.append({"id": el["id"], "name": el["name"], "level_sensor": ws["level_sensor"],
                          "datum_level": ws["datum_level"], "polygon": poly,
                          "bottom_up": float(vground(xy[:, 0], xy[:, 1]).min()) - 2.0,
                          "color": "#2f5d66", "opacity": 0.88})
            continue
        if not mesh or len(mesh["indices"]) < 3:
            continue
        xy = np.asarray(mesh["positions"], float).reshape(-1, 3)[:, :2]
        if el["ifc_class"] in GROUND_CLASSES:
            if el["ifc_class"] == "IfcEarthworksCut":
                disturbed.append(_rect(xy, 0.0))
                protected.append(_rect(xy, MARGIN))
            continue
        mat = by_id.get(el["id"]) or by_class.get(el["ifc_class"]) or default
        prims.append(P.mesh(el["id"], mesh["positions"], mesh["indices"], mat, group=el["id"]))
        protected.append(_rect(xy, MARGIN))

    sensors = [(s.position[0], s.position[1]) for s in tpl.instruments()]
    return Site(
        natural=lambda e, n: vground(np.asarray(e, float), np.asarray(n, float)),
        protected=protected,
        protected_points=[(e, n, 14.0) for e, n in sensors],
        channels=[], roads=[], primitives=prims, water=water,
        disturbed=disturbed, exclusion=protected,
    )
