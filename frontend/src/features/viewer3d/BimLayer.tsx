import { useEffect } from 'react';
import {
  Color,
  ColorGeometryInstanceAttribute,
  GeometryInstance,
  PerInstanceColorAppearance,
  Primitive,
  type Matrix4,
} from 'cesium';
import { useCesium } from 'resium';
import type { BimElement, BimModel } from '../../api/types';
import { useWorkspace } from '../workspace/workspaceStore';
import { meshGeometry } from './geometry';

export interface ElementPickId {
  kind: 'element';
  id: string;
  name: string;
  pickable: boolean;
}

const XRAY_ALPHA = 0.2;

/**
 * Static BIM meshes: one batched Primitive for opaque elements, one for natively
 * translucent ones, and (lazily, on first use) one translucent batch for x-ray mode.
 * Geometry is built once per model; x-ray only toggles `show`.
 */
export function BimLayer({ model, enu }: { model: BimModel; enu: Matrix4 }) {
  const { viewer } = useCesium();

  useEffect(() => {
    if (!viewer) return;
    const scene = viewer.scene;
    const meshEls = model.elements.filter((e) => e.mesh && e.mesh.indices.length >= 3);

    const make = (els: BimElement[], alpha: (e: BimElement) => number, translucent: boolean) => {
      if (!els.length) return null;
      const instances = els.map((el) => {
        const id: ElementPickId = {
          kind: 'element',
          id: el.id,
          name: el.name,
          pickable: el.pickable ?? true,
        };
        return new GeometryInstance({
          geometry: meshGeometry(el.mesh!),
          id,
          attributes: {
            color: ColorGeometryInstanceAttribute.fromColor(
              Color.fromCssColorString(el.color).withAlpha(alpha(el)),
            ),
          },
        });
      });
      return scene.primitives.add(
        new Primitive({
          geometryInstances: instances,
          appearance: new PerInstanceColorAppearance({
            translucent,
            closed: false,
            faceForward: true,
          }),
          asynchronous: false,
          modelMatrix: enu,
        }),
      ) as Primitive;
    };

    const opaque = make(
      meshEls.filter((e) => e.opacity >= 1),
      () => 1,
      false,
    );
    const translucent = make(
      meshEls.filter((e) => e.opacity < 1),
      (e) => e.opacity,
      true,
    );
    let xray: Primitive | null = null;

    const applyXray = (on: boolean) => {
      if (on && !xray) xray = make(meshEls, (e) => Math.min(e.opacity, XRAY_ALPHA), true);
      if (opaque) opaque.show = !on;
      if (translucent) translucent.show = !on;
      if (xray) xray.show = on;
      scene.requestRender();
    };
    applyXray(useWorkspace.getState().xray);
    const unsub = useWorkspace.subscribe((s, prev) => {
      if (s.xray !== prev.xray) applyXray(s.xray);
    });

    return () => {
      unsub();
      if (viewer.isDestroyed()) return;
      for (const p of [opaque, translucent, xray]) if (p) scene.primitives.remove(p);
      scene.requestRender();
    };
  }, [viewer, model, enu]);

  return null;
}
