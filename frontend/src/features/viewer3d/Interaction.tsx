import { useEffect, useRef } from 'react';
import {
  BoundingSphere,
  Cartesian2,
  Cartesian3,
  EasingFunction,
  HeadingPitchRange,
  Matrix4,
  SceneTransforms,
  ScreenSpaceEventHandler,
  ScreenSpaceEventType,
  defined,
} from 'cesium';
import { useCesium } from 'resium';
import type { Sensor } from '../../api/types';
import { toast } from '../../components/toastStore';
import { useWorkspace } from '../workspace/workspaceStore';
import { worldToLocal } from './geometry';
import type { SensorPickId } from './SensorLayer';

function sensorCodeOf(picked: unknown): string | null {
  if (!picked || typeof picked !== 'object') return null;
  const id = (picked as { id?: unknown }).id as SensorPickId | undefined;
  return id && typeof id === 'object' && id.kind === 'sensor' ? id.code : null;
}

const HIT_RADIUS_PX = 9;

interface Props {
  enu: Matrix4;
  sensors: Sensor[];
  onSelect: (code: string) => void;
}

/**
 * Mouse interaction: hover (scene.pick, at most once per animation frame), click select,
 * double-click fly-to, and placement mode (pickPosition -> local ENU).
 */
export function Interaction({ enu, sensors, onSelect }: Props) {
  const { viewer } = useCesium();
  const sensorsRef = useRef(sensors);
  sensorsRef.current = sensors;
  const onSelectRef = useRef(onSelect);
  onSelectRef.current = onSelect;

  useEffect(() => {
    if (!viewer) return;
    const scene = viewer.scene;
    const canvas = scene.canvas;
    const camera = viewer.camera;
    const handler = new ScreenSpaceEventHandler(canvas);
    const store = useWorkspace;

    const worldOf = (code: string) => {
      const s = sensorsRef.current.find((x) => x.code === code);
      if (!s) return null;
      return Matrix4.multiplyByPoint(
        enu,
        new Cartesian3(s.position.east, s.position.north, s.position.up),
        new Cartesian3(),
      );
    };

    const screenOf = (code: string) => {
      const world = worldOf(code);
      const win = world ? SceneTransforms.worldToWindowCoordinates(scene, world) : undefined;
      return win ? { x: win.x, y: win.y } : null;
    };

    /**
     * Sensor under the cursor. scene.pick first; if it hits something else (points are drawn
     * on top via disableDepthTestDistance but translucent water / meshes can win the pick
     * buffer), fall back to a screen-space test against the projected sensor positions -
     * which matches what the user sees. O(sensors) projections, at most once per frame.
     */
    const scratch = new Cartesian2();
    const local = new Cartesian3();
    const world = new Cartesian3();
    const sensorAt = (pos: Cartesian2): string | null => {
      const picked = sensorCodeOf(scene.pick(pos, 6, 6));
      if (picked) return picked;
      let best: string | null = null;
      let bestD = HIT_RADIUS_PX * HIT_RADIUS_PX;
      for (const s of sensorsRef.current) {
        local.x = s.position.east;
        local.y = s.position.north;
        local.z = s.position.up;
        Matrix4.multiplyByPoint(enu, local, world);
        const win = SceneTransforms.worldToWindowCoordinates(scene, world, scratch);
        if (!win) continue;
        const d = (win.x - pos.x) ** 2 + (win.y - pos.y) ** 2;
        if (d <= bestD) {
          bestD = d;
          best = s.code;
        }
      }
      return best;
    };

    // ---------------------------------------------------------------- hover (throttled)
    const lastMouse = new Cartesian2();
    let hasMouse = false;
    let raf = 0;
    const doPick = () => {
      raf = 0;
      if (!hasMouse || store.getState().placing) return;
      const code = sensorAt(lastMouse);
      if (!code) {
        if (store.getState().hover) store.getState().setHover(null);
        canvas.style.cursor = '';
        return;
      }
      canvas.style.cursor = 'pointer';
      const pos = screenOf(code);
      if (pos) store.getState().setHover({ code, ...pos });
    };
    handler.setInputAction((m: ScreenSpaceEventHandler.MotionEvent) => {
      Cartesian2.clone(m.endPosition, lastMouse);
      hasMouse = true;
      if (!raf) raf = requestAnimationFrame(doPick);
    }, ScreenSpaceEventType.MOUSE_MOVE);

    const onLeave = () => {
      hasMouse = false;
      store.getState().setHover(null);
    };
    canvas.addEventListener('mouseleave', onLeave);
    const offMove = camera.moveStart.addEventListener(() => store.getState().setHover(null));

    // ---------------------------------------------------------------- click / placement
    handler.setInputAction((c: ScreenSpaceEventHandler.PositionedEvent) => {
      const st = store.getState();
      if (st.placing) {
        if (!scene.pickPositionSupported) {
          toast.error('This browser cannot pick 3D positions; enter coordinates manually.');
          st.placeAt({ east: 0, north: 0, up: 0 });
          return;
        }
        scene.render(); // make sure the depth buffer is current (request render mode)
        const world = scene.pickPosition(c.position);
        if (!defined(world)) {
          toast.info('Click on the model surface to place the instrument.');
          return;
        }
        st.placeAt(worldToLocal(enu, world));
        return;
      }
      const code = sensorAt(c.position);
      if (code) onSelectRef.current(code);
    }, ScreenSpaceEventType.LEFT_CLICK);

    // ---------------------------------------------------------------- fly-to
    const flyTo = (code: string) => {
      const world = worldOf(code);
      if (!world) return;
      camera.cancelFlight();
      camera.flyToBoundingSphere(new BoundingSphere(world, 10), {
        duration: 1.0,
        offset: new HeadingPitchRange(camera.heading, -0.45, 80),
        easingFunction: EasingFunction.CUBIC_IN_OUT,
      });
    };
    handler.setInputAction((c: ScreenSpaceEventHandler.PositionedEvent) => {
      if (store.getState().placing) return;
      const code = sensorAt(c.position);
      if (code) flyTo(code);
    }, ScreenSpaceEventType.LEFT_DOUBLE_CLICK);

    const unsub = store.subscribe((s, prev) => {
      if (s.flyRequest && s.flyRequest !== prev.flyRequest) flyTo(s.flyRequest.code);
      if (s.placing !== prev.placing) {
        canvas.style.cursor = s.placing ? 'crosshair' : '';
        scene.requestRender();
      }
    });

    return () => {
      unsub();
      offMove();
      if (raf) cancelAnimationFrame(raf);
      canvas.removeEventListener('mouseleave', onLeave);
      if (!handler.isDestroyed()) handler.destroy();
    };
  }, [viewer, enu]);

  return null;
}
