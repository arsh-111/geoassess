import { useMemo, useState } from 'react';
import {
  useAlerts,
  useChangepoints,
  useHealth,
  useQuality,
  useRootCause,
} from '../../api/hooks/analytics';
import { useReadings } from '../../api/hooks/sensors';
import type { Sensor } from '../../api/types';
import { ErrorBox, Pending } from '../../components/Feedback';
import { StatusPill } from '../../components/StatusPill';
import { TimeSeriesChart } from '../../components/viz';
import { shortDate, useReadingChart } from './charts';
import './analytics.css';

interface TabProps {
  assetId: string;
  sensor: Sensor;
}

function num(v: number | null | undefined, digits = 2) {
  return v === null || v === undefined || !Number.isFinite(v) ? '—' : v.toFixed(digits);
}

// ------------------------------------------------------------------ Reading chart
/** Zoomable reading vs expected chart of one sensor (alerts shaded, changepoints marked). */
export function ReadingChart({
  assetId,
  sensor,
  height = 220,
  compact = false,
}: TabProps & { height?: number; compact?: boolean }) {
  const readings = useReadings(assetId, sensor.code, 'D');
  const cps = useChangepoints(assetId, sensor.code);
  const alerts = useAlerts(assetId);
  const chart = useReadingChart(readings.data, alerts.data, sensor.code, cps.data?.changepoints);
  return readings.isPending ? (
    <Pending>Loading readings…</Pending>
  ) : readings.isError ? (
    <ErrorBox error={readings.error} onRetry={() => void readings.refetch()} />
  ) : chart ? (
    <TimeSeriesChart
      title="Reading vs expected"
      ariaLabel={`Daily readings of ${sensor.code} with the load-based expectation`}
      caption={
        chart.band
          ? 'Blue = measured, dashed grey = what the loads (drivers) explain; the grey band is the typical scatter (±2σ of past residuals). Amber columns = days outside it. Drag to zoom, double-click to reset.'
          : 'Blue = measured. Drag to zoom, double-click to reset.'
      }
      height={height}
      compact={compact}
      linkZoom
      {...chart}
    />
  ) : (
    <p className="muted">No readings yet.</p>
  );
}

// ------------------------------------------------------------------ Overview
export function OverviewTab({ assetId, sensor }: TabProps) {
  const health = useHealth(assetId, sensor.code);

  return (
    <div className="tab-stack">
      {health.isPending ? (
        <Pending>Computing health…</Pending>
      ) : health.isError ? (
        <ErrorBox error={health.error} onRetry={() => void health.refetch()} />
      ) : (
        <dl className="kv">
          <div>
            <dt>Status</dt>
            <dd>
              <StatusPill status={health.data.status} />
            </dd>
          </div>
          <div>
            <dt>Latest</dt>
            <dd className="mono">
              {num(health.data.latest)} {health.data.unit}
            </dd>
          </div>
          <div>
            <dt>Alert threshold</dt>
            <dd className="mono">
              {health.data.alert_level === null || health.data.alert_level === undefined
                ? 'none set'
                : `${num(health.data.alert_level, 1)} ${health.data.unit}`}
            </dd>
          </div>
          <div>
            <dt>Residual z (30 d)</dt>
            <dd className="mono">{num(health.data.residual_z_30d)}</dd>
          </div>
          {health.data.reasons.length > 0 && (
            <div className="kv-wide">
              <dt>Reasons</dt>
              <dd>
                <ul>
                  {health.data.reasons.map((r) => (
                    <li key={r}>{r}</li>
                  ))}
                </ul>
              </dd>
            </div>
          )}
        </dl>
      )}
      <ReadingChart assetId={assetId} sensor={sensor} />
    </div>
  );
}

