import { useMemo, useState } from 'react';
import { useTimeOfFailure } from '../../api/hooks/tarp';
import type { Sensor } from '../../api/types';
import { ErrorBox, Pending } from '../../components/Feedback';
import { fmt, fmtDate, TimeSeriesChart } from '../../components/viz';
import { tofChart } from './tof';

const STATUS: Record<string, string> = {
  accelerating: 'Accelerating',
  not_accelerating: 'Not accelerating',
  insufficient_data: 'Not enough data',
};

/**
 * v0.8 time-of-failure (inverse velocity, Fukuzono). On demand, every window side by side and
 * the caveats always visible: the prediction depends on the window and often comes late.
 */
export function TimeOfFailureSection({ assetId, sensor }: { assetId: string; sensor: Sensor }) {
  const [asked, setAsked] = useState(false);
  const q = useTimeOfFailure(assetId, sensor.code, asked);
  const chart = useMemo(() => (q.data ? tofChart(q.data) : null), [q.data]);

  return (
    <section aria-labelledby="tof-h" className="design-section">
      <h3 id="tof-h" className="focus-h">
        Time of failure (inverse velocity)
      </h3>
      {!asked ? (
        <button type="button" className="btn btn-ghost btn-sm" onClick={() => setAsked(true)}>
          Estimate time of failure
        </button>
      ) : q.isPending ? (
        <Pending>Fitting inverse velocity…</Pending>
      ) : q.isError ? (
        <ErrorBox error={q.error} onRetry={() => void q.refetch()} />
      ) : (
        <>
          <div className="design-table-wrap">
            <table className="table design-table" aria-label="Time-of-failure predictions">
              <thead>
                <tr>
                  <th scope="col">Fit window</th>
                  <th scope="col">Movement</th>
                  <th scope="col">Predicted failure</th>
                  <th scope="col">Days</th>
                  <th scope="col">R²</th>
                </tr>
              </thead>
              <tbody>
                {q.data.windows.map((w) => (
                  <tr key={w.window_days}>
                    <td className="mono">{fmt(w.window_days)} d</td>
                    <td>{STATUS[w.status] ?? w.status}</td>
                    <td>{w.predicted_failure ? fmtDate(w.predicted_failure) : '—'}</td>
                    <td className="mono">
                      {w.days_to_failure != null ? fmt(w.days_to_failure) : '—'}
                    </td>
                    <td className="mono">{w.r2 != null ? fmt(w.r2) : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {q.data.spread_days != null && (
            <p className="small">Windows disagree by {fmt(q.data.spread_days)} days.</p>
          )}
          {chart && chart.timestamps.length > 0 && (
            <TimeSeriesChart
              timestamps={chart.timestamps}
              series={chart.series}
              unit={`d/${sensor.unit}`}
              height={150}
              presets={false}
              overview={false}
            />
          )}
          <ul className="small muted" aria-label="Caveats">
            {q.data.caveats.map((c) => (
              <li key={c}>{c}</li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
