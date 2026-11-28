import type { BimModel, Sensor } from '../../api/types';

const DEG = Math.PI / 180;
/** Fly-to framing (integrator review, round 5): context around the sensor, never a close-up. */
export const FLY_PITCH = -35 * DEG;
export const FLY_MIN_RANGE = 60;
export const FLY_MAX_RANGE = 250;
const HOST_FACTOR = 3;

/** Largest axis-aligned size (m) of an element's mesh, or null without a mesh. */
function elementSize(positions: number[] | undefined): number | null {
  if (!positions || positions.length < 6) return null;
  const lo = [Infinity, Infinity, Infinity];
  const hi = [-Infinity, -Infinity, -Infinity];
  for (let i = 0; i + 2 < positions.length; i += 3)
    for (let a = 0; a < 3; a += 1) {
      const v = positions[i + a]!;
      if (v < lo[a]!) lo[a] = v;
      if (v > hi[a]!) hi[a] = v;
    }
  return Math.max(hi[0]! - lo[0]!, hi[1]! - lo[1]!, hi[2]! - lo[2]!);
}

/**
 * Camera range for flying to a sensor: about 3x its host element's size (2-4x band), clamped
 * to 60-250 m so the sensor is framed with its surroundings and the asset stays recognisable.
 * Without a host element, a third of the asset's largest size is used, with the same clamp.
 */
export function flyRange(model: BimModel, sensor: Pick<Sensor, 'host_element'>): number {
  const host = sensor.host_element
    ? model.elements.find(
        (e) => e.id === sensor.host_element || e.global_id === sensor.host_element,
      )
    : undefined;
  let size = elementSize(host?.mesh?.positions) ?? null;
  let factor = HOST_FACTOR;
  if (size === null) {
    size = Math.max(0, ...model.elements.map((e) => elementSize(e.mesh?.positions) ?? 0));
    factor = 1 / 3;
  }
  const r = size * factor;
  return Math.min(FLY_MAX_RANGE, Math.max(FLY_MIN_RANGE, Number.isFinite(r) ? r : FLY_MIN_RANGE));
}
