import { useHealth, useRootCause } from '../../api/hooks/analytics';
import type { AssetType, Sensor, Status } from '../../api/types';
import { ErrorBox, Pending } from '../../components/Feedback';
import { SignalBadges } from '../../components/SignalBadges';
import { useTarpStatus } from '../../api/hooks/tarp';
import { DesignTab } from '../tarp/DesignTab';
import { EscalationPanel } from '../tarp/EscalationPanel';
import { Tabs } from '../../components/Tabs';
import { moreTabsFor, type AnalysisSection, type DetailTab } from './detailTabs';
import { WhatIfTab } from '../twin/WhatIfTab';
import { AdaptiveLine } from '../twin/AdaptiveLine';
import { QualityTab, ReadingChart, RootCauseTab } from '../analytics/AnalyticsTabs';
import { AnalysisTab } from '../analytics/AnalysisTab';
import { useWorkspace } from '../workspace/workspaceStore';
import { SettingsTab } from './SettingsTab';
import { CalibrationsTab } from '../reduction/CalibrationsTab';
import { ProfileChart, ShearZoneLine } from '../reduction/ProfileChart';

const STATUS_SENTENCE: Record<Status, string> = {
  OK: 'Normal: the reading is within what the loads explain.',
  WATCH: 'Watch: the reading is drifting away from what the loads explain.',
  ALERT: 'Alert: the reading is outside what the loads explain.',
  UNKNOWN: 'Unknown: not enough recent data to judge.',
};

function num(v: number | null | undefined, digits = 2) {
  return v === null || v === undefined || !Number.isFinite(v) ? '—' : v.toFixed(digits);
}

