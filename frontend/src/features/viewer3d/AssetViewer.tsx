import './cesiumSetup';
import 'cesium/Build/Cesium/Widgets/widgets.css';
import { memo, useMemo, useState } from 'react';
import { GridImageryProvider, ImageryLayer } from 'cesium';
import { Viewer } from 'resium';
import type {
  BimModel,
  SceneManifest,
  ExternalModel,
  InsarPoint,
  Sensor,
  Timeline,
  ZoneState,
} from '../../api/types';
import { BimLayer } from './BimLayer';
import { CameraRig } from './CameraRig';
import { ExternalModelsLayer } from './ExternalModelsLayer';
import { InspectionLayer } from './InspectionLayer';
import { Interaction } from './Interaction';
import { SceneSetup } from './SceneSetup';
import { SensorLayer } from './SensorLayer';
import { WaterLayer, type LevelSeries } from './WaterLayer';
import { InsarLayer } from './InsarLayer';
import { InstrumentModelLayer } from './InstrumentModelLayer';
import { SceneBadge, SceneLayer } from './SceneLayer';
import { ZoneLayer } from './ZoneLayer';
import { enuFrame } from './geometry';
import './viewer.css';

const NO_MODELS: ExternalModel[] = [];
const NO_ZONES: ZoneState[] = [];
const NO_INSAR: InsarPoint[] = [];

// Resium maps baseLayer={false} to Cesium's default (ion world imagery) and removes it only
// after construction, which still calls api.cesium.com. A procedural local layer avoids any
// network/ion access; the globe is hidden anyway.
const offlineBaseLayer = () => new ImageryLayer(new GridImageryProvider({}), { show: false });

export interface AssetViewerProps {
  model: BimModel;
  sensors: Sensor[];
  timeline: Timeline | undefined;
  levels: LevelSeries;
  selectedCode: string | null;
  onSelect: (code: string) => void;
  /** v0.7 zone states (shown when the View tools "Zones" toggle is on). */
  zones?: ZoneState[];
  /** v0.8 InSAR points (shown when the View tools InSAR toggle is on). */
  insar?: InsarPoint[];
  /** Realistic scene (3D Tiles) when one is built for the asset type. */
  scene?: SceneManifest | null;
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
  zones = NO_ZONES,
  insar = NO_INSAR,
  scene = null,
}: AssetViewerProps) {
  // Keyed on the origin values: a refetched model (e.g. after placing a library model)
  // keeps the same frame and the BIM geometry is not rebuilt.
  const o = model.site.origin;
  const enu = useMemo(
    () => enuFrame(model),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [o.longitude, o.latitude, o.height],
  );
  const externals = model.external_models ?? NO_MODELS;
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
      <InspectionLayer enu={enu} datumHeight={o.height ?? 0} />
      <BimLayer elements={model.elements} enu={enu} />
      {scene && <SceneLayer scene={scene} enu={enu} />}
      {scene && <SceneBadge scene={scene} />}
      {scene && <InstrumentModelLayer sensors={sensors} enu={enu} />}
      <WaterLayer elements={model.elements} enu={enu} levels={levels} />
      <ExternalModelsLayer models={externals} enu={enu} />
      <SensorLayer sensors={sensors} timeline={timeline} selectedCode={selectedCode} enu={enu} />
      <ZoneLayer zones={zones} enu={enu} />
      <InsarLayer points={insar} enu={enu} />
      <Interaction enu={enu} sensors={sensors} onSelect={onSelect} />
      <CameraRig model={model} sensors={sensors} enu={enu} />
    </Viewer>
  );
}

export const AssetViewer = memo(AssetViewerImpl);
export default AssetViewer;
