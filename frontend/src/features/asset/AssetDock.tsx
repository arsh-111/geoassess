import { Tabs } from '../../components/Tabs';
import { AlertsView } from './AlertsView';
import { BehaviourView } from './BehaviourView';
import { ModelsView } from '../modelstore/ModelsView';
import { AuditView } from '../tarp/AuditView';
import { ReportsView } from '../reports/ReportsView';

import type { AssetView } from './assetView';

const VIEWS = [
  { id: 'alerts' as const, label: 'Alerts timeline' },
  { id: 'behaviour' as const, label: 'Behaviour' },
  { id: 'models' as const, label: 'Models' },
  { id: 'reports' as const, label: 'Reports' },
  { id: 'audit' as const, label: 'Audit log' },
];

/** Bottom dock under the 3D view for asset-level analytics (URL `?view=`). */
export function AssetDock({
  assetId,
  view,
  onView,
  onClose,
  selectedSensor,
  onSelectSensor,
  onMoveTime,
}: {
  assetId: string;
  view: AssetView;
  onView: (v: AssetView) => void;
  onClose: () => void;
  selectedSensor: string | null;
  onSelectSensor: (code: string) => void;
  onMoveTime: (ms: number) => void;
}) {
  const props = { assetId, selectedSensor, onSelectSensor, onMoveTime };
  return (
    <section className="asset-dock" aria-label="Asset analytics">
      <header className="dock-head">
        <Tabs tabs={VIEWS} value={view} onChange={onView} label="Asset analytics" idPrefix="dock" />
        <button
          type="button"
          className="btn btn-ghost btn-icon"
          aria-label="Close asset analytics"
          onClick={onClose}
        >
          ×
        </button>
      </header>
      <div
        className="dock-body"
        role="tabpanel"
        id="dock-panel"
        aria-labelledby={`dock-tab-${view}`}
      >
        {view === 'audit' ? (
          <AuditView assetId={assetId} />
        ) : view === 'alerts' ? (
          <AlertsView {...props} />
        ) : view === 'reports' ? (
          <ReportsView assetId={assetId} />
        ) : view === 'models' ? (
          <ModelsView assetId={assetId} />
        ) : (
          <BehaviourView {...props} />
        )}
      </div>
    </section>
  );
}
