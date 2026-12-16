import type { AlertEpisode, EventMarker, Series } from '../../api/types';

/** A sensor's daily readings aligned to the timeline days (null where missing). */
export function alignDaily(timestamps: string[], s: Series | undefined): (number | null)[] {
  if (!s) return [];
  const byDay = new Map<string, number | null>();
  s.timestamps.forEach((t, i) => byDay.set(t.slice(0, 10), s.values[i] ?? null));
  return timestamps.map((t) => byDay.get(t.slice(0, 10)) ?? null);
}

export const fmtVal = (v: number | null | undefined, unit: string) =>
  v === null || v === undefined || !Number.isFinite(v)
    ? '—'
    : `${Math.abs(v) >= 100 ? v.toFixed(0) : v.toFixed(1)}${unit ? ` ${unit}` : ''}`;

const DAY_FMT = new Intl.DateTimeFormat('en-GB', {
  weekday: 'short',
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  timeZone: 'UTC',
});
export const dayText = (iso: string | undefined) => (iso ? DAY_FMT.format(new Date(iso)) : '—');

/** Index of the timeline day closest to `iso`. */
export function nearestDay(timestamps: string[], iso: string): number {
  const ms = Date.parse(iso);
  let best = 0;
  let bestD = Infinity;
  for (let i = 0; i < timestamps.length; i += 1) {
    const d = Math.abs(Date.parse(timestamps[i]!) - ms);
    if (d < bestD) {
      bestD = d;
      best = i;
    }
  }
  return best;
}

/** One entry of the Replay jump list: an alert episode or a ground-truth incident. */
export interface ReplayEvent {
  key: string;
  kind: 'episode' | 'incident';
  level: 'ALERT' | 'WATCH' | 'INCIDENT';
  day: number;
  start: string;
  sensor: string | null;
  title: string;
  label: string;
}

/**
 * Alert episodes + incidents, in time order, mapped to timeline days. With `sensor`, only
 * that sensor's episodes (and asset-level ones) are kept; incidents always stay.
 */
export function replayEvents(
  timestamps: string[],
  episodes: AlertEpisode[],
  incidents: EventMarker[],
  sensor: string | null = null,
): ReplayEvent[] {
  if (!timestamps.length) return [];
  const eps = episodes
    .filter((e) => !sensor || !e.sensor_code || e.sensor_code === sensor)
    .map<ReplayEvent>((e) => ({
      key: `ep:${e.id}`,
      kind: 'episode',
      level: e.level,
      day: nearestDay(timestamps, e.start),
      start: e.start,
      sensor: e.sensor_code ?? null,
      title: e.title,
      label: `${e.level} ${e.sensor_code ?? 'asset'}: ${e.title}, ${e.start.slice(0, 10)} to ${
        e.end ? e.end.slice(0, 10) : 'ongoing'
      }. Show this date in 3D.`,
    }));
  const evs = incidents.map<ReplayEvent>((ev) => ({
    key: `ev:${ev.event_id}`,
    kind: 'incident',
    level: 'INCIDENT',
    day: nearestDay(timestamps, ev.start),
    start: ev.start,
    sensor: null,
    title: ev.description,
    label: `Incident ${ev.event_id} (${ev.category.replace(/_/g, ' ')}) on ${ev.start.slice(0, 10)}: ${ev.description}. Show this date in 3D.`,
  }));
  return [...eps, ...evs].sort((a, b) => a.day - b.day || a.key.localeCompare(b.key));
}

/** Next / previous event day strictly after / before `day` (null when none). */
export function adjacentEvent(events: ReplayEvent[], day: number, dir: 1 | -1) {
  if (dir > 0) return events.find((e) => e.day > day) ?? null;
  for (let i = events.length - 1; i >= 0; i -= 1) if (events[i]!.day < day) return events[i]!;
  return null;
}

/**
 * One playback step: advance `acc` (fractional day) by `days`; wraps to `a` with loop or
 * stops at `b`. Returns the new position and whether playback continues.
 */
export function advance(acc: number, days: number, a: number, b: number, loop: boolean) {
  const next = acc + days;
  if (!loop || b <= a) return next < b ? { pos: next, playing: true } : { pos: b, playing: false };
  // Looping: the last day is shown for a full step before wrapping to the start.
  if (next < b + 1) return { pos: next, playing: true };
  return { pos: a + ((next - a) % (b - a + 1)), playing: true };
}
