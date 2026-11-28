"""Minimal, dependency-free GLB (binary glTF 2.0) writing.

* ``pack_gltf``: a .gltf JSON with external buffers / images -> one self-contained .glb.
* ``meshes_to_glb``: colour-grouped triangle meshes -> .glb (used for IFC conversions).
* ``read_glb``: parse a .glb back (validation in tests and in the fetch script).
"""

from __future__ import annotations

import json
import mimetypes
import struct
from dataclasses import dataclass
from pathlib import Path

import numpy as np

GLB_MAGIC = 0x46546C67
CHUNK_JSON = 0x4E4F534A
CHUNK_BIN = 0x004E4942


def _pad(data: bytes, fill: bytes = b"\x00") -> bytes:
    return data + fill * ((4 - len(data) % 4) % 4)


def write_glb(gltf: dict, binary: bytes) -> bytes:
    js = _pad(json.dumps(gltf, separators=(",", ":")).encode("utf-8"), b" ")
    bin_chunk = _pad(binary)
    total = 12 + 8 + len(js) + (8 + len(bin_chunk) if bin_chunk else 0)
    out = [struct.pack("<III", GLB_MAGIC, 2, total), struct.pack("<II", len(js), CHUNK_JSON), js]
    if bin_chunk:
        out += [struct.pack("<II", len(bin_chunk), CHUNK_BIN), bin_chunk]
    return b"".join(out)


def read_glb(data: bytes) -> tuple[dict, bytes]:
    magic, version, total = struct.unpack_from("<III", data, 0)
    if magic != GLB_MAGIC or version != 2 or total != len(data):
        raise ValueError("not a glTF 2.0 binary")
    pos, gltf, binary = 12, None, b""
    while pos < total:
        length, kind = struct.unpack_from("<II", data, pos)
        chunk = data[pos + 8: pos + 8 + length]
        if kind == CHUNK_JSON:
            gltf = json.loads(chunk.decode("utf-8"))
        elif kind == CHUNK_BIN:
            binary = chunk
        pos += 8 + length
    if gltf is None:
        raise ValueError("GLB without a JSON chunk")
    return gltf, binary


def pack_gltf(gltf_path: Path) -> bytes:
    """Embed every external buffer and image of a .gltf (relative URIs only) into a GLB."""
    gltf = json.loads(Path(gltf_path).read_text(encoding="utf-8"))
    base = Path(gltf_path).parent.resolve()

    def load(uri: str) -> bytes:
        if "://" in uri or uri.startswith("data:"):
            raise ValueError(f"only relative URIs are packed: {uri!r}")
        path = (base / uri).resolve()
        if base not in path.parents:
            raise ValueError(f"URI escapes the model folder: {uri!r}")
        return path.read_bytes()

    blob = bytearray()
    offsets = []
    for buf in gltf.get("buffers", []):
        data = load(buf["uri"])
        offsets.append(len(blob))
        blob += _pad(data)
    for view in gltf.get("bufferViews", []):
        view["byteOffset"] = view.get("byteOffset", 0) + offsets[view["buffer"]]
        view["buffer"] = 0
    for image in gltf.get("images", []):
        if "uri" not in image:
            continue
        data = load(image["uri"])
        mime = image.get("mimeType") or mimetypes.guess_type(image["uri"])[0] or "image/png"
        gltf.setdefault("bufferViews", []).append(
            {"buffer": 0, "byteOffset": len(blob), "byteLength": len(data)})
        blob += _pad(data)
        image["bufferView"] = len(gltf["bufferViews"]) - 1
        image["mimeType"] = mime
        del image["uri"]
    gltf["buffers"] = [{"byteLength": len(blob)}] if blob else []
    return write_glb(gltf, bytes(blob))


@dataclass
class MeshGroup:
    color: tuple[float, float, float, float]
    positions: np.ndarray      # (n, 3) float32, glTF axes (Y up), metres
    normals: np.ndarray        # (n, 3) float32
    indices: np.ndarray        # (m,) uint32


def meshes_to_glb(groups: list[MeshGroup], name: str = "model",
                  extras: dict | None = None) -> bytes:
    """One mesh, one primitive + material per colour group."""
    blob = bytearray()
    views, accessors, primitives, materials = [], [], [], []

    def add_view(arr: np.ndarray, target: int) -> int:
        data = arr.tobytes()
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(data),
                      "target": target})
        blob.extend(_pad(data))
        return len(views) - 1

    for g in groups:
        if len(g.indices) == 0:
            continue
        pos = np.ascontiguousarray(g.positions, dtype=np.float32)
        nor = np.ascontiguousarray(g.normals, dtype=np.float32)
        idx = np.ascontiguousarray(g.indices, dtype=np.uint32)
        accessors.append({"bufferView": add_view(pos, 34962), "componentType": 5126,
                          "count": len(pos), "type": "VEC3",
                          "min": pos.min(axis=0).tolist(), "max": pos.max(axis=0).tolist()})
        accessors.append({"bufferView": add_view(nor, 34962), "componentType": 5126,
                          "count": len(nor), "type": "VEC3"})
        accessors.append({"bufferView": add_view(idx, 34963), "componentType": 5125,
                          "count": len(idx), "type": "SCALAR"})
        r, gr, b, a = (float(v) for v in g.color)
        mat = {"pbrMetallicRoughness": {"baseColorFactor": [r, gr, b, a],
                                        "metallicFactor": 0.0, "roughnessFactor": 0.9},
               "doubleSided": True}
        if a < 0.99:
            mat["alphaMode"] = "BLEND"
        materials.append(mat)
        n = len(accessors)
        primitives.append({"attributes": {"POSITION": n - 3, "NORMAL": n - 2},
                           "indices": n - 1, "material": len(materials) - 1, "mode": 4})
    gltf = {"asset": {"version": "2.0", "generator": "sensorsense model_library"},
            "scene": 0, "scenes": [{"nodes": [0]}],
            "nodes": [{"name": name, "mesh": 0}],
            "meshes": [{"name": name, "primitives": primitives}],
            "materials": materials, "accessors": accessors, "bufferViews": views,
            "buffers": [{"byteLength": len(blob)}]}
    if extras:
        gltf["asset"]["extras"] = extras
    return write_glb(gltf, bytes(blob))


def triangle_count(glb: bytes) -> int:
    gltf, _ = read_glb(glb)
    acc = gltf.get("accessors", [])
    total = 0
    for mesh in gltf.get("meshes", []):
        for prim in mesh.get("primitives", []):
            if "indices" in prim:
                total += acc[prim["indices"]]["count"] // 3
            else:
                total += acc[prim["attributes"]["POSITION"]]["count"] // 3
    return total
