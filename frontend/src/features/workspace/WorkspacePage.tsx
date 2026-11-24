import { useCallback, useEffect, useMemo } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { useAsset, useAssetModel } from '../../api/hooks/assets';
import { useTimeline } from '../../api/hooks/analytics';
import { useReadingsMany, useSensors } from '../../api/hooks/sensors';
import type { Driver } from '../../api/types';
import { EmptyState, ErrorBox, Skeleton } from '../../components/Feedback';
import { StatusPill } from '../../components/StatusPill';
import { AssistantBox } from '../assistant/AssistantBox';
import { AddSensorSheet } from '../sensors/AddSensorSheet';
import { confirmDiscard } from '../sensors/dirtyGuard';
import { SensorDetail } from '../sensors/SensorDetail';
import { isDetailTab, type DetailTab } from '../sensors/detailTabs';
import { SensorList } from '../sensors/SensorList';
import { AssetViewer } from '../viewer3d/AssetViewer';
import type { LevelSeries } from '../viewer3d/WaterLayer';
import { HoverTooltip } from './HoverTooltip';
import { alignLevels } from './levels';
import { TimeBar } from './TimeBar';
import { useWorkspace } from './workspaceStore';
import './workspace.css';

export function WorkspacePage() {
  const { assetId = '' } = useParams();
  const [params, setParams] = useSearchParams();
  const selectedCode = params.get('sensor');
  const tabParam = params.get('tab');
  const tab: DetailTab = isDetailTab(tabParam) ? tabParam : 'overview';

  const asset = useAsset(assetId);
  const model = useAssetModel(assetId);
  const sensors = useSensors(assetId);
  const timeline = useTimeline(assetId);

  const placing = useWorkspace((s) => s.placing);
  const pendingPosition = useWorkspace((s) => s.pendingPosition);
  const xray = useWorkspace((s) => s.xray);

  // Reset time state when the asset or its timeline length changes.
  const dayCount = timeline.data?.timestamps.length ?? 0;
  useEffect(() => {
    useWorkspace.getState().reset(dayCount);
  }, [assetId, dayCount]);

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

  const select = useCallback(
    (code: string | null, nextTab?: DetailTab) => {
      if (!confirmDiscard()) return;
      setParams((prev) => {
        const p = new URLSearchParams(prev);
        if (code) p.set('sensor', code);
        else p.delete('sensor');
        if (nextTab) p.set('tab', nextTab);
        else if (!code) p.delete('tab');
        return p;
      });
    },
    [setParams],
  );
  const onSelect3d = useCallback((code: string) => select(code), [select]);
  const setTab = (t: DetailTab) => {
    if (t === tab || !confirmDiscard()) return;
    setParams(
      (prev) => {
        const p = new URLSearchParams(prev);
        p.set('tab', t);
        return p;
      },
      { replace: true },
    );
  };

  const sensorList = useMemo(() => sensors.data ?? [], [sensors.data]);
  const selected = sensorList.find((s) => s.code === selectedCode) ?? null;
  const primaryDriver = useMemo<Driver | undefined>(() => {
    const keys = Object.keys(timeline.data?.drivers ?? {}) as Driver[];
    return keys.includes('water_level') ? 'water_level' : keys[0];
  }, [timeline.data]);

  if (asset.isError) {
    return (
      <div className="workspace-error">
        <ErrorBox error={asset.error} onRetry={() => void asset.refetch()} />
        <Link to="/">Back to all assets</Link>
      </div>
    );
  }

  return (
    <div className={`workspace${placing ? ' is-placing' : ''}`}>
      <header className="ws-head">
        <nav aria-label="Breadcrumb" className="crumbs">
          <Link to="/">Assets</Link>
          <span aria-hidden="true">/</span>
          <span aria-current="page">{asset.data?.name ?? assetId}</span>
        </nav>
        {asset.data && (
          <div className="ws-pills">
            {(['ALERT', 'WATCH', 'OK'] as const)
              .filter((s) => (asset.data.status_counts[s] ?? 0) > 0)
              .map((s) => (
                <StatusPill key={s} status={s} count={asset.data.status_counts[s]} />
              ))}
          </div>
        )}
        <span style={{ flex: 1 }} />
        <button
          type="button"
          className="btn"
          aria-pressed={xray}
          onClick={() => useWorkspace.getState().toggleXray()}
          title="Make the model translucent to see buried instruments"
        >
          X-ray
        </button>
        <button
          type="button"
          className="btn btn-primary"
          disabled={!model.data || placing}
          onClick={() => useWorkspace.getState().startPlacing()}
        >
          + Add instrument
        </button>
      </header>

      <div className="ws-body">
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
            />
          ) : (
            <div className="scene-msg" role="status">
              Loading 3D model…
            </div>
          )}
          {placing && (
            <div className="placement-banner" role="status">
              Click on the model to place the new instrument · <kbd>Esc</kbd> to cancel
              <button
                type="button"
                className="btn"
                onClick={() => useWorkspace.getState().cancelPlacing()}
              >
                Cancel
              </button>
            </div>
          )}
          <HoverTooltip sensors={sensorList} timeline={timeline.data} />
        </div>

        <aside className="ws-panel" aria-label="Instruments">
          <AssistantBox assetId={assetId} />
          {sensors.isPending ? (
            <div className="panel-skeleton">
              {Array.from({ length: 6 }, (_, i) => (
                <Skeleton key={i} style={{ height: 34, marginBottom: 6 }} />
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
              selectedCode={selectedCode}
              onSelect={(c) => select(c)}
            />
          )}
          {selected && asset.data && (
            <SensorDetail
              assetId={assetId}
              assetType={asset.data.type}
              sensor={selected}
              tab={tab}
              onTab={setTab}
              onClose={() => select(null)}
              onDeleted={() => select(null)}
            />
          )}
          {selectedCode && !selected && sensors.isSuccess && (
            <p className="muted" role="status">
              Instrument {selectedCode} does not exist on this asset.
            </p>
          )}
        </aside>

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
      </div>

      <footer className="ws-time">
        {timeline.data ? (
          <TimeBar timeline={timeline.data} driver={primaryDriver} />
        ) : timeline.isError ? (
          <ErrorBox error={timeline.error} onRetry={() => void timeline.refetch()} />
        ) : (
          <Skeleton style={{ height: 36 }} />
        )}
      </footer>
    </div>
  );
}

export default WorkspacePage;
