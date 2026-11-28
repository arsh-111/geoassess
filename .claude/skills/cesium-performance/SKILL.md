---
name: cesium-performance
description: Rules for smooth CesiumJS / Resium interaction (hover, zoom, pan, picking, time animation) in the SensorSense 3D asset view. Load before writing or reviewing any Cesium or Resium code.
---

# Smooth CesiumJS in SensorSense

The old viewer (src/sensorsense/web/app.js) stuttered. Root causes, all to be avoided:

1. Reservoir polygon used `CallbackProperty(..., isConstant=false)` for hierarchy AND height
   -> Cesium re-tessellated the polygon geometry on every frame (~60x/s).
2. Continuous rendering (no `requestRenderMode`) -> full redraw every frame even when idle.
3. 15+ labels with `disableDepthTestDistance: Infinity` and no culling.
4. Every click triggered `flyTo` with long durations; no hover feedback at all.

## Rules

**Rendering**
- Create the viewer with `requestRenderMode: true, maximumRenderTimeChange: Infinity`; call
  `viewer.scene.requestRender()` after any state change you make (colour, level, selection).
- `scene.fxaa = true`, `scene.msaaSamples = 4` (if WebGL2), `scene.globe.depthTestAgainstTerrain = true`
  only when terrain exists. `scene.postProcessStages.fxaa.enabled = true` is cheap.
- Disable what you do not use: `skyAtmosphere`/`fog` may stay; `baseLayer: false`, no ion
  token; `timeline/animation/geocoder/baseLayerPicker/navigationHelpButton: false`.
- `useBrowserRecommendedResolution: true` (default) — do NOT force devicePixelRatio > 1 on
  low-end GPUs.

**Static geometry (BIM meshes)**
- One `Primitive` per element batch with `asynchronous: false`; never Entities for meshes.
- Build geometry once; change colour/opacity via
  `primitive.getGeometryInstanceAttributes(id).color = ColorGeometryInstanceAttribute.toValue(c)`.
- Translucent appearance only for elements that can become translucent (x-ray toggle).
- Compute normals once (`GeometryPipeline.computeNormal`) and pass a bounding sphere.

**Dynamic water surfaces**
- Never per-frame callbacks for geometry. When the selected date changes, update a
  `ConstantProperty` (or rebuild one small Primitive) and `requestRender()`.
- Throttle slider-driven updates to animation frames (`requestAnimationFrame` coalescing).

**Instruments**
- Use a `PointPrimitiveCollection` + `LabelCollection` (or `BillboardCollection`) rather than
  hundreds of Entities. With Resium, `<PointPrimitiveCollection>` / `<PointPrimitive>` are fine.
- Labels: `distanceDisplayCondition` (e.g. 0–1500 m), `scaleByDistance`, and show labels for
  hovered/selected/alerting sensors only when zoomed out. Avoid `disableDepthTestDistance: Infinity`
  on labels; use it on points only (so buried instruments stay visible in x-ray mode).
- Colour updates: mutate `point.color` in place; do not recreate collections.

**Hover and picking**
- Hover: `ScreenSpaceEventHandler` `MOUSE_MOVE`, throttled to ~1 pick per animation frame,
  using `scene.pick` (never `drillPick` on move). Change cursor to pointer, enlarge the point,
  show an HTML tooltip positioned with `SceneTransforms.worldToWindowCoordinates`
  (`wgs84ToWindowCoordinates` in older versions) — tooltip is React DOM, not a Cesium label.
- Click: select; double-click: fly to. Disable Cesium's default double-click tracking:
  `viewer.cesiumWidget.screenSpaceEventHandler.removeInputAction(LEFT_DOUBLE_CLICK)`.
- Placing a new sensor: `scene.pickPosition` on the BIM surface (requires
  `scene.pickTranslucentDepth = true` for translucent meshes) -> convert world -> local ENU
  with the inverse of `Transforms.eastNorthUpToFixedFrame(origin)`.

