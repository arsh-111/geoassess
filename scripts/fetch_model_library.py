"""Download (and convert) the free model library into ``data/external_models/``.

    PYTHONPATH=src .venv/Scripts/python.exe scripts/fetch_model_library.py            # all
    PYTHONPATH=src .venv/Scripts/python.exe scripts/fetch_model_library.py --list
    PYTHONPATH=src .venv/Scripts/python.exe scripts/fetch_model_library.py --only gni-office-block
    ... --verify        # only check the files already there against the manifest

Policy (user-approved): open licences only (CC0, CC BY, ODbL) - entries come exclusively from
``sensorsense.model_library.manifest``, which quotes each licence from its source page; an
entry with any other licence is refused here as well.

Sources:
* ``polyhaven_gltf``: Poly Haven API -> 1k glTF + textures -> packed into one GLB (pure Python).
* ``zip_ifc``: archive (resumable HTTP download, md5 checked against the published value) ->
  IFC member -> GLB via web-ifc (WASM) in Node. The converter is installed on first use with
  ``npm install web-ifc@<pinned>`` into ``data/external_models/.converter/`` (gitignored).
  IfcOpenShell is not used: compiled Python extensions are blocked by Application Control on
  the development machine, while web-ifc is WebAssembly.

Output: ``<models_dir>/<file_name>`` + ``<models_dir>/library.lock.json`` (sha256, size, source,
licence, attribution, fetched-at) which the registry reads.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sensorsense.model_library import glb  # noqa: E402
from sensorsense.model_library.manifest import (  # noqa: E402
    ALLOWED_LICENCES,
    MANIFEST,
    ManifestItem,
)
from sensorsense.model_library.registry import LOCK_NAME, models_dir  # noqa: E402

USER_AGENT = "sensorsense-model-fetch/0.4 (+open-licence model library)"
WEB_IFC_VERSION = "0.0.77"
MAX_GLB_BYTES = 20 * 1024 * 1024
# IFC classes left out of conversions (no use for a context model; keep files small)
IFC_SKIP = ["IFCSPACE", "IFCOPENINGELEMENT", "IFCFURNISHINGELEMENT", "IFCFURNITURE",
            "IFCANNOTATION", "IFCSYSTEMFURNITUREELEMENT", "IFCVIRTUALELEMENT"]

NODE_CONVERTER = r"""
// ifc -> colour-grouped triangle soup (Y up, metres). Usage: node ifc2mesh.mjs in.ifc out.bin
import fs from "node:fs";
import * as WebIFC from "web-ifc";

const [, , src, dst, skipList] = process.argv;
const skip = new Set((skipList || "").split(",").filter(Boolean)
  .map((n) => WebIFC[n]).filter((v) => v !== undefined));
const api = new WebIFC.IfcAPI();
await api.Init();
const model = api.OpenModel(new Uint8Array(fs.readFileSync(src)), { COORDINATE_TO_ORIGIN: true });
const groups = new Map();
let skipped = 0, elements = 0;
const types = {};
api.StreamAllMeshes(model, (mesh) => {
  const type = api.GetLineType(model, mesh.expressID);
  if (skip.has(type)) { skipped++; return; }
  elements++;
  const tname = api.GetNameFromTypeCode ? api.GetNameFromTypeCode(type) : String(type);
  const placed = mesh.geometries;
  for (let i = 0; i < placed.size(); i++) {
    const pg = placed.get(i);
    const geom = api.GetGeometry(model, pg.geometryExpressID);
    const v = api.GetVertexArray(geom.GetVertexData(), geom.GetVertexDataSize());
    const ix = api.GetIndexArray(geom.GetIndexData(), geom.GetIndexDataSize());
    const m = pg.flatTransformation;
    const c = pg.color;
    const key = [c.x, c.y, c.z, c.w].map((q) => Math.round(q * 50) / 50).join(",");
    if (!groups.has(key)) groups.set(key, { pos: [], nor: [], idx: [], n: 0 });
    const g = groups.get(key);
    const base = g.n;
    for (let k = 0; k < v.length; k += 6) {
      const x = v[k], y = v[k + 1], z = v[k + 2];
      g.pos.push(m[0] * x + m[4] * y + m[8] * z + m[12],
                 m[1] * x + m[5] * y + m[9] * z + m[13],
                 m[2] * x + m[6] * y + m[10] * z + m[14]);
      const nx = v[k + 3], ny = v[k + 4], nz = v[k + 5];
      g.nor.push(m[0] * nx + m[4] * ny + m[8] * nz,
                 m[1] * nx + m[5] * ny + m[9] * nz,
                 m[2] * nx + m[6] * ny + m[10] * nz);
      g.n++;
    }
    for (let k = 0; k < ix.length; k++) g.idx.push(ix[k] + base);
    types[tname] = (types[tname] || 0) + ix.length / 3;
    geom.delete();
  }
});
const header = [];
const parts = [];
for (const [key, g] of groups) {
  header.push({ color: key.split(",").map(Number), vertices: g.n, indices: g.idx.length });
  parts.push(Buffer.from(new Float32Array(g.pos).buffer),
             Buffer.from(new Float32Array(g.nor).buffer),
             Buffer.from(new Uint32Array(g.idx).buffer));
}
const meta = Buffer.from(JSON.stringify({ groups: header, elements, skipped, types,
  schema: api.GetModelSchema(model) }));
