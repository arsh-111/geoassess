# Realistic 3D scenes ("scene3d")

The asset workspace can show a realistic, generated 3D scene of an asset instead of the
schematic BIM. This document covers the audit of the previous viewer, the architecture of the
asset-generation framework, how to build and extend scenes, performance measures, and licences.

Status: scenes exist for every asset type in the app:

| Type | Adapter | Content |
|---|---|---|
| dam | `adapters/dam.py` (hand-made reference) | Zoned embankment, ogee spillway and chute, intake and bridge, valve house, weirs, riprap, carved channels and roads |
| tailings | `adapters/dam.py` (shares the dam layout) | As the dam, with a tailings-coloured water tint |
| mine | `adapters/bim.py` (generic) | 130 m benched pit carved into the DEM, rock on steep walls and gravel in the pit, waste dump, plant, office, survey pillar, wells |
| lake | `adapters/bim.py` | Lake basin, shoreline embankment, outlet weir, pump station, toe drain; the lake level follows its sensor |
| metro_station | `adapters/bim.py` | Street level over soft clay and sand strata; diaphragm walls, struts, base slab and running tunnel below ground (seen in X-ray or underground view), adjacent building |
| airport | `adapters/bim.py` | Runway, taxiway and apron pavements, subgrade, terminal, met station on graded clay ground |

Bridges, slopes and tunnels are not asset types in SensorSense yet. Once a template exists,
the generic adapter covers it with a config alone (see *Extending*).

## 1. Audit of the previous viewer (summary)

| Area | Before | Kept / changed |
|---|---|---|
| Geometry | BIM JSON from `GET /assets/{id}/model`, packed in the browser into one GLB per group (`structure`, `ground`); valley terrain on a 30 m grid (~2.3k triangles); embankment lofts; all other parts are boxes; flat colours | BIM kept as the fallback ("schematic"); the realistic scene is added on top |
| Instruments | `PointPrimitiveCollection` and labels, picked in screen space (no `scene.pick`: a glTF pick pass measured 54–88 ms) | Kept unchanged. 3D instrument models are added only at close range |
| X-ray / underground | Model colour alpha (0.2 / 0.25) | Same alphas, applied as tileset styles |
| Section planes, exaggeration | `ClippingPlaneCollection` in local ENU; `displayFrame` = ENU × scale(1, 1, k) | Same frame and planes on every tileset |
| Water | Prism moved by the level sensor (RL-01) per replay day | Kept (replay and monitoring unchanged) |
| Rendering | `requestRenderMode`, fixed SW light, no shadows, no IBL | Sun from the scene config, optional shadows, sky irradiance (spherical harmonics) from the HDRI |

The previous viewer had no limitation that Cesium could not handle: Cesium 1.124 supports 3D Tiles
1.1, `EXT_mesh_gpu_instancing`, `EXT_texture_webp`, PBR, shadows and image-based lighting. So
**CesiumJS is retained**; Three.js / React Three Fiber were not needed.

## 2. Architecture

```
scene3d/configs/dam.json        what to build: extent, terrain look, strata, materials,
                                scatter rules, lighting, output         (config, validated)
        +
scene3d adapters/<type>.py      engineering truth from scenario/layout.py: embankment,
                                spillway, intake, weirs, channels, roads, protected zones
        |
        v   sensorsense.scene3d.spec   (numpy, deterministic, unit-tested; no Blender)
spec.json + heights.f32 + masks.u8 + strata.f32 + scatter_*.f32
        |
        v   Blender 5.2 (headless): scene3d/blender/build_scene.py + sstwin/
terrain quadtree tiles (baked PBR textures), geology walls + stratum surfaces,
structures (one mesh, one draw call per material), GPU-instanced vegetation/riprap,
sky spherical harmonics                                  -> GLB per tile + blender_outputs.json
        |
        v   sensorsense.scene3d.package
shared content-hashed images, gzip, 3D Tiles 1.1 tilesets, manifest.json
        |
        v
data/scene3d/<asset_type>/<version>/ + current.json
        |
  GET /api/v1/assets/{id}/scene  -> SceneManifest (404 when none is built)
  GET /static/scene/...          -> files (immutable cache, gzip)
        |
        v   frontend: SceneLayer (Cesium3DTileset per layer), InstrumentModelLayer, SceneBadge
```

Rules:

* **Placement lives in the spec, not in Blender.** Blender only turns the spec into meshes,
  materials, bakes and glTF. This keeps the scene deterministic and testable without Blender.
  The version is a content hash of the spec plus the realiser code.
* **Engineering geometry comes from the template.** The embankment, spillway crest and
  instrument positions use `scenario/layout.py`, the same source as the simulator and the BIM.
  Near structures and instruments ("protected" zones), the terrain equals the analytic design
  ground. A test checks this at every instrument.
* **Instrument coordinates are unchanged.** The scene uses the same local ENU frame
  (x east, y north, z up above the asset datum).

### Layers (3D Tiles)

