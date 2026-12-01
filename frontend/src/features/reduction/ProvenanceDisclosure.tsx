import type { Provenance } from '../../api/types';
import { fmtDateTime } from '../../components/viz';

function paramValue(v: unknown): string {
  if (v === null || v === undefined) return '—';
  if (typeof v === 'string') return v;
  if (typeof v === 'number' || typeof v === 'boolean') return String(v);
  if (Array.isArray(v)) return v.map(paramValue).join(', ');
  return JSON.stringify(v);
}

const METHOD_TEXT: Record<string, string> = {
  identity: 'stored values, unchanged',
};

/**
 * "Provenance" disclosure (details on demand): how the shown values were derived from the
 * raw readings — method, reduction version, parameters, inputs and notes.
 */
export function ProvenanceDisclosure({
  provenance,
}: {
  provenance: Provenance | null | undefined;
}) {
  if (!provenance) return null;
  const params = Object.entries(provenance.parameters ?? {});
  const inputs = provenance.inputs ?? [];
  const notes = provenance.notes ?? [];
  return (
    <details className="prov">
      <summary>Provenance</summary>
      <dl className="prov-kv" aria-label="Provenance">
        <div>
          <dt>Layer</dt>
          <dd>{provenance.layer}</dd>
        </div>
        <div>
          <dt>Method</dt>
          <dd>
            <span className="mono">{provenance.method}</span>
            {METHOD_TEXT[provenance.method] && (
              <span className="muted"> ({METHOD_TEXT[provenance.method]})</span>
            )}
          </dd>
        </div>
        <div>
          <dt>Version</dt>
          <dd className="mono">{provenance.version}</dd>
        </div>
        {provenance.computed_at && (
          <div>
            <dt>Computed</dt>
            <dd>{fmtDateTime(provenance.computed_at)} UTC</dd>
          </div>
        )}
        <div className="prov-wide">
          <dt>Parameters</dt>
          <dd>
            {params.length === 0 ? (
              <span className="muted">none</span>
            ) : (
              <ul>
                {params.map(([k, v]) => (
                  <li key={k}>
                    <span className="mono">{k}</span>: {paramValue(v)}
                  </li>
                ))}
              </ul>
            )}
          </dd>
        </div>
        <div className="prov-wide">
          <dt>Inputs</dt>
          <dd>
            {inputs.length === 0 ? (
              <span className="muted">raw readings only</span>
            ) : (
              <ul>
                {inputs.map((i) => (
                  <li key={i}>{i}</li>
                ))}
              </ul>
            )}
          </dd>
        </div>
        {notes.length > 0 && (
          <div className="prov-wide">
            <dt>Notes</dt>
            <dd>
              <ul>
                {notes.map((n) => (
                  <li key={n}>{n}</li>
                ))}
              </ul>
            </dd>
          </div>
        )}
      </dl>
    </details>
  );
}
