import { useCalibrations } from '../../api/hooks/reduction';
import type { Calibration, Sensor } from '../../api/types';
import { ErrorBox, Pending } from '../../components/Feedback';
import { fmt, fmtDate } from '../../components/viz';
import { knownChanges } from './knownChanges';
import './reduction.css';

function formula(c: Calibration) {
  const [a, b, cc] = c.coefficients;
  if (c.method === 'linear')
    return `P = ${fmt(a ?? null)} · (R − ${c.zero_reading === null || c.zero_reading === undefined ? 'R0' : fmt(c.zero_reading)})`;
  return `P = ${a?.toExponential(2) ?? '—'}·R² ${(b ?? 0) < 0 ? '−' : '+'} ${fmt(Math.abs(b ?? 0))}·R + ${fmt(cc ?? null)}`;
}

function thermal(c: Calibration) {
  if (c.thermal_factor === null || c.thermal_factor === undefined) return '—';
  return `K ${fmt(c.thermal_factor)} kPa/°C, T0 ${fmt(c.zero_temperature_c ?? null)} °C`;
}

/**
 * Calibration certificates of one instrument (More analysis). Each boundary after the first
 * certificate is a known instrument change, marked on the readings chart.
 */
export function CalibrationsTab({ assetId, sensor }: { assetId: string; sensor: Sensor }) {
  const cals = useCalibrations(assetId, sensor.code);
  if (cals.isPending) return <Pending>Loading calibration certificates…</Pending>;
  if (cals.isError) return <ErrorBox error={cals.error} onRetry={() => void cals.refetch()} />;
  const list = cals.data;
  if (!list.length)
    return (
      <p className="muted small">
        No calibration certificates recorded for {sensor.code}. Its readings are shown as stored.
      </p>
    );
  const changes = knownChanges(list, []);
  return (
    <div className="tab-stack">
      <p className="small">
        Readings are reduced with the certificate valid at their time.{' '}
        {changes.length > 0
          ? `${changes.length} known instrument change${changes.length > 1 ? 's are' : ' is'} marked on the readings chart.`
          : 'No instrument change in this period.'}
      </p>
      <div className="table-wrap">
        <table className="table cal-table" aria-label="Calibration certificates">
          <thead>
            <tr>
              <th scope="col">Serial</th>
              <th scope="col">Valid</th>
              <th scope="col">Method</th>
              <th scope="col">Coefficients</th>
              <th scope="col">Thermal</th>
              <th scope="col">Barometric B0</th>
              <th scope="col">Source</th>
            </tr>
          </thead>
          <tbody>
            {list.map((c, i) => (
              <tr key={c.id}>
                <td className="mono">{c.serial}</td>
                <td>
                  {fmtDate(c.valid_from)} – {c.valid_to ? fmtDate(c.valid_to) : 'open'}
                  {i > 0 && (
                    <div className="muted small">
                      <span aria-hidden="true">┆</span> known instrument change
                    </div>
                  )}
                </td>
                <td>{c.method}</td>
                <td className="mono small">{formula(c)}</td>
                <td className="small">{thermal(c)}</td>
                <td className="mono">
                  {c.zero_barometric_kpa === null || c.zero_barometric_kpa === undefined
                    ? 'vented'
                    : `${fmt(c.zero_barometric_kpa)} kPa`}
                </td>
                <td className="small">{c.source || '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
