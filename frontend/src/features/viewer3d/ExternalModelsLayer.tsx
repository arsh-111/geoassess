import { useEffect, useRef } from 'react';
import { Cesium3DTileset, Model, type Matrix4 } from 'cesium';
import { useCesium } from 'resium';
import type { ExternalModel } from '../../api/types';
import { toast } from '../../components/toastStore';
import { bindFrame, bindSection, createSectionPlanes } from './inspection';
import { STATIC_MODEL_OPTIONS, placementMatrix } from './localModel';

export interface ExternalPickId {
  kind: 'external';
  id: string;
  name: string;
}

type Loaded = { primitive: Model | Cesium3DTileset; off: () => void };
type Pending = { token: object };
const isPending = (v: Loaded | Pending): v is Pending => 'token' in v;

/**
 * Library models placed on the asset: GLB/glTF via Model.fromGltfAsync, 3D Tiles via
 * Cesium3DTileset.fromUrl. Diffed by id (adding one never reloads the others); each obeys
 * the section planes and the vertical exaggeration; requestRender on every change.
 */
export function ExternalModelsLayer({ models, enu }: { models: ExternalModel[]; enu: Matrix4 }) {
  const { viewer } = useCesium();
  const loaded = useRef(new Map<string, Loaded | Pending>());

  useEffect(() => {
    if (!viewer) return;
    const scene = viewer.scene;
    const map = loaded.current;
    const wanted = new Set(models.map((m) => m.id));

    for (const [id, l] of map) {
      if (wanted.has(id)) continue;
      map.delete(id);
      if (!isPending(l)) {
        l.off();
        scene.primitives.remove(l.primitive);
      }
    }

    for (const m of models) {
      if (map.has(m.id)) continue;
      const token = {};
      map.set(m.id, { token });
      const pickId: ExternalPickId = { kind: 'external', id: m.id, name: m.name };
      const load = async (): Promise<Model | Cesium3DTileset> => {
        if (m.format === '3dtiles') {
          const t = await Cesium3DTileset.fromUrl(m.url, { ...STATIC_MODEL_OPTIONS });
          return t;
        }
        return Model.fromGltfAsync({
          url: m.url,
          id: pickId,
          enableVerticalExaggeration: false,
          ...STATIC_MODEL_OPTIONS,
        } as Parameters<typeof Model.fromGltfAsync>[0]);
      };
      load()
        .then((primitive) => {
          const cur = map.get(m.id);
          if (viewer.isDestroyed() || !cur || !isPending(cur) || cur.token !== token) {
            primitive.destroy();
            return;
          }
          const clip = createSectionPlanes();
          primitive.clippingPlanes = clip;
          scene.primitives.add(primitive);
          const offFrame = bindFrame(enu, (frame) => {
            primitive.modelMatrix = placementMatrix(frame, m);
            scene.requestRender();
          });
          const offSection = bindSection(clip, scene);
          if (primitive instanceof Model)
            primitive.readyEvent.addEventListener(() => scene.requestRender());
          else primitive.allTilesLoaded.addEventListener(() => scene.requestRender());
          map.set(m.id, {
            primitive,
            off: () => {
              offFrame();
              offSection();
            },
          });
          scene.requestRender();
        })
        .catch((err: unknown) => {
          const cur = map.get(m.id);
          if (cur && isPending(cur) && cur.token === token) map.delete(m.id);
          console.error('External model failed to load', m.url, err);
          toast.error(`Could not load the model "${m.name}" (${m.format}).`);
        });
    }
  }, [viewer, models, enu]);

  // Remove everything when the viewer / asset frame goes away.
  useEffect(() => {
    const map = loaded.current;
    return () => {
      const scene = viewer?.scene;
      for (const l of map.values()) {
        if (isPending(l)) continue;
        l.off();
        if (scene && !viewer?.isDestroyed()) scene.primitives.remove(l.primitive);
      }
      map.clear();
    };
  }, [viewer, enu]);

  return null;
}
