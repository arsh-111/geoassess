import { useState } from 'react';
import { useModels, useRetrainModels, type RetrainPhase } from '../../api/hooks/modelStore';
import type { ModelArtifact, ModelStoreSummary } from '../../api/types';
import { Dialog } from '../../components/Dialog';
import { ErrorBox, Skeleton } from '../../components/Feedback';
import { fmtDate } from '../../components/viz';
import {
  KIND_LABEL,
  ageText,
  bytesText,
  healthLine,
  keyMetrics,
  reuseText,
  sortArtifacts,
  staleReasonText,
  subjectText,
  trainReasonText,
} from './modelText';
import './modelstore.css';

export const EMPTY_TEXT = 'No stored models yet: they are created the first time an analysis runs.';

/** ISA-101: neutral for normal states, colour + icon + text only for stale / failed. */
export function ArtifactStatus({ status }: { status: ModelArtifact['status'] }) {
  if (status === 'stale')
    return (
      <span className="pill pill-WATCH">
        <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
          <path d="M6 1.5 11 10.5H1z" fill="none" stroke="currentColor" strokeWidth="1.4" />
          <path d="M6 5v2.6" stroke="currentColor" strokeWidth="1.4" />
        </svg>
        Stale
      </span>
    );
  if (status === 'failed')
    return (
      <span className="pill pill-ALERT">
        <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
          <circle cx="6" cy="6" r="5" fill="currentColor" />
          <path d="M6 3v3.6M6 8.2v.9" stroke="#fff" strokeWidth="1.5" />
        </svg>
        Failed
      </span>
    );
  return (
    <span className={`ms-status ms-status-${status}`}>
      {status === 'active' ? 'Active' : 'Superseded'}
    </span>
  );
}

function ArtifactRow({ a, now }: { a: ModelArtifact; now: number }) {
  const why = staleReasonText(a);
  const metrics = keyMetrics(a.metrics);
  return (
    <tr className={a.status === 'superseded' ? 'ms-row-old' : undefined}>
      <td>{KIND_LABEL[a.kind] ?? a.kind}</td>
      <td className="mono">{subjectText(a)}</td>
      <td className="mono">v{a.version}</td>
      <td>
        <ArtifactStatus status={a.status} />
        {why && <span className="ms-reason">{why}</span>}
      </td>
      <td>
        <span title={a.trained_at}>{fmtDate(a.trained_at)}</span>
        <span className="ms-sub">
          {ageText(a.trained_at, now)} · {trainReasonText(a.reason)}
        </span>
      </td>
      <td>
        {a.train_start && a.train_end ? (
          <>
            {fmtDate(a.train_start)} → {fmtDate(a.train_end)}
          </>
        ) : (
          <span className="muted">-</span>
        )}
      </td>
      <td className="ms-num">{a.n_samples != null ? a.n_samples.toLocaleString('en') : '-'}</td>
      <td>
        {metrics.length ? (
          <ul className="ms-metrics">
            {metrics.map((m) => (
              <li key={m.key}>
                <span className="muted">{m.label}</span> <span className="mono">{m.value}</span>
              </li>
            ))}
          </ul>
        ) : (
          <span className="muted">-</span>
        )}
      </td>
    </tr>
  );
}

export function ModelTable({
  artifacts,
  now = Date.now(),
}: {
  artifacts: ModelArtifact[];
  now?: number;
}) {
  return (
    <div className="ms-table-wrap">
      <table className="table ms-table" aria-label="Stored models">
        <thead>
          <tr>
            <th scope="col">Kind</th>
            <th scope="col">Subject</th>
            <th scope="col">Version</th>
            <th scope="col">Status</th>
            <th scope="col">Trained</th>
            <th scope="col">Training window</th>
            <th scope="col" className="ms-num">
              Samples
            </th>
            <th scope="col">Key metrics</th>
          </tr>
        </thead>
        <tbody>
          {sortArtifacts(artifacts).map((a) => (
            <ArtifactRow key={a.id} a={a} now={now} />
          ))}
        </tbody>
      </table>
    </div>
  );
}

const PHASE_TEXT: Record<Exclude<RetrainPhase, 'idle' | 'error'>, string> = {
  queued: 'Retrain queued…',
  running: 'Retraining in the background…',
  done: 'Retrain finished: every model is current.',
  timeout:
    'Still retraining after 2 minutes. Checking less often now (up to every minute); the table updates when the refit finishes.',
};

