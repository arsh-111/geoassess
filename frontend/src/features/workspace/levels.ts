import type { Series } from '../../api/types';

/**
 * Align a level sensor's daily readings to the timeline days, carrying the last value
 * forward over gaps (and back-filling the start) so the water surface never flickers.
 */
export function alignLevels(timestamps: string[], series: Series | undefined): (number | null)[] {
  if (!series) return timestamps.map(() => null);
  const byDay = new Map<string, number>();
  series.timestamps.forEach((t, i) => {
    const v = series.values[i];
    if (v !== null && v !== undefined && Number.isFinite(v)) byDay.set(t.slice(0, 10), v);
  });
  const out: (number | null)[] = [];
  let last: number | null = null;
  for (const t of timestamps) {
    const v = byDay.get(t.slice(0, 10));
    if (v !== undefined) last = v;
    out.push(last);
  }
  const first = out.find((v) => v !== null) ?? null;
  return out.map((v) => v ?? first);
}
