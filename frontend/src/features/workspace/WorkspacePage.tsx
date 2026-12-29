import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Link, useParams, useSearchParams } from 'react-router';
import { useAsset, useAssetModel, useAssetScene, useAssetStatus } from '../../api/hooks/assets';
import { useTimeline } from '../../api/hooks/analytics';
import { isOpenEscalation, useEscalations, useTarpStatuses } from '../../api/hooks/tarp';
import { useReadingsMany, useSensors } from '../../api/hooks/sensors';
import { EmptyState, ErrorBox, Skeleton } from '../../components/Feedback';
import { AssistantBox } from '../assistant/AssistantBox';
import { AddSensorSheet } from '../sensors/AddSensorSheet';
import { confirmDiscard } from '../sensors/dirtyGuard';
import { SensorDetail } from '../sensors/SensorDetail';
import { resolveTab, type DetailTab } from '../sensors/detailTabs';
import { SensorList } from '../sensors/SensorList';
import { TimeDomainContext } from '../../components/viz';
import { AssetDock } from '../asset/AssetDock';
import { isAssetView, type AssetView } from '../asset/assetView';
import '../asset/asset.css';
import { moveSliderTo, toMs, useWorkspaceTimeDomain } from '../asset/timeDomain';
import { FindingFocus, InvestigateHome } from '../investigate/InvestigatePanel';
import { CreditsOverlay } from '../models/CreditsOverlay';
import { ModelsDialog } from '../models/ModelsDialog';
import { PlaceModelSheet } from '../models/PlaceModelSheet';
import { RetrainChip } from '../modelstore/RetrainChip';
import { ReplayPanel } from '../replay/ReplayPanel';
import { AssetViewer } from '../viewer3d/AssetViewer';
import { localExtent } from '../viewer3d/geometry';
import { InspectPanel } from '../viewer3d/InspectPanel';
import { useInsarLayer } from '../../api/hooks/insar';
import { useZones } from '../../api/hooks/twin';
import { OriginBadge } from '../twin/OriginBadge';
import { ViewCube } from '../viewer3d/ViewCube';
import type { LevelSeries } from '../viewer3d/WaterLayer';
import { attentionOf } from './attention';
import { DepartureLegend } from './DepartureLegend';
import { HoverTooltip } from './HoverTooltip';
import { alignLevels } from './levels';
import { dayIndexOf, isMode, isoDay, MODES, readPrefs, savePrefs, type Mode } from './modes';
import { StatusHeader } from './StatusHeader';
import { TimeChip } from './TimeChip';
import { useWorkspace } from './workspaceStore';
import './workspace.css';

/** Mode switch: Monitor (now) · Investigate · Replay. */
function ModeSwitch({ mode, onMode }: { mode: Mode; onMode: (m: Mode) => void }) {
  return (
    <div className="mode-switch" role="group" aria-label="Workspace mode">
      {MODES.map((m) => (
        <button
          key={m.id}
          type="button"
          className="mode-btn"
          aria-pressed={mode === m.id}
          title={m.hint}
          onClick={() => onMode(m.id)}
        >
          {m.label}
        </button>
      ))}
    </div>
  );
}

