import {
  BoundingSphere,
  Cartesian3,
  ComponentDatatype,
  Geometry,
  GeometryAttribute,
  GeometryPipeline,
  Matrix4,
  PrimitiveType,
  Transforms,
} from 'cesium';
import type { BimElement, BimModel, LocalPosition } from '../../api/types';
import { triangulate } from './triangulate';

/** Local ENU (metres, origin = asset origin) -> Earth-fixed frame. */
export function enuFrame(model: BimModel): Matrix4 {
  const o = model.site.origin;
  return Transforms.eastNorthUpToFixedFrame(
    Cartesian3.fromDegrees(o.longitude, o.latitude, o.height ?? 0),
  );
}

/** World (ECEF) point -> local ENU position, rounded to centimetres. */
export function worldToLocal(enu: Matrix4, world: Cartesian3): LocalPosition {
  const inv = Matrix4.inverseTransformation(enu, new Matrix4());
  const p = Matrix4.multiplyByPoint(inv, world, new Cartesian3());
  const r = (v: number) => Math.round(v * 100) / 100;
  return { east: r(p.x), north: r(p.y), up: r(p.z) };
}

/** Build a static mesh geometry in local coordinates, with normals computed once. */
export function meshGeometry(mesh: NonNullable<BimElement['mesh']>): Geometry {
  const positions = new Float64Array(mesh.positions);
  const geometry = new Geometry({
    attributes: {
      position: new GeometryAttribute({
        componentDatatype: ComponentDatatype.DOUBLE,
        componentsPerAttribute: 3,
        values: positions,
      }),
    } as unknown as Geometry['attributes'],
    indices: Uint32Array.from(mesh.indices),
    primitiveType: PrimitiveType.TRIANGLES,
    boundingSphere: BoundingSphere.fromVertices(Array.from(positions)),
  });
  return GeometryPipeline.computeNormal(geometry);
}

/** Flat horizontal polygon at up = 0 (moved vertically via the primitive's modelMatrix). */
export function waterGeometry(polygon: [number, number][]): Geometry | null {
  if (polygon.length < 3) return null;
  const indices = triangulate(polygon);
  if (!indices.length) return null;
  const positions = new Float64Array(polygon.flatMap(([e, n]) => [e, n, 0]));
  const normals = new Float32Array(polygon.flatMap(() => [0, 0, 1]));
  return new Geometry({
    attributes: {
      position: new GeometryAttribute({
        componentDatatype: ComponentDatatype.DOUBLE,
        componentsPerAttribute: 3,
        values: positions,
      }),
      normal: new GeometryAttribute({
        componentDatatype: ComponentDatatype.FLOAT,
        componentsPerAttribute: 3,
        values: normals,
      }),
    } as unknown as Geometry['attributes'],
    indices: Uint32Array.from(indices),
    primitiveType: PrimitiveType.TRIANGLES,
    boundingSphere: BoundingSphere.fromVertices(Array.from(positions)),
  });
}

/** Bounding sphere (world) of all meshes + water outlines + sensors, for fit-to-asset. */
export function modelSphere(
  model: BimModel,
  enu: Matrix4,
  extra: LocalPosition[] = [],
): BoundingSphere {
  const pts: Cartesian3[] = [];
  for (const el of model.elements) {
    const p = el.mesh?.positions;
    if (p) {
      // Sample at most ~2000 vertices per element; plenty for a bounding sphere.
      const stride = Math.max(1, Math.floor(p.length / 3 / 2000)) * 3;
      for (let i = 0; i + 2 < p.length; i += stride) {
        pts.push(new Cartesian3(p[i], p[i + 1], p[i + 2]));
      }
    }
    el.water_surface?.polygon.forEach(([e, n]) => pts.push(new Cartesian3(e, n, 0)));
  }
  extra.forEach((s) => pts.push(new Cartesian3(s.east, s.north, s.up)));
  if (!pts.length) pts.push(new Cartesian3(0, 0, 0));
  const local = BoundingSphere.fromPoints(pts);
  local.radius = Math.max(local.radius, 30);
  return BoundingSphere.transform(local, enu, new BoundingSphere());
}
