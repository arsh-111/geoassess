"""Scene generation without Blender: config validation, terrain, masks, scatter, tilesets."""

from __future__ import annotations

import json

import numpy as np
import pytest

from sensorsense.bim import dam as bim_dam
from sensorsense.scenario.templates.dam import DamTemplate
from sensorsense.scene3d import config, package, spec
from sensorsense.scene3d.adapters import get_adapter
from sensorsense.scene3d.terrain import inside_polygon

CFG = "scene3d/configs/dam.json"


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("spec")
    cfg = config.load(CFG)
    return cfg, spec.build(cfg, out), out


def test_config_rejects_unknown_material_and_closed_licence():
    raw = json.loads(open(CFG, encoding="utf-8").read())
    raw["terrain"]["surface"]["rock"] = "nope"
    with pytest.raises(ValueError, match="materials not defined"):
        config.SceneConfig.model_validate(raw)
    raw = json.loads(open(CFG, encoding="utf-8").read())
    raw["scatter"][0]["models"] = ["sketchfab:something"]
    with pytest.raises(ValueError, match="open-licence"):
        config.SceneConfig.model_validate(raw)


def test_spec_is_deterministic(built, tmp_path):
    cfg, _, out = built
    spec.build(cfg, tmp_path)
    assert spec.digest(tmp_path) == spec.digest(out)


def test_design_ground_preserved_near_structures_and_instruments(built):
    cfg, s, out = built
    g = s["terrain"]["grid"]
    h = np.fromfile(out / "heights.f32", "<f4").reshape(g["ny"], g["nx"])
    for sensor in DamTemplate().sensor_definitions():
        e, n, _ = sensor.position
        i = int(round((e - g["east0"]) / g["step"]))
        j = int(round((n - g["north0"]) / g["step"]))
        e0, n0 = g["east0"] + i * g["step"], g["north0"] + j * g["step"]
        # same analytic valley as the BIM (bim.dam.terrain_up), unless a design cut lowers it
        assert h[j, i] <= bim_dam.terrain_up(e0, n0) + 0.05, sensor.code


def test_masks_and_scatter_rules(built):
    cfg, s, out = built
    g = s["terrain"]["grid"]
    m = np.fromfile(out / "masks.u8", np.uint8).reshape(g["ny"], g["nx"], 4)
    assert m[..., 1].max() == 255 and m[..., 2].max() > 200      # submerged + channels exist
    site = get_adapter("dam")(cfg.model_dump())
    for sc in s["scatter"]:
        rows = np.fromfile(out / sc["file"], "<f4").reshape(-1, 8)
        assert len(rows) == sc["count"] > 0
        if sc["layer"] != "vegetation":
            continue
        for poly in site.exclusion:
            assert not inside_polygon(rows[:, 0], rows[:, 1], poly).any(), sc["id"]


def test_tilesets_quadtree_and_vegetation():
    items = [{"layer": "terrain", "level": lv, "x": x, "y": y, "file": f"terrain/t{lv}{x}{y}.glb",
              "min": [0, 0, 0], "max": [1, 1, 1]}
             for lv in range(3) for x in range(2 ** lv) for y in range(2 ** lv)]
    items += [{"layer": "vegetation", "x": 0, "y": 0, "file": "vegetation/v.glb",
               "min": [0, 0, 0], "max": [5, 5, 5]}]
    ts = package.tilesets(items)
    root = ts["terrain"]["root"]
    assert len(root["children"]) == 4 and len(root["children"][0]["children"]) == 4
    assert root["children"][0]["children"][0]["geometricError"] == 0
    veg = ts["vegetation"]["root"]
    assert veg["refine"] == "ADD" and "content" not in veg
    assert veg["children"][0]["children"][0]["content"]["uri"] == "v.glb"


def test_externalise_images_shares_files_and_keeps_geometry(tmp_path):
    from sensorsense.model_library.glb import read_glb, write_glb

    pos = b"\x01" * 36
    img = b"RIFF" + b"\x00" * 28
    gltf = {"asset": {"version": "2.0"}, "buffers": [{"byteLength": 36 + 32}],
            "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 32},
                            {"buffer": 0, "byteOffset": 32, "byteLength": 36}],
            "accessors": [{"bufferView": 1, "componentType": 5126, "count": 3, "type": "VEC3"}],
            "images": [{"bufferView": 0, "mimeType": "image/webp"}]}
    glb = write_glb(gltf, img + pos)
    a = package.externalise_images(glb, tmp_path / "images", "../images")
    b = package.externalise_images(glb, tmp_path / "images", "../images")
    assert a == b and len(list((tmp_path / "images").iterdir())) == 1
    out, binary = read_glb(a)
    assert out["images"][0]["uri"].startswith("../images/") and "bufferView" not in out["images"][0]
    view = out["bufferViews"][out["accessors"][0]["bufferView"]]
    assert binary[view["byteOffset"]: view["byteOffset"] + 36] == pos


@pytest.mark.parametrize("asset_type", ["mine", "lake", "metro_station", "airport", "tailings"])
def test_every_asset_type_builds_and_keeps_design_ground(asset_type, tmp_path):
    from sensorsense.scenario.registry import get_template

    cfg = config.load(f"scene3d/configs/{asset_type}.json")
    s = spec.build(cfg, tmp_path)
    assert s["asset_type"] == asset_type and s["primitives"]
    g = s["terrain"]["grid"]
    h = np.fromfile(tmp_path / "heights.f32", "<f4").reshape(g["ny"], g["nx"])
    tpl = get_template(asset_type)
    insts = tpl.sensor_definitions() if hasattr(tpl, "sensor_definitions") else tpl.instruments()
    for inst in insts:
        e, n, _ = inst.position
        i = int(round((e - g["east0"]) / g["step"]))
        j = int(round((n - g["north0"]) / g["step"]))
        if not (0 <= i < g["nx"] and 0 <= j < g["ny"]):
            continue
        e0, n0 = g["east0"] + i * g["step"], g["north0"] + j * g["step"]
        # never above the template's design ground (a fill may sit on top of the DEM)
        assert h[j, i] <= tpl.ground_level(e0, n0) + 0.05, inst.code
