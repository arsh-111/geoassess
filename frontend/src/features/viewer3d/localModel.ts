import {
  Axis,
  Cartesian3,
  Color,
  ColorBlendMode,
  Math as CesiumMath,
  Matrix3,
  Matrix4,
  Model,
  ShadowMode,
} from 'cesium';
import type { BimElement, ExternalModel } from '../../api/types';

/** Terrain-like elements become see-through in underground mode. */
export const isGround = (e: BimElement) => e.ifc_class === 'IfcGeographicElement';

/**
 * Options for every Model we load. Cesium >= 1.121 gives each Model a dynamic atmosphere
 * environment map that is regenerated on camera/clock changes and keeps requesting renders
 * (measured: ~10 rendered fps while orbiting, non-zero idle frames). Static BIM does not need
 * it, nor shadows.
 */
export const STATIC_MODEL_OPTIONS = {
  environmentMapOptions: { enabled: false },
  shadows: ShadowMode.DISABLED,
} as const;

let inMemorySeq = 0;

/**
 * Load an in-memory GLB (local ENU coordinates) as a Model; resolves to null if cancelled.
 * `gltf` accepts a binary buffer (used by Cesium internally for 3D Tiles; not in the typings).
 * Cesium's ResourceCache keys glTF loaders by resource URL, so every buffer gets a unique
 * virtual base path; nothing is fetched because the GLB embeds its binary chunk.
 */
export async function loadLocalModel(
  glb: Uint8Array,
  id: unknown,
  isCancelled: () => boolean,
): Promise<Model | null> {
  inMemorySeq += 1;
  const model = await Model.fromGltfAsync({
    gltf: glb,
    basePath: `${window.location.origin}/__in-memory__/${inMemorySeq}/model.glb`,
    id,
    upAxis: Axis.Z,
    forwardAxis: Axis.X,
    // Exaggeration is applied by us (modelMatrix scale) so sensors and models stay aligned.
    enableVerticalExaggeration: false,
    backFaceCulling: false,
    colorBlendMode: ColorBlendMode.HIGHLIGHT,
    color: Color.WHITE,
    ...STATIC_MODEL_OPTIONS,
  } as unknown as Parameters<typeof Model.fromGltfAsync>[0]);
  if (isCancelled()) {
    model.destroy();
    return null;
  }
  return model;
}

/** frame x translation(position) x rotation(heading about U, clockwise from north) x scale. */
export function placementMatrix(
  frame: Matrix4,
  m: Pick<ExternalModel, 'position' | 'heading_deg' | 'scale'>,
) {
  const rot = Matrix3.fromRotationZ(-CesiumMath.toRadians(m.heading_deg));
  const local = Matrix4.fromRotationTranslation(
    rot,
    new Cartesian3(m.position.east, m.position.north, m.position.up),
  );
  Matrix4.multiplyByUniformScale(local, m.scale, local);
  return Matrix4.multiply(frame, local, new Matrix4());
}