/** "What to check": the most likely cause and its recommended actions (abnormal only). */
function WhatToCheck({ assetId, code }: { assetId: string; code: string }) {
  const rca = useRootCause(assetId, code);
  if (rca.isPending) return <Pending>Ranking likely causes…</Pending>;
  if (rca.isError) return <ErrorBox error={rca.error} onRetry={() => void rca.refetch()} />;
  const top =
    rca.data.hypotheses.find((h) => h.hypothesis === rca.data.most_likely) ??
    rca.data.hypotheses[0];
  if (!top) return <p className="muted small">No likely cause identified.</p>;
  return (
    <div className="focus-check">
      <p>
        Most likely: <strong>{top.title}</strong>{' '}
        <span className="muted">({Math.round(top.support * 100)}% support)</span>
      </p>
      {top.recommended_actions.length > 0 && (
        <ul>
          {top.recommended_actions.slice(0, 3).map((a) => (
            <li key={a}>{a}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Summary first: status in words, why (reasons), what to check, key numbers. */
function SensorSummary({ assetId, sensor }: { assetId: string; sensor: Sensor }) {
  const health = useHealth(assetId, sensor.code);
  // The health response may carry the design signal; otherwise ask the TARP status.
  const embedded = health.data?.design_signal;
  const tarp = useTarpStatus(assetId, sensor.code, health.isSuccess && !embedded);
  const design = embedded ?? tarp.data ?? null;
  if (health.isPending) return <Pending>Computing health…</Pending>;
  if (health.isError)
    return <ErrorBox error={health.error} onRetry={() => void health.refetch()} />;
  const h = health.data;
  const abnormal = h.status === 'ALERT' || h.status === 'WATCH';
  return (
    <div className="focus-summary">
      <p className={`focus-status is-${h.status}`}>
        <SignalBadges
          status={h.statistical_signal ?? h.status}
          design={design}
          designLoading={!embedded && tarp.isPending}
        />{' '}
        <span>{STATUS_SENTENCE[h.status]}</span>
      </p>
      {design?.level && (
        <p className="small muted">
          Design / TARP: {design.level}
          {design.since ? ` since ${design.since.slice(0, 10)}` : ''}
          {design.envelope === 'above' || design.envelope === 'below'
            ? ` · reading ${design.envelope} the design envelope`
            : ''}
          . Independent of the statistical signal.
        </p>
      )}
      <AdaptiveLine signal={h.early_warning} />
      <EscalationPanel assetId={assetId} sensorCode={sensor.code} hideWhenEmpty />
      {sensor.data_type === 'profile' && <ShearZoneLine assetId={assetId} code={sensor.code} />}
      <dl className="focus-kv">
        <div>
          <dt>Latest</dt>
          <dd className="mono">
            {num(h.latest)} {h.unit}
          </dd>
        </div>
        <div>
          <dt>Residual (30 d)</dt>
          <dd className="mono">{num(h.residual_z_30d, 1)} σ</dd>
        </div>
        {h.early_warning && (
          <div title="Adaptive CUSUM on the residual (separate from the status)">
            <dt>Shift evidence</dt>
            <dd className="mono">
              {num(h.early_warning.cusum, 1)} / {num(h.early_warning.threshold, 0)}
            </dd>
          </div>
        )}
        {h.alert_level !== null && h.alert_level !== undefined && (
          <div title="An ALERT is raised when the reading crosses this value">
            <dt>Alert threshold</dt>
            <dd className="mono">
              {num(h.alert_level, 1)} {h.unit}
            </dd>
          </div>
        )}
      </dl>
      {h.reasons.length > 0 && (
        <section aria-labelledby="focus-why">
          <h3 id="focus-why" className="focus-h">
            Why
          </h3>
          <ul className="focus-list">
            {h.reasons.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
        </section>
      )}
      {abnormal && (
        <section aria-labelledby="focus-check">
          <h3 id="focus-check" className="focus-h">
            What to check
          </h3>
          <WhatToCheck assetId={assetId} code={sensor.code} />
        </section>
      )}
    </div>
  );
}

/**
 * Investigate: one focused panel per instrument. Summary first (status, why, what to check),
 * then the zoomable reading chart; root cause ranking, lag / hysteresis / forecast, data
 * quality and settings are behind "More analysis" (URL `tab`, `overview` = collapsed).
 */
export function SensorDetail({
  assetId,
  assetType,
  sensor,
  tab,
  section,
  onTab,
  onClose,
  onDeleted,
}: {
  assetId: string;
  assetType: AssetType;
  sensor: Sensor;
  tab: DetailTab;
  section?: AnalysisSection | null;
  onTab: (t: DetailTab) => void;
  onClose: () => void;
  onDeleted: () => void;
}) {
  const flyTo = useWorkspace((s) => s.flyTo);
  const props = { assetId, sensor };
  const more = tab !== 'overview';
  return (
    <section className="sensor-detail focus-panel" aria-label={`Instrument ${sensor.code}`}>
      <header className="sensor-detail-head">
        <div className="focus-title">
          <h2 className="mono">{sensor.code}</h2>
          <span className="muted small">
            {sensor.kind.replace(/_/g, ' ')}
            {sensor.zone ? ` · ${sensor.zone}` : ''} · {sensor.role}
          </span>
        </div>
        {sensor.role !== 'driver' && (
          <button
            type="button"
            className="btn btn-sm"
            aria-pressed={tab === 'whatif'}
            onClick={() => onTab('whatif')}
            title="Predict the response if a driver (water level, rain …) changes"
          >
            What-if
          </button>
        )}
        <button type="button" className="btn btn-sm" onClick={() => flyTo(sensor.code)}>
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

      <SensorSummary {...props} />
      {sensor.data_type === 'profile' ? (
        <>
          <ProfileChart {...props} height={340} compact />
          <details className="more-inline">
            <summary>Shear-zone displacement over time</summary>
            <ReadingChart {...props} height={180} compact title="Shear-zone displacement" />
          </details>
        </>
      ) : (
        <ReadingChart {...props} height={200} compact />
      )}

      <div className="more">
        <button
          type="button"
          className="btn more-toggle"
          aria-expanded={more}
          aria-controls="detail-more"
          onClick={() => onTab(more ? 'overview' : 'rca')}
        >
          <span aria-hidden="true">{more ? '▾' : '▸'}</span> More analysis
          <span className="muted small">
            root cause, lag, forecast, design / TARP, what-if, data quality, calibrations, settings
          </span>
        </button>
        {more && (
          <div id="detail-more" className="more-body">
            <Tabs
              tabs={moreTabsFor(sensor.role)}
              value={tab}
              onChange={onTab}
              label="More analysis"
              idPrefix="detail"
            />
            <div
              className="sensor-detail-body"
              role="tabpanel"
              id="detail-panel"
              aria-labelledby={`detail-tab-${tab}`}
              key={`${sensor.code}-${tab}`}
            >
              {tab === 'rca' && <RootCauseTab {...props} />}
              {tab === 'analysis' && <AnalysisTab {...props} section={section} />}
              {tab === 'design' && <DesignTab {...props} />}
              {tab === 'whatif' && <WhatIfTab {...props} />}
              {tab === 'quality' && <QualityTab {...props} />}
              {tab === 'calibrations' && <CalibrationsTab {...props} />}
              {tab === 'settings' && (
                <SettingsTab
                  assetId={assetId}
                  assetType={assetType}
                  sensor={sensor}
                  onDeleted={onDeleted}
                />
              )}
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
