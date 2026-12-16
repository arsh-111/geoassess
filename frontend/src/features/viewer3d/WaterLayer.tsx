import { useEffect, useRef } from 'react';
import { Cartesian3, Matrix4, type Model } from 'cesium';
import { useCesium } from 'resium';
import type { BimElement } from '../../api/types';
import { useWorkspace } from '../workspace/workspaceStore';
import { loadLocalModel } from './localModel';
import { buildGlb, hexToRgb } from './gltf';
import { bindFrame, bindSection, createSectionPlanes, displayFrame } from './inspection';
import { triangulate } from './triangulate';

/** Elevation per timeline day for each level sensor code (carried forward over gaps). */
export type LevelSeries = Record<string, (number | null)[]>;

interface Surface {
  model: Model;
  ws: NonNullable<BimElement['water_surface']>;
  lastHeight: number;
}

/**
 * Dynamic water surfaces. Each is a small glTF Model built ONCE at up = 0; the selected day
 * only changes its modelMatrix translation (no re-tessellation, no per-frame callbacks), and
 * it obeys the section planes like the BIM. Slider updates are coalesced to one per frame.
 */
export function WaterLayer({
  elements,
  enu,
  levels,
}: {
  elements: BimElement[];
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
    let cancelled = false;
    const surfaces: Surface[] = [];
    const unsubs: (() => void)[] = [];
    const frame = new Matrix4();
    const offset = new Cartesian3();

    const place = (s: Surface, h: number) => {
      offset.z = h;
      s.model.modelMatrix = Matrix4.multiplyByTranslation(frame, offset, new Matrix4());
    };
    const apply = (force = false) => {
      const day = useWorkspace.getState().dayIndex;
      let changed = false;
      for (const s of surfaces) {
        const level = levelsRef.current[s.ws.level_sensor]?.[day] ?? null;
        const show = level !== null;
        if (s.model.show !== show) {
          s.model.show = show;
          changed = true;
        }
        if (level === null) continue;
        const h = level - s.ws.datum_level;
        if (h === s.lastHeight && !force) continue;
        s.lastHeight = h;
        place(s, h);
        changed = true;
      }
      if (changed) scene.requestRender();
    };
    applyRef.current = () => apply();

    displayFrame(enu, useWorkspace.getState().exaggeration, frame);
    void Promise.all(
      elements.map(async (el) => {
        const ws = el.water_surface;
        if (!ws || ws.polygon.length < 3) return;
        const indices = triangulate(ws.polygon);
        if (!indices.length) return;
        const [r, g, b] = hexToRgb(el.color);
        const glb = buildGlb([
          {
            name: el.id,
            positions: ws.polygon.flatMap(([e, n]) => [e, n, 0]),
            indices,
            normals: ws.polygon.flatMap(() => [0, 0, 1]),
            color: [r, g, b, Math.min(el.opacity, 0.8)],
          },
        ]);
        const model = await loadLocalModel(
          glb,
          { kind: 'water', id: el.id, name: el.name },
          () => cancelled,
        );
        if (!model || viewer.isDestroyed()) return;
        const clip = createSectionPlanes();
        model.clippingPlanes = clip;
        model.show = false;
        scene.primitives.add(model);
        surfaces.push({ model, ws, lastHeight: Number.NaN });
        unsubs.push(bindSection(clip, scene));
        model.readyEvent.addEventListener(() => scene.requestRender());
      }),
    )
      .then(() => {
        if (cancelled) return;
        unsubs.push(
          bindFrame(enu, (f) => {
            Matrix4.clone(f, frame);
            apply(true);
          }),
        );
      })
      .catch((err: unknown) => console.error('Water surfaces failed to load', err));

    let raf = 0;
    const unsub = useWorkspace.subscribe((st, prev) => {
      if (st.dayIndex === prev.dayIndex || raf) return;
      raf = requestAnimationFrame(() => {
        raf = 0;
        apply();
      });
    });

    return () => {
      cancelled = true;
      unsub();
      unsubs.forEach((u) => u());
      if (raf) cancelAnimationFrame(raf);
      applyRef.current = () => undefined;
      if (viewer.isDestroyed()) return;
      surfaces.forEach((s) => scene.primitives.remove(s.model));
      scene.requestRender();
    };
  }, [viewer, elements, enu]);

  // New level data (e.g. readings arrived) -> re-apply without rebuilding geometry.
  useEffect(() => {
    applyRef.current();
  }, [levels]);

  return null;
}
