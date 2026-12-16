import { useState } from 'react';
import { useAudit } from '../../api/hooks/tarp';
import type { AuditEvent } from '../../api/types';
import { ErrorBox } from '../../components/Feedback';
import { fmtDateTime } from '../../components/viz';
import './tarp.css';

export const AUDIT_PAGE = 25;

const ENTITY_TYPES = [
  { id: '', label: 'All entries' },
  { id: 'escalation', label: 'Escalations' },
  { id: 'tarp', label: 'TARP plans' },
  { id: 'envelope', label: 'Design envelopes' },
  { id: 'alert', label: 'Alert acknowledgements' },
  { id: 'sensor', label: 'Thresholds' },
];

function Change({ e }: { e: AuditEvent }) {
  if (!e.before && !e.after) return <span className="muted">—</span>;
  return (
    <details>
      <summary className="small">before → after</summary>
      <pre className="audit-diff mono">
        {JSON.stringify(e.before ?? null, null, 1)}
        {'\n→ '}
        {JSON.stringify(e.after ?? null, null, 1)}
      </pre>
    </details>
  );
}

/**
 * Append-only audit log of the asset (newest first, paged, read-only): who changed which
 * plan, envelope or threshold, acknowledgements and every escalation step.
 */
export function AuditView({ assetId }: { assetId: string }) {
  const [offset, setOffset] = useState(0);
  const [entityType, setEntityType] = useState('');
  const q = useAudit(assetId, { limit: AUDIT_PAGE, offset, entityType: entityType || null });
  const total = q.data?.total ?? 0;
  const items = q.data?.items ?? [];
  const from = total ? offset + 1 : 0;
  const to = Math.min(offset + items.length, total);
  return (
    <section className="audit-view" aria-label="Audit log">
      <div className="audit-toolbar">
        <label className="small">
          Show{' '}
          <select
            className="input"
            value={entityType}
            onChange={(e) => {
              setEntityType(e.target.value);
              setOffset(0);
            }}
          >
            {ENTITY_TYPES.map((t) => (
              <option key={t.id} value={t.id}>
                {t.label}
              </option>
            ))}
          </select>
        </label>
        <span className="muted small">Read-only: entries are never edited or deleted.</span>
        <span className="ws-spacer" />
        <div className="audit-pager" role="group" aria-label="Audit pages">
          <span className="small" aria-live="polite">
            {q.isPending ? 'Loading…' : `${from}–${to} of ${total}`}
          </span>
          <button
            type="button"
            className="btn btn-sm"
            disabled={offset === 0 || q.isFetching}
            onClick={() => setOffset(Math.max(0, offset - AUDIT_PAGE))}
          >
            ‹ Newer
          </button>
          <button
            type="button"
            className="btn btn-sm"
            disabled={offset + AUDIT_PAGE >= total || q.isFetching}
            onClick={() => setOffset(offset + AUDIT_PAGE)}
          >
            Older ›
          </button>
        </div>
      </div>
      {q.isError ? (
        <ErrorBox error={q.error} onRetry={() => void q.refetch()} />
      ) : q.isPending ? (
        <p className="muted small" role="status">
          Loading the audit log…
        </p>
      ) : items.length === 0 ? (
        <p className="muted small">No audit entries.</p>
      ) : (
        <div className="design-table-wrap">
          <table className="table design-table" aria-label="Audit entries, newest first">
            <thead>
              <tr>
                <th scope="col">When (UTC)</th>
                <th scope="col">Who</th>
                <th scope="col">Action</th>
                <th scope="col">Entity</th>
                <th scope="col">Note</th>
                <th scope="col">Change</th>
              </tr>
            </thead>
            <tbody>
              {items.map((e) => (
                <tr key={e.id}>
                  <td className="mono">{fmtDateTime(e.at)}</td>
                  <td>{e.actor}</td>
                  <td className="mono">{e.action}</td>
                  <td>
                    {e.entity_type} <span className="mono muted">{e.entity_id}</span>
                  </td>
                  <td>{e.note || '—'}</td>
                  <td>
                    <Change e={e} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
