import { useEffect, useRef } from 'react';
import {
  BoundingSphere,
  Cartesian2,
  Cartesian3,
  EasingFunction,
  HeadingPitchRange,
  Math as CesiumMath,
  Matrix4,
  Transforms,
  defined,
  type PerspectiveFrustum,
} from 'cesium';
import { useCesium } from 'resium';
import type { BimModel, Sensor } from '../../api/types';
import { FLY_PITCH, flyRange } from './framing';
import { useWorkspace, type ViewPreset } from '../workspace/workspaceStore';
import { localSphere } from './geometry';
import { initialFitState, shouldFit } from './fitPolicy';
import { cameraBus, displayFrame } from './inspection';
import {
  clampPitch,
  clampRange,
  lerpOrbit,
  orbitFromOffset,
  panTarget,
  presetAngles,
  wrap,
  type Orbit,
} from './orbitMath';

const ROTATE_SPEED = 0.006; // rad per pixel
const INERTIA_DECAY = 0.9; // per frame, like screenSpaceCameraController.inertiaSpin
const FIT_HEADING = -0.55;
const FIT_PITCH = -0.5;

/**
 * Camera control for the asset workspace.
 *
 * Orbit mode (default): a CAD-like controller around a target in the asset's local frame,
 * applied with `camera.lookAtTransform(ENU(target), HeadingPitchRange)`. Left-drag orbits
 * (heading + pitch), right- or ctrl-drag tilts, wheel / pinch zooms toward the target,
 * middle- or shift-drag pans the target in the local E-N plane. Pitch may go below the
 * horizon (look up from underground). Input is coalesced to one camera update per frame;
 * rotation keeps inertia. Free mode: Cesium's default globe controls.
 *
 * Also handles fit-on-open (fitPolicy), view presets (animated <= 0.8 s), fly-to-sensor and
 * publishes the camera pose for the HTML view cube via `cameraBus`.
 */