| Layer | Content | LOD |
|---|---|---|
| terrain | DEM with valley shaping, ranges and faded noise detail. The spillway cut, river and discharge channels are carved in; road corridors are graded. Textures are baked from slope, masks (drawdown, silt, channel, disturbed ground) and noise blends of open-licence PBR sets | Quadtree, REPLACE: 16 m, 8 m and 4 m grids, each tile with its own baked colour and normal map and edge skirts |
| geology | Perimeter walls with the strata bands (topsoil, colluvium, weathered and fresh sandstone) and the stratum boundary surfaces. This is the cross-section when sectioned or in underground view | Single tile |
| structure | Zoned embankment (riprap face, asphalt crest, rockfill; filter and clay core inside), WES ogee spillway with chute, stilling basin and pier; intake tower with access bridge; valve house; seepage weirs; crest parapet and guardrail; weather station; roads; river water; riprap boulders | Single tile; posts and boulders GPU-instanced |
| vegetation | Shrubs, riparian shrubs, deadwood and boulders, placed by rules (slope, flooding, exclusions, channel proximity, clumping noise) | ADD-refined 4×4 tiles: each tile loads within ~400 m |

### Provenance

`provenance` is `synthetic`, `design` or `surveyed`, plus a note. The demo dam is
**synthetic**. The workspace always shows a badge with the note and the source credits, and the
*Scene → Tint by provenance* toggle colours the geometry by provenance. Surveyed data (a real
DEM, point clouds or as-built models) would come in through an adapter or config, with
`provenance: "surveyed"`.

### Performance measures

* **Level of detail:** terrain quadtree with geometric errors (14 m, 5 m, 0); vegetation loads
  per tile only when the camera is near; instrument models only within 450 m; Cesium
  dynamic and foveated SSE.
* **GPU instancing:** `EXT_mesh_gpu_instancing` for plants, rocks, riprap and posts. A model
  variant's mesh is stored once per tile.
* **Compression:** WebP textures (`EXT_texture_webp`) and gzip transport (pre-compressed
  `.gz` files). Draco and meshopt cannot be used on the build machine: Windows Application
  Control blocks Blender's encoder DLLs. `output.compression` is kept so they can be turned on
  where the encoders load.
* **Caching:** versioned directories served with `Cache-Control: immutable`. Images are
  content-addressed and shared between tiles, so Cesium's resource cache fetches each once.
  Tileset `cacheBytes` is 768 MB.
* **Lazy loading:** the scene is fetched only for the open asset, and tiles stream by
  view. Without a built scene (404) the schematic BIM shows as before.
* **On-demand rendering:** `requestRenderMode` is unchanged; tile loads and toggles call
  `requestRender()`.

## 3. Building a scene

Requirements: Blender ≥ 4.2 (tested with 5.2.6 LTS, portable), the Python environment of
this repo and network access to `api.polyhaven.com` for the first build.

```powershell
$env:SENSORSENSE_BLENDER = "D:\AgenticAI\tools\blender-5.2.6-windows-x64\blender.exe"
python scripts/build_scene.py scene3d/configs/dam.json             # full quality (~8–10 min)
python scripts/build_scene.py scene3d/configs/dam.json --quality 0.25 --preview   # draft
```

The build:

1. Validates the config.
2. Writes the spec.
3. Downloads the sources once into `data/scene3d/sources/`, recording sha256 hashes in
   `sources.lock.json`. A later download that differs from the lock is refused.
4. Runs Blender headless.
5. Packages the result and installs it to `data/scene3d/<type>/<version>/`.

`--preview` also writes Cycles stills (`preview_*.png`) next to the installed scene.
`data/` is git-ignored.

## 4. Extending to another asset type

**Usually config only.** `adapters/bim.py` turns any template's BIM into a scene:
- its ground function becomes the DEM, exact near structures and instruments;
- each structural element becomes a textured mesh, with materials chosen by IFC class or
  element id;
- ground classes (`IfcGeographicElement`, `IfcGeotechnicalStratum`, `IfcEarthworksCut`) are
  left to the DEM and the geology layer, and cuts are textured as disturbed ground;
- water surfaces keep following their level sensors.

To add a type:
1. Copy a config, for example `scene3d/configs/mine.json`.
2. Set `terrain.valley.module` and `terrain.valley.ground`. Use `terrain_up` when a fill
   element would otherwise coincide with the ground.
3. Set the extent: its span divided by `step_m` must be a multiple of 4, for the tile
   quadtree.
4. Set strata, materials (from `sources.SOURCES`, open licences only) and scatter.
5. Register the type in `adapters.get_adapter`.

**Hand-made adapter for more detail**, as for the dam. Write `build(cfg) -> Site` using
the primitives in `prims.py` (`loft`, `prism`, `extrude`, `box`, `cylinder`, `ribbon`,
`instances`, `mesh`), and add channels and roads that are carved into the DEM. Read
dimensions from the template's layout; do not hard-code them twice.

`tests/unit/scene3d/test_spec.py` builds every config and checks that the DEM never rises
above the template's design ground at any instrument.

## 5. Licences

Every texture, model and HDRI comes from Poly Haven under **CC0 1.0**. They are listed in
`src/sensorsense/scene3d/sources.py` with page and licence; the authors are recorded at fetch
time. The manifest carries credits, and the viewer shows them in the scene badge. Instrument
models are generated in the browser (`instrumentShapes.ts`). No asset with a non-commercial
or unclear licence is used.

## 6. Known limits

* The realistic scene is per asset **type** (the stock template layout). An asset whose
  geometry differs from the template should use the schematic BIM.
* Element picking (BIM element properties) works in the schematic mode only; the realistic
  tiles carry no per-element features. Instrument selection works in both modes.
* No Draco or meshopt compression on this build machine (see above).
* The reservoir water is still the replay-driven prism from the BIM.
