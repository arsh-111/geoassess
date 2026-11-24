import { useEffect } from 'react';
import { Color, ScreenSpaceEventType } from 'cesium';
import { useCesium } from 'resium';
import { cssVar } from './colors';
import { useWorkspace } from '../workspace/workspaceStore';

/**
 * One-time scene configuration per the cesium-performance skill: request render mode is set
 * on the Viewer itself; here we tune anti-aliasing, camera inertia/limits, picking, and
 * remove Cesium's default double-click tracking.
 */
const PERF_SAMPLES = 120;

export function SceneSetup() {
  const { viewer } = useCesium();

  useEffect(() => {
    if (!viewer) return;
    const scene = viewer.scene;

    scene.postProcessStages.fxaa.enabled = true;
    if (scene.msaaSupported) scene.msaaSamples = 4;
    // No terrain/imagery: the BIM model is the scene. Hiding the globe keeps excavations
    // below up = 0 visible and avoids z-fighting with the ellipsoid.
    scene.globe.show = false;
    if (scene.skyAtmosphere) scene.skyAtmosphere.show = false;
    scene.fog.enabled = false;
    scene.pickTranslucentDepth = true;

    const ctl = scene.screenSpaceCameraController;
    ctl.inertiaZoom = 0.8;
    ctl.inertiaTranslate = 0.9;
    ctl.inertiaSpin = 0.9;
    ctl.minimumZoomDistance = 5;
    ctl.maximumZoomDistance = 5000;
    ctl.enableCollisionDetection = true;

    viewer.cesiumWidget.screenSpaceEventHandler.removeInputAction(
      ScreenSpaceEventType.LEFT_DOUBLE_CLICK,
    );
    viewer.cesiumWidget.screenSpaceEventHandler.removeInputAction(ScreenSpaceEventType.LEFT_CLICK);

    const applyTheme = () => {
      scene.backgroundColor = Color.fromCssColorString(cssVar('--scene-bg', '#dfe4e8'));
      scene.requestRender();
    };
    applyTheme();
    const mq = window.matchMedia?.('(prefers-color-scheme: dark)');
    mq?.addEventListener?.('change', applyTheme);
    window.addEventListener('sensorsense:theme', applyTheme);

    // Opt-in frame meter (?perf=1): counts rendered frames per second and the longest gap
    // between consecutive rendered frames. Idle scene in request-render mode shows 0 fps.
    let removePerf: (() => void) | undefined;
    if (new URLSearchParams(window.location.search).has('perf')) {
      // Diagnostics hook for automated perf checks (only with ?perf=1).
      Object.assign(window, { __ssViewer: viewer, __ssStore: useWorkspace });
      const box = document.createElement('div');
      box.className = 'perf-meter';
      viewer.container.appendChild(box);
      let frames = 0;
      let last = 0;
      let maxGap = 0;
      const off = scene.postRender.addEventListener(() => {
        const now = performance.now();
        if (last && now - last < 1000) maxGap = Math.max(maxGap, now - last);
        last = now;
        frames += 1;
      });
      const timer = window.setInterval(() => {
        box.textContent = `${frames} frames/s · max frame gap ${maxGap.toFixed(0)} ms`;
        // Keep only the last PERF_SAMPLES one-second samples (bounded memory).
        const w = window as unknown as { __perf?: unknown[] };
        const samples = (w.__perf ??= []);
        samples.push({ frames, maxGap });
        if (samples.length > PERF_SAMPLES) samples.splice(0, samples.length - PERF_SAMPLES);
        frames = 0;
        maxGap = 0;
      }, 1000);
      removePerf = () => {
        off();
        window.clearInterval(timer);
        box.remove();
      };
    }

    scene.requestRender();
    return () => {
      mq?.removeEventListener?.('change', applyTheme);
      window.removeEventListener('sensorsense:theme', applyTheme);
      removePerf?.();
    };
  }, [viewer]);

  return null;
}
