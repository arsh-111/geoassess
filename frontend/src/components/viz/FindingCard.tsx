import { useId, type ReactNode } from 'react';
import type { BehaviourFinding, FeatureChange, Verdict } from '../../api/types';
import { longDate, VERDICT_LABEL, verdictText } from './findingText';
import { fmt } from './utils';

/**
 * One behaviour finding as an engineer reads it: what changed (headline), how sure we are
 * (confidence + reasons), the evidence in engineering units (before -> after with a z bar),
 * which instruments (chips select them in 3D), what to check, and the analyst verdict.
 * Presentational: the container posts verdicts and renders the evidence chart (children).
 */
export interface FindingCardProps {
  finding: BehaviourFinding;
  /** Current analyst verdict (from the finding's behaviour alert episode), if any. */
  verdict?: Verdict | null;
  verdictBy?: string | null;
  /** When the verdict was recorded (AlertEpisode.verdict_at). */
  verdictAt?: string | null;
  /** Why no verdict can be recorded (hides the buttons and shows this text instead). */
  verdictUnavailable?: string | null;
  /** Shown next to the verdict buttons, e.g. when the verdict target is shared. */
  verdictWarning?: string | null;
  /** Called with the chosen verdict; buttons are hidden when undefined. */
  onVerdict?: (v: Verdict) => void;
  verdictPending?: boolean;
  verdictError?: string | null;
  onSelectSensor?: (code: string) => void;
  selectedSensor?: string | null;
  /** "Show evidence" toggle; the evidence itself is passed as children. */
  onToggleEvidence?: () => void;
  evidenceOpen?: boolean;
  children?: ReactNode;
}

const CONF_LABEL: Record<BehaviourFinding['confidence'], string> = {
  high: 'High confidence',
  medium: 'Medium confidence',
  low: 'Low confidence',
};

/**
 * z bar scale: the analysis clips z at +-25; a square-root scale keeps 3 sigma visible
 * (~17 % of a half bar) while 25 sigma fills it.
 */
const Z_MAX = 25;

export function ChangeRow({
  change,
  onSelectSensor,
}: {
  change: FeatureChange;
  onSelectSensor?: (code: string) => void;
}) {
  const z = change.z;
  const pct = Math.sqrt(Math.min(1, Math.abs(z) / Z_MAX)) * 50;
  const clipped = Math.abs(z) >= Z_MAX;
  const unit = change.unit ? ` ${change.unit}` : '';
  return (
    <tr className="fc-row">
      <th scope="row">
        {onSelectSensor ? (
          <button
            type="button"
            className="chip-btn mono"
            onClick={() => onSelectSensor(change.sensor_code)}
          >
            {change.sensor_code}
          </button>
        ) : (
          <span className="mono">{change.sensor_code}</span>
        )}
      </th>
      <td className="fc-label">{change.label}</td>
      <td className="fc-values mono">
        {fmt(change.before)} <span aria-label="to">→</span> <b>{fmt(change.after)}</b>
        {unit}
      </td>
      <td className="fc-z">
        <span
          className="fc-zbar"
          role="meter"
          aria-valuemin={-Z_MAX}
          aria-valuemax={Z_MAX}
          aria-valuenow={Math.max(-Z_MAX, Math.min(Z_MAX, z))}
          aria-label={`${change.label}: change of ${fmt(z, 1)} standard deviations`}
        >
          <span className="fc-zbar-mid" />
          <span
            className={`fc-zbar-fill${Math.abs(z) >= 3 ? ' is-strong' : ''}`}
            style={z >= 0 ? { left: '50%', width: `${pct}%` } : { right: '50%', width: `${pct}%` }}
          />
        </span>
        <span
          className="mono small"
          title={clipped ? `Capped at ${Z_MAX} σ by the analysis` : undefined}
        >
          {clipped ? (z >= 0 ? '≥ +' : '≤ ') : z >= 0 ? '+' : ''}
          {fmt(z, 1)} σ
        </span>
      </td>
    </tr>
  );
}

