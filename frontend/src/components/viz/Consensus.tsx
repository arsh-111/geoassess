import type { ReactNode } from 'react';
import { fmt } from './utils';

export type Confidence = 'high' | 'medium' | 'low' | 'none';

const CONF_ICON: Record<Confidence, string> = { high: '●', medium: '◐', low: '○', none: '–' };
const CONF_TEXT: Record<Confidence, string> = {
  high: 'High confidence',
  medium: 'Medium confidence',
  low: 'Low confidence',
  none: 'No consensus',
};

/** Confidence / agreement chip: icon + text, never colour alone. */
export function ConsensusChip({
  confidence,
  label,
  detail,
}: {
  confidence: Confidence | null | undefined;
  /** Replaces the default text, e.g. "3/4 methods". */
  label?: ReactNode;
  detail?: string;
}) {
  const c: Confidence = confidence ?? 'none';
  return (
    <span className={`viz-chip viz-chip-${c}`} title={detail}>
      <span aria-hidden="true">{CONF_ICON[c]}</span> {label ?? CONF_TEXT[c]}
    </span>
  );
}

export interface IndexTableProps {
  title?: string;
  caption?: string;
  indices: Record<string, number | null | undefined>;
  descriptions?: Record<string, string>;
  /** Optional verdict row above the table. */
  consensus?: {
    verdict: string;
    agreement?: string;
    confidence?: Confidence | null;
  } | null;
  /** Map raw keys to readable labels. */
  labels?: Record<string, string>;
  digits?: number;
}

const DEFAULT_LABELS: Record<string, string> = {
  lloyd_hi: 'Lloyd hysteresis index',
  zuecco_ratio: 'Zuecco index',
  normalized_area: 'Normalised loop area',
  loop_area: 'Loop area',
  rising_slope: 'Rising-limb slope',
  falling_slope: 'Falling-limb slope',
  lag_days: 'Phase lag (days)',
};

/** Named indices with their values and an optional consensus verdict. */
export function IndexTable({
  title,
  caption = 'Several independent indices describe the same loop; when they agree on hysteresis and direction the result is robust.',
  indices,
  descriptions,
  consensus,
  labels = DEFAULT_LABELS,
  digits,
}: IndexTableProps) {
  const entries = Object.entries(indices);
  return (
    <figure className="viz viz-index">
      {title && (
        <div className="viz-head">
          <figcaption className="viz-title">{title}</figcaption>
        </div>
      )}
      {consensus && (
        <p className="viz-verdict">
          <ConsensusChip
            confidence={consensus.confidence ?? null}
            label={consensus.agreement ?? undefined}
          />{' '}
          {consensus.verdict}
        </p>
      )}
      {entries.length ? (
        <table className="table viz-table">
          <tbody>
            {entries.map(([k, v]) => (
              <tr key={k}>
                <th scope="row" title={descriptions?.[k]}>
                  {labels[k] ?? k.replace(/_/g, ' ')}
                </th>
                <td className="mono">{fmt(v ?? null, digits)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p className="muted">No indices available.</p>
      )}
      {caption && <p className="viz-caption">{caption}</p>}
    </figure>
  );
}

export interface CheckItem {
  check?: string;
  title: string;
  passed: boolean | null;
  detail: string;
}

/** Cross-feature consistency checks with a confidence verdict. */
export function ConsistencyPanel({
  title = 'Do the analyses agree?',
  checks,
  confidence,
  summary,
  caption = 'Each check compares two analyses of the same sensor. ✓ consistent, ✗ contradicts, – not applicable. Confidence drops when checks fail.',
  onSelectCheck,
}: {
  title?: string;
  checks: CheckItem[];
  confidence: Confidence | null | undefined;
  summary?: string;
  caption?: string;
  onSelectCheck?: (check: CheckItem) => void;
}) {
  const passed = checks.filter((c) => c.passed === true).length;
  const applicable = checks.filter((c) => c.passed !== null).length;
  return (
    <figure className="viz viz-consistency" aria-label={title}>
      <div className="viz-head">
        <figcaption className="viz-title">{title}</figcaption>
        <ConsensusChip confidence={confidence} />
      </div>
      {summary && <p className="viz-summary">{summary}</p>}
      <p className="muted viz-count">
        {passed} of {applicable} applicable checks consistent
      </p>
      <ul className="viz-checks">
        {checks.map((c) => {
          const state = c.passed === true ? 'pass' : c.passed === false ? 'fail' : 'na';
          const icon = state === 'pass' ? '✓' : state === 'fail' ? '✗' : '–';
          const text = state === 'pass' ? 'consistent' : state === 'fail' ? 'contradicts' : 'n/a';
          const inner = (
            <>
              <span className={`viz-check-icon is-${state}`} aria-hidden="true">
                {icon}
              </span>
              <span className="viz-check-body">
                <strong>{c.title}</strong> <span className="visually-hidden">({text})</span>
                <span className="viz-check-detail">{c.detail}</span>
              </span>
            </>
          );
          return (
            <li key={c.check ?? c.title} className={`viz-check is-${state}`}>
              {onSelectCheck ? (
                <button type="button" className="viz-check-btn" onClick={() => onSelectCheck(c)}>
                  {inner}
                </button>
              ) : (
                inner
              )}
            </li>
          );
        })}
      </ul>
      {caption && <p className="viz-caption">{caption}</p>}
    </figure>
  );
}
