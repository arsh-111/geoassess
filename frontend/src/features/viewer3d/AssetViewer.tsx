import './cesiumSetup';
import 'cesium/Build/Cesium/Widgets/widgets.css';
import { memo, useEffect, useMemo, useRef, useState } from 'react';
import { GridImageryProvider, HeadingPitchRange, ImageryLayer } from 'cesium';
import { Viewer, useCesium } from 'resium';
import type { BimModel, Sensor, Timeline } from '../../api/types';
import { BimLayer } from './BimLayer';
import { Interaction } from './Interaction';
import { SceneSetup } from './SceneSetup';
import { SensorLayer } from './SensorLayer';
import { WaterLayer, type LevelSeries } from './WaterLayer';
import { enuFrame, modelSphere } from './geometry';
import { initialFitState, shouldFit } from './fitPolicy';
import { useWorkspace } from '../workspace/workspaceStore';
import './viewer.css';

// Resium maps baseLayer={false} to Cesium's default (ion world imagery) and removes it only
// after construction, which still calls api.cesium.com. A procedural local layer avoids any
// network/ion access; the globe is hidden anyway.
const offlineBaseLayer = () => new ImageryLayer(new GridImageryProvider({}), { show: false });

function FitOnOpen({ model, sensors }: { model: BimModel; sensors: Sensor[] }) {
  const { viewer } = useCesium();
  const state = useRef(initialFitState<BimModel>());

  // Any camera input by the user (or a fly-to request) cancels the pending refit.
  useEffect(() => {
    if (!viewer) return;
    const canvas = viewer.scene.canvas;
    const mark = () => {
      state.current.userMoved = true;
    };
    canvas.addEventListener('pointerdown', mark);
    canvas.addEventListener('wheel', mark, { passive: true });
    const unsub = useWorkspace.subscribe((s, prev) => {
      if (s.flyRequest !== prev.flyRequest) mark();
    });
    return () => {
      unsub();
      canvas.removeEventListener('pointerdown', mark);
      canvas.removeEventListener('wheel', mark);
    };
  }, [viewer]);

  // Fit when the model opens; refit once when sensors arrive later (see fitPolicy.ts).
  useEffect(() => {
    if (!viewer || !shouldFit(state.current, model, sensors.length > 0)) return;
    const sphere = modelSphere(
      model,
      enuFrame(model),
      sensors.map((s) => s.position),
    );
    viewer.camera.cancelFlight();
    viewer.camera.flyToBoundingSphere(sphere, {
      duration: 0,
      offset: new HeadingPitchRange(-0.55, -0.5, sphere.radius * 2.4),
    });
    viewer.scene.requestRender();
  }, [viewer, model, sensors]);
  return null;
}

export interface AssetViewerProps {
  model: BimModel;
  sensors: Sensor[];
  timeline: Timeline | undefined;
  levels: LevelSeries;
  selectedCode: string | null;
  onSelect: (code: string) => void;
}

/**
 * The 3D view. Viewer options are constants so Resium never re-creates the viewer; it stays
 * mounted while the user navigates inside the asset (selection/tab live in the URL).
 */
function AssetViewerImpl({
  model,
  sensors,
  timeline,
  levels,
  selectedCode,
  onSelect,
}: AssetViewerProps) {
  const enu = useMemo(() => enuFrame(model), [model]);
  // One per Viewer instance (the viewer destroys its layers on unmount).
  const [baseLayer] = useState(offlineBaseLayer);
  return (
    <Viewer
      className="cesium-host"
      requestRenderMode
      scene3DOnly
      maximumRenderTimeChange={Number.POSITIVE_INFINITY}
      baseLayer={baseLayer}
      baseLayerPicker={false}
      geocoder={false}
      timeline={false}
      animation={false}
      homeButton={false}
      sceneModePicker={false}
      navigationHelpButton={false}
      fullscreenButton={false}
      infoBox={false}
      selectionIndicator={false}
      skyBox={false}
      useBrowserRecommendedResolution
    >
      <SceneSetup />
      <BimLayer model={model} enu={enu} />
      <WaterLayer model={model} enu={enu} levels={levels} />
      <SensorLayer sensors={sensors} timeline={timeline} selectedCode={selectedCode} enu={enu} />
      <Interaction enu={enu} sensors={sensors} onSelect={onSelect} />
      <FitOnOpen model={model} sensors={sensors} />
    </Viewer>
  );
}

export const AssetViewer = memo(AssetViewerImpl);
export default AssetViewer;
