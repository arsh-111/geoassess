import type { TrackRecord } from '../../api/types';
import { BASIS_LABEL } from './findingText';
import { fmt, fmtDate } from './utils';

const BASIS_HINT: Record<TrackRecord['basis'], string> = {
  ground_truth:
    'This demo asset has known, simulated incidents; every warning was checked against them.',
  analyst_verdicts:
    'Counts come from the verdicts recorded on findings (confirmed / false alarm / known cause).',
  none: 'Mark findings as confirmed, false alarm or known cause to build a track record for this asset.',
};

function lead(days: number | null | undefined, what: string) {
  if (days === null || days === undefined || !Number.isFinite(days)) return null;
  const d = Math.abs(days);
  const n = `${fmt(d, d < 10 ? 1 : 0)} d`;
  if (days > 0) return `${n} before ${what}`;
  if (days < 0) return `${n} after ${what}`;
  return `same day as ${what}`;
}

/**
 * How well the early-warning model has done on this asset's own history, with an honest
 * statement of what the numbers are based on.
 */
export function TrackRecordCard({
  record,
  title = 'Track record',
}: {
  record: TrackRecord;
  title?: string;
}) {
  const basis = record.basis;
  const stats: { label: string; value: number; tone?: string }[] = [
    { label: 'Warnings', value: record.warnings },
    { label: 'Confirmed', value: record.confirmed, tone: 'good' },
    { label: 'False alarms', value: record.false_alarms, tone: 'warn' },
    { label: 'Missed', value: record.missed, tone: 'bad' },
  ];
  const leadHealth = lead(record.median_lead_days_vs_health_alert, 'the sensor-health alert');
  const leadOnset = lead(record.median_lead_days_vs_onset, 'the incident onset');
  return (
    <section className="track-card" aria-label={title}>
      <header className="track-head">
        <h4>{title}</h4>
        <span className={`track-basis is-${basis}`}>{BASIS_LABEL[basis]}</span>
      </header>
      {basis === 'none' ? (
        <p className="muted small">{BASIS_HINT.none}</p>
      ) : (
        <>
          <dl className="track-stats">
            {stats.map((s) => (
              <div key={s.label} className={s.tone ? `is-${s.tone}` : undefined}>
                <dt>{s.label}</dt>
                <dd className="mono">{s.value}</dd>
              </div>
            ))}
          </dl>
          {(leadHealth || leadOnset) && (
            <p className="small">
              Median warning time: {[leadHealth, leadOnset].filter(Boolean).join('; ')}.
            </p>
          )}
          <p className="muted small">
            {BASIS_HINT[basis]}
            {record.period_start && record.period_end
              ? ` Period ${fmtDate(record.period_start)} – ${fmtDate(record.period_end)}.`
              : ''}
          </p>
        </>
      )}
      {(record.notes ?? []).length > 0 && (
        <ul className="muted small track-notes">
          {(record.notes ?? []).map((n) => (
            <li key={n}>{n}</li>
          ))}
        </ul>
      )}
    </section>
  );
}
