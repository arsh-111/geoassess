import { useMemo, useState } from 'react';
import { useAsset } from '../../api/hooks/assets';
import { useWhatIf } from '../../api/hooks/twin';
import { ApiError } from '../../api/client';
import type { Driver, Sensor } from '../../api/types';
import { ErrorBox, Pending } from '../../components/Feedback';
import { DesignBadge } from '../../components/SignalBadges';
import { TimeSeriesChart } from '../../components/viz';
import {
  DRIVER_UNIT,
  MODE_LABEL,
  defaultForm,
  headline,
  validate,
  withDriver,
  type Mode,
  type WhatIfForm,
} from './whatif';
import './twin.css';

/**
 * What-if: change one driver over a window (from the day after the last reading) and see the
 * instrument's predicted response next to the prediction with unchanged drivers, with its
 * empirical 90 % interval, the TARP level it would reach and the model's caveats.
 */
export function WhatIfTab({ assetId, sensor }: { assetId: string; sensor: Sensor }) {
  const asset = useAsset(assetId);
  const drivers = useMemo(
    () => Object.keys(asset.data?.drivers ?? {}) as Driver[],
    [asset.data?.drivers],
  );
  const [form, setForm] = useState<WhatIfForm | null>(null);
  const [touched, setTouched] = useState(false);
  const run = useWhatIf(assetId, sensor.code);
  if (sensor.role === 'driver')
    return <p className="muted small">What-if applies to response instruments.</p>;
  if (asset.isPending) return <Pending>Loading drivers…</Pending>;
  if (asset.isError) return <ErrorBox error={asset.error} onRetry={() => void asset.refetch()} />;
  if (!drivers.length)
    return <p className="muted small">This asset measures no drivers to vary.</p>;
  const f = form ?? defaultForm(drivers);
  const { errors, body } = validate(f);
  const server = run.error instanceof ApiError ? run.error : null;
  const submit = () => {
    setTouched(true);
    if (body) run.mutate(body);
  };
  const r = run.data;
  const unit = DRIVER_UNIT[f.driver] ?? '';
  return (
    <div className="whatif">
      <form
        className="whatif-form"
        aria-label="What-if scenario"
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
        noValidate
      >
        <label className="field">
          <span>Driver</span>
          <select
            className="input"
            value={f.driver}
            onChange={(e) => setForm(withDriver(f, e.target.value as Driver))}
          >
            {drivers.map((d) => (
              <option key={d} value={d}>
                {d.replace(/_/g, ' ')}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>Change</span>
          <select
            className="input"
            value={f.mode}
            onChange={(e) => setForm({ ...f, mode: e.target.value as Mode })}
          >
            {(Object.keys(MODE_LABEL) as Mode[]).map((m) => (
              <option key={m} value={m}>
                {MODE_LABEL[m]}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>Value {f.mode === 'scale' ? '(factor)' : unit && `(${unit})`}</span>
          <input
            className="input mono"
            inputMode="decimal"
            value={f.value}
            onChange={(e) => setForm({ ...f, value: e.target.value })}
            aria-invalid={Boolean(touched && errors.value)}
            aria-describedby="whatif-value-err"
          />
          <span id="whatif-value-err" className="field-error">
            {(touched && errors.value) || ''}
          </span>
        </label>
        <label className="field">
          <span>Days</span>
          <input
            className="input mono"
            inputMode="numeric"
            value={f.days}
            onChange={(e) => setForm({ ...f, days: e.target.value })}
            aria-invalid={Boolean(touched && errors.days)}
            aria-describedby="whatif-days-err"
          />
          <span id="whatif-days-err" className="field-error">
            {(touched && errors.days) || ''}
          </span>
        </label>
        <label className="inline-field">
          <input
            type="checkbox"
            checked={f.ramp}
            onChange={(e) => setForm({ ...f, ramp: e.target.checked })}
          />
          Ramp in gradually over the window
        </label>
        <button type="submit" className="btn btn-primary" disabled={run.isPending}>
          {run.isPending ? 'Simulating…' : 'Run scenario'}
        </button>
      </form>

      {run.isError &&
        (server?.status === 422 ? (
          <p className="field-error" role="alert">
            {server.message}
          </p>
        ) : (
          <ErrorBox error={run.error} onRetry={submit} />
        ))}
      {!r && !run.isPending && !run.isError && (
        <p className="muted small">
          Starts the day after the last reading. The same load model that judges the
          instrument&apos;s health predicts the response; nothing is stored.
        </p>
      )}
      {r && (
        <section aria-label="Scenario result" className="whatif-result">
          <p className="whatif-headline">{headline(r)}</p>
          <p className="whatif-flags">
            {r.peak_tarp_level ? (
              <>
                Highest TARP level reached:{' '}
                <DesignBadge
                  design={{ sensor_code: sensor.code, level: r.peak_tarp_level, rank: null }}
                />
              </>
            ) : (
              <span className="muted small">No TARP plan for {sensor.code}.</span>
            )}
            {r.exceeds_alert_level && (
              <span className="whatif-warn" role="status">
                ⚠ Reaches the alert threshold ({r.alert_level} {r.unit})
              </span>
            )}
          </p>
          <TimeSeriesChart
            title="Predicted response"
            caption="Solid: with the changed driver. Dashed grey: drivers unchanged. Shaded: 90 % interval (empirical, not guaranteed)."
            timestamps={r.points.map((p) => p.timestamp)}
            series={[
              {
                id: 'scenario',
                label: 'Scenario',
                values: r.points.map((p) => p.scenario),
                role: 'primary',
              },
              {
                id: 'baseline',
                label: 'Drivers unchanged',
                values: r.points.map((p) => p.baseline),
                role: 'expected',
              },
            ]}
            band={{
              label: '90 % interval',
              low: r.points.map((p) => p.lower),
              high: r.points.map((p) => p.upper),
            }}
            unit={r.unit}
            height={200}
            presets={false}
            overview={false}
          />
          {(r.caveats ?? []).length > 0 && (
            <ul className="whatif-caveats small">
              {(r.caveats ?? []).map((c) => (
                <li key={c}>{c}</li>
              ))}
            </ul>
          )}
          <details className="more-inline">
            <summary>Method</summary>
            <p className="small muted">{r.method}</p>
          </details>
        </section>
      )}
    </div>
  );
}
