import { useEffect, useRef } from 'react';
import {
  Cartesian2,
  Cartesian3,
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
import { bindFrame } from './inspection';

const HIT_RADIUS_PX = 9;

interface Props {
  enu: Matrix4;
  sensors: Sensor[];
  onSelect: (code: string) => void;
}

/**
 * Mouse interaction: hover (screen-space hit test, at most once per animation frame), click select,
 * double-click fly-to (handled by CameraRig via the store), and placement mode
 * (pickPosition -> local ENU through the inverse display frame, so vertical exaggeration
 * does not distort picked positions).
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
    const frame = new Matrix4();
    const offFrame = bindFrame(enu, (f) => Matrix4.clone(f, frame));

    const worldOf = (code: string) => {
      const s = sensorsRef.current.find((x) => x.code === code);
      if (!s) return null;
      return Matrix4.multiplyByPoint(
        frame,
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
     * Sensor under the cursor: screen-space test against the projected sensor positions.
     * Points are always drawn on top (disableDepthTestDistance), so this matches what the
     * user sees. O(sensors) projections, at most once per frame, and NO scene.pick: with the
     * glTF Models a pick pass measured 54-88 ms (GPU read-back) and made orbiting stutter.
     */
    const scratch = new Cartesian2();
    const local = new Cartesian3();
    const world = new Cartesian3();
    const sensorAt = (pos: Cartesian2): string | null => {
      let best: string | null = null;
      let bestD = HIT_RADIUS_PX * HIT_RADIUS_PX;
      for (const s of sensorsRef.current) {
        local.x = s.position.east;
        local.y = s.position.north;
        local.z = s.position.up;
        Matrix4.multiplyByPoint(frame, local, world);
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

    // Diagnostics for automated checks (only with ?perf=1).
    if (new URLSearchParams(window.location.search).has('perf'))
      Object.assign(window, {
        __ssSensorAt: (x: number, y: number) => sensorAt(new Cartesian2(x, y)),
        __ssProject: (code: string) => {
          const s = sensorsRef.current.find((x) => x.code === code);
          const w = worldOf(code);
          const win = w ? SceneTransforms.worldToWindowCoordinates(scene, w) : undefined;
          return {
            pos: s?.position,
            n: sensorsRef.current.length,
            win: win ? [win.x, win.y] : null,
            frame: Array.from(frame).slice(12, 15),
          };
        },
      });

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
    // No hover work while a button is held (orbit / tilt / pan drags).
    let buttons = 0;
    const onButtons = (e: PointerEvent) => {
      buttons = e.buttons;
    };
    canvas.addEventListener('pointerdown', onButtons);
    window.addEventListener('pointerup', onButtons);
    handler.setInputAction((m: ScreenSpaceEventHandler.MotionEvent) => {
      Cartesian2.clone(m.endPosition, lastMouse);
      hasMouse = true;
      if (buttons) return;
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
        st.placeAt(worldToLocal(frame, world));
        return;
      }
      const code = sensorAt(c.position);
      if (code) onSelectRef.current(code);
    }, ScreenSpaceEventType.LEFT_CLICK);

    // ---------------------------------------------------------------- fly-to (CameraRig)
    handler.setInputAction((c: ScreenSpaceEventHandler.PositionedEvent) => {
      if (store.getState().placing) return;
      const code = sensorAt(c.position);
      if (code) store.getState().flyTo(code);
    }, ScreenSpaceEventType.LEFT_DOUBLE_CLICK);

    const unsub = store.subscribe((s, prev) => {
      if (s.placing !== prev.placing) {
        canvas.style.cursor = s.placing ? 'crosshair' : '';
        scene.requestRender();
      }
    });

    return () => {
      unsub();
      offFrame();
      offMove();
      if (raf) cancelAnimationFrame(raf);
      canvas.removeEventListener('mouseleave', onLeave);
      canvas.removeEventListener('pointerdown', onButtons);
      window.removeEventListener('pointerup', onButtons);
      if (!handler.isDestroyed()) handler.destroy();
    };
  }, [viewer, enu]);

  return null;
}
