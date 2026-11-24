import { useEffect, useRef } from 'react';
import {
  Cartesian3,
  Color,
  ColorGeometryInstanceAttribute,
  GeometryInstance,
  Matrix4,
  PerInstanceColorAppearance,
  Primitive,
} from 'cesium';
import { useCesium } from 'resium';
import type { BimModel } from '../../api/types';
import { useWorkspace } from '../workspace/workspaceStore';
import { waterGeometry } from './geometry';

/** Elevation per timeline day for each level sensor code (carried forward over gaps). */
export type LevelSeries = Record<string, (number | null)[]>;

/**
 * Dynamic water surfaces. Each is a small Primitive built ONCE at up = 0; the selected day
 * only changes its modelMatrix translation (no re-tessellation, no per-frame callbacks).
 * Slider updates are coalesced to one per animation frame.
 */
export function WaterLayer({
  model,
  enu,
  levels,
}: {
  model: BimModel;
  enu: Matrix4;
  levels: LevelSeries;
}) {
  const { viewer } = useCesium();
  const levelsRef = useRef(levels);
  levelsRef.current = levels;
  const applyRef = useRef<() => void>(() => undefined);

  useEffect(() => {
    if (!viewer) return;
    const scene = viewer.scene;
    const surfaces = model.elements.flatMap((el) => {
      const ws = el.water_surface;
      const geometry = ws ? waterGeometry(ws.polygon) : null;
      if (!ws || !geometry) return [];
      const primitive = scene.primitives.add(
        new Primitive({
          geometryInstances: new GeometryInstance({
            geometry,
            id: { kind: 'water', id: el.id, name: el.name },
            attributes: {
              color: ColorGeometryInstanceAttribute.fromColor(
                Color.fromCssColorString(el.color).withAlpha(Math.min(el.opacity, 0.8)),
              ),
            },
          }),
          appearance: new PerInstanceColorAppearance({
            translucent: true,
            flat: true,
            closed: false,
          }),
          asynchronous: false,
          modelMatrix: enu,
          show: false,
        }),
      ) as Primitive;
      return [{ primitive, ws, lastHeight: Number.NaN }];
    });

    const offset = new Cartesian3();
    const apply = () => {
      const day = useWorkspace.getState().dayIndex;
      let changed = false;
      for (const s of surfaces) {
        const series = levelsRef.current[s.ws.level_sensor];
        const level = series?.[day] ?? null;
        const show = level !== null;
        if (s.primitive.show !== show) {
          s.primitive.show = show;
          changed = true;
        }
        if (level === null) continue;
        const h = level - s.ws.datum_level;
        if (h === s.lastHeight) continue;
        s.lastHeight = h;
        offset.z = h;
        s.primitive.modelMatrix = Matrix4.multiplyByTranslation(enu, offset, new Matrix4());
        changed = true;
      }
      if (changed) scene.requestRender();
    };
    applyRef.current = apply;
    apply();

    let raf = 0;
    const unsub = useWorkspace.subscribe((st, prev) => {
      if (st.dayIndex === prev.dayIndex || raf) return;
      raf = requestAnimationFrame(() => {
        raf = 0;
        apply();
      });
    });

    return () => {
      unsub();
      if (raf) cancelAnimationFrame(raf);
      applyRef.current = () => undefined;
      if (viewer.isDestroyed()) return;
      surfaces.forEach((s) => scene.primitives.remove(s.primitive));
      scene.requestRender();
    };
  }, [viewer, model, enu]);

  // New level data (e.g. readings arrived) -> re-apply without rebuilding geometry.
  useEffect(() => {
    applyRef.current();
  }, [levels]);

  return null;
}