const len = Buffer.alloc(4); len.writeUInt32LE(meta.length);
fs.writeFileSync(dst, Buffer.concat([len, meta, ...parts]));
api.CloseModel(model);
console.log(JSON.stringify({ groups: header.length, elements, skipped }));
"""


# --------------------------------------------------------------------------- helpers
def log(msg: str) -> None:
    print(msg, flush=True)


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def md5_of(path: Path) -> str:
    h = hashlib.md5()  # noqa: S324 - only to compare with the publisher's checksum
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def http_get(url: str, timeout: float = 120.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - https manifest URLs
        return r.read()


def download(url: str, dest: Path, retries: int = 4) -> Path:
    """Resumable download (HTTP Range) to ``dest``."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    for attempt in range(1, retries + 1):
        have = part.stat().st_size if part.exists() else 0
        headers = {"User-Agent": USER_AGENT}
        if have:
            headers["Range"] = f"bytes={have}-"
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=180) as r:  # noqa: S310
                mode = "ab" if have and r.status == 206 else "wb"
                with open(part, mode) as f:
                    shutil.copyfileobj(r, f, 1 << 20)
            part.replace(dest)
            return dest
        except OSError as exc:
            log(f"    download attempt {attempt} failed: {exc}")
            time.sleep(min(30, 5 * attempt))
    raise OSError(f"could not download {url}")


# --------------------------------------------------------------------------- sources
def fetch_polyhaven(item: ManifestItem, cache: Path) -> bytes:
    files = json.loads(http_get(item.download_url))
    entry = files["gltf"]["1k"]["gltf"]
    folder = cache / item.library_id
    folder.mkdir(parents=True, exist_ok=True)
    gltf_path = folder / Path(entry["url"]).name
    gltf_path.write_bytes(http_get(entry["url"]))
    for rel, inc in entry.get("include", {}).items():
        target = (folder / rel).resolve()
        if folder.resolve() not in target.parents:
            raise ValueError(f"unsafe include path {rel!r}")
        target.parent.mkdir(parents=True, exist_ok=True)
        data = http_get(inc["url"])
        if inc.get("md5") and hashlib.md5(data).hexdigest() != inc["md5"]:  # noqa: S324
            raise ValueError(f"md5 mismatch for {rel}")
        target.write_bytes(data)
    return glb.pack_gltf(gltf_path)


def ensure_converter(models: Path) -> Path:
    conv = (models / ".converter").resolve()
    script = conv / "ifc2mesh.mjs"
    if not (conv / "node_modules" / "web-ifc").is_dir():
        conv.mkdir(parents=True, exist_ok=True)
        (conv / "package.json").write_text(json.dumps(
            {"name": "sensorsense-ifc-converter", "private": True, "type": "module",
             "dependencies": {"web-ifc": WEB_IFC_VERSION}}, indent=2), encoding="utf-8")
        npm = shutil.which("npm") or shutil.which("npm.cmd")
        if npm is None:
            raise RuntimeError("npm not found: install Node.js to convert IFC models")
        log(f"    installing web-ifc@{WEB_IFC_VERSION} into {conv}")
        subprocess.run([npm, "install", "--no-audit", "--no-fund", "--ignore-scripts"],
                       cwd=conv, check=True)
    script.write_text(NODE_CONVERTER, encoding="utf-8")
    return script


def read_mesh_bin(path: Path) -> tuple[list[glb.MeshGroup], dict]:
    data = path.read_bytes()
    (n,) = struct.unpack_from("<I", data, 0)
    meta = json.loads(data[4:4 + n].decode("utf-8"))
    pos = 4 + n
    groups = []
    for g in meta["groups"]:
        nv, ni = g["vertices"], g["indices"]
        p = np.frombuffer(data, np.float32, nv * 3, pos).reshape(-1, 3)
        pos += nv * 12
        nr = np.frombuffer(data, np.float32, nv * 3, pos).reshape(-1, 3)
        pos += nv * 12
        ix = np.frombuffer(data, np.uint32, ni, pos)
        pos += ni * 4
        groups.append(glb.MeshGroup(tuple(g["color"]), p, nr, ix))
    return groups, meta


def recentre(groups: list[glb.MeshGroup]) -> dict:
    """Origin at the footprint centre, base at y = 0 (glTF Y up, metres)."""
    allp = np.concatenate([g.positions for g in groups if len(g.positions)])
    lo, hi = allp.min(axis=0), allp.max(axis=0)
    shift = np.array([(lo[0] + hi[0]) / 2, lo[1], (lo[2] + hi[2]) / 2], dtype=np.float32)
    for g in groups:
        g.positions = g.positions - shift
    size = (hi - lo).round(2).tolist()
    return {"extent_m": {"x": size[0], "y_up": size[1], "z": size[2]}}


