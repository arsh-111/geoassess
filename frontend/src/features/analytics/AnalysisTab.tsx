import { useEffect, useMemo, useRef, useState } from 'react';
import { useForecast, useHysteresis, useSynthesis } from '../../api/hooks/analytics';
import { useReadings } from '../../api/hooks/sensors';
import type { Driver, Forecast, HysteresisResult, LagResult, Sensor } from '../../api/types';
import { ErrorBox, Pending } from '../../components/Feedback';
import {
  ConsensusChip,
  ConsistencyPanel,
  Correlogram,
  FanChart,
  ForestPlot,
  HysteresisLoop,
  IndexTable,
  PitHistogram,
  ReliabilityDiagram,
  fmt,
  type CheckItem,
  type Confidence,
} from '../../components/viz';
import type { AnalysisSection } from '../sensors/detailTabs';
import { DRIVER_LABEL, DRIVER_UNIT, lagRows, methodLabel } from './synthesisView';
import './analytics.css';

interface Props {
  assetId: string;
  sensor: Sensor;
  /** Section to scroll to on open (from the URL / a consistency check). */
  section?: AnalysisSection | null;
  onSection?: (s: AnalysisSection) => void;
}

const SECTIONS: { id: AnalysisSection; label: string }[] = [
  { id: 'consensus', label: 'Consensus' },
  { id: 'lag', label: 'Lag' },
  { id: 'hysteresis', label: 'Hysteresis' },
  { id: 'forecast', label: 'Forecast' },
];

/** Which section a consistency check is about (drill-down from the consensus panel). */
function sectionOfCheck(c: CheckItem): AnalysisSection {
  const id = `${c.check ?? ''} ${c.title}`.toLowerCase();
  if (id.includes('forecast')) return 'forecast';
  if (id.includes('hysteresis') || id.includes('loop')) return 'hysteresis';
  return 'lag';
}

/**
 * One Analysis view built on GET /synthesis: the consensus of lag, hysteresis and forecast
 * on top, then the evidence for each with drill-down (driver, load, horizon).
 */
export function AnalysisTab({ assetId, sensor, section, onSection }: Props) {
  const syn = useSynthesis(assetId, sensor.code);
  const refs = useRef<Partial<Record<AnalysisSection, HTMLElement | null>>>({});

  const go = (s: AnalysisSection) => {
    refs.current[s]?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    onSection?.(s);
  };

  // Scroll to the requested section once the content exists.
  const ready = syn.isSuccess;
  useEffect(() => {
    if (ready && section && section !== 'consensus') {
      refs.current[section]?.scrollIntoView?.({ block: 'start' });
    }
  }, [ready, section]);

  if (syn.isPending)
    return <Pending>Computing the consensus of lag, hysteresis and forecast…</Pending>;
  if (syn.isError) return <ErrorBox error={syn.error} onRetry={() => void syn.refetch()} />;
  const s = syn.data;

  return (
    <div className="tab-stack analysis">
      <nav className="analysis-nav" aria-label="Analysis sections">
        {SECTIONS.map((x) => (
          <button
            key={x.id}
            type="button"
            className="chip-btn"
            aria-current={section === x.id ? 'true' : undefined}
            onClick={() => go(x.id)}
          >
            {x.label}
          </button>
        ))}
      </nav>

      <section ref={(el) => (refs.current.consensus = el)} aria-label="Consensus">
        <ConsistencyPanel
          checks={s.checks}
          confidence={s.confidence}
          summary={s.summary}
          onSelectCheck={(c) => go(sectionOfCheck(c))}
        />
      </section>

      <section
        ref={(el) => (refs.current.lag = el)}
        aria-labelledby="an-lag"
        className="analysis-section"
      >
        <h3 id="an-lag">Response lag</h3>
        <LagSection lag={s.lag} sensor={sensor} />
      </section>

      <section
        ref={(el) => (refs.current.hysteresis = el)}
        aria-labelledby="an-hyst"
        className="analysis-section"
      >
        <h3 id="an-hyst">Hysteresis</h3>
        <HysteresisSection assetId={assetId} sensor={sensor} base={s.hysteresis} />
      </section>

      <section
        ref={(el) => (refs.current.forecast = el)}
        aria-labelledby="an-fc"
        className="analysis-section"
      >
        <h3 id="an-fc">Forecast</h3>
        <ForecastSection assetId={assetId} sensor={sensor} base={s.forecast} />
      </section>
    </div>
  );
}

