import {
  Cartesian3,
  ClippingPlane,
  ClippingPlaneCollection,
  Color,
  Matrix4,
  type Scene,
} from 'cesium';
import { useWorkspace, type SectionAxis, type SectionState } from '../workspace/workspaceStore';

/**
 * Shared helpers for the 3D inspection controls (cesium-performance skill, round 2):
 * the display frame (ENU x vertical exaggeration), axis section planes and a tiny bus that
 * publishes the camera orientation to the HTML view cube without React renders.
 */

// ------------------------------------------------------------------ display frame
/** Local ENU -> world, with the up axis scaled by the vertical exaggeration about up = 0. */
export function displayFrame(enu: Matrix4, k: number, result = new Matrix4()): Matrix4 {
  if (k === 1) return Matrix4.clone(enu, result);
  return Matrix4.multiply(enu, Matrix4.fromScale(new Cartesian3(1, 1, k)), result);
}

/**
 * Call `apply(frame)` now and whenever the exaggeration changes. Returns the unsubscribe.
 * Updating a modelMatrix is cheap (no geometry rebuild).
 */
export function bindFrame(enu: Matrix4, apply: (frame: Matrix4, k: number) => void) {
  const frame = new Matrix4();
  apply(
    displayFrame(enu, useWorkspace.getState().exaggeration, frame),
    useWorkspace.getState().exaggeration,
  );
  return useWorkspace.subscribe((s, prev) => {
    if (s.exaggeration !== prev.exaggeration)
      apply(displayFrame(enu, s.exaggeration, frame), s.exaggeration);
  });
}

// ------------------------------------------------------------------ section planes
const AXES: SectionAxis[] = ['e', 'n', 'u'];
const UNIT: Record<SectionAxis, Cartesian3> = {
  e: Cartesian3.UNIT_X,
  n: Cartesian3.UNIT_Y,
  u: Cartesian3.UNIT_Z,
};
/** Distance used for disabled planes: keeps everything (plane far outside the asset). */
const FAR = 1e7;
export const SECTION_EDGE = Color.fromCssColorString('#ff7a1a');

/**
 * Cesium keeps the side where `normal . p + distance >= 0`. Unflipped we keep coordinates
 * <= value (normal -axis, distance value); flipped we keep >= value (normal +axis,
 * distance -value). Several planes are combined with unionClippingRegions (box section).
 */
export function planeFor(axis: SectionAxis, s: { on: boolean; value: number; flip: boolean }) {
  const sign = s.flip ? 1 : -1;
  const normal = Cartesian3.multiplyByScalar(UNIT[axis], sign, new Cartesian3());
  return { normal, distance: s.on ? -sign * s.value : FAR };
}

/** Whether a local position survives the current section (for dimming instruments). */
export function insideSection(
  section: SectionState,
  p: { east: number; north: number; up: number },
) {
  const v = { e: p.east, n: p.north, u: p.up };
  return AXES.every((a) => {
    const s = section[a];
    if (!s.on) return true;
    return s.flip ? v[a] >= s.value : v[a] <= s.value;
  });
}

export function createSectionPlanes(modelMatrix?: Matrix4): ClippingPlaneCollection {
  const section = useWorkspace.getState().section;
  const planes = AXES.map((a) => {
    const p = planeFor(a, section[a]);
    return new ClippingPlane(p.normal, p.distance);
  });
  return new ClippingPlaneCollection({
    planes,
    unionClippingRegions: true,
    edgeWidth: 2,
    edgeColor: SECTION_EDGE,
    enabled: AXES.some((a) => section[a].on),
    ...(modelMatrix ? { modelMatrix } : {}),
  });
}

export function applySection(coll: ClippingPlaneCollection, section: SectionState) {
  if (coll.isDestroyed()) return;
  AXES.forEach((a, i) => {
    const plane = coll.get(i);
    const p = planeFor(a, section[a]);
    if (!Cartesian3.equals(plane.normal, p.normal)) plane.normal = p.normal;
    if (plane.distance !== p.distance) plane.distance = p.distance;
  });
  const enabled = AXES.some((a) => section[a].on);
  if (coll.enabled !== enabled) coll.enabled = enabled;
}

/**
 * Keep a collection in sync with the store: plane distances are updated in place and
 * slider drags are coalesced to one update per animation frame.
 */
export function bindSection(coll: ClippingPlaneCollection, scene: Scene) {
  let raf = 0;
  const unsub = useWorkspace.subscribe((s, prev) => {
    if (s.section === prev.section || raf) return;
    raf = requestAnimationFrame(() => {
      raf = 0;
      applySection(coll, useWorkspace.getState().section);
      scene.requestRender();
    });
  });
  return () => {
    unsub();
    if (raf) cancelAnimationFrame(raf);
  };
}

// ------------------------------------------------------------------ camera bus
export interface CameraPose {
  /** Radians, 0 = looking north, clockwise. */
  heading: number;
  /** Radians, negative = looking down. */
  pitch: number;
}
type PoseListener = (p: CameraPose) => void;
const poseListeners = new Set<PoseListener>();
let lastPose: CameraPose = { heading: 0, pitch: -0.5 };

export const cameraBus = {
  emit(p: CameraPose) {
    lastPose = p;
    poseListeners.forEach((l) => l(p));
  },
  subscribe(l: PoseListener) {
    poseListeners.add(l);
    l(lastPose);
    return () => {
      poseListeners.delete(l);
    };
  },
};

/** Screen-space projection of the local E, N, U unit axes for a camera pose (view cube). */
export function projectAxes({ heading: h, pitch: p }: CameraPose) {
  const right = [Math.cos(h), -Math.sin(h), 0];
  const up = [-Math.sin(h) * Math.sin(p), -Math.cos(h) * Math.sin(p), Math.cos(p)];
  const axes = { e: [1, 0, 0], n: [0, 1, 0], u: [0, 0, 1] } as const;
  const fwd = [Math.sin(h) * Math.cos(p), Math.cos(h) * Math.cos(p), Math.sin(p)];
  const out = {} as Record<SectionAxis, { x: number; y: number; depth: number }>;
  (Object.keys(axes) as SectionAxis[]).forEach((k) => {
    const a = axes[k];
    out[k] = {
      x: a[0] * right[0]! + a[1] * right[1]! + a[2] * right[2]!,
      y: -(a[0] * up[0]! + a[1] * up[1]! + a[2] * up[2]!),
      depth: a[0] * fwd[0]! + a[1] * fwd[1]! + a[2] * fwd[2]!,
    };
  });
  return out;
}
