import { lowerBound } from './timeseries';

/**
 * Colour of a departure score (robust z, 0 = as usual) around the threshold: below it a
 * light-to-mid blue ("still within its own normal"), at and above it a warm ramp
 * (amber -> deep red at twice the threshold). Shared by the heatmap and the 3D layer.
 */
export function departureColor(
  score: number | null | undefined,
  threshold: number,
  /** Opaque colours (3D points); otherwise "as usual" cells are translucent blue so they
   * read as calm on both light and dark backgrounds. */
  opaque = false,
): string {
  if (score === null || score === undefined || !Number.isFinite(score)) return '#8a9099';
  const s = Math.abs(score);
  const th = threshold > 0 ? threshold : 3;
  if (s < th) {
    const k = s / th;
    if (opaque) return mix('#c9daf2', '#5b8fd6', k);
    return `rgba(111, 155, 216, ${(0.15 + 0.65 * k).toFixed(2)})`;
  }
  const k = Math.min(1, (s - th) / th);
  return k < 0.5 ? mix('#f5b13d', '#e0662d', k * 2) : mix('#e0662d', '#a51d1d', (k - 0.5) * 2);
}

function mix(a: string, b: string, k: number) {
  const pa = [1, 3, 5].map((i) => parseInt(a.slice(i, i + 2), 16));
  const pb = [1, 3, 5].map((i) => parseInt(b.slice(i, i + 2), 16));
  const c = pa.map((v, i) => Math.round(v + (pb[i]! - v) * Math.min(1, Math.max(0, k))));
  return `#${c.map((v) => v.toString(16).padStart(2, '0')).join('')}`;
}

/** Window column of a time: the first window whose end is at or after `ms` (-1 if none). */
export function windowIndexAt(windowEnds: number[], ms: number) {
  const j = lowerBound(windowEnds, ms);
  return j < windowEnds.length ? j : -1;
}
