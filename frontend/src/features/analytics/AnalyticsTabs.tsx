import { useMemo, useState } from 'react';
import {
  useAlerts,
  useChangepoints,
  useHealth,
  useQuality,
  useRootCause,
} from '../../api/hooks/analytics';
import { useCalibrations, useManualReadings } from '../../api/hooks/reduction';
import { useReadings } from '../../api/hooks/sensors';
import type { ReadingLayer, Sensor } from '../../api/types';
import { ErrorBox, Pending } from '../../components/Feedback';
import { StatusPill } from '../../components/StatusPill';
import { TimeSeriesChart } from '../../components/viz';
import { shortDate, useReadingChart } from './charts';
import { knownChanges, manualMarkers } from '../reduction/knownChanges';
import { ProvenanceDisclosure } from '../reduction/ProvenanceDisclosure';
import '../reduction/reduction.css';
import './analytics.css';

interface TabProps {
  assetId: string;
  sensor: Sensor;
}

function num(v: number | null | undefined, digits = 2) {
  return v === null || v === undefined || !Number.isFinite(v) ? '—' : v.toFixed(digits);
}

// ------------------------------------------------------------------ Reading chart
const LAYER_LABEL: Record<ReadingLayer, string> = { reduced: 'Reduced', raw: 'Raw' };

/**
 * Zoomable reading vs expected chart of one sensor (alerts shaded, changepoints marked).
 * v0.6: a raw / reduced toggle (reduced by default; raw = stored units, e.g. digits for a
 * vibrating-wire gauge), gaps from `gap_mask` drawn as breaks, manual readings as markers,
 * known instrument changes (certificate / probe changes) as labelled lines, and the
 * provenance of the shown series on demand.
 */
export function ReadingChart({
  assetId,
  sensor,
  height = 220,
  compact = false,
  title = 'Reading vs expected',
}: TabProps & { height?: number; compact?: boolean; title?: string }) {
  const [layer, setLayer] = useState<ReadingLayer>('reduced');
  const readings = useReadings(assetId, sensor.code, 'D', layer);
  const reduced = useReadings(assetId, sensor.code, 'D');
  const cps = useChangepoints(assetId, sensor.code);
  const alerts = useAlerts(assetId);
  const cals = useCalibrations(assetId, sensor.code);
  const manual = useManualReadings(assetId, sensor.code);
  const chart = useReadingChart(readings.data, alerts.data, sensor.code, cps.data?.changepoints);
  const changes = useMemo(() => knownChanges(cals.data, manual.data), [cals.data, manual.data]);
  // Manual readings are in engineering units: only meaningful on the reduced layer.
  const markers = useMemo(
    () => (layer === 'reduced' ? manualMarkers(manual.data) : []),
    [layer, manual.data],
  );
  const dataType = sensor.data_type ?? 'scalar';
  const method = reduced.data?.provenance?.method;
  // Profile raw data are the surveys (see the profile plot); scalar raw == reduced unless a
  // calibration applies.
  const canRaw =
    dataType === 'vibrating_wire' ||
    (dataType === 'scalar' && method !== undefined && method !== 'identity');
  const data = readings.data;
  const gapCount = data?.gap_mask?.filter(Boolean).length ?? 0;
  const caption =
    layer === 'raw'
      ? `Raw stored values in ${data?.unit ?? 'instrument units'}, never modified. Steps at a known instrument change come from the new probe or certificate, not from the structure. Switch to Reduced for engineering values.`
      : (chart?.band
          ? 'Blue = measured, dashed grey = what the loads (drivers) explain; the grey band is the typical scatter (±2σ of past residuals). Amber columns = days outside it.'
          : 'Blue = measured.') +
        (gapCount ? ' Shaded grey columns are gaps: no readings, never interpolated.' : '') +
        (markers.length ? ' Hollow dots are hand-taken readings.' : '') +
        ' Drag to zoom, double-click to reset.';
  return (
    <div className="reading-block">
      {canRaw && (
        <div className="reading-toolbar">
          <span className="seg" role="group" aria-label="Reading layer">
            {(['reduced', 'raw'] as const).map((l) => (
              <button
                key={l}
                type="button"
                className="btn btn-sm"
                aria-pressed={layer === l}
                onClick={() => setLayer(l)}
              >
                {LAYER_LABEL[l]}
              </button>
            ))}
          </span>
          <span className="muted small">
            {layer === 'raw'
              ? `as stored (${data?.unit ?? '…'})`
              : 'engineering values with calibration applied'}
          </span>
        </div>
      )}
      {readings.isPending ? (
        <Pending>Loading readings…</Pending>
      ) : readings.isError ? (
        <ErrorBox error={readings.error} onRetry={() => void readings.refetch()} />
      ) : chart ? (
        <>
          <TimeSeriesChart
            key={layer}
            title={layer === 'raw' ? `Raw readings (${data?.unit ?? ''})` : title}
            ariaLabel={
              layer === 'raw'
                ? `Raw daily readings of ${sensor.code} in ${data?.unit ?? 'instrument units'}`
                : `Daily readings of ${sensor.code} with the load-based expectation`
            }
            caption={caption}
            height={height}
            compact={compact}
            linkZoom
            {...chart}
            gapMask={data?.gap_mask ?? null}
            markers={markers}
            changes={changes}
          />
          <ProvenanceDisclosure provenance={data?.provenance} />
        </>
      ) : (
        <p className="muted">No readings yet.</p>
      )}
    </div>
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