export function WorkspacePage() {
  const { assetId = '' } = useParams();
  const [params, setParams] = useSearchParams();
  const paramsRef = useRef(params);
  paramsRef.current = params;
  const selectedCode = params.get('sensor');
  const findingId = params.get('finding');
  const { tab, section } = resolveTab(params.get('tab'), params.get('section'));
  const viewParam = params.get('view');
  const view: AssetView | null = isAssetView(viewParam) ? viewParam : null;
  const modeParam = params.get('mode');
  const [prefs, setPrefs] = useState(() => readPrefs(assetId));
  useEffect(() => setPrefs(readPrefs(assetId)), [assetId]);
  // URL wins; old links (?view=, ?sensor=) open Investigate; else the remembered mode.
  const mode: Mode = isMode(modeParam)
    ? modeParam
    : view || selectedCode || findingId
      ? 'investigate'
      : prefs.mode;
  const [modelsOpen, setModelsOpen] = useState(false);

  const asset = useAsset(assetId);
  const zones = useZones(assetId);
  const insar = useInsarLayer(assetId);
  const model = useAssetModel(assetId);
  const scene = useAssetScene(assetId);
  const sensors = useSensors(assetId);
  const status = useAssetStatus(assetId);
  const timeline = useTimeline(assetId);

  const placing = useWorkspace((s) => s.placing);
  const placingKind = useWorkspace((s) => s.placingKind);
  const placingModel = useWorkspace((s) => s.placingModel);
  const pendingPosition = useWorkspace((s) => s.pendingPosition);
  const pendingModel = useWorkspace((s) => s.pendingModel);
  const xray = useWorkspace((s) => s.xray);

  // Section planes / exaggeration / underground are per asset; x-ray and ground are remembered.
  useEffect(() => {
    const ws = useWorkspace.getState();
    ws.resetInspection();
    const p = readPrefs(assetId);
    if (p.xray) ws.toggleXray();
    ws.setShowGlobe(p.showGlobe);
    const dep = ws.departure;
    if (dep && dep.assetId !== assetId) ws.setDeparture(null);
    return useWorkspace.subscribe((s, prev) => {
      if (s.xray !== prev.xray || s.showGlobe !== prev.showGlobe)
        savePrefs(assetId, { xray: s.xray, showGlobe: s.showGlobe });
    });
  }, [assetId]);

  const timeDomain = useWorkspaceTimeDomain(timeline.data?.timestamps);
  const dayMs = useMemo(() => toMs(timeline.data?.timestamps ?? []), [timeline.data]);
  const moveTime = useCallback((ms: number) => moveSliderTo(ms, dayMs), [dayMs]);
  const extent = useMemo<Record<'e' | 'n' | 'u', [number, number]>>(
    () => (model.data ? localExtent(model.data) : { e: [-100, 100], n: [-100, 100], u: [-50, 50] }),
    [model.data],
  );
  const externals = useMemo(() => model.data?.external_models ?? [], [model.data]);

  const patchParams = useCallback(
    (fn: (p: URLSearchParams) => void, replace = false) =>
      setParams(
        (prev) => {
          const p = new URLSearchParams(prev);
          fn(p);
          return p;
        },
        { replace },
      ),
    [setParams],
  );

  const setView = useCallback(
    (v: AssetView | null) =>
      patchParams((p) => {
        if (v) {
          p.set('view', v);
          p.set('mode', 'investigate');
        } else p.delete('view');
      }, true),
    [patchParams],
  );

  // Time state: an asset opens on its latest day ("now"); a shared Replay link restores `at`.
  const dayCount = timeline.data?.timestamps.length ?? 0;
  useEffect(() => {
    useWorkspace.getState().reset(dayCount);
    if (!dayCount || !timeline.data) return;
    const p = paramsRef.current;
    if (p.get('mode') === 'replay') {
      const i = dayIndexOf(timeline.data.timestamps, p.get('at'));
      if (i >= 0) useWorkspace.getState().setDay(i);
    }
    // Only when the asset or its timeline length changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [assetId, dayCount]);

  const setMode = useCallback(
    (m: Mode) => {
      if (m === mode) return;
      if (!confirmDiscard()) return;
      const ws = useWorkspace.getState();
      if (m === 'replay') {
        ws.setPlaying(false);
      } else {
        ws.goNow();
        savePrefs(assetId, { mode: m });
        setPrefs((p) => ({ ...p, mode: m }));
      }
      patchParams((p) => {
        p.set('mode', m);
        if (m !== 'replay') p.delete('at');
        else {
          const iso = timeline.data?.timestamps[useWorkspace.getState().dayIndex];
          if (iso) p.set('at', isoDay(iso));
        }
        if (m === 'monitor') {
          p.delete('view');
          p.delete('finding');
        }
      });
    },
    [mode, assetId, patchParams, timeline.data],
  );

  // Stop playback when leaving the page.
  useEffect(() => () => useWorkspace.getState().setPlaying(false), []);

  // Esc cancels placement mode.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && useWorkspace.getState().placing)
        useWorkspace.getState().cancelPlacing();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  // Level sensors that drive water surfaces -> aligned per-day elevations.
  const levelCodes = useMemo(
    () => [
      ...new Set(
        (model.data?.elements ?? []).flatMap((e) =>
          e.water_surface ? [e.water_surface.level_sensor] : [],
        ),
      ),
    ],
    [model.data],
  );
  const levelData = useReadingsMany(assetId, levelCodes);
  const levels: LevelSeries = useMemo(() => {
    const ts = timeline.data?.timestamps ?? [];
    const out: LevelSeries = {};
    levelCodes.forEach((code, i) => {
      out[code] = alignLevels(ts, levelData[i]);
    });
    return out;
  }, [timeline.data, levelCodes, levelData]);

  /** Select a sensor: opens its focused panel (Investigate), except while replaying. */
  const select = useCallback(
    (code: string | null, nextTab?: DetailTab) => {
      if (!confirmDiscard()) return;
      patchParams((p) => {
        if (code) {
          p.set('sensor', code);
          p.delete('finding');
          if (p.get('mode') !== 'replay') p.set('mode', 'investigate');
        } else p.delete('sensor');
        if (nextTab) p.set('tab', nextTab);
        else if (!code) p.delete('tab');
      });
    },
    [patchParams],
  );
  const onSelect3d = useCallback((code: string) => select(code), [select]);
  const setTab = (t: DetailTab) => {
    if (t === tab || !confirmDiscard()) return;
    patchParams((p) => {
      p.set('tab', t);
      p.delete('section');
    }, true);
  };
  const openFinding = (id: string | null) =>
    patchParams((p) => {
      if (id) {
        p.set('finding', id);
        p.set('mode', 'investigate');
        p.delete('sensor');
      } else p.delete('finding');
    });
  const commitReplayDay = useCallback(
    (iso: string) =>
      patchParams((p) => {
        if (p.get('mode') === 'replay') p.set('at', isoDay(iso));
      }, true),
    [patchParams],
  );

  const sensorList = useMemo(() => sensors.data ?? [], [sensors.data]);
  const selected = sensorList.find((s) => s.code === selectedCode) ?? null;
  const responseCodes = useMemo(
    () => sensorList.filter((s) => s.role === 'response').map((s) => s.code),
    [sensorList],
  );
  const design = useTarpStatuses(assetId, responseCodes);
  const escalations = useEscalations(assetId);
  const openEscalations = escalations.data?.filter(isOpenEscalation).length;
  const attention = useMemo(
    () => attentionOf(status.data, sensorList, design),
    [status.data, sensorList, design],
  );

  if (asset.isError) {
    return (
      <div className="workspace-error">
        <ErrorBox error={asset.error} onRetry={() => void asset.refetch()} />
        <Link to="/assets">Back to all assets</Link>
      </div>
    );
  }

  const selectFromDock = (code: string) => {
    if (code !== selectedCode) select(code);
  };
  // Opening an item keeps the camera where it is (the selection is highlighted in 3D);
  // "Fly to" in the panel or a double-click moves the camera on request.
  const openFirst = (code: string) => select(code);
  const showPanel = mode !== 'monitor' || prefs.showList;

  const sensorListBlock = sensors.isPending ? (
    <div className="panel-skeleton" aria-label="Loading instruments">
      {Array.from({ length: 6 }, (_, i) => (
        <Skeleton key={i} style={{ height: 32, marginBottom: 8 }} />
      ))}
    </div>
  ) : sensors.isError ? (
    <ErrorBox error={sensors.error} onRetry={() => void sensors.refetch()} />
  ) : sensorList.length === 0 ? (
    <EmptyState
      title="No instruments"
      action={
        <button
          type="button"
          className="btn btn-primary"
          disabled={!model.data}
          onClick={() => useWorkspace.getState().startPlacing()}
        >
          Place the first instrument
        </button>
      }
    >
      Add an instrument by clicking its position on the model.
    </EmptyState>
  ) : (
    <SensorList
      sensors={sensorList}
      design={design}
      selectedCode={selectedCode}
      onSelect={(c) => select(c)}
    />
  );

  let panel: ReactNode = null;
  if (mode === 'replay') {
    panel = timeline.data ? (
      <ReplayPanel
        assetId={assetId}
        timeline={timeline.data}
        sensors={sensorList}
        selected={selected}
        driverSensors={asset.data?.drivers}
        onExit={() => setMode(prefs.mode)}
        onCommitDay={commitReplayDay}
        onSelectSensor={(c) => c !== selectedCode && select(c)}
      />
    ) : timeline.isError ? (
      <ErrorBox error={timeline.error} onRetry={() => void timeline.refetch()} />
    ) : (
      <p className="spinner-text" role="status">
        Loading the time series…
      </p>
    );
  } else if (mode === 'investigate') {
    if (selected && asset.data)
      panel = (
        <SensorDetail
          assetId={assetId}
          assetType={asset.data.type}
          sensor={selected}
          tab={tab}
          section={section}
          onTab={setTab}
          onClose={() => select(null)}
          onDeleted={() => select(null)}
        />
      );
    else if (findingId)
      panel = (
        <FindingFocus
          assetId={assetId}
          findingId={findingId}
          selectedSensor={selectedCode}
          onSelectSensor={(c) => select(c)}
          onBack={() => openFinding(null)}
        />
      );
    else if (selectedCode && sensors.isSuccess)
      panel = (
        <p className="muted" role="status">
          Instrument {selectedCode} does not exist on this asset.{' '}
          <button type="button" className="btn btn-sm" onClick={() => select(null)}>
            Back
          </button>
        </p>
      );
    else if (selectedCode) panel = <Skeleton style={{ height: 200 }} />;
    else
      panel = (
        <>
          <InvestigateHome
            assetId={assetId}
            attention={attention}
            onSelectSensor={(c) => select(c)}
            onOpenFinding={(id) => openFinding(id)}
            onOpenView={(v) => setView(v)}
          />
          <details className="inv-more">
            <summary>All instruments ({sensorList.length})</summary>
            {sensorListBlock}
          </details>
        </>
      );
  } else {
    panel = (
      <>
        {sensorListBlock}
        <AssistantBox assetId={assetId} />
      </>
    );
  }

  return (
    <TimeDomainContext.Provider value={timeDomain}>
      <div className={`workspace mode-${mode}${placing ? ' is-placing' : ''}`}>
        <header className="ws-head">
          <nav aria-label="Breadcrumb" className="crumbs">
            <Link to="/assets">Assets</Link>
            <span aria-hidden="true">/</span>
            <span aria-current="page">{asset.data?.name ?? assetId}</span>
            {asset.data && <OriginBadge asset={asset.data} />}
          </nav>
          <ModeSwitch mode={mode} onMode={setMode} />
          <RetrainChip assetId={assetId} onOpen={() => setView('models')} />
          <Link to={`/field/${assetId}`} className="btn btn-ghost btn-sm">
            Field mode
          </Link>
          <span className="ws-spacer" />
          <div className="ws-tools" role="toolbar" aria-label="3D view tools">
            <button
              type="button"
              className="btn btn-sm"
              aria-pressed={xray}
              onClick={() => useWorkspace.getState().toggleXray()}
              title="Make the model translucent to see buried instruments"
            >
              X-ray
            </button>
            {mode === 'monitor' && (
              <button
                type="button"
                className="btn btn-sm"
                aria-pressed={prefs.showList}
                onClick={() => {
                  const next = !prefs.showList;
                  savePrefs(assetId, { showList: next });
                  setPrefs((p) => ({ ...p, showList: next }));
                }}
                title="Show or hide the instrument list"
              >
                Instruments
              </button>
            )}
            <button
              type="button"
              className="btn btn-sm"
              disabled={!model.data || placing}
              onClick={() => setModelsOpen(true)}
              title="Place freely licensed 3D models (cranes, buildings…) on the asset"
            >
              Models{externals.length ? ` (${externals.length})` : ''}
            </button>
            <button
              type="button"
              className="btn btn-sm"
              disabled={!model.data || placing}
              onClick={() => useWorkspace.getState().startPlacing()}
            >
              + Instrument
            </button>
          </div>
        </header>

        <div className={`ws-body${showPanel ? '' : ' no-panel'}`}>
          <div className="ws-main">
            <div className="ws-scene">
              {model.isError ? (
                <div className="scene-msg">
                  <ErrorBox error={model.error} onRetry={() => void model.refetch()} />
                </div>
              ) : model.data ? (
                <AssetViewer
                  model={model.data}
                  sensors={sensorList}
                  timeline={timeline.data}
                  levels={levels}
                  selectedCode={selectedCode}
                  onSelect={onSelect3d}
                  zones={zones.data?.zones}
                  insar={insar.data?.points}
                  scene={scene.data}
                />
              ) : (
                <div className="scene-msg" role="status">
                  Loading 3D model…
                </div>
              )}
              {mode === 'monitor' && !placing && (
                <StatusHeader
                  attention={attention}
                  loading={status.isPending && sensors.isPending}
                  onOpen={openFirst}
                  onShowAll={() => setMode('investigate')}
                  openEscalations={openEscalations}
                  onEscalations={() => setMode('investigate')}
                />
              )}
              {model.data && (
                <>
                  <InspectPanel
                    extent={extent}
                    zones={zones.data?.zones}
                    assetId={assetId}
                    insar={insar.data}
                  />
                  <ViewCube />
                  <CreditsOverlay models={externals} />
                </>
              )}
              {placing && (
                <div className="placement-banner" role="status">
                  Click on the model to place{' '}
                  {placingKind === 'model' && placingModel
                    ? `the ${placingModel.name}`
                    : 'the new instrument'}{' '}
                  · <kbd>Esc</kbd> to cancel
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => useWorkspace.getState().cancelPlacing()}
                  >
                    Cancel
                  </button>
                </div>
              )}
              {mode !== 'replay' && (
                <TimeChip timeline={timeline.data} onReplay={() => setMode('replay')} />
              )}
              <HoverTooltip sensors={sensorList} timeline={timeline.data} />
              <DepartureLegend />
            </div>
            {mode === 'investigate' && view && (
              <AssetDock
                assetId={assetId}
                view={view}
                onView={setView}
                onClose={() => setView(null)}
                selectedSensor={selectedCode}
                onSelectSensor={selectFromDock}
                onMoveTime={moveTime}
              />
            )}
          </div>

          {showPanel && (
            <aside
              className="ws-panel"
              aria-label={
                mode === 'replay'
                  ? 'Replay'
                  : mode === 'investigate'
                    ? 'Investigate'
                    : 'Instruments'
              }
            >
              {panel}
            </aside>
          )}

          {pendingPosition && asset.data && (
            <AddSensorSheet
              assetId={assetId}
              assetType={asset.data.type}
              position={pendingPosition}
              sensors={sensorList}
              onClose={() => useWorkspace.getState().clearPending()}
              onCreated={(code) => {
                useWorkspace.getState().clearPending();
                select(code, 'overview');
              }}
            />
          )}
          {pendingModel && (
            <PlaceModelSheet
              assetId={assetId}
              model={pendingModel.model}
              position={pendingModel.position}
              onClose={() => useWorkspace.getState().clearPendingModel()}
            />
          )}
        </div>

        {modelsOpen && asset.data && (
          <ModelsDialog
            assetId={assetId}
            assetType={asset.data.type}
            placed={externals}
            onClose={() => setModelsOpen(false)}
            onPlace={(m) => {
              setModelsOpen(false);
              useWorkspace.getState().startPlacingModel(m);
            }}
          />
        )}
      </div>
    </TimeDomainContext.Provider>
  );
}

export default WorkspacePage;
