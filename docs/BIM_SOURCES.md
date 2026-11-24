# Using existing (third-party) BIM / 3D models

Status: **feasibility study, not implemented.** The current build keeps generating its own
IFC-style models per asset type. This note records what is available, what it costs to use,
and the smallest change that would let an asset use an external model with our sensors
placed on it.

## What we found (November 2026)

| Source | What | Licence (as published) | Fit for our assets |
|---|---|---|---|
| GNI BIM Dataset (TUM) | 224 IFC building models | CC BY 4.0 | Buildings only; useful for metro station / terminal buildings |
| Open IFC Model Repository (Univ. of Auckland) | ~130 IFC models for interoperability tests | Creative Commons (check per model) | Mostly buildings |
| Kaggle IFC sample sets | Small sample buildings | One set labelled CC0 | Demos only |
| buildingSMART IFC 4.3 bridge sample (UCM) | IFC 4.3 bridge example | CC BY-NC-SA 4.0 | Infrastructure, but **non-commercial only** |
| bSI RailwayRoom test code | Synthetic IFC 4.3 rail cases | Not stated in search results | Rail/metro tests; verify LICENSE before use |
| Open Infra Studio (OpenAEC) | Tool exporting georeferenced IFC 4.3 (terrain, pavement, earthworks) | GPL-3.0 (tool) | Best route to *create* open infrastructure IFC ourselves |
| Cesium OSM Buildings | Global 3D building tiles | Data ODbL; access via Cesium ion token under Cesium's terms | City context around metro / airport sites; needs an ion account |

Gaps: we found **no openly licensed IFC models of dams, open-pit mines, lakes, metro stations
or airports** as complete assets. Openly available models are overwhelmingly buildings. Real
infrastructure models usually belong to owners and contractors, so in practice they arrive as
a client's own IFC export, under that client's terms. Not yet checked: terms for Google
Photorealistic 3D Tiles and the Copernicus GLO-30 DEM licence (terrain). Verify both before
relying on them.

## How an external model would plug in

### Pipeline (all open source)
```
IFC (client / open dataset)
  ├─ browser: web-ifc (@thatopen/components) parses IFC directly        [verify licence of each package;
  │                                                                       some of that ecosystem is AGPL]
  └─ server:  IfcOpenShell / IfcConvert -> glTF (GLB) -> 3D Tiles (b3dm/glb)
              (e.g. ifc2b3dm, Py3DTilers; or Cesium ion Design Tiler if a commercial service is acceptable)
```
CesiumJS renders glTF and 3D Tiles natively, so the recommended path for us is:
**IFC -> GLB/3D Tiles on the server, keep IFC GlobalIds as per-feature metadata**, so a click
on the model returns the IFC element and its properties.

### Georeferencing
If the IFC carries `IfcMapConversion` / site coordinates, use them. Otherwise the user places
the model once (origin longitude/latitude/height, heading, scale) in a "place model" step.
Our local ENU frame then stays the asset origin, and the model gets a transform into it.

### Sensors on an external model
This already fits the current contract:
- `SensorCreate.position` is local ENU. The frontend's placement mode uses `scene.pickPosition`
  on whatever is rendered, whether our mesh or a 3D Tiles model.
- `SensorCreate.host_element` stores the picked element's id. For an IFC-derived tileset that is
  the IFC GlobalId from the feature metadata, so the link survives model updates.

### Proposed contract extension (additive, backwards compatible)
```python
class ExternalModel(Model):
    id: str
    format: Literal["gltf", "3dtiles", "ifc"]
    url: str                              # served by the assets service or a CDN
    origin: GeoPoint                      # where the model's local origin sits
    heading_deg: float = 0.0
    scale: float = 1.0
    licence: str                          # e.g. "CC-BY-4.0"; shown in the viewer credits
    attribution: str
    global_id_property: str | None = "GlobalId"   # feature metadata key holding the IFC id

class BimModel(Model):
    ...existing fields...
    external_models: list[ExternalModel] = []
```
New endpoints (assets service):
`POST /assets/{id}/models` (upload IFC/GLB, 201, starts conversion),
`GET /assets/{id}/models/{model_id}` (conversion status),
`DELETE /assets/{id}/models/{model_id}`.

### Effort and risks
- Conversion service (IfcOpenShell + 3D Tiles packing): the largest piece. IfcOpenShell has
  compiled parts, so check it against this machine's Application Control policy first.
- Large IFC files (hundreds of MB) need background jobs and tiling, not a request/response.
- Licence tracking per model (attribution in the viewer; NC licences barred from commercial use).
- Our synthetic sensors' physics assumes our own geometry (distance to reservoir, slope
  zones). On an external model, simulated data for user-added sensors would use the
  template's physics by position only. Real deployments would ingest real readings instead.
