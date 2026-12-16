import { useEffect, useRef } from 'react';
import {
  Cartesian3,
  Color,
  PointPrimitiveCollection,
  type Matrix4,
  type PointPrimitive,
} from 'cesium';
import { useCesium } from 'resium';
import type { InsarPoint } from '../../api/types';
import { velocityHex, velocityScale } from '../insar/insar';
import { useWorkspace } from '../workspace/workspaceStore';
import { bindFrame } from './inspection';

/**
 * v0.8 InSAR layer: one small point per satellite measurement point at ground level, coloured
 * by mean velocity (diverging, see insar.ts). One PointPrimitiveCollection created per viewer;
 * points are rebuilt only when the layer data changes; visibility and the selected point follow
 * the store imperatively (no React re-render around the viewer).
 */
export function InsarLayer({ points, enu }: { points: InsarPoint[]; enu: Matrix4 }) {
  const { viewer } = useCesium();
  const coll = useRef<PointPrimitiveCollection | null>(null);
  const byPid = useRef(new Map<string, PointPrimitive>());

  useEffect(() => {
    if (!viewer) return;
    const scene = viewer.scene;
    const c = scene.primitives.add(
      new PointPrimitiveCollection({ modelMatrix: enu, show: useWorkspace.getState().showInsar }),
    ) as PointPrimitiveCollection;
    coll.current = c;
    const pids = byPid.current;
    const offFrame = bindFrame(enu, (frame) => {
      c.modelMatrix = frame;
      scene.requestRender();
    });
    const unsub = useWorkspace.subscribe((s, prev) => {
      if (s.showInsar !== prev.showInsar) c.show = s.showInsar;
      if (s.insarPid !== prev.insarPid) {
        highlight(pids, prev.insarPid, false);
        highlight(pids, s.insarPid, true);
      }
      scene.requestRender();
    });
    return () => {
      unsub();
      offFrame();
      pids.clear();
      coll.current = null;
      if (viewer.isDestroyed()) return;
      scene.primitives.remove(c);
      scene.requestRender();
    };
  }, [viewer, enu]);

  useEffect(() => {
    const c = coll.current;
    if (!c) return;
    c.removeAll();
    byPid.current.clear();
    const scale = velocityScale(points);
    for (const p of points) {
      byPid.current.set(
        p.pid,
        c.add({
          position: new Cartesian3(p.position.east, p.position.north, 0),
          pixelSize: 7,
          color: Color.fromCssColorString(velocityHex(p.mean_velocity, scale)),
          outlineColor: Color.BLACK.withAlpha(0.5),
          outlineWidth: 1,
          disableDepthTestDistance: Number.POSITIVE_INFINITY,
        }),
      );
    }
    highlight(byPid.current, useWorkspace.getState().insarPid, true);
    viewer?.scene.requestRender();
  }, [points, viewer, enu]);

  return null;
}

function highlight(map: Map<string, PointPrimitive>, pid: string | null, on: boolean) {
  const p = pid ? map.get(pid) : undefined;
  if (!p) return;
  p.pixelSize = on ? 14 : 7;
  p.outlineColor = on ? Color.WHITE : Color.BLACK.withAlpha(0.5);
  p.outlineWidth = on ? 2 : 1;
}
