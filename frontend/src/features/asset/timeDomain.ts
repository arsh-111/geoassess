import { useMemo } from 'react';
import { createZoomChannel, nearestIndex, type TimeDomain } from '../../components/viz';
import { useWorkspace } from '../workspace/workspaceStore';

/** Parse ISO timestamps once (sorted ascending, as the timeline returns them). */
export function toMs(timestamps: string[]) {
  return timestamps.map((t) => Date.parse(t));
}

/** Move the workspace time slider to the day closest to `ms`. */
export function moveSliderTo(ms: number, dayMs: number[]) {
  const i = nearestIndex(dayMs, ms);
  if (i >= 0) {
    useWorkspace.getState().setPlaying(false);
    useWorkspace.getState().setDay(i);
  }
}

/**
 * TimeDomain bound to the workspace time slider: charts show the selected day as a cursor
 * (updated imperatively via the store subscription) and clicking a time chart moves the slider.
 */
export function useWorkspaceTimeDomain(timestamps: string[] | undefined): TimeDomain | null {
  return useMemo(() => {
    if (!timestamps?.length) return null;
    const ms = toMs(timestamps);
    return {
      // Charts with `linkZoom` (e.g. reading vs expected) share one zoom per asset timeline.
      ...createZoomChannel(),
      domain: [ms[0]!, ms[ms.length - 1]!],
      getSelected: () => ms[useWorkspace.getState().dayIndex] ?? null,
      subscribe: (cb) =>
        useWorkspace.subscribe((s, prev) => {
          if (s.dayIndex !== prev.dayIndex) cb(ms[s.dayIndex] ?? null);
        }),
      selectDate: (t) => moveSliderTo(t, ms),
    } satisfies TimeDomain;
  }, [timestamps]);
}