// ------------------------------------------------------------------ Root cause
export function RootCauseTab({ assetId, sensor }: TabProps) {
  const rca = useRootCause(assetId, sensor.code);
  if (rca.isPending) return <Pending>Ranking root-cause hypotheses…</Pending>;
  if (rca.isError) return <ErrorBox error={rca.error} onRetry={() => void rca.refetch()} />;
  const r = rca.data;
  return (
    <div className="tab-stack">
      <p>
        <StatusPill status={r.status} /> {r.summary}
      </p>
      {r.onset && <p className="muted">Onset: {shortDate(r.onset)}</p>}
      <ol className="hypotheses">
        {r.hypotheses.map((h) => (
          <li key={h.hypothesis} className={h.hypothesis === r.most_likely ? 'is-top' : ''}>
            <div className="hyp-head">
              <strong>{h.title}</strong>
              <span className="muted">{h.category}</span>
            </div>
            <div
              className="bar"
              role="meter"
              aria-valuemin={0}
              aria-valuemax={1}
              aria-valuenow={h.support}
              aria-label={`Support for ${h.title}`}
            >
              <span style={{ width: `${Math.round(h.support * 100)}%` }} />
              <em>{Math.round(h.support * 100)}%</em>
            </div>
            {h.evidence_for.length > 0 && (
              <p>
                <b>For:</b> {h.evidence_for.join('; ')}
              </p>
            )}
            {h.evidence_against.length > 0 && (
              <p>
                <b>Against:</b> {h.evidence_against.join('; ')}
              </p>
            )}
            {h.recommended_actions.length > 0 && (
              <p>
                <b>Actions:</b> {h.recommended_actions.join('; ')}
              </p>
            )}
          </li>
        ))}
      </ol>
      {(r.runbook_citations ?? []).length > 0 && (
        <details>
          <summary>Runbook citations</summary>
          <ul>
            {(r.runbook_citations ?? []).map((c, i) => (
              <li key={i}>
                <b>{c.heading}</b> <span className="muted">({c.source})</span>: {c.text}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ Data quality
export function QualityTab({ assetId, sensor }: TabProps) {
  const [days, setDays] = useState(60);
  const q = useQuality(assetId, sensor.code, days);
  const raw = useReadings(assetId, sensor.code, 'D');
  const rawSeries = useMemo(
    () =>
      raw.data
        ? [{ id: 'reading', label: 'Reading', values: raw.data.values, role: 'primary' as const }]
        : [],
    [raw.data],
  );
  const lastDays = useMemo<[number, number] | null>(() => {
    const ts = raw.data?.timestamps;
    if (!ts?.length) return null;
    const end = Date.parse(ts[ts.length - 1]!);
    return [end - days * 86_400_000, end];
  }, [raw.data, days]);
  return (
    <div className="tab-stack">
      <label className="inline-field">
        Window{' '}
        <select className="input" value={days} onChange={(e) => setDays(Number(e.target.value))}>
          {[30, 60, 180, 365].map((d) => (
            <option key={d} value={d}>
              {d} days
            </option>
          ))}
        </select>
      </label>
      {q.isPending ? (
        <Pending>Checking data quality…</Pending>
      ) : q.isError ? (
        <ErrorBox error={q.error} onRetry={() => void q.refetch()} />
      ) : q.data.issues.length === 0 ? (
        <p>
          <StatusPill status="OK" /> No data-quality issues in the last {q.data.window_days} days.
        </p>
      ) : (
        <ul>
          {q.data.issues.map((i) => (
            <li key={i}>{i}</li>
          ))}
        </ul>
      )}
      {raw.data && raw.data.timestamps.length > 0 && (
        <TimeSeriesChart
          key={days}
          title="Raw daily readings"
          caption="Gaps in the line are missing days; spikes and flat stretches are what the checks above look for. Opens on the checked window; drag to zoom, double-click for everything."
          timestamps={raw.data.timestamps}
          series={rawSeries}
          unit={raw.data.unit}
          initialRange={lastDays}
          height={170}
        />
      )}
    </div>
  );
}
