"""Openly licensed source assets for scene generation (textures, models, HDRIs).

Same policy as the model library (``model_library.manifest``): open licences only, each
source logged with its page, licence quote and authors. Scenes may only use sources listed
here (``SOURCES``); the fetcher downloads them once into a cache, records sha256 + size in
``sources.lock.json`` and refuses a later download that no longer matches the lock.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import time
import urllib.request
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from ..model_library.manifest import (
    ALLOWED_LICENCES,
    POLY_HAVEN_LICENCE_URL,
    POLY_HAVEN_QUOTE,
)

USER_AGENT = "sensorsense-scene-builder/1.0"
TEXTURE_MAPS = {"diff": "Diffuse", "nor_gl": "nor_gl", "rough": "Rough"}


@dataclass(frozen=True)
class Source:
    id: str                          # "polyhaven:<asset>"
    kind: str                        # texture | model | hdri
    asset: str
    title: str
    licence: str = "CC0-1.0"
    licence_url: str = POLY_HAVEN_LICENCE_URL
    licence_quote: str = POLY_HAVEN_QUOTE
    resolution: str = "1k"

    @property
    def page(self) -> str:
        return f"https://polyhaven.com/a/{self.asset}"


def _ph(kind: str, asset: str, title: str) -> Source:
    return Source(f"polyhaven:{asset}", kind, asset, title)


SOURCES: dict[str, Source] = {s.id: s for s in [
    # ground, strata and structures (PBR texture sets)
    _ph("texture", "red_laterite_soil_stones", "Red laterite soil with stones"),
    _ph("texture", "dry_ground_rocks", "Dry ground with rocks"),
    _ph("texture", "withered_grass", "Withered grass"),
    _ph("texture", "cliff_side", "Layered sandstone cliff"),
    _ph("texture", "mud_cracked_dry_riverbed_002", "Cracked dry mud"),
    _ph("texture", "red_dirt_mud_01", "Red dirt mud"),
    _ph("texture", "rocky_gravel", "Rocky gravel"),
    _ph("texture", "gravel_road", "Gravel road"),
    _ph("texture", "excavated_soil_wall", "Excavated soil wall"),
    _ph("texture", "sandstone_cracks", "Weathered sandstone"),
    _ph("texture", "concrete_wall_008", "Concrete wall"),
    _ph("texture", "asphalt_02", "Asphalt"),
    _ph("texture", "dry_riverbed_rock", "Riverbed rock"),
    _ph("texture", "aerial_ground_rock", "Rocky ground"),
    # scattered models (decimated and GPU-instanced by the generator)
    _ph("model", "wild_rooibos_bush", "Wild rooibos bush"),
    _ph("model", "shrub_02", "Shrub 02"),
    _ph("model", "shrub_03", "Shrub 03"),
    _ph("model", "shrub_04", "Shrub 04"),
    _ph("model", "dead_tree_trunk_02", "Dead tree trunk"),
    _ph("model", "dry_branches_medium_01", "Dry branches"),
    _ph("model", "namaqualand_boulder_04", "Boulder (Namaqualand 04)"),
    _ph("model", "namaqualand_boulder_06", "Boulder (Namaqualand 06)"),
    _ph("model", "boulder_01", "Boulder 01"),
    _ph("model", "namaqualand_boulder_05", "Boulder (Namaqualand 05)"),
    _ph("model", "rock_07", "Rock 07"),
    # image-based lighting
    _ph("hdri", "kloofendal_43d_clear_puresky", "Kloofendal clear sky"),
]}
assert all(s.licence in ALLOWED_LICENCES for s in SOURCES.values())


def _get(url: str, retries: int = 4) -> bytes:
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=120) as resp:
                return resp.read()
        except (OSError, http.client.HTTPException):
            if attempt == retries - 1:
                raise
            time.sleep(2 ** attempt)
    raise AssertionError("unreachable")


def _files_of(src: Source) -> dict[str, str]:
    """relative path -> download URL for one source (Poly Haven files API)."""
    files = json.loads(_get(f"https://api.polyhaven.com/files/{src.asset}"))
    res = src.resolution
    if src.kind == "texture":
        return {f"{key}.jpg": files[name][res]["jpg"]["url"] for key, name in TEXTURE_MAPS.items()}
    if src.kind == "hdri":
        return {"sky.hdr": files["hdri"][res]["hdr"]["url"]}
    entry = files["gltf"][res]["gltf"]
    out = {"model.gltf": entry["url"]}
    out.update({rel: inc["url"] for rel, inc in entry.get("include", {}).items()})
    return out


def fetch(ids: list[str], cache: Path, log=print) -> dict[str, dict]:
    """Download (once) and verify the given sources. Returns the lock entries used."""
    unknown = sorted(set(ids) - set(SOURCES))
    if unknown:
        raise KeyError(f"not in the open-licence source list: {', '.join(unknown)}")
    lock_path = cache / "sources.lock.json"
    lock = json.loads(lock_path.read_text("utf-8")) if lock_path.is_file() else {}
    for sid in sorted(set(ids)):
        src = SOURCES[sid]
        folder = cache / src.kind / src.asset
        entry = lock.get(sid)
        if entry and all((folder / rel).is_file() and _sha(folder / rel) == rec["sha256"]
                         for rel, rec in entry["files"].items()):
            continue
        log(f"fetching {sid}")
        info = json.loads(_get(f"https://api.polyhaven.com/info/{src.asset}"))
        recs = {}
        for rel, url in _files_of(src).items():
            data = _get(url)
            digest = hashlib.sha256(data).hexdigest()
            pinned = (entry or {}).get("files", {}).get(rel, {}).get("sha256")
            if pinned and pinned != digest:
                raise RuntimeError(f"{sid}/{rel} changed upstream (sha256 {digest} != lock "
                                   f"{pinned}); review the source and delete its lock entry")
            (folder / rel).parent.mkdir(parents=True, exist_ok=True)
            (folder / rel).write_bytes(data)
            recs[rel] = {"sha256": digest, "size": len(data), "url": url}
        lock[sid] = {"files": recs, "authors": sorted(info.get("authors", {})),
                     "licence": src.licence, "page": src.page,
                     "fetched_on": date.today().isoformat()}
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        lock_path.write_text(json.dumps(lock, indent=2, sort_keys=True) + "\n", "utf-8")
    return {sid: lock[sid] for sid in ids}


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def credits(used: dict[str, dict]) -> list[dict]:
    """Attribution lines for the manifest (CC0 needs none; we credit anyway)."""
    out = []
    for sid in sorted(used):
        src, rec = SOURCES[sid], used[sid]
        by = ", ".join(rec.get("authors") or []) or "Poly Haven"
        out.append({"text": f"{src.title} by {by}, Poly Haven", "url": src.page,
                    "licence": src.licence})
    return out
