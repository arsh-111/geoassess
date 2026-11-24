import type { AssetType, Sensor } from '../../api/types';
import { StatusPill } from '../../components/StatusPill';
import { Tabs } from '../../components/Tabs';
import { DETAIL_TABS, type DetailTab } from './detailTabs';
import {
  ForecastTab,
  HysteresisTab,
  LagTab,
  OverviewTab,
  QualityTab,
  RootCauseTab,
} from '../analytics/AnalyticsTabs';
import { useWorkspace } from '../workspace/workspaceStore';
import { SettingsTab } from './SettingsTab';

export function SensorDetail({
  assetId,
  assetType,
  sensor,
  tab,
  onTab,
  onClose,
  onDeleted,
}: {
  assetId: string;
  assetType: AssetType;
  sensor: Sensor;
  tab: DetailTab;
  onTab: (t: DetailTab) => void;
  onClose: () => void;
  onDeleted: () => void;
}) {
  const flyTo = useWorkspace((s) => s.flyTo);
  const props = { assetId, sensor };
  return (
    <section className="sensor-detail" aria-label={`Instrument ${sensor.code}`}>
      <header className="sensor-detail-head">
        <div>
          <h2 className="mono">{sensor.code}</h2>
          <span className="muted">
            {sensor.kind.replace(/_/g, ' ')}
            {sensor.zone ? ` · ${sensor.zone}` : ''} · {sensor.role}
          </span>
        </div>
        <StatusPill status={sensor.status} />
        <button type="button" className="btn" onClick={() => flyTo(sensor.code)}>
          Fly to
        </button>
        <button
          type="button"
          className="btn btn-ghost btn-icon"
          aria-label="Close instrument detail"
          onClick={onClose}
        >
          ×
        </button>
      </header>
      <Tabs
        tabs={DETAIL_TABS}
        value={tab}
        onChange={onTab}
        label="Instrument analytics"
        idPrefix="detail"
      />
      <div
        className="sensor-detail-body"
        role="tabpanel"
        id="detail-panel"
        aria-labelledby={`detail-tab-${tab}`}
        key={`${sensor.code}-${tab}`}
      >
        {tab === 'overview' && <OverviewTab {...props} />}
        {tab === 'rca' && <RootCauseTab {...props} />}
        {tab === 'lag' && <LagTab {...props} />}
        {tab === 'hysteresis' && <HysteresisTab {...props} />}
        {tab === 'forecast' && <ForecastTab {...props} />}
        {tab === 'quality' && <QualityTab {...props} />}
        {tab === 'settings' && (
          <SettingsTab
            assetId={assetId}
            assetType={assetType}
            sensor={sensor}
            onDeleted={onDeleted}
          />
        )}
      </div>
    </section>
  );
}
