"""Free model library: manifest policy, registry contract, GLB tooling, fetch script."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import struct
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from sensorsense.contracts import schemas
from sensorsense.contracts.catalog import ASSET_TYPES
from sensorsense.contracts.domain import LibraryEntry
from sensorsense.model_library import glb, manifest, registry

ROOT = Path(__file__).resolve().parents[3]
MODELS = ROOT / "data" / "external_models"


def _fetch_module():
    spec = importlib.util.spec_from_file_location("fetch_model_library",
                                                  ROOT / "scripts" / "fetch_model_library.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# --------------------------------------------------------------------------- manifest policy
def test_manifest_has_4_to_8_open_licence_entries():
    assert 4 <= len(manifest.MANIFEST) <= 8
    assert manifest.ALLOWED_LICENCES <= {"CC0-1.0", "CC-BY-4.0", "CC-BY-3.0", "ODbL-1.0"}
    for m in manifest.MANIFEST:
        assert m.licence in manifest.ALLOWED_LICENCES, m.library_id
        assert "NC" not in m.licence and "ND" not in m.licence


def test_every_entry_is_documented():
    ids = [m.library_id for m in manifest.MANIFEST]
    files = [m.file_name for m in manifest.MANIFEST]
    assert len(set(ids)) == len(ids) and len(set(files)) == len(files)
    for m in manifest.MANIFEST:
        assert m.source_url.startswith("https://") and m.licence_url.startswith("https://")
        assert m.download_url.startswith("https://")
        assert len(m.licence_quote) > 40 and m.attribution
        assert m.format == "glb" and m.file_name.endswith(".glb")
        assert "/" not in m.file_name and "\\" not in m.file_name and ".." not in m.file_name
        assert m.suggested_asset_types and set(m.suggested_asset_types) <= set(ASSET_TYPES)
        assert m.fetch in {"polyhaven_gltf", "zip_ifc"}
        assert m.sha256 and len(m.sha256) == 64 and m.size_bytes and m.size_bytes < 20 * 2**20
        if m.licence.startswith("CC-BY"):
            assert "CC BY" in m.attribution        # attribution is mandatory for CC BY
        if m.fetch == "zip_ifc":
            assert m.member and m.archive_md5


def test_every_asset_type_gets_suggestions():
    covered = {t for m in manifest.MANIFEST for t in m.suggested_asset_types}
    assert covered == set(ASSET_TYPES)


# --------------------------------------------------------------------------- registry contract
def test_registry_contract(monkeypatch, tmp_path):
    monkeypatch.setenv("SENSORSENSE_MODELS_DIR", str(tmp_path))
    entries = registry.list_entries()
    assert len(entries) == len(manifest.MANIFEST)
    for e in entries:
        assert isinstance(e, LibraryEntry)
        assert registry.get_entry(e.library_id) == e
        assert e.local_path(str(tmp_path)) == f"{tmp_path}/{e.file_name}"
        # what the backend builds from it validates against the API schema
        schemas.LibraryModel(id=e.library_id, name=e.name, description=e.description,
                             format=e.format, licence=e.licence, attribution=e.attribution,
                             source_url=e.source_url,
                             suggested_asset_types=list(e.suggested_asset_types),
                             size_bytes=e.size_bytes, available=False)
        assert not registry.is_available(e, tmp_path)
    with pytest.raises(KeyError):
        registry.get_entry("no-such-model")


def test_registry_prefers_the_lock_file(monkeypatch, tmp_path):
    monkeypatch.setenv("SENSORSENSE_MODELS_DIR", str(tmp_path))
    first = manifest.MANIFEST[0]
    (tmp_path / registry.LOCK_NAME).write_text(json.dumps(
        {"entries": {first.library_id: {"sha256": "ab" * 32, "size_bytes": 123}}}))
    (tmp_path / first.file_name).write_bytes(b"x")
    e = registry.get_entry(first.library_id)
    assert e.sha256 == "ab" * 32 and e.size_bytes == 123
    assert registry.is_available(e, tmp_path)
    (tmp_path / registry.LOCK_NAME).write_text("{not json")     # broken lock -> manifest
    assert registry.get_entry(first.library_id).sha256 == first.sha256


def test_registry_never_returns_a_disallowed_licence(monkeypatch):
    bad = replace(manifest.MANIFEST[0], library_id="nc-model", licence="CC-BY-NC-4.0")
    monkeypatch.setattr(registry, "MANIFEST", [*manifest.MANIFEST, bad])
    assert "nc-model" not in {e.library_id for e in registry.list_entries()}
    with pytest.raises(KeyError):
        registry.get_entry("nc-model")


# --------------------------------------------------------------------------- GLB tooling
def _cube_group() -> glb.MeshGroup:
    p = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], np.float32)
    return glb.MeshGroup((0.5, 0.5, 0.5, 1.0), p, np.tile([0, 0, 1], (4, 1)).astype(np.float32),
                         np.array([0, 1, 2, 0, 2, 3], np.uint32))


def test_meshes_to_glb_roundtrip():
    data = glb.meshes_to_glb([_cube_group(), replace(_cube_group(), color=(1, 0, 0, 0.5))],
                             name="t", extras={"k": 1})
    gltf, binary = glb.read_glb(data)
    assert gltf["asset"]["version"] == "2.0" and gltf["asset"]["extras"] == {"k": 1}
    assert len(gltf["meshes"][0]["primitives"]) == 2
    assert gltf["materials"][1]["alphaMode"] == "BLEND"
    assert glb.triangle_count(data) == 4
    assert len(data) % 4 == 0 and len(binary) >= gltf["buffers"][0]["byteLength"]


def test_pack_gltf_embeds_buffers_and_images(tmp_path):
    positions = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], np.float32).tobytes()
    (tmp_path / "m.bin").write_bytes(positions)
    (tmp_path / "tex.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    gltf = {"asset": {"version": "2.0"}, "buffers": [{"uri": "m.bin", "byteLength": 36}],
            "bufferViews": [{"buffer": 0, "byteLength": 36}],
            "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"}],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
            "images": [{"uri": "tex.png"}]}
    (tmp_path / "m.gltf").write_text(json.dumps(gltf))
    out, binary = glb.read_glb(glb.pack_gltf(tmp_path / "m.gltf"))
    assert "uri" not in out["buffers"][0] and "uri" not in out["images"][0]
    assert out["images"][0]["mimeType"] == "image/png"
    view = out["bufferViews"][out["images"][0]["bufferView"]]
    assert binary[view["byteOffset"]:view["byteOffset"] + 4] == b"\x89PNG"
    assert binary[:36] == positions
    assert glb.triangle_count(glb.pack_gltf(tmp_path / "m.gltf")) == 1


def test_pack_gltf_refuses_escaping_or_remote_uris(tmp_path):
    for uri in ("../secret.bin", "https://example.org/x.bin"):
        (tmp_path / "m.gltf").write_text(json.dumps(
            {"asset": {"version": "2.0"}, "buffers": [{"uri": uri, "byteLength": 1}]}))
        with pytest.raises(ValueError):
            glb.pack_gltf(tmp_path / "m.gltf")


def test_read_glb_rejects_garbage():
    with pytest.raises((ValueError, struct.error)):
        glb.read_glb(b"not a glb at all")


# --------------------------------------------------------------------------- fetch script
def test_fetch_script_lists_offline(tmp_path, capsys):
    fetch = _fetch_module()
    assert fetch.main(["--list", "--dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert all(m.library_id in out for m in manifest.MANIFEST)


def test_fetch_refuses_disallowed_licence(tmp_path):
    fetch = _fetch_module()
    bad = replace(manifest.MANIFEST[0], licence="CC-BY-NC-4.0")
    with pytest.raises(ValueError, match="not allowed"):
        fetch.fetch(bad, tmp_path, force=True)


def test_mesh_bin_reader_and_recentre(tmp_path):
    fetch = _fetch_module()
    pos = np.array([[10, 5, 20], [12, 5, 20], [12, 9, 24]], np.float32)
    nor = np.tile([0, 1, 0], (3, 1)).astype(np.float32)
    idx = np.array([0, 1, 2], np.uint32)
    meta = json.dumps({"groups": [{"color": [1, 1, 1, 1], "vertices": 3, "indices": 3}],
                       "elements": 1}).encode()
    path = tmp_path / "mesh.bin"
    path.write_bytes(struct.pack("<I", len(meta)) + meta + pos.tobytes() + nor.tobytes()
                     + idx.tobytes())
    groups, info = fetch.read_mesh_bin(path)
    assert info["elements"] == 1 and np.allclose(groups[0].positions, pos)
    extent = fetch.recentre(groups)["extent_m"]
    p = groups[0].positions
    assert p[:, 1].min() == 0 and abs(p[:, 0].min() + p[:, 0].max()) < 1e-6
    assert extent == {"x": 2.0, "y_up": 4.0, "z": 4.0}


# --------------------------------------------------------------------------- downloaded files
@pytest.mark.parametrize("item", manifest.MANIFEST, ids=lambda m: m.library_id)
def test_downloaded_file_matches_manifest(item):
    path = MODELS / item.file_name
    if not path.exists():
        pytest.skip("not downloaded (run scripts/fetch_model_library.py)")
    data = path.read_bytes()
    assert hashlib.sha256(data).hexdigest() == item.sha256
    assert len(data) == item.size_bytes
    gltf, _ = glb.read_glb(data)
    assert gltf["asset"]["version"] == "2.0" and glb.triangle_count(data) > 100
