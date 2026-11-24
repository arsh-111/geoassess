import type { Sensor, Timeline } from '../../api/types';
import { StatusPill } from '../../components/StatusPill';
import { dayStatusLabel } from './dayStatus';
import { useWorkspace } from './workspaceStore';

/** HTML tooltip for the hovered instrument; only this component re-renders on hover. */
export function HoverTooltip({
  sensors,
  timeline,
}: {
  sensors: Sensor[];
  timeline: Timeline | undefined;
}) {
  const hover = useWorkspace((s) => s.hover);
  const day = useWorkspace((s) => s.dayIndex);
  if (!hover) return null;
  const s = sensors.find((x) => x.code === hover.code);
  if (!s) return null;
  const z = timeline?.residual_z[s.code]?.[day];
  return (
    <div
      className="hover-tip"
      style={{ transform: `translate(${hover.x + 14}px, ${hover.y - 12}px)` }}
      role="tooltip"
    >
      <div className="hover-tip-head">
        <strong className="mono">{s.code}</strong>
        <StatusPill status={s.status} />
      </div>
      <div className="muted">{s.kind.replace(/_/g, ' ')}</div>
      <div className="mono">
        {s.latest_value === null || s.latest_value === undefined
          ? '—'
          : `${s.latest_value} ${s.unit}`}
      </div>
      {z !== undefined && <div className="muted">{dayStatusLabel(z)}</div>}
    </div>
  );
}
