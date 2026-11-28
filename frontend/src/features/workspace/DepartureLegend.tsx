import { fmt } from '../../components/viz';
import { useWorkspace } from './workspaceStore';

/** Legend of the optional "colour by behaviour departure" 3D layer, with a way back. */
export function DepartureLegend() {
  const colorBy = useWorkspace((s) => s.colorBy);
  const departure = useWorkspace((s) => s.departure);
  if (colorBy !== 'departure' || !departure) return null;
  return (
    <div className="dep-legend" role="status">
      <strong>Colour = behaviour departure</strong>
      <span className="small muted">of the window containing the date shown in 3D</span>
      <span className="dep-legend-ramp small">
        <span className="dep-ramp is-low" aria-hidden="true" /> as usual
        <span className="dep-ramp is-high" aria-hidden="true" /> ≥ {fmt(departure.threshold, 1)} σ
        departed
      </span>
      <button
        type="button"
        className="btn btn-ghost"
        onClick={() => useWorkspace.getState().setColorBy('status')}
      >
        Back to status colours
      </button>
    </div>
  );
}
