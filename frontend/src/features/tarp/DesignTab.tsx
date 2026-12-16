import { useMemo, useState } from 'react';
import { useAsset } from '../../api/hooks/assets';
import { useReadings } from '../../api/hooks/sensors';
import { useEnvelope, useEscalations, useTarpPlan, useTarpStatus } from '../../api/hooks/tarp';
import type { DesignEnvelope, Sensor, TarpPlan } from '../../api/types';
import { ErrorBox, Pending } from '../../components/Feedback';
import { DesignBadge } from '../../components/SignalBadges';
import {
  fmt,
  fmtDate,
  fmtDateTime,
  interpolateEnvelope,
  TarpTimeline,
  useTimeDomain,
  type EnvelopeBand,
} from '../../components/viz';
import { EscalationPanel } from './EscalationPanel';
import { TimeOfFailureSection } from './TimeOfFailureSection';
import { triggerText } from './escalationText';
import './tarp.css';

const ENVELOPE_LABEL = {
  inside: 'inside the design envelope',
  above: 'above the design envelope',
  below: 'below the design envelope',
  not_covered: 'not covered by the envelope (outside its range)',
  none: 'no design envelope',
} as const;

/** Read-only TARP plan: one row per level with triggers, actions, role and response time. */
export function TarpPlanTable({ plan, unit }: { plan: TarpPlan; unit: string }) {
  const levels = [...plan.levels].sort((a, b) => a.rank - b.rank);
  return (
    <section aria-labelledby="tarp-plan-h" className="design-section">
      <h3 id="tarp-plan-h" className="focus-h">
        TARP plan (version {plan.version})
      </h3>
      <p className="design-source">
        Source: {plan.source || 'not recorded'} · updated {fmtDateTime(plan.updated_at)} by{' '}
        {plan.updated_by}
      </p>
      <div className="design-table-wrap">
        <table className="table design-table" aria-label="TARP levels">
          <thead>
            <tr>
              <th scope="col">Level</th>
              <th scope="col">Triggers (any)</th>
              <th scope="col">Required actions</th>
              <th scope="col">Responsible</th>
              <th scope="col">Response</th>
              <th scope="col">Escalates to</th>
            </tr>
          </thead>
          <tbody>
            {levels.map((l) => (
              <tr key={l.name}>
                <th scope="row">
                  <DesignBadge
                    design={{
                      sensor_code: plan.sensor_code,
                      level: l.name,
                      rank: l.rank,
                      levels: levels.map((x) => x.name),
                      envelope: 'none',
                      crossings: [],
                    }}
                  />
                </th>
                <td>
                  {(l.triggers ?? []).length ? (
                    <ul>
                      {(l.triggers ?? []).map((t, i) => (
                        <li key={i}>{triggerText(t, unit)}</li>
                      ))}
                    </ul>
                  ) : (
                    <span className="muted">normal</span>
                  )}
                </td>
                <td>
                  {(l.required_actions ?? []).length ? (
                    <ul>
                      {(l.required_actions ?? []).map((a) => (
                        <li key={a}>{a}</li>
                      ))}
                    </ul>
                  ) : (
                    '—'
                  )}
                </td>
                <td>{l.responsible_role || '—'}</td>
                <td className="mono">{l.response_time_h ? `${fmt(l.response_time_h)} h` : '—'}</td>
                <td>{(l.escalation_chain ?? []).join(' → ') || '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

const ENVELOPE_ROWS = 25;

/** Read-only design envelope: basis, source note and the imported points. */
export function EnvelopeTable({ envelope, unit }: { envelope: DesignEnvelope; unit: string }) {
  const [all, setAll] = useState(false);
  const rows = all ? envelope.points : envelope.points.slice(0, ENVELOPE_ROWS);
  const xLabel =
    envelope.basis === 'time' ? 'Date' : `${(envelope.load_driver ?? 'load').replace(/_/g, ' ')}`;
  return (
    <section aria-labelledby="env-h" className="design-section">
      <h3 id="env-h" className="focus-h">
        Design envelope ({envelope.basis === 'time' ? 'over time' : `vs ${xLabel}`})
      </h3>
      <p className="design-source">
        Source: {envelope.source} · imported {fmtDateTime(envelope.imported_at)} by{' '}
        {envelope.imported_by} · {envelope.points.length} points, linear interpolation, no
        extrapolation
      </p>
      <div className="design-table-wrap">
        <table className="table design-table" aria-label="Design envelope points">
          <thead>
            <tr>
              <th scope="col">{xLabel}</th>
              <th scope="col">Lower ({unit})</th>
              <th scope="col">Expected ({unit})</th>
              <th scope="col">Upper ({unit})</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((p, i) => (
              <tr key={i}>
                <td className="mono">
                  {envelope.basis === 'time' ? fmtDate(p.x) : fmt(Number(p.x))}
                </td>
                <td className="mono">{fmt(p.lower)}</td>
                <td className="mono">{fmt(p.expected)}</td>
                <td className="mono">{fmt(p.upper)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {envelope.points.length > ENVELOPE_ROWS && (
        <button type="button" className="btn btn-ghost btn-sm" onClick={() => setAll(!all)}>
          {all ? 'Show fewer' : `Show all ${envelope.points.length} points`}
        </button>
      )}
    </section>
  );
}

/** Envelope resolved at the reading timestamps (time basis directly, load via the driver). */
function useEnvelopeBand(
  assetId: string,
  envelope: DesignEnvelope | null | undefined,
  timestamps: string[],
): EnvelopeBand | null {
  const asset = useAsset(assetId);
  const driverCode =
    envelope?.basis === 'load' && envelope.load_driver
      ? (asset.data?.drivers?.[envelope.load_driver] ?? undefined)
      : undefined;
  const driver = useReadings(assetId, driverCode);
  return useMemo(() => {
    if (!envelope) return null;
    if (envelope.basis === 'time')
      return interpolateEnvelope(
        envelope.points,
        timestamps.map((s) => Date.parse(s)),
        'time',
      );
    if (!driver.data) return null;
    const byTime = new Map(
      driver.data.timestamps.map((s, i) => [s, driver.data.values[i] ?? null]),
    );
    return interpolateEnvelope(
      envelope.points,
      timestamps.map((s) => byTime.get(s) ?? null),
      'load',
    );
  }, [envelope, timestamps, driver.data]);
}

/**
 * "Design / TARP" under More analysis: the design signal of one instrument. Read-only plan
 * and envelope viewers, the TARP timeline and this instrument's escalations.
 */
export function DesignTab({ assetId, sensor }: { assetId: string; sensor: Sensor }) {
  const status = useTarpStatus(assetId, sensor.code);
  const plan = useTarpPlan(assetId, sensor.code);
  const envelope = useEnvelope(assetId, sensor.code);
  const readings = useReadings(assetId, sensor.code);
  const escalations = useEscalations(assetId);
  const ctx = useTimeDomain();
  const timestamps = useMemo(() => readings.data?.timestamps ?? [], [readings.data]);
  const band = useEnvelopeBand(assetId, envelope.data, timestamps);
  const escMarks = useMemo(
    () =>
      (escalations.data ?? [])
        .filter((e) => e.sensor_code === sensor.code)
        .map((e) => ({
          id: e.id,
          at: e.triggered_at,
          level: e.level,
          status: e.status,
          assignee_role: e.assignee_role,
          historical: e.historical,
        })),
    [escalations.data, sensor.code],
  );

  if (status.isPending || plan.isPending || envelope.isPending)
    return <Pending>Loading the design signal…</Pending>;
  if (status.isError)
    return <ErrorBox error={status.error} onRetry={() => void status.refetch()} />;
  const s = status.data;
  const levels = s.levels?.length
    ? s.levels
    : [...(plan.data?.levels ?? [])].sort((a, b) => a.rank - b.rank).map((l) => l.name);
  const unit = sensor.unit;

  return (
    <div className="design-tab">
      <p className="small">
        <DesignBadge design={s} />{' '}
        {s.level ? (
          <>
            since {s.since ? fmtDate(s.since) : '—'} · reading{' '}
            {ENVELOPE_LABEL[s.envelope ?? 'none']}
            {s.envelope_margin !== null && s.envelope_margin !== undefined && (
              <>
                {' '}
                (margin {fmt(s.envelope_margin)} {unit})
              </>
            )}
          </>
        ) : (
          'No TARP plan is defined for this instrument.'
        )}
      </p>
      <p className="muted small">
        The design signal compares the reading with the design predictions and the response plan. It
        is independent of the statistical signal (residual health) and never merged with it.
      </p>

      {(s.level || envelope.data) && (
        <TarpTimeline
          title="TARP timeline"
          ariaLabel={`TARP levels, crossings and design envelope of ${sensor.code}`}
          compact
          height={170}
          timestamps={timestamps}
          values={readings.data?.values ?? []}
          unit={unit}
          envelope={band}
          levels={levels}
          crossings={s.crossings ?? []}
          currentLevel={s.level}
          escalations={escMarks}
          loading={readings.isPending}
          onSelectTime={ctx ? (iso) => ctx.selectDate?.(Date.parse(iso)) : undefined}
        />
      )}

      <EscalationPanel assetId={assetId} sensorCode={sensor.code} />

      {plan.isError ? (
        <ErrorBox error={plan.error} onRetry={() => void plan.refetch()} />
      ) : plan.data ? (
        <TarpPlanTable plan={plan.data} unit={unit} />
      ) : (
        <p className="muted small">No TARP plan defined.</p>
      )}
      {envelope.isError ? (
        <ErrorBox error={envelope.error} onRetry={() => void envelope.refetch()} />
      ) : envelope.data ? (
        <EnvelopeTable envelope={envelope.data} unit={unit} />
      ) : (
        <p className="muted small">No design envelope imported.</p>
      )}
      {sensor.role !== 'driver' && <TimeOfFailureSection assetId={assetId} sensor={sensor} />}
    </div>
  );
}
