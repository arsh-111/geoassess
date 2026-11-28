import type { Timeline } from '../../api/types';
import { dayText } from '../replay/replayModel';
import { useWorkspace } from './workspaceStore';

/**
 * Outside Replay the 3D view shows "now". When a chart click or an alert moved the 3D date,
 * this chip says so and offers the way back (or into Replay). Re-renders only when the shown
 * date changes outside playback, which never happens per frame.
 */
export function TimeChip({
  timeline,
  onReplay,
}: {
  timeline: Timeline | undefined;
  onReplay: () => void;
}) {
  const day = useWorkspace((s) => (s.dayCount && s.dayIndex !== s.dayCount - 1 ? s.dayIndex : -1));
  if (day < 0 || !timeline) return null;
  return (
    <div className="time-chip" role="status">
      <span>
        3D shows <strong className="mono">{dayText(timeline.timestamps[day])}</strong>
      </span>
      <button type="button" className="btn btn-sm" onClick={() => useWorkspace.getState().goNow()}>
        Back to now
      </button>
      <button type="button" className="btn btn-ghost btn-sm" onClick={onReplay}>
        Replay from here
      </button>
    </div>
  );
}
