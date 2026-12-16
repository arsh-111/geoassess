/**
 * Pure orbit-camera math (unit-tested). Angles in radians; heading 0 = looking north,
 * clockwise; pitch < 0 = looking down. Matches Cesium's HeadingPitchRange semantics for
 * `camera.lookAtTransform(ENU(target), hpr)`.
 */
import type { ViewPreset } from '../workspace/workspaceStore';

export interface Orbit {
  /** Target in local ENU metres. */
  target: [number, number, number];
  heading: number;
  pitch: number;
  range: number;
}

const DEG = Math.PI / 180;
export const PITCH_LIMIT = 89.5 * DEG;
export const MIN_RANGE = 5;
export const MAX_RANGE = 5000;

export const clampPitch = (p: number) => Math.min(PITCH_LIMIT, Math.max(-PITCH_LIMIT, p));
export const clampRange = (r: number) => Math.min(MAX_RANGE, Math.max(MIN_RANGE, r));
export const wrap = (h: number) => ((h % (2 * Math.PI)) + 2 * Math.PI) % (2 * Math.PI);

/** Heading / pitch preset for a named view (range kept). `null` for reset (fit). */
export function presetAngles(p: ViewPreset): { heading: number; pitch: number } | null {
  switch (p) {
    case 'top':
      return { heading: 0, pitch: -PITCH_LIMIT };
    case 'bottom':
      return { heading: 0, pitch: PITCH_LIMIT };
    case 'front': // from the south, looking north
      return { heading: 0, pitch: -5 * DEG };
    case 'back': // from the north, looking south
      return { heading: Math.PI, pitch: -5 * DEG };
    case 'right': // from the east, looking west
      return { heading: 270 * DEG, pitch: -5 * DEG };
    case 'left': // from the west, looking east
      return { heading: 90 * DEG, pitch: -5 * DEG };
    case 'iso': // from the south-west, looking north-east
      return { heading: 45 * DEG, pitch: -35.264 * DEG };
    default:
      return null;
  }
}

/** Camera offset from the target in local ENU for an orbit (camera = target + offset). */
export function orbitOffset(
  o: Pick<Orbit, 'heading' | 'pitch' | 'range'>,
): [number, number, number] {
  const { heading: h, pitch: p, range: r } = o;
  return [-r * Math.sin(h) * Math.cos(p), -r * Math.cos(h) * Math.cos(p), -r * Math.sin(p)];
}

/** Inverse of orbitOffset: heading / pitch / range from a camera offset. */
export function orbitFromOffset(v: [number, number, number]) {
  const range = Math.hypot(v[0], v[1], v[2]) || 1;
  const d = [-v[0] / range, -v[1] / range, -v[2] / range] as const;
  return {
    heading: wrap(Math.atan2(d[0], d[1])),
    pitch: clampPitch(Math.asin(Math.max(-1, Math.min(1, d[2])))),
    range,
  };
}

/** Pan the target in the local E-N plane by a screen drag (grab semantics). */
export function panTarget(o: Orbit, dxPx: number, dyPx: number, metresPerPixel: number): Orbit {
  const h = o.heading;
  const right = [Math.cos(h), -Math.sin(h)];
  const fwd = [Math.sin(h), Math.cos(h)];
  // Looking almost straight down/up the screen "up" is the horizontal forward direction.
  const e = -dxPx * metresPerPixel * right[0]! + dyPx * metresPerPixel * fwd[0]!;
  const n = -dxPx * metresPerPixel * right[1]! + dyPx * metresPerPixel * fwd[1]!;
  return { ...o, target: [o.target[0] + e, o.target[1] + n, o.target[2]] };
}

/** Shortest signed angular difference b - a in (-pi, pi]. */
export function angleDelta(a: number, b: number) {
  let d = wrap(b) - wrap(a);
  if (d > Math.PI) d -= 2 * Math.PI;
  if (d <= -Math.PI) d += 2 * Math.PI;
  return d;
}

export const easeInOutCubic = (t: number) => (t < 0.5 ? 4 * t * t * t : 1 - (-2 * t + 2) ** 3 / 2);

/** Interpolate two orbits (heading along the shortest arc, range geometrically). */
export function lerpOrbit(a: Orbit, b: Orbit, t: number): Orbit {
  const k = easeInOutCubic(Math.min(1, Math.max(0, t)));
  return {
    target: [
      a.target[0] + (b.target[0] - a.target[0]) * k,
      a.target[1] + (b.target[1] - a.target[1]) * k,
      a.target[2] + (b.target[2] - a.target[2]) * k,
    ],
    heading: wrap(a.heading + angleDelta(a.heading, b.heading) * k),
    pitch: a.pitch + (b.pitch - a.pitch) * k,
    range: a.range * (b.range / a.range) ** k,
  };
}
