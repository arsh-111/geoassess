import { useEffect } from 'react';
import { Cartesian3, Color, DirectionalLight, Matrix4, type Model } from 'cesium';
import { useCesium } from 'resium';
import type { BimElement } from '../../api/types';
import { useWorkspace } from '../workspace/workspaceStore';
import { buildGlb, hexToRgb, type GltfMesh } from './gltf';
import { bindFrame, bindSection, createSectionPlanes } from './inspection';
import { isGround, loadLocalModel } from './localModel';

export interface ElementPickId {
  kind: 'element';
  group: 'structure' | 'ground';
}

const XRAY_ALPHA = 0.2;
const UNDERGROUND_ALPHA = 0.25;

function meshesOf(els: BimElement[]): GltfMesh[] {
  return els.map((el) => {
    const [r, g, b] = hexToRgb(el.color);
    return {
      name: el.id,
      positions: el.mesh!.positions,
      indices: el.mesh!.indices,
      color: [r, g, b, Math.min(1, Math.max(0.05, el.opacity))],
    };
  });
}

/**
 * Static BIM meshes as two in-memory glTF Models built once per model: "structure" and
 * "ground" (IfcGeographicElement). Model (unlike Primitive) supports ClippingPlaneCollection
 * with edge highlight, so section planes work. X-ray / underground only change the model
 * colour alpha; exaggeration only changes the modelMatrix. No per-frame work.
 */
export function BimLayer({ elements, enu }: { elements: BimElement[]; enu: Matrix4 }) {
  const { viewer } = useCesium();

  useEffect(() => {
    if (!viewer) return;
    const scene = viewer.scene;
    let cancelled = false;
    const meshEls = elements.filter((e) => e.mesh && e.mesh.indices.length >= 3);
    const groups = [
      { group: 'structure' as const, els: meshEls.filter((e) => !isGround(e)) },
      { group: 'ground' as const, els: meshEls.filter(isGround) },
    ].filter((g) => g.els.length);

    // Fixed light from the south-west above the asset: consistent shading at any clock time.
    const lightDir = Matrix4.multiplyByPointAsVector(
      enu,
      Cartesian3.normalize(new Cartesian3(0.45, 0.6, -1), new Cartesian3()),
      new Cartesian3(),
    );
    scene.light = new DirectionalLight({ direction: Cartesian3.normalize(lightDir, lightDir) });

    const loaded: { group: 'structure' | 'ground'; model: Model }[] = [];
    const unsubs: (() => void)[] = [];

    const alphaFor = (group: 'structure' | 'ground') => {
      const { xray, underground } = useWorkspace.getState();
      if (xray) return XRAY_ALPHA;
      if (group === 'ground' && underground) return UNDERGROUND_ALPHA;
      return 1;
    };
    const applyLook = () => {
      const hidden = useWorkspace.getState().sceneShown;
      for (const l of loaded) {
        l.model.show = !hidden;
        const a = alphaFor(l.group);
        if (l.model.color?.alpha !== a) l.model.color = Color.WHITE.withAlpha(a);
      }
      scene.requestRender();
    };

    void Promise.all(
      groups.map(async (g) => {
        const id: ElementPickId = { kind: 'element', group: g.group };
        const model = await loadLocalModel(buildGlb(meshesOf(g.els)), id, () => cancelled);
        if (!model || viewer.isDestroyed()) return;
        const clip = createSectionPlanes();
        model.clippingPlanes = clip;
        scene.primitives.add(model);
        loaded.push({ group: g.group, model });
        unsubs.push(
          bindFrame(enu, (frame) => {
            model.modelMatrix = frame;
            scene.requestRender();
          }),
          bindSection(clip, scene),
        );
        model.readyEvent.addEventListener(() => scene.requestRender());
        applyLook();
      }),
    ).catch((err: unknown) => {
      console.error('BIM model failed to load', err);
    });

    const unsub = useWorkspace.subscribe((s, prev) => {
      if (
        s.xray !== prev.xray ||
        s.underground !== prev.underground ||
        s.sceneShown !== prev.sceneShown
      )
        applyLook();
    });

    return () => {
      cancelled = true;
      unsub();
      unsubs.forEach((u) => u());
      if (viewer.isDestroyed()) return;
      for (const l of loaded) scene.primitives.remove(l.model);
      scene.requestRender();
    };
  }, [viewer, elements, enu]);

  return null;
}