function RetrainDialog({
  onConfirm,
  onCancel,
}: {
  onConfirm: (reason: string) => void;
  onCancel: () => void;
}) {
  const [reason, setReason] = useState('');
  const tooLong = reason.length > 200;
  return (
    <Dialog
      title="Retrain models?"
      onClose={onCancel}
      initialFocus="#retrain-reason"
      actions={
        <>
          <button type="button" className="btn" onClick={onCancel}>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={tooLong}
            onClick={() => onConfirm(reason.trim() || 'manual')}
          >
            Retrain
          </button>
        </>
      }
    >
      <p>
        Every model of this asset is fitted again in the background. Analyses keep using the current
        models until the new ones are ready; status, behaviour and alerts then refresh.
      </p>
      <div className="field">
        <label htmlFor="retrain-reason">Reason (optional)</label>
        <input
          id="retrain-reason"
          type="text"
          maxLength={200}
          placeholder="e.g. sensor recalibrated"
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          aria-describedby="retrain-reason-hint"
        />
        <span id="retrain-reason-hint" className="muted small">
          Recorded with the retrain request (max 200 characters).
        </span>
      </div>
    </Dialog>
  );
}

function SummaryLine({ s }: { s: ModelStoreSummary }) {
  const reuse = reuseText(s);
  return (
    <div>
      <p className="small ms-summary">
        <b>{healthLine(s)}</b>
        {' · '}
        {bytesText(s.total_bytes)}
        {s.next_scheduled_refit && <> · next scheduled refit {fmtDate(s.next_scheduled_refit)}</>}
      </p>
      {reuse && (
        <p className="small ms-counters" data-testid="model-reuse">
          {reuse}
        </p>
      )}
    </div>
  );
}

/**
 * "Models" (Investigate → More analysis): the fitted models stored for this asset, their
 * freshness and metrics, and a Retrain action.
 */
export function ModelsView({
  assetId,
  pollMs,
  timeoutMs,
}: {
  assetId: string;
  pollMs?: number;
  timeoutMs?: number;
}) {
  const models = useModels(assetId);
  const retrain = useRetrainModels(assetId, { pollMs, timeoutMs });
  const [confirm, setConfirm] = useState(false);
  const [showOld, setShowOld] = useState(false);

  const busy = retrain.isPending;
  const header = (
    <header className="ms-head">
      <div>
        <h3>Stored models</h3>
        <p className="muted small">
          Fitted once and reused by every analysis until the code, the instruments or the training
          data change, or a scheduled refit is due.
        </p>
      </div>
      <button
        type="button"
        className="btn"
        disabled={busy || !models.data?.artifacts.length}
        onClick={() => setConfirm(true)}
      >
        {busy ? 'Retraining…' : 'Retrain…'}
      </button>
    </header>
  );

  let body;
  if (models.isPending)
    body = (
      <div aria-busy="true" aria-label="Loading models">
        <Skeleton style={{ height: 18, marginBottom: 8 }} />
        <Skeleton style={{ height: 120 }} />
      </div>
    );
  else if (models.isError)
    body = <ErrorBox error={models.error} onRetry={() => void models.refetch()} />;
  else if (!models.data.artifacts.length)
    body = (
      <p className="ms-empty" role="status">
        {EMPTY_TEXT}
      </p>
    );
  else {
    const all = models.data.artifacts;
    const old = all.filter((a) => a.status === 'superseded').length;
    const shown = showOld ? all : all.filter((a) => a.status !== 'superseded');
    body = (
      <>
        <SummaryLine s={models.data} />
        <ModelTable artifacts={shown} />
        {old > 0 && (
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            aria-pressed={showOld}
            onClick={() => setShowOld((v) => !v)}
          >
            {showOld ? 'Hide' : 'Show'} {old} superseded version{old === 1 ? '' : 's'}
          </button>
        )}
      </>
    );
  }

  return (
    <section className="models-view" aria-label="Stored models">
      {header}
      {/* Announced by the header chip's live region (RetrainChip), not here: no double speech. */}
      <div className="ms-retrain-status">
        {retrain.phase !== 'idle' && retrain.phase !== 'error' && (
          <p className={`small ms-phase ms-phase-${retrain.phase}`}>
            {retrain.result && !retrain.result.queued_kinds.length && retrain.phase !== 'done'
              ? 'A retrain is already running; waiting for it to finish…'
              : PHASE_TEXT[retrain.phase]}
            {retrain.result && retrain.phase !== 'timeout' && (
              <span className="muted"> {retrain.result.message}</span>
            )}
          </p>
        )}
      </div>
      {retrain.phase === 'error' && <ErrorBox error={retrain.error} />}
      {body}
      {confirm && (
        <RetrainDialog
          onCancel={() => setConfirm(false)}
          onConfirm={(reason) => {
            setConfirm(false);
            retrain.retrain({ reason });
          }}
        />
      )}
    </section>
  );
}
