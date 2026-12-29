"""Blender outputs -> servable scene: shared images, gzip, 3D Tiles 1.1 tilesets, manifest.

    raw/<layer>/*.glb + blender_outputs.json
        -> <version>/{terrain,geology,structure,vegetation}/tileset.json + GLBs
           <version>/images/<sha>.webp       (textures shared between tiles, cached once)
           <version>/manifest.json
           *.gz siblings (served with Content-Encoding: gzip)

Mesh compression: Draco/meshopt encoders are blocked on the build machine (Application
Control), so GLBs ship uncompressed geometry + gzip transport; ``output.compression`` is kept
in the config for when an encoder is available.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import shutil
from pathlib import Path

from ..model_library.glb import read_glb, write_glb
from .sources import credits as source_credits

# Geometric error (m) per terrain level, coarsest first; the leaves are exact (0).
TERRAIN_ERRORS = [14.0, 5.0, 0.0]
VEGETATION_START = 28.0        # root error: shrubs and rocks appear within ~1.5 km
VEGETATION_TILE = 7.0          # per tile: its plants load within ~400 m


def externalise_images(glb: bytes, images_dir: Path, rel: str) -> bytes:
    """Move embedded images to content-addressed files so tiles share one copy."""
    gltf, binary = read_glb(glb)
    images = gltf.get("images", [])
    drop = {}
    for img in images:
        bv = img.pop("bufferView", None)
        if bv is None:
            continue
        view = gltf["bufferViews"][bv]
        data = binary[view.get("byteOffset", 0): view.get("byteOffset", 0) + view["byteLength"]]
        ext = {"image/webp": "webp", "image/jpeg": "jpg", "image/png": "png"}[img["mimeType"]]
        name = f"{hashlib.sha256(data).hexdigest()[:20]}.{ext}"
        path = images_dir / name
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        img["uri"] = f"{rel}/{name}"
        img.pop("mimeType", None)
        drop[bv] = True
    if not drop:
        return glb
    remap, blob, views = {}, bytearray(), []
    for i, view in enumerate(gltf["bufferViews"]):
        if i in drop:
            continue
        off = view.get("byteOffset", 0)
        chunk = binary[off: off + view["byteLength"]]
        blob += b"\x00" * ((-len(blob)) % 4)
        view["byteOffset"] = len(blob)
        blob += chunk
        remap[i] = len(views)
        views.append(view)
    gltf["bufferViews"] = views
    for acc in gltf.get("accessors", []):
        if "bufferView" in acc:
            acc["bufferView"] = remap[acc["bufferView"]]
    gltf["buffers"] = [{"byteLength": len(blob)}]
    return write_glb(gltf, bytes(blob))


def _box(lo, hi) -> dict:
    c = [(a + b) / 2 for a, b in zip(lo, hi, strict=True)]
    h = [max((b - a) / 2, 0.5) for a, b in zip(lo, hi, strict=True)]
    return {"box": [round(v, 3) for v in (*c, h[0], 0, 0, 0, h[1], 0, 0, 0, h[2])]}


def _merge(boxes):
    lo = [min(b[0][k] for b in boxes) for k in range(3)]
    hi = [max(b[1][k] for b in boxes) for k in range(3)]
    return lo, hi


def _tileset(root: dict, error: float) -> dict:
    return {"asset": {"version": "1.1", "generator": "sensorsense scene3d"},
            "geometricError": error, "root": root}


def tilesets(items: list[dict]) -> dict[str, dict]:
    by = {}
    for it in items:
        by.setdefault(it["layer"], []).append(it)
    out = {}
    terr = {(t["level"], t["x"], t["y"]): t for t in by.get("terrain", [])}
    if terr:
        def node(lev, x, y):
            t = terr[(lev, x, y)]
            kids = [node(lev + 1, 2 * x + dx, 2 * y + dy) for dy in (0, 1) for dx in (0, 1)
                    if (lev + 1, 2 * x + dx, 2 * y + dy) in terr]
            n = {"boundingVolume": _box(t["min"], t["max"]),
                 "geometricError": TERRAIN_ERRORS[min(lev, len(TERRAIN_ERRORS) - 1)] if kids else 0,
                 "refine": "REPLACE", "content": {"uri": t["file"].split("/", 1)[1]}}
            if kids:
                n["children"] = kids
            return n
        out["terrain"] = _tileset(node(0, 0, 0), 64.0)
    for layer in ("geology", "structure"):
        if by.get(layer):
            t = by[layer][0]
            out[layer] = _tileset({"boundingVolume": _box(t["min"], t["max"]), "geometricError": 0,
                                   "refine": "ADD", "content": {"uri": t["file"].split("/", 1)[1]}},
                                  32.0)
    veg = by.get("vegetation", [])
    if veg:
        kids = [{"boundingVolume": _box(t["min"], t["max"]), "geometricError": VEGETATION_TILE,
                 "refine": "ADD",
                 "children": [{"boundingVolume": _box(t["min"], t["max"]), "geometricError": 0,
                               "content": {"uri": t["file"].split("/", 1)[1]}}]} for t in veg]
        lo, hi = _merge([(t["min"], t["max"]) for t in veg])
        out["vegetation"] = _tileset({"boundingVolume": _box(lo, hi),
                                      "geometricError": VEGETATION_START, "refine": "ADD",
                                      "children": kids}, VEGETATION_START * 2)
    return out


LAYER_INFO = {
    "terrain": ("Terrain", "ground"), "geology": ("Geology", "ground"),
    "structure": ("Structures", "structure"), "vegetation": ("Vegetation", "vegetation"),
}


def package(spec: dict, raw: Path, dest: Path, version: str, used_sources: dict) -> dict:
    """Write the servable scene into ``dest`` (a fresh directory) and return its manifest."""
    outputs = json.loads((raw / "blender_outputs.json").read_text("utf-8"))
    dest.mkdir(parents=True, exist_ok=True)
    stats = {}
    for it in outputs["items"]:
        data = externalise_images((raw / it["file"]).read_bytes(), dest / "images", "../images")
        target = dest / it["file"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        s = stats.setdefault(it["layer"], {"tiles": 0, "triangles": 0, "bytes": 0})
        s["tiles"] += 1
        s["triangles"] += it["triangles"]
        s["bytes"] += len(data)
    layers = []
    for layer, ts in tilesets(outputs["items"]).items():
        (dest / layer / "tileset.json").write_text(json.dumps(ts, separators=(",", ":")), "utf-8")
        title, role = LAYER_INFO[layer]
        layers.append({"id": layer, "title": title, "role": role,
                       "url": f"{layer}/tileset.json", **stats[layer]})
    lt = outputs["lighting"]
    manifest = {
        "scene_id": spec["id"], "asset_type": spec["asset_type"], "version": version,
        "name": spec["name"], "provenance": spec["provenance"],
        "provenance_note": spec.get("provenance_note", ""),
        "layers": layers,
        "water": [{k: w[k] for k in ("id", "name", "level_sensor", "datum_level", "polygon",
                                     "bottom_up", "color", "opacity")} for w in spec["water"]],
        "lighting": {"sun_azimuth_deg": lt["sun_azimuth_deg"],
                     "sun_elevation_deg": lt["sun_elevation_deg"],
                     "spherical_harmonics": lt.get("spherical_harmonics")},
        "credits": source_credits(used_sources),
        "generator": {"blender": outputs.get("blender", ""), "spec_version": spec["spec_version"]},
    }
    (dest / "manifest.json").write_text(json.dumps(manifest, indent=1), "utf-8")
    for p in list(dest.rglob("*")):
        if p.suffix in {".glb", ".json"}:
            p.with_name(p.name + ".gz").write_bytes(gzip.compress(p.read_bytes(), 9, mtime=0))
    return manifest


def install(built: Path, root: Path, asset_type: str, version: str) -> Path:
    """Copy into ``root/<asset_type>/<version>`` and point ``current.json`` at it."""
    target = root / asset_type / version
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(built, target)
    (root / asset_type / "current.json").write_text(json.dumps({"version": version}), "utf-8")
    return target