// ------------------------------------------------------------------ lag
function LagSection({ lag, sensor }: { lag: Record<string, LagResult>; sensor: Sensor }) {
  const drivers = Object.keys(lag) as Driver[];
  const [driver, setDriver] = useState<Driver | undefined>(
    drivers.includes('water_level') ? 'water_level' : drivers[0],
  );
  const r = driver ? lag[driver] : undefined;
  if (!drivers.length || !r)
    return <p className="muted">No drivers configured for {sensor.code} (see Settings).</p>;
  const ci = r.consensus_ci_hours;
  return (
    <div className="tab-stack">
      {drivers.length > 1 && (
        <div className="seg" role="group" aria-label="Driver">
          {drivers.map((d) => (
            <button
              key={d}
              type="button"
              className="btn"
              aria-pressed={d === driver}
              onClick={() => setDriver(d)}
            >
              {DRIVER_LABEL[d] ?? d}
            </button>
          ))}
        </div>
      )}
      <p className="analysis-headline">
        <span className="big-number">
          {r.lag_hours === null ? 'No reliable lag' : `${fmt(r.lag_hours, 0)} h`}
        </span>
        {ci && (
          <span className="muted">
            {' '}
            ({fmt(ci[0], 0)}–{fmt(ci[1], 0)} h)
          </span>
        )}{' '}
        <ConsensusChip
          confidence={
            (r.confidence as Confidence | null | undefined) ?? (r.accepted ? 'medium' : 'none')
          }
          label={r.agreement}
          detail={`Agreeing: ${r.agreeing_methods.map(methodLabel).join(', ') || 'none'}`}
        />
      </p>
      <p className="muted small">
        {sensor.code} responds to {(DRIVER_LABEL[r.driver] ?? r.driver).toLowerCase()} after{' '}
        {r.lag_hours === null ? 'an undetermined delay' : `about ${fmt(r.lag_hours, 0)} hours`}.
        Resolution {r.resolution === 'h' ? 'hourly' : r.resolution === 'D' ? 'daily' : r.resolution}
        ; {r.accepted ? 'accepted' : 'not accepted'}.
      </p>
      <ForestPlot
        title="Lag by method"
        rows={lagRows(r)}
        consensus={
          ci ? { estimate: r.lag_hours, low: ci[0], high: ci[1] } : { estimate: r.lag_hours }
        }
        unit="h"
      />
      {r.correlogram ? (
        <Correlogram
          title="Cross-correlation evidence"
          lags={r.correlogram.lags_hours}
          values={r.correlogram.values}
          significance={r.correlogram.significance}
          markLag={r.lag_hours}
        />
      ) : (
        <p className="muted small">No correlogram returned for this driver.</p>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ hysteresis
function HysteresisSection({
  assetId,
  sensor,
  base,
}: {
  assetId: string;
  sensor: Sensor;
  base: HysteresisResult | null;
}) {
  const loads = sensor.drivers.filter((d) => d === 'water_level' || d === 'temperature');
  const [load, setLoad] = useState<Driver | undefined>(base?.load ?? loads[0]);
  // Drill-down: another load than the one in the synthesis is fetched on demand.
  const other = useHysteresis(assetId, sensor.code, base && load !== base.load ? load : undefined);
  const h = base && load === base.load ? base : other.data;
  if (!base && !loads.length)
    return (
      <p className="muted">
        No load driver (water level / temperature): hysteresis not applicable.
      </p>
    );
  const c = h?.consensus;
  const verdict =
    !c || c.hysteretic === null
      ? 'Indices disagree or there are too few cycles to decide.'
      : c.hysteretic
        ? `Hysteretic, ${c.direction} loop${c.phase_lag_hours !== null && c.phase_lag_hours !== undefined ? ` (phase lag ≈ ${fmt(c.phase_lag_hours, 0)} h)` : ''}.`
        : 'No significant hysteresis: the response follows the load directly.';
  const conf: Confidence =
    !c || c.hysteretic === null ? 'none' : c.agreement.startsWith('3/3') ? 'high' : 'medium';
  return (
    <div className="tab-stack">
      {loads.length > 1 && (
        <div className="seg" role="group" aria-label="Load">
          {loads.map((d) => (
            <button
              key={d}
              type="button"
              className="btn"
              aria-pressed={d === load}
              onClick={() => setLoad(d)}
            >
              {DRIVER_LABEL[d]}
            </button>
          ))}
        </div>
      )}
      {!h ? (
        other.isError ? (
          <ErrorBox error={other.error} onRetry={() => void other.refetch()} />
        ) : (
          <Pending>Computing hysteresis loop…</Pending>
        )
      ) : (
        <>
          {h.note && <p className="muted small">{h.note}</p>}
          <IndexTable
            indices={{ ...(h.indices ?? {}), loop_area: h.metrics.loop_area ?? null }}
            descriptions={h.descriptions ?? undefined}
            consensus={{ verdict, agreement: c?.agreement, confidence: conf }}
          />
          {h.loop ? (
            <HysteresisLoop
              title={`${DRIVER_LABEL[h.load]} vs ${sensor.code}`}
              load={h.loop.load}
              response={h.loop.response}
              time={h.loop.timestamps}
              direction={c?.direction}
              loadLabel={DRIVER_LABEL[h.load]}
              loadUnit={DRIVER_UNIT[h.load] ?? ''}
              responseLabel={sensor.code}
              responseUnit={sensor.unit}
            />
          ) : (
            <p className="muted small">The loop series was not returned.</p>
          )}
          <p className="muted small">{h.n_cycles} load cycles analysed.</p>
        </>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ forecast
const HORIZONS = [24, 72, 168];

function ForecastSection({
  assetId,
  sensor,
  base,
}: {
  assetId: string;
  sensor: Sensor;
  base: Forecast | null;
}) {
  const baseH = base?.points[base.points.length - 1]?.horizon_hours ?? 72;
  const [horizon, setHorizon] = useState(baseH);
  // Use the synthesis forecast for its own horizon; fetch other horizons on demand.
  const useBase = Boolean(base) && horizon === baseH;
  const drill = useForecast(assetId, sensor.code, horizon, !useBase);
  const f = useBase ? base : drill.data;
  const readings = useReadings(assetId, sensor.code, 'D');
  const history = useMemo(() => {
    const r = readings.data;
    if (!r || !f) return null;
    const origin = Date.parse(f.origin);
    const idx = r.timestamps
      .map((t, i) => [Date.parse(t), i] as const)
      .filter(([t]) => t <= origin);
    const last = idx.slice(-14);
    return {
      timestamps: last.map(([, i]) => r.timestamps[i]!),
      values: last.map(([, i]) => r.values[i] ?? null),
    };
  }, [readings.data, f]);
  if (!base && !drill.data && drill.isPending) return <Pending>Computing forecast…</Pending>;
  const ev = f?.evaluation;
  return (
    <div className="tab-stack">
      <div className="seg" role="group" aria-label="Forecast horizon">
        {HORIZONS.map((h) => (
          <button
            key={h}
            type="button"
            className="btn"
            aria-pressed={h === horizon}
            onClick={() => setHorizon(h)}
          >
            {h < 48 ? `${h} h` : `${h / 24} d`}
          </button>
        ))}
      </div>
      {!f ? (
        drill.isError ? (
          <ErrorBox error={drill.error} onRetry={() => void drill.refetch()} />
        ) : (
          <Pending>Computing forecast…</Pending>
        )
      ) : (
        <>
          <p className="muted small">
            {f.method} · from {f.origin.slice(0, 16).replace('T', ' ')} · latest {fmt(f.latest)}{' '}
            {sensor.unit}
          </p>
          <FanChart
            title={`Next ${horizon} h`}
            points={f.points}
            history={history}
            unit={sensor.unit}
            coverage={f.coverage_target}
          />
          {ev ? (
            <>
              <dl className="kv">
                <div>
                  <dt>Coverage (target {fmt(f.coverage_target * 100, 0)} %)</dt>
                  <dd className="mono">
                    {fmt(ev.coverage * 100, 1)} %{' '}
                    <ConsensusChip
                      confidence={
                        Math.abs(ev.coverage - f.coverage_target) <= 0.03
                          ? 'high'
                          : Math.abs(ev.coverage - f.coverage_target) <= 0.08
                            ? 'medium'
                            : 'low'
                      }
                      label={
                        Math.abs(ev.coverage - f.coverage_target) <= 0.03
                          ? 'calibrated'
                          : ev.coverage < f.coverage_target
                            ? 'too narrow'
                            : 'too wide'
                      }
                    />
                  </dd>
                </div>
                <div>
                  <dt>CRPS (lower is better)</dt>
                  <dd className="mono">{fmt(ev.crps ?? null)}</dd>
                </div>
                <div>
                  <dt>Pinball loss</dt>
                  <dd className="mono">{fmt(ev.pinball_loss ?? null)}</dd>
                </div>
                <div>
                  <dt>Winkler score</dt>
                  <dd className="mono">{fmt(ev.winkler_score ?? null)}</dd>
                </div>
              </dl>
              {ev.pit_histogram && ev.pit_histogram.length > 0 && (
                <PitHistogram title="Calibration: PIT histogram" frequencies={ev.pit_histogram} />
              )}
              {ev.reliability && ev.reliability.length > 0 && (
                <ReliabilityDiagram title="Calibration: reliability" pairs={ev.reliability} />
              )}
            </>
          ) : (
            <p className="muted small">No held-out evaluation available for this forecast.</p>
          )}
          {(f.members?.length ?? 0) > 0 && (
            <details>
              <summary>Combined models ({f.members?.length})</summary>
              <table className="table">
                <thead>
                  <tr>
                    <th scope="col">Model</th>
                    <th scope="col">Weight</th>
                  </tr>
                </thead>
                <tbody>
                  {f.members?.map((m) => (
                    <tr key={m.name}>
                      <td title={m.description}>
                        {m.name.replace(/_/g, ' ')}
                        <div className="muted small">{m.description}</div>
                      </td>
                      <td className="mono">
                        {m.weight === null || m.weight === undefined
                          ? '—'
                          : `${fmt(m.weight * 100, 0)} %`}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </details>
          )}
        </>
      )}
    </div>
  );
}
