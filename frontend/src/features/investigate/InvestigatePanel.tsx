import { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useAlerts, useBehaviour } from '../../api/hooks/analytics';
import { qk } from '../../api/keys';
import type { AlertEpisode, BehaviourFinding } from '../../api/types';
import { ErrorBox } from '../../components/Feedback';
import { StatusPill } from '../../components/StatusPill';
import { SignalBadges } from '../../components/SignalBadges';
import { EscalationPanel } from '../tarp/EscalationPanel';
import { fmtDate } from '../../components/viz';
import { ComputingState, FindingsSection } from '../asset/BehaviourView';
import type { AssetView } from '../asset/assetView';
import { ModelHealthLine } from '../modelstore/ModelHealthLine';
import type { Attention } from '../workspace/attention';
import './investigate.css';

const BEHAVIOUR_WINDOW = 14;

function sortEpisodes(eps: AlertEpisode[]) {
  return [...eps].sort(
    (a, b) =>
      (a.level === b.level ? 0 : a.level === 'ALERT' ? -1 : 1) ||
      Date.parse(b.start) - Date.parse(a.start),
  );
}

/** Behaviour findings, loaded only on request (the first assessment can take ~30 s). */
function FindingsBlock({
  assetId,
  onOpenFinding,
}: {
  assetId: string;
  onOpenFinding: (id: string) => void;
}) {
  const client = useQueryClient();
  const cached = client.getQueryData(qk.behaviour(assetId, BEHAVIOUR_WINDOW)) !== undefined;
  const [on, setOn] = useState(cached);
  const beh = useBehaviour(assetId, BEHAVIOUR_WINDOW, on);
  if (!on)
    return (
      <div className="inv-block-empty">
        <p className="muted small">
          Compare every instrument with its own reference period to find groups that changed
          together.
        </p>
        <button type="button" className="btn" onClick={() => setOn(true)}>
          Assess behaviour
        </button>
      </div>
    );
  if (beh.isPending) return <ComputingState />;
  if (beh.isError) return <ErrorBox error={beh.error} onRetry={() => void beh.refetch()} />;
  const findings = beh.data.findings ?? [];
  if (!findings.length)
    return (
      <p className="small">
        <StatusPill status="OK" /> Every instrument behaves as in its reference period.
      </p>
    );
  return (
    <ul className="inv-list" aria-label="Behaviour findings">
      {findings.map((f) => (
        <li key={f.id}>
          <button type="button" className="inv-row" onClick={() => onOpenFinding(f.id)}>
            <StatusPill status={f.level} />
            <span className="inv-row-main">
              <span className="inv-row-title">{f.headline}</span>
              <span className="inv-row-sub">
                {f.sensors.length} instrument{f.sensors.length === 1 ? '' : 's'} · since{' '}
                {fmtDate(f.started)} · {f.confidence} confidence
              </span>
            </span>
          </button>
        </li>
      ))}
    </ul>
  );
}

/**
 * Investigate home: everything that can be investigated, one list per kind, each row opening
 * the same focused panel. Heavy asset-level views (alert history, behaviour statistics) stay
 * reachable under "More analysis".
 */
