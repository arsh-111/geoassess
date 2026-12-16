import { BoundingSphere, Cartesian3, Matrix4, Transforms } from 'cesium';
import type { BimModel, LocalPosition } from '../../api/types';

/** Local ENU (metres, origin = asset origin) -> Earth-fixed frame. */
export function enuFrame(model: BimModel): Matrix4 {
  const o = model.site.origin;
  return Transforms.eastNorthUpToFixedFrame(
    Cartesian3.fromDegrees(o.longitude, o.latitude, o.height ?? 0),
  );
}

/** World (ECEF) point -> local ENU position, rounded to centimetres. */
export function worldToLocal(enu: Matrix4, world: Cartesian3): LocalPosition {
  // General inverse: the display frame may contain the vertical-exaggeration scale.
  const inv = Matrix4.inverse(enu, new Matrix4());
  const p = Matrix4.multiplyByPoint(inv, world, new Cartesian3());
  const r = (v: number) => Math.round(v * 100) / 100;
  return { east: r(p.x), north: r(p.y), up: r(p.z) };
}

/** Bounding sphere (world) of all meshes + water outlines + sensors, for fit-to-asset. */
export function modelSphere(
  model: BimModel,
  enu: Matrix4,
  extra: LocalPosition[] = [],
): BoundingSphere {
  return BoundingSphere.transform(localSphere(model, extra), enu, new BoundingSphere());
}

/** Axis-aligned extent of the BIM meshes in local metres (section-plane slider ranges). */
export function localExtent(model: BimModel): Record<'e' | 'n' | 'u', [number, number]> {
  const lo = [Infinity, Infinity, Infinity];
  const hi = [-Infinity, -Infinity, -Infinity];
  for (const el of model.elements) {
    const p = el.mesh?.positions;
    if (!p) continue;
    for (let i = 0; i + 2 < p.length; i += 3) {
      for (let a = 0; a < 3; a += 1) {
        const v = p[i + a]!;
        if (v < lo[a]!) lo[a] = v;
        if (v > hi[a]!) hi[a] = v;
      }
    }
  }
  const r = (a: number): [number, number] =>
    Number.isFinite(lo[a]!) ? [Math.floor(lo[a]!), Math.ceil(hi[a]!)] : [-100, 100];
  return { e: r(0), n: r(1), u: r(2) };
}

/** Bounding sphere in local ENU coordinates. */
export function localSphere(model: BimModel, extra: LocalPosition[] = []): BoundingSphere {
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
  return local;
}