def fetch_zip_ifc(item: ManifestItem, cache: Path, models: Path) -> bytes:
    archive = cache / Path(item.download_url.split("?")[0]).name
    if not archive.exists() or (item.archive_md5 and md5_of(archive) != item.archive_md5):
        log(f"    downloading archive {item.download_url} (resumable)")
        download(item.download_url, archive)
    if item.archive_md5 and md5_of(archive) != item.archive_md5:
        raise ValueError("archive md5 does not match the published checksum")
    with zipfile.ZipFile(archive) as z, tempfile.TemporaryDirectory() as tmp:
        ifc = Path(tmp) / "model.ifc"
        with z.open(item.member) as src, open(ifc, "wb") as dst:
            shutil.copyfileobj(src, dst, 1 << 20)
        script = ensure_converter(models)
        node = shutil.which("node") or shutil.which("node.exe")
        if node is None:
            raise RuntimeError("node not found: install Node.js to convert IFC models")
        out = Path(tmp) / "mesh.bin"
        skip = ",".join([*IFC_SKIP, *item.ifc_skip])
        res = subprocess.run([node, str(script), str(ifc), str(out), skip],
                             cwd=script.parent, capture_output=True, text=True, timeout=1800)
        if res.returncode != 0:
            raise RuntimeError(f"web-ifc conversion failed: {res.stderr[-2000:]}")
        groups, meta = read_mesh_bin(out)
    extras = recentre(groups)
    extras["triangles_by_class"] = meta.get("types", {})
    extras.update({"source": item.source_url, "licence": item.licence,
                   "attribution": item.attribution, "ifc_member": item.member,
                   "ifc_schema": meta.get("schema"), "elements": meta.get("elements")})
    return glb.meshes_to_glb(groups, name=item.name, extras=extras)


# --------------------------------------------------------------------------- main
def load_lock(models: Path) -> dict:
    try:
        return json.loads((models / LOCK_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"entries": {}}


def fetch(item: ManifestItem, models: Path, force: bool) -> dict:
    if item.licence not in ALLOWED_LICENCES:
        raise ValueError(f"{item.library_id}: licence {item.licence} is not allowed")
    target = models / item.file_name
    if target.exists() and not force:
        log(f"  {item.library_id}: present")
    else:
        cache = models / ".cache"
        if item.fetch == "polyhaven_gltf":
            data = fetch_polyhaven(item, cache)
        elif item.fetch == "zip_ifc":
            data = fetch_zip_ifc(item, cache, models)
        else:
            raise ValueError(f"unknown fetch method {item.fetch}")
        glb.read_glb(data)  # validate
        if len(data) > MAX_GLB_BYTES:
            raise ValueError(f"{item.library_id}: {len(data) / 1e6:.1f} MB exceeds the limit")
        target.write_bytes(data)
        log(f"  {item.library_id}: wrote {target.name} ({len(data) / 1e6:.2f} MB)")
    data = target.read_bytes()
    rec = {"file_name": item.file_name, "sha256": sha256_of(target), "size_bytes": len(data),
           "triangles": glb.triangle_count(data), "licence": item.licence,
           "attribution": item.attribution, "source_url": item.source_url,
           "download_url": item.download_url, "member": item.member,
           "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    if item.sha256 and item.sha256 != rec["sha256"]:
        log(f"  note: {item.library_id} differs from the pinned sha256 (upstream changed?)")
    return rec


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--only", action="append", help="library id(s) to fetch")
    ap.add_argument("--force", action="store_true", help="re-download and re-convert")
    ap.add_argument("--list", action="store_true", help="print the manifest and exit")
    ap.add_argument("--verify", action="store_true", help="check files, do not download")
    ap.add_argument("--dir", help="target folder (default SENSORSENSE_MODELS_DIR or "
                                  "data/external_models)")
    args = ap.parse_args(argv)
    models = Path(args.dir) if args.dir else models_dir()
    items = [m for m in MANIFEST if not args.only or m.library_id in args.only]
    if args.list:
        for m in items:
            present = (models / m.file_name).exists()
            log(f"{m.library_id:45s} {m.licence:10s} {'present' if present else 'missing':8s} "
                f"{m.source_url}")
        return 0
    models.mkdir(parents=True, exist_ok=True)
    lock = load_lock(models)
    failures = 0
    for item in items:
        try:
            if args.verify:
                path = models / item.file_name
                ok = path.exists() and (not item.sha256 or sha256_of(path) == item.sha256)
                log(f"  {item.library_id}: {'ok' if ok else 'MISSING/CHANGED'}")
                failures += not ok
                continue
            lock["entries"][item.library_id] = fetch(item, models, args.force)
        except Exception as exc:  # noqa: BLE001 - report every entry, keep going
            failures += 1
            log(f"  {item.library_id}: FAILED ({exc})")
            lock["entries"].pop(item.library_id, None)
    if not args.verify:
        lock["generated_by"] = "scripts/fetch_model_library.py"
        lock["updated_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        (models / LOCK_NAME).write_text(json.dumps(lock, indent=2), encoding="utf-8")
    log(f"done: {len(items) - failures}/{len(items)} ok -> {models}")
    return 1 if failures else 0


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUTF8", "1")
    raise SystemExit(main())
