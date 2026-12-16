import { useInsarPoint } from '../../api/hooks/insar';
import type { InsarLayer } from '../../api/types';
import { TimeSeriesChart } from '../../components/viz';
import { useWorkspace } from '../workspace/workspaceStore';
import './insar.css';
import { fastest, velocityHex, velocityScale, velocityText } from './insar';

const LIST = 8;

/**
 * View tools section of the v0.8 InSAR layer: show / hide the points, the fastest-moving ones
 * (click to select and highlight in 3D) and the selected point's displacement series with its
 * nearest instruments. InSAR is a separate signal: compare it with the instruments, never mix.
 */
export function InsarSection({ assetId, layer }: { assetId: string; layer?: InsarLayer }) {
  const show = useWorkspace((s) => s.showInsar);
  const pid = useWorkspace((s) => s.insarPid);
  const st = useWorkspace.getState();
  const n = layer?.points.length ?? 0;
  if (!n) {
    return (
      <fieldset>
        <legend>Satellite InSAR</legend>
        <p className="muted small">
          No InSAR points. Import EGMS data with{' '}
          <code>python -m sensorsense.ingest egms FILE --into {assetId}</code>.
        </p>
      </fieldset>
    );
  }
  const scale = velocityScale(layer!.points);
  return (
    <fieldset>
      <legend>Satellite InSAR</legend>
      <label className="inline-field">
        <input
          type="checkbox"
          checked={show}
          onChange={(e) => st.setShowInsar(e.target.checked)}
        />
        Show {n} InSAR points ({layer!.product || 'EGMS'})
      </label>
      {show && (
        <>
          <p className="muted small">
            Colour: mean velocity, red negative, blue positive (scale ±{scale.toFixed(1)}{' '}
            mm/yr).
          </p>
          <ul className="zone-list" aria-label="Fastest InSAR points">
            {fastest(layer!.points, LIST).map((p) => (
              <li key={p.pid}>
                <button
                  type="button"
                  className="btn btn-ghost"
                  aria-pressed={pid === p.pid}
                  onClick={() => st.setInsarPid(pid === p.pid ? null : p.pid)}
                >
                  <span
                    className="insar-swatch"
                    style={{ background: velocityHex(p.mean_velocity, scale) }}
                    aria-hidden
                  />
                  <span>{p.pid}</span>
                  <span className="mono muted">{velocityText(p.mean_velocity)}</span>
                </button>
              </li>
            ))}
          </ul>
          {pid && <InsarPointDetail assetId={assetId} pid={pid} />}
        </>
      )}
    </fieldset>
  );
}

function InsarPointDetail({ assetId, pid }: { assetId: string; pid: string }) {
  const q = useInsarPoint(assetId, pid);
  if (q.isPending) return <p className="muted small">Loading {pid}…</p>;
  if (q.isError) return <p className="field-error">Could not load {pid}.</p>;
  const d = q.data;
  return (
    <section aria-label={`InSAR point ${pid}`} className="insar-detail">
      <p className="small">
        <strong>{pid}</strong> {velocityText(d.point.mean_velocity)}
        {d.point.coherence !== null && d.point.coherence !== undefined
          ? `, coherence ${d.point.coherence.toFixed(2)}`
          : ''}
        , {d.point.n_epochs} acquisitions {d.point.first} to {d.point.last}
      </p>
      <TimeSeriesChart
        timestamps={d.series.map((e) => `${e.date}T00:00:00Z`)}
        series={[{ id: 'disp', label: 'Displacement', values: d.series.map((e) => e.value) }]}
        unit="mm"
        height={140}
        presets={false}
        overview={false}
      />
      <p className="small">
        Nearest instruments:{' '}
        {d.nearest_instruments.map((x, i) => (
          <span key={x.code}>
            {i ? ', ' : ''}
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={() => useWorkspace.getState().flyTo(x.code)}
            >
              {x.code}
            </button>{' '}
            <span className="muted">({x.distance_m.toFixed(0)} m)</span>
          </span>
        ))}
      </p>
    </section>
  );
}
