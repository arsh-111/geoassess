import { useMemo, useState } from 'react';
import { Line, Scatter } from 'react-chartjs-2';
import {
  useChangepoints,
  useForecast,
  useHealth,
  useHysteresis,
  useLag,
  useQuality,
  useRootCause,
} from '../../api/hooks/analytics';
import { useReadings } from '../../api/hooks/sensors';
import type { Driver, Sensor } from '../../api/types';
import { ErrorBox, Pending } from '../../components/Feedback';
import { StatusPill } from '../../components/StatusPill';
import { baseOptions, chartColors, shortDate } from './charts';
import './analytics.css';

interface TabProps {
  assetId: string;
  sensor: Sensor;
}

const DRIVER_LABEL: Record<Driver, string> = {
  rainfall: 'Rainfall',
  water_level: 'Water level',
  temperature: 'Temperature',
  excavation: 'Excavation',
  traffic: 'Traffic',
};

function num(v: number | null | undefined, digits = 2) {
  return v === null || v === undefined || !Number.isFinite(v) ? '—' : v.toFixed(digits);
}

// ------------------------------------------------------------------ Overview
export function OverviewTab({ assetId, sensor }: TabProps) {
  const health = useHealth(assetId, sensor.code);
  const readings = useReadings(assetId, sensor.code, 'D');
  const cps = useChangepoints(assetId, sensor.code);

  const data = useMemo(() => {
    const r = readings.data;
    if (!r) return null;
    const c = chartColors();
    const labels = r.timestamps.map(shortDate);
    const cpSet = new Set((cps.data?.changepoints ?? []).map(shortDate));
    const datasets = [
      {
        label: 'Observed',
        data: r.values,
        borderColor: c.observed,
        backgroundColor: c.observed,
        spanGaps: false,
      },
      ...(r.expected
        ? [
            {
              label: 'Expected',
              data: r.expected,
              borderColor: c.expected,
              backgroundColor: c.expected,
              borderDash: [5, 4],
            },
          ]
        : []),
      ...(cpSet.size
        ? [
            {
              label: 'Changepoint',
              data: labels.map((l, i) => (cpSet.has(l) ? (r.values[i] ?? null) : null)),
              borderColor: c.critical,
              backgroundColor: c.critical,
              showLine: false,
              pointRadius: 6,
              pointStyle: 'triangle' as const,
            },
          ]
        : []),
    ];
    return { labels, datasets };
  }, [readings.data, cps.data]);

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
            <dt>Alert level</dt>
            <dd className="mono">{num(health.data.alert_level)}</dd>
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
      <h3>Reading vs expected</h3>
      {readings.isPending ? (
        <Pending>Loading readings…</Pending>
      ) : readings.isError ? (
        <ErrorBox error={readings.error} onRetry={() => void readings.refetch()} />
      ) : data && readings.data.timestamps.length ? (
        <div
          className="chart-box"
          role="img"
          aria-label={`Daily readings of ${sensor.code} with expected response`}
        >
          <Line data={data} options={baseOptions(readings.data.unit, data.datasets.length >= 2)} />
        </div>
      ) : (
        <p className="muted">No readings yet.</p>
      )}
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

function DriverSelect({
  drivers,
  value,
  onChange,
  label,
}: {
  drivers: Driver[];
  value: Driver | undefined;
  onChange: (d: Driver) => void;
  label: string;
}) {
  return (
    <label className="inline-field">
      {label}{' '}
      <select
        className="input"
        value={value ?? ''}
        onChange={(e) => onChange(e.target.value as Driver)}
      >
        {drivers.map((d) => (
          <option key={d} value={d}>
            {DRIVER_LABEL[d]}
          </option>
        ))}
      </select>
    </label>
  );
}

// ------------------------------------------------------------------ Lag
export function LagTab({ assetId, sensor }: TabProps) {
  const [driver, setDriver] = useState<Driver | undefined>(sensor.drivers[0]);
  const lag = useLag(assetId, sensor.code, driver);
  if (!sensor.drivers.length)
    return <p className="muted">This instrument has no drivers configured (see Settings).</p>;
  return (
    <div className="tab-stack">
      <DriverSelect drivers={sensor.drivers} value={driver} onChange={setDriver} label="Driver" />
      {lag.isPending ? (
        <Pending>Estimating lag…</Pending>
      ) : lag.isError ? (
        <ErrorBox error={lag.error} onRetry={() => void lag.refetch()} />
      ) : (
        <>
          <p className="big-number">
            {lag.data.lag_hours === null ? 'No reliable lag' : `${num(lag.data.lag_hours, 0)} h`}{' '}
            <span className={`pill pill-${lag.data.accepted ? 'OK' : 'UNKNOWN'}`}>
              {lag.data.accepted ? 'accepted' : 'not accepted'}
            </span>
          </p>
          <p className="muted">
            Agreement: {lag.data.agreement} ({lag.data.agreeing_methods.join(', ') || 'none'}) ·
            resolution {lag.data.resolution}
          </p>
          <table className="table">
            <thead>
              <tr>
                <th scope="col">Method</th>
                <th scope="col">Lag (h)</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(lag.data.methods).map(([m, v]) => (
                <tr key={m}>
                  <td>{m}</td>
                  <td className="mono">{num(v.lag_hours, 1)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ Hysteresis
export function HysteresisTab({ assetId, sensor }: TabProps) {
  const loads = sensor.drivers.filter((d) => d === 'water_level' || d === 'temperature');
  const options = loads.length ? loads : sensor.drivers;
  const [load, setLoad] = useState<Driver | undefined>(options[0]);
  const hyst = useHysteresis(assetId, sensor.code, load);
  const chart = useMemo(() => {
    const loop = hyst.data?.loop;
    if (!loop) return null;
    const c = chartColors();
    return {
      datasets: [
        {
          label: 'Load vs response',
          data: loop.load.map((x, i) => ({ x, y: loop.response[i] ?? null })),
          borderColor: c.observed,
          backgroundColor: c.observed,
          showLine: true,
          pointRadius: 0,
          borderWidth: 2,
        },
      ],
    };
  }, [hyst.data]);
  if (!options.length)
    return <p className="muted">No load driver configured for this instrument.</p>;
  return (
    <div className="tab-stack">
      <DriverSelect drivers={options} value={load} onChange={setLoad} label="Load" />
      {hyst.isPending ? (
        <Pending>Computing hysteresis loop…</Pending>
      ) : hyst.isError ? (
        <ErrorBox error={hyst.error} onRetry={() => void hyst.refetch()} />
      ) : (
        <>
          {hyst.data.note && <p className="muted">{hyst.data.note}</p>}
          <table className="table">
            <tbody>
              {Object.entries(hyst.data.metrics).map(([k, v]) => (
                <tr key={k}>
                  <th scope="row" title={hyst.data.descriptions?.[k]}>
                    {k.replace(/_/g, ' ')}
                  </th>
                  <td className="mono">{num(v)}</td>
                </tr>
              ))}
              <tr>
                <th scope="row">cycles</th>
                <td className="mono">{hyst.data.n_cycles}</td>
              </tr>
            </tbody>
          </table>
          {chart && (
            <div className="chart-box" role="img" aria-label="Hysteresis loop">
              <Scatter
                data={chart}
                options={{
                  ...(baseOptions(sensor.unit, false) as object),
                  interaction: { mode: 'nearest', intersect: false },
                  scales: {
                    x: {
                      type: 'linear',
                      title: { display: true, text: DRIVER_LABEL[hyst.data.load] },
                    },
                    y: { title: { display: true, text: sensor.unit } },
                  },
                }}
              />
            </div>
          )}
        </>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ Forecast
export function ForecastTab({ assetId, sensor }: TabProps) {
  const fc = useForecast(assetId, sensor.code, 72);
  const data = useMemo(() => {
    const f = fc.data;
    if (!f) return null;
    const c = chartColors();
    return {
      labels: f.points.map((p) => `+${p.horizon_hours} h`),
      datasets: [
        {
          label: 'Lower',
          data: f.points.map((p) => p.lower),
          borderColor: 'transparent',
          pointRadius: 0,
          fill: false,
        },
        {
          label: `${Math.round(f.coverage_target * 100)}% interval`,
          data: f.points.map((p) => p.upper),
          borderColor: 'transparent',
          backgroundColor: c.observedSoft,
          pointRadius: 0,
          fill: '-1',
        },
        {
          label: 'Forecast',
          data: f.points.map((p) => p.yhat),
          borderColor: c.observed,
          backgroundColor: c.observed,
        },
      ],
    };
  }, [fc.data]);
  if (fc.isPending) return <Pending>Computing forecast…</Pending>;
  if (fc.isError) return <ErrorBox error={fc.error} onRetry={() => void fc.refetch()} />;
  return (
    <div className="tab-stack">
      <p className="muted">
        {fc.data.method} · from {shortDate(fc.data.origin)} · latest {num(fc.data.latest)}{' '}
        {sensor.unit}
      </p>
      {data && (
        <div className="chart-box" role="img" aria-label="72 hour forecast with interval">
          <Line
            data={data}
            options={{
              ...baseOptions(sensor.unit, true),
              plugins: {
                legend: { display: true, labels: { filter: (item) => item.text !== 'Lower' } },
                tooltip: { mode: 'index', intersect: false },
              },
            }}
          />
        </div>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ Data quality
export function QualityTab({ assetId, sensor }: TabProps) {
  const [days, setDays] = useState(60);
  const q = useQuality(assetId, sensor.code, days);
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
    </div>
  );
}