export function FindingCard({
  finding: f,
  verdict,
  verdictBy,
  verdictAt,
  verdictUnavailable,
  verdictWarning,
  onVerdict,
  verdictPending,
  verdictError,
  onSelectSensor,
  selectedSensor,
  onToggleEvidence,
  evidenceOpen,
  children,
}: FindingCardProps) {
  const headId = useId();
  const evidenceId = useId();
  const linked = (f.related_alert_ids ?? []).length > 0;
  const canVerdict = Boolean(onVerdict) && linked && !verdictUnavailable;
  return (
    <article className={`finding is-${f.level}`} aria-labelledby={headId}>
      <header className="finding-head">
        <span className={`pill pill-${f.level}`}>
          <span aria-hidden="true">{f.level === 'ALERT' ? '●' : '▲'}</span>{' '}
          {f.level === 'ALERT' ? 'Alert' : 'Watch'}
        </span>
        <span className="finding-zone">{f.zone}</span>
        <span className="muted small">since {longDate(f.started)}</span>
        <span
          className={`viz-chip viz-chip-${f.confidence}`}
          title={f.confidence_reasons.join('\n')}
        >
          {CONF_LABEL[f.confidence]}
        </span>
        {verdict && (
          <span className="finding-verdict small" role="status">
            <span aria-hidden="true">✓ </span>
            {verdictText(verdict, verdictBy, verdictAt)}
          </span>
        )}
      </header>
      <h4 className="finding-title" id={headId}>
        {f.headline}
      </h4>

      {f.confidence_reasons.length > 0 && (
        <ul className="finding-reasons small" aria-label="Why this confidence">
          {f.confidence_reasons.map((r) => (
            <li key={r}>{r}</li>
          ))}
        </ul>
      )}

      {f.changes.length > 0 && (
        <table className="fc-table" aria-label="What changed (reference period → recent window)">
          <thead className="visually-hidden">
            <tr>
              <th scope="col">Sensor</th>
              <th scope="col">Feature</th>
              <th scope="col">Before → after</th>
              <th scope="col">Size of change</th>
            </tr>
          </thead>
          <tbody>
            {f.changes.map((c, i) => (
              <ChangeRow
                key={`${c.sensor_code}-${c.feature}-${c.driver ?? ''}-${i}`}
                change={c}
                onSelectSensor={onSelectSensor}
              />
            ))}
          </tbody>
        </table>
      )}

      <div className="finding-sensors" role="group" aria-label="Instruments involved">
        {f.sensors.map((s) => (
          <button
            key={s}
            type="button"
            className="chip-btn mono"
            aria-current={selectedSensor === s ? 'true' : undefined}
            title={`Select ${s} and fly to it in 3D`}
            onClick={() => onSelectSensor?.(s)}
          >
            {s}
          </button>
        ))}
      </div>

      {(f.suggested_checks ?? []).length > 0 && (
        <div className="finding-checks">
          <span className="small strong">Suggested checks</span>
          <ul className="small">
            {(f.suggested_checks ?? []).map((c) => (
              <li key={c}>{c}</li>
            ))}
          </ul>
        </div>
      )}

      <footer className="finding-actions">
        {onToggleEvidence && (
          <button
            type="button"
            className="btn btn-ghost"
            aria-expanded={Boolean(evidenceOpen)}
            aria-controls={evidenceId}
            onClick={onToggleEvidence}
          >
            {evidenceOpen ? 'Hide evidence' : 'Show evidence'}
          </button>
        )}
        <span style={{ flex: 1 }} />
        {canVerdict ? (
          <span className="seg" role="group" aria-label="Your verdict on this finding">
            {(Object.keys(VERDICT_LABEL) as Verdict[]).map((v) => (
              <button
                key={v}
                type="button"
                className="btn"
                aria-pressed={verdict === v}
                disabled={verdictPending}
                onClick={() => onVerdict?.(v)}
              >
                {VERDICT_LABEL[v]}
              </button>
            ))}
          </span>
        ) : (
          onVerdict && (
            <span className="muted small finding-noverdict">
              {verdictUnavailable ?? 'No alert episode linked yet: verdicts unavailable.'}
            </span>
          )
        )}
      </footer>
      {canVerdict && verdictWarning && (
        <p className="finding-shared small" role="note">
          <span aria-hidden="true">▲</span> {verdictWarning}
        </p>
      )}
      {verdictError && (
        <p className="field-error small" role="alert">
          {verdictError}
        </p>
      )}
      {evidenceOpen && (
        <div id={evidenceId} className="finding-evidence">
          {children}
        </div>
      )}
    </article>
  );
}
