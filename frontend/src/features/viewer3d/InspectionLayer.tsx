import { useEffect } from 'react';
import { Color, NearFarScalar, type Matrix4 } from 'cesium';
import { useCesium } from 'resium';
import { useWorkspace } from '../workspace/workspaceStore';
import { bindFrame, bindSection, createSectionPlanes } from './inspection';

const GLOBE_COLOR = Color.fromCssColorString('#8f9a84');
const UNDERGROUND_COLOR = Color.fromCssColorString('#1d2126');

/**
 * Globe-side inspection state: optional ground surface, underground see-through mode
 * (translucent globe, dark underground colour, no camera collision), section planes applied
 * to the globe and Scene.verticalExaggeration about the asset datum. Property changes only;
 * every change calls requestRender (request render mode).
 */
export function InspectionLayer({ enu, datumHeight }: { enu: Matrix4; datumHeight: number }) {
  const { viewer } = useCesium();

  useEffect(() => {
    if (!viewer) return;
    const scene = viewer.scene;
    const globe = scene.globe;
    const ctl = scene.screenSpaceCameraController;
    globe.baseColor = GLOBE_COLOR;
    globe.undergroundColor = UNDERGROUND_COLOR;
    globe.undergroundColorAlphaByDistance = new NearFarScalar(100, 0.6, 5000, 1);
    globe.translucency.frontFaceAlphaByDistance = new NearFarScalar(50, 0.25, 5000, 0.85);
    globe.translucency.backFaceAlpha = 0.3;

    const clip = createSectionPlanes();
    globe.clippingPlanes = clip;
    const offFrame = bindFrame(enu, (frame) => {
      clip.modelMatrix = frame;
      scene.requestRender();
    });
    const offSection = bindSection(clip, scene);

    const apply = () => {
      const { underground, showGlobe, exaggeration } = useWorkspace.getState();
      globe.show = showGlobe;
      globe.translucency.enabled = underground;
      ctl.enableCollisionDetection = !underground;
      scene.verticalExaggeration = exaggeration;
      scene.verticalExaggerationRelativeHeight = datumHeight;
      scene.requestRender();
    };
    apply();
    const unsub = useWorkspace.subscribe((s, prev) => {
      if (
        s.underground !== prev.underground ||
        s.showGlobe !== prev.showGlobe ||
        s.exaggeration !== prev.exaggeration
      )
        apply();
    });

    return () => {
      unsub();
      offFrame();
      offSection();
      if (viewer.isDestroyed()) return;
      globe.clippingPlanes = undefined as unknown as typeof globe.clippingPlanes;
      globe.show = false;
      globe.translucency.enabled = false;
      scene.verticalExaggeration = 1;
      ctl.enableCollisionDetection = true;
      scene.requestRender();
    };
  }, [viewer, enu, datumHeight]);

  return null;
}