export function InvestigateHome({
  assetId,
  attention,
  onSelectSensor,
  onOpenFinding,
  onOpenView,
}: {
  assetId: string;
  attention: Attention;
  onSelectSensor: (code: string) => void;
  onOpenFinding: (id: string) => void;
  onOpenView: (v: AssetView) => void;
}) {
  const alerts = useAlerts(assetId);
  const active = sortEpisodes((alerts.data?.episodes ?? []).filter((e) => !e.end));
  const [allAlerts, setAllAlerts] = useState(false);
  const shown = allAlerts ? active : active.slice(0, 5);
  return (
    <section className="investigate-home" aria-labelledby="inv-h">
      <header className="inv-head">
        <h2 id="inv-h">Investigate</h2>
        <p className="muted small">Pick an instrument, alert or finding to see why.</p>
      </header>

      <section className="inv-block" aria-labelledby="inv-attn">
        <h3 id="inv-attn">Needs attention ({attention.items.length})</h3>
        {attention.items.length === 0 ? (
          <p className="small">
            <StatusPill status="OK" /> Nothing needs attention right now.
          </p>
        ) : (
          <ul className="inv-list">
            {attention.items.map((it) => (
              <li key={it.code}>
                <button type="button" className="inv-row" onClick={() => onSelectSensor(it.code)}>
                  <SignalBadges status={it.status} design={it.design} />
                  <span className="inv-row-main">
                    <span className="inv-row-title mono">{it.code}</span>
                    <span className="inv-row-sub">{it.reason}</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="inv-block" aria-label="Escalations">
        <EscalationPanel assetId={assetId} onSelectSensor={onSelectSensor} />
      </section>

      <section className="inv-block" aria-labelledby="inv-alerts">
        <h3 id="inv-alerts">Active alerts ({alerts.data ? active.length : '…'})</h3>
        {alerts.isPending ? (
          <p className="muted small" role="status">
            Loading alerts…
          </p>
        ) : alerts.isError ? (
          <ErrorBox error={alerts.error} onRetry={() => void alerts.refetch()} />
        ) : active.length === 0 ? (
          <p className="small muted">No active alert episodes.</p>
        ) : (
          <>
            <ul className="inv-list">
              {shown.map((e) => (
                <li key={e.id}>
                  <button
                    type="button"
                    className="inv-row"
                    onClick={() =>
                      e.sensor_code ? onSelectSensor(e.sensor_code) : onOpenView('alerts')
                    }
                  >
                    <StatusPill status={e.level} />
                    <span className="inv-row-main">
                      <span className="inv-row-title">
                        {e.sensor_code && <b className="mono">{e.sensor_code} </b>}
                        {e.title}
                      </span>
                      <span className="inv-row-sub">
                        since {fmtDate(e.start)}
                        {e.acknowledged ? ' · acknowledged' : ''}
                      </span>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
            {active.length > shown.length && (
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => setAllAlerts(true)}
              >
                Show all {active.length}
              </button>
            )}
          </>
        )}
      </section>

      <section className="inv-block" aria-labelledby="inv-findings">
        <h3 id="inv-findings">Behaviour findings</h3>
        <FindingsBlock assetId={assetId} onOpenFinding={onOpenFinding} />
      </section>

      <ModelHealthLine assetId={assetId} onOpen={() => onOpenView('models')} />

      <details className="inv-more">
        <summary>More analysis</summary>
        <div className="inv-more-body">
          <button type="button" className="btn" onClick={() => onOpenView('alerts')}>
            Alert history
            <span className="muted small">timeline, filters, acknowledge</span>
          </button>
          <button type="button" className="btn" onClick={() => onOpenView('behaviour')}>
            Behaviour statistics
            <span className="muted small">where and when, track record, control charts</span>
          </button>
          <button type="button" className="btn" onClick={() => onOpenView('models')}>
            Models
            <span className="muted small">stored fits, freshness, retrain</span>
          </button>
          <button type="button" className="btn" onClick={() => onOpenView('audit')}>
            Audit log
            <span className="muted small">who changed what, escalation steps (read-only)</span>
          </button>
          <p className="muted small">
            TARP plans and design envelopes: open an instrument, then More analysis → Design / TARP.
          </p>
        </div>
      </details>
    </section>
  );
}

/** One behaviour finding in the focused panel (evidence + verdict, as in the Behaviour view). */
export function FindingFocus({
  assetId,
  findingId,
  selectedSensor,
  onSelectSensor,
  onBack,
}: {
  assetId: string;
  findingId: string;
  selectedSensor: string | null;
  onSelectSensor: (code: string) => void;
  onBack: () => void;
}) {
  const beh = useBehaviour(assetId, BEHAVIOUR_WINDOW);
  const finding: BehaviourFinding | undefined = beh.data?.findings?.find((f) => f.id === findingId);
  return (
    <section className="focus-panel" aria-label="Behaviour finding">
      <header className="sensor-detail-head">
        <button type="button" className="btn btn-ghost btn-sm" onClick={onBack}>
          ‹ All items
        </button>
      </header>
      {beh.isPending ? (
        <ComputingState />
      ) : beh.isError ? (
        <ErrorBox error={beh.error} onRetry={() => void beh.refetch()} />
      ) : finding ? (
        <FindingsSection
          assetId={assetId}
          findings={[finding]}
          selectedSensor={selectedSensor}
          onSelectSensor={onSelectSensor}
        />
      ) : (
        <p className="muted" role="status">
          This finding is no longer reported.
        </p>
      )}
    </section>
  );
}
