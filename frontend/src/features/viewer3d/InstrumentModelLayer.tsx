import { useEffect } from 'react';
import { Cartesian3, DistanceDisplayCondition, Matrix4, type Model } from 'cesium';
import { useCesium } from 'resium';
import type { Sensor } from '../../api/types';
import { useWorkspace } from '../workspace/workspaceStore';
import { INSTRUMENT_MODEL_RANGE, instrumentGlb } from './instrumentShapes';
import { bindFrame } from './inspection';
import { loadLocalModel } from './localModel';

/**
 * Representative 3D instruments at close range, one in-memory GLB per kind (built once,
 * shared by the instances of that kind). Placed at the instrument position in the display
 * frame without the vertical exaggeration stretching them. Picking stays screen-space on
 * the points (Interaction), so no extra pick cost.
 */
export function InstrumentModelLayer({ sensors, enu }: { sensors: Sensor[]; enu: Matrix4 }) {
  const { viewer } = useCesium();
  const realistic = useWorkspace((s) => s.realistic);

  useEffect(() => {
    if (!viewer || !realistic) return;
    const scene = viewer.scene;
    let cancelled = false;
    const glbs = new Map<string, Uint8Array>();
    const models: { model: Model; pos: Cartesian3 }[] = [];
    const ddc = new DistanceDisplayCondition(0, INSTRUMENT_MODEL_RANGE);
    const place = (frame: Matrix4, k: number) => {
      for (const m of models) {
        const t = Matrix4.multiply(frame, Matrix4.fromTranslation(m.pos), new Matrix4());
        m.model.modelMatrix = Matrix4.multiplyByScale(t, new Cartesian3(1, 1, 1 / k), t);
      }
      scene.requestRender();
    };
    let off: () => void = () => {};
    void Promise.all(
      sensors.map(async (s) => {
        if (!glbs.has(s.kind)) glbs.set(s.kind, instrumentGlb(s.kind));
        const model = await loadLocalModel(
          glbs.get(s.kind)!,
          { kind: 'sensor', code: s.code },
          () => cancelled,
        );
        if (!model || viewer.isDestroyed()) return;
        model.distanceDisplayCondition = ddc;
        scene.primitives.add(model);
        models.push({
          model,
          pos: new Cartesian3(s.position.east, s.position.north, s.position.up),
        });
      }),
    ).then(() => {
      if (!cancelled) off = bindFrame(enu, place);
    });
    return () => {
      cancelled = true;
      off();
      if (viewer.isDestroyed()) return;
      for (const m of models) scene.primitives.remove(m.model);
      scene.requestRender();
    };
  }, [viewer, sensors, enu, realistic]);

  return null;
}