**Camera**
- Smooth zoom/pan: keep inertia (`screenSpaceCameraController.inertiaZoom ≈ 0.8`,
  `inertiaTranslate ≈ 0.9`, `inertiaSpin ≈ 0.9`), set `minimumZoomDistance` (~5 m) and
  `maximumZoomDistance` (~5 km) for asset scale, `enableCollisionDetection` on.
- Zoom toward the cursor is default; do not override `zoomFactor` aggressively (≤ 3).
- `camera.flyTo` with `duration: 0.8–1.2 s` and `easingFunction: EasingFunction.CUBIC_IN_OUT`;
  cancel an in-flight flight (`camera.cancelFlight()`) before starting another.
- Fit to asset on open with `camera.flyToBoundingSphere(sphere, { offset: HeadingPitchRange })`.

**React + Resium**
- Keep the `<Viewer>` mounted while navigating inside an asset; unmount only when leaving the
  asset. Memoise props (`useMemo`) — Resium re-applies changed props.
- Never put fast-changing values (slider day, hover id) into props of large components; store
  them in a ref/Zustand store and apply imperatively + `requestRender()`.
- Cesium static assets: `vite-plugin-cesium` (or copy `Build/Cesium/{Workers,Assets,Widgets,ThirdParty}`
  and set `window.CESIUM_BASE_URL`). Pin the cesium version.

## Verification
- In dev tools Performance panel, idle scene must show ~0 frames/s (request render mode).
- Hover over 20 sensors quickly: no frame > 50 ms. Dragging the time slider: ≥ 30 fps.
- Report measured numbers in coordination/STATUS.md.

## 3D inspection controls (round 2: inspect along x, y and z)
Users found globe-style panning poor for inspecting an asset. Provide, all smooth under the
rules above:
- **Orbit mode (default in the asset workspace)**: rotate / tilt / zoom around the asset centre
  like a CAD viewer. Use `camera.lookAtTransform(Transforms.eastNorthUpToFixedFrame(target),
  offset)` with the target at the asset (or selected sensor) centre; left-drag rotates (heading),
  right/ctrl-drag tilts (pitch), wheel zooms toward the target, middle/shift-drag pans the target
  in the local E-N plane. Release with `camera.lookAtTransform(Matrix4.IDENTITY)` when switching
  to free mode. Allow pitch below the horizon so users can look up from underground.
- **View cube / axis gizmo + presets**: an HTML overlay showing E (x, red), N (y, green), U (z,
  blue) synced to the camera heading/pitch on `camera.changed` (set
  `camera.percentageChanged = 0.01`); click faces for top / front (from south) / side (from
  east) / isometric; "reset view" fits the asset. Animate with `flyTo` ≤ 0.8 s.
- **Axis section planes**: `ClippingPlaneCollection` with up to 3 planes (normals ±E, ±N, ±U) in
  the asset's local frame (`modelMatrix` = ENU frame), sliders per axis with the asset extent as
  range, "flip side" toggle, and an edge highlight (`edgeWidth`, `edgeColor`). Apply to the BIM
  primitives and the globe (`globe.clippingPlanes`). Update `plane.distance` in place (no
  rebuild) and `requestRender()`.
- **Underground view**: `scene.screenSpaceCameraController.enableCollisionDetection = false` when
  underground mode is on; `globe.translucency.enabled = true`, `frontFaceAlphaByDistance` for a
  see-through ground; `globe.undergroundColor` dark. Instruments stay visible (points with
  `disableDepthTestDistance`).
- **Vertical exaggeration** (flat sites such as airports): `scene.verticalExaggeration` (Cesium ≥
  1.116) with the BIM meshes scaled by the same factor about the datum (scale the modelMatrix in
  U), sensors' positions transformed identically; slider 1–10×.
- **External library models**: glTF/GLB via `Model.fromGltfAsync({url, modelMatrix})` placed with
  ENU frame × translation(position) × rotation(heading) × scale; 3D Tiles via
  `Cesium3DTileset.fromUrl`. Show licence/attribution in the viewer credits. Models obey the same
  clipping planes and requestRender rules.