export function CameraRig({
  model,
  sensors,
  enu,
}: {
  model: BimModel;
  sensors: Sensor[];
  enu: Matrix4;
}) {
  const { viewer } = useCesium();
  const sensorsRef = useRef(sensors);
  sensorsRef.current = sensors;
  const modelRef = useRef(model);
  modelRef.current = model;
  const fitState = useRef(initialFitState<BimModel['elements']>());
  const api = useRef<{ fit: (animate: boolean) => void } | null>(null);

  useEffect(() => {
    if (!viewer) return;
    const scene = viewer.scene;
    const camera = viewer.camera;
    const canvas = scene.canvas;
    const ctl = scene.screenSpaceCameraController;
    const store = useWorkspace;
    camera.percentageChanged = 0.01;

    let orbit: Orbit = { target: [0, 0, 0], heading: FIT_HEADING, pitch: FIT_PITCH, range: 300 };
    let frame = displayFrame(enu, store.getState().exaggeration);
    let raf = 0;
    let tween: { from: Orbit; to: Orbit; t0: number; dur: number } | null = null;
    let inertia: { vh: number; vp: number } | null = null;
    let zoomGoal: number | null = null;

    const isOrbit = () => store.getState().navMode === 'orbit';
    const markUserMoved = () => {
      fitState.current.userMoved = true;
    };

    // ------------------------------------------------------------ apply
    const scratchTarget = new Cartesian3();
    const applyNow = () => {
      Matrix4.multiplyByPoint(
        frame,
        Cartesian3.fromArray(orbit.target, 0, scratchTarget),
        scratchTarget,
      );
      const transform = Transforms.eastNorthUpToFixedFrame(scratchTarget);
      camera.lookAtTransform(
        transform,
        new HeadingPitchRange(orbit.heading, orbit.pitch, orbit.range),
      );
      // Release the reference frame right away (the camera keeps its world pose). With a
      // non-identity camera.transform Cesium re-orthonormalises direction/up every frame; the
      // ~1e-15 changes exceed its camera-changed epsilon and the scene re-rendered forever in
      // request-render mode (measured 11 idle frames/s on the airport). The orbit state lives
      // here, so the transform is not needed afterwards.
      camera.lookAtTransform(Matrix4.IDENTITY);
      cameraBus.emit({ heading: orbit.heading, pitch: orbit.pitch });
      scene.requestRender();
    };

    const loop = (now: number) => {
      raf = 0;
      let again = false;
      if (tween) {
        const t = (now - tween.t0) / tween.dur;
        orbit = lerpOrbit(tween.from, tween.to, t);
        if (t >= 1) tween = null;
        else again = true;
      }
      if (inertia) {
        orbit.heading = wrap(orbit.heading + inertia.vh);
        orbit.pitch = clampPitch(orbit.pitch + inertia.vp);
        inertia.vh *= INERTIA_DECAY;
        inertia.vp *= INERTIA_DECAY;
        if (Math.abs(inertia.vh) + Math.abs(inertia.vp) < 2e-4) inertia = null;
        else again = true;
      }
      if (zoomGoal !== null) {
        orbit.range += (zoomGoal - orbit.range) * 0.3;
        if (Math.abs(zoomGoal - orbit.range) < 0.002 * zoomGoal) {
          orbit.range = zoomGoal;
          zoomGoal = null;
        } else again = true;
      }
      if (isOrbit()) applyNow();
      if (again) schedule();
    };
    const schedule = () => {
      if (!raf) raf = requestAnimationFrame(loop);
    };
    const stopMotion = () => {
      tween = null;
      inertia = null;
      zoomGoal = null;
    };
    const animateTo = (to: Orbit, dur = 800) => {
      stopMotion();
      tween = { from: { ...orbit, target: [...orbit.target] }, to, t0: performance.now(), dur };
      schedule();
    };

    // ------------------------------------------------------------ fit / presets / fly-to
    const fitOrbit = (): Orbit => {
      const s = localSphere(
        modelRef.current,
        sensorsRef.current.map((x) => x.position),
      );
      // Targets are local (unscaled) coordinates; the display frame applies exaggeration.
      return {
        target: [s.center.x, s.center.y, s.center.z],
        heading: FIT_HEADING,
        pitch: FIT_PITCH,
        range: clampRange(s.radius * 2.4),
      };
    };

    const worldSphereOf = (o: Orbit, radius: number) =>
      new BoundingSphere(
        Matrix4.multiplyByPoint(frame, Cartesian3.fromArray(o.target), new Cartesian3()),
        radius,
      );

    const fit = (animate: boolean) => {
      const goal = fitOrbit();
      if (isOrbit()) {
        if (animate) animateTo(goal);
        else {
          stopMotion();
          orbit = goal;
          applyNow();
        }
        return;
      }
      camera.cancelFlight();
      camera.flyToBoundingSphere(worldSphereOf(goal, goal.range / 2.4), {
        duration: animate ? 0.8 : 0,
        offset: new HeadingPitchRange(goal.heading, goal.pitch, goal.range),
        easingFunction: EasingFunction.CUBIC_IN_OUT,
      });
    };
    api.current = { fit };

    const preset = (p: ViewPreset) => {
      markUserMoved();
      const ang = presetAngles(p);
      if (!ang) {
        fit(true);
        return;
      }
      if (isOrbit()) {
        animateTo({ ...orbit, target: [...orbit.target], ...ang });
        return;
      }
      const s = fitOrbit();
      camera.cancelFlight();
      camera.flyToBoundingSphere(worldSphereOf(s, s.range / 2.4), {
        duration: 0.8,
        offset: new HeadingPitchRange(ang.heading, ang.pitch, s.range),
        easingFunction: EasingFunction.CUBIC_IN_OUT,
      });
    };

    const flyToSensor = (code: string) => {
      const s = sensorsRef.current.find((x) => x.code === code);
      if (!s) return;
      markUserMoved();
      const target: [number, number, number] = [s.position.east, s.position.north, s.position.up];
      // Frame the sensor with its surroundings (host element 2-4x, 60-250 m, pitch -35 deg).
      const range = flyRange(modelRef.current, s);
      if (isOrbit()) {
        animateTo({ target, heading: orbit.heading, pitch: FLY_PITCH, range }, 1000);
        return;
      }
      camera.cancelFlight();
      camera.flyToBoundingSphere(worldSphereOf({ target, heading: 0, pitch: 0, range: 0 }, 10), {
        duration: 1.0,
        offset: new HeadingPitchRange(camera.heading, FLY_PITCH, range),
        easingFunction: EasingFunction.CUBIC_IN_OUT,
      });
    };

    // ------------------------------------------------------------ mode switch
    const enterOrbit = () => {
      camera.cancelFlight();
      ctl.enableInputs = false;
      // Orbit around what is in the middle of the screen, else the asset centre.
      const centre = new Cartesian2(canvas.clientWidth / 2, canvas.clientHeight / 2);
      let target: [number, number, number] | null = null;
      if (scene.pickPositionSupported) {
        scene.render();
        const w = scene.pickPosition(centre);
        if (defined(w)) {
          const inv = Matrix4.inverse(frame, new Matrix4());
          const l = Matrix4.multiplyByPoint(inv, w, new Cartesian3());
          target = [l.x, l.y, l.z];
        }
      }
      if (!target) target = fitOrbit().target;
      const tw = Matrix4.multiplyByPoint(frame, Cartesian3.fromArray(target), new Cartesian3());
      const inv = Matrix4.inverseTransformation(
        Transforms.eastNorthUpToFixedFrame(tw),
        new Matrix4(),
      );
      const v = Matrix4.multiplyByPoint(inv, camera.positionWC, new Cartesian3());
      const o = orbitFromOffset([v.x, v.y, v.z]);
      orbit = { target, heading: o.heading, pitch: o.pitch, range: clampRange(o.range) };
      applyNow();
    };
    const enterFree = () => {
      stopMotion();
      camera.lookAtTransform(Matrix4.IDENTITY);
      ctl.enableInputs = true;
      scene.requestRender();
    };
    if (isOrbit()) ctl.enableInputs = false;

    // Free mode: publish the pose for the view cube when the camera moves.
    const offChanged = camera.changed.addEventListener(() => {
      if (!isOrbit()) cameraBus.emit({ heading: camera.heading, pitch: camera.pitch });
    });

    // ------------------------------------------------------------ pointer input (orbit)
    type Drag = 'rotate' | 'tilt' | 'pan';
    const pointers = new Map<number, { x: number; y: number }>();
    let drag: { kind: Drag; x: number; y: number; t: number; vh: number; vp: number } | null = null;
    let pinch: number | null = null;

    const metresPerPixel = () => {
      const fovy = (camera.frustum as PerspectiveFrustum).fovy ?? CesiumMath.toRadians(60);
      return (2 * orbit.range * Math.tan(fovy / 2)) / Math.max(1, canvas.clientHeight);
    };

    const onDown = (e: PointerEvent) => {
      markUserMoved();
      if (!isOrbit()) return;
      stopMotion();
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (pointers.size === 2) {
        const [a, b] = [...pointers.values()];
        pinch = Math.hypot(a!.x - b!.x, a!.y - b!.y);
        drag = null;
        return;
      }
      const kind: Drag =
        e.button === 1 || (e.button === 0 && e.shiftKey)
          ? 'pan'
          : e.button === 2 || (e.button === 0 && e.ctrlKey)
            ? 'tilt'
            : 'rotate';
      drag = { kind, x: e.clientX, y: e.clientY, t: performance.now(), vh: 0, vp: 0 };
    };
    const onMove = (e: PointerEvent) => {
      if (!isOrbit() || !pointers.has(e.pointerId)) return;
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (pinch !== null && pointers.size === 2) {
        const [a, b] = [...pointers.values()];
        const d = Math.hypot(a!.x - b!.x, a!.y - b!.y);
        if (d > 0) orbit.range = clampRange((orbit.range * pinch) / d);
        pinch = d;
        schedule();
        return;
      }
      if (!drag) return;
      const dx = e.clientX - drag.x;
      const dy = e.clientY - drag.y;
      const now = performance.now();
      drag.x = e.clientX;
      drag.y = e.clientY;
      if (drag.kind === 'pan') {
        orbit = panTarget(orbit, dx, dy, metresPerPixel());
      } else {
        const dh = drag.kind === 'rotate' ? -dx * ROTATE_SPEED : 0;
        const dp = -dy * ROTATE_SPEED;
        orbit.heading = wrap(orbit.heading + dh);
        orbit.pitch = clampPitch(orbit.pitch + dp);
        // velocity per ~frame for inertia
        const frames = Math.max(1, (now - drag.t) / 16.7);
        drag.vh = dh / frames;
        drag.vp = dp / frames;
      }
      drag.t = now;
      schedule();
    };
    const onUp = (e: PointerEvent) => {
      if (!pointers.has(e.pointerId)) return;
      pointers.delete(e.pointerId);
      if (pointers.size < 2) pinch = null;
      if (drag && drag.kind !== 'pan' && performance.now() - drag.t < 60) {
        if (Math.abs(drag.vh) + Math.abs(drag.vp) > 1e-3) {
          inertia = { vh: drag.vh, vp: drag.vp };
          schedule();
        }
      }
      drag = null;
    };
    const onWheel = (e: WheelEvent) => {
      markUserMoved();
      if (!isOrbit()) return;
      e.preventDefault();
      tween = null;
      const delta = e.deltaY * (e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? 400 : 1);
      zoomGoal = clampRange((zoomGoal ?? orbit.range) * Math.exp(delta * 0.0015));
      schedule();
    };
    const onContext = (e: Event) => e.preventDefault();

    canvas.addEventListener('pointerdown', onDown);
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
    window.addEventListener('pointercancel', onUp);
    canvas.addEventListener('wheel', onWheel, { passive: false });
    canvas.addEventListener('contextmenu', onContext);

    // ------------------------------------------------------------ store
    const unsub = store.subscribe((s, prev) => {
      if (s.navMode !== prev.navMode) {
        if (s.navMode === 'orbit') enterOrbit();
        else enterFree();
      }
      if (s.viewRequest && s.viewRequest !== prev.viewRequest) preset(s.viewRequest.preset);
      if (s.flyRequest && s.flyRequest !== prev.flyRequest) flyToSensor(s.flyRequest.code);
      if (s.exaggeration !== prev.exaggeration) {
        frame = displayFrame(enu, s.exaggeration);
        if (isOrbit()) schedule();
      }
    });

    return () => {
      unsub();
      offChanged();
      if (raf) cancelAnimationFrame(raf);
      canvas.removeEventListener('pointerdown', onDown);
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      window.removeEventListener('pointercancel', onUp);
      canvas.removeEventListener('wheel', onWheel);
      canvas.removeEventListener('contextmenu', onContext);
      api.current = null;
      if (viewer.isDestroyed()) return;
      camera.lookAtTransform(Matrix4.IDENTITY);
      ctl.enableInputs = true;
    };
  }, [viewer, enu]);

  // Fit when the model opens; refit once when sensors arrive later (see fitPolicy.ts).
  // Keyed on `elements` so adding an external model (same elements) never moves the camera.
  useEffect(() => {
    if (!api.current || !shouldFit(fitState.current, model.elements, sensors.length > 0)) return;
    api.current.fit(false);
  }, [viewer, model.elements, sensors]);

  return null;
}
