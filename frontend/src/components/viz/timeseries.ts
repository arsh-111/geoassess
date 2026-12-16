/**
 * Pure helpers of TimeSeriesChart: view clamping, zoom/pan maths, min/max decimation,
 * runs of samples outside a band and a robust residual scale. No React, unit-testable.
 */

export type Range = [number, number];
export const DAY = 86_400_000;

/** First index with t[i] >= v (t sorted ascending). */
export function lowerBound(t: number[], v: number) {
  let lo = 0;
  let hi = t.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (t[mid]! < v) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

/** Visible index window [i0, i1] (inclusive) of `view`, padded by one sample each side. */
export function visibleIndices(t: number[], view: Range): [number, number] {
  if (!t.length) return [0, -1];
  const i0 = Math.max(0, lowerBound(t, view[0]) - 1);
  const i1 = Math.min(t.length - 1, lowerBound(t, view[1]));
  return [i0, i1];
}

/**
 * Keep a view inside the full range with a minimum span; a view covering (almost) the whole
 * range snaps to it exactly so "zoomed" is a clear state.
 */
export function clampView(v: Range, full: Range, minSpan = 2 * DAY): Range {
  const fullSpan = full[1] - full[0];
  if (fullSpan <= 0) return full;
  let span = Math.max(Math.min(v[1] - v[0], fullSpan), Math.min(minSpan, fullSpan));
  if (span >= fullSpan * 0.999) return [full[0], full[1]];
  let a = v[0];
  if (v[1] - v[0] < span) a = (v[0] + v[1]) / 2 - span / 2;
  a = Math.min(Math.max(a, full[0]), full[1] - span);
  span = Math.min(span, full[1] - a);
  return [a, a + span];
}

/** Zoom by `factor` (< 1 zooms in) keeping `anchor` (ms) at the same screen position. */
export function zoomAt(view: Range, anchor: number, factor: number, full: Range): Range {
  const a = anchor - (anchor - view[0]) * factor;
  const b = anchor + (view[1] - anchor) * factor;
  return clampView([a, b], full);
}

/** Shift the view by `dt` ms, keeping its span. */
export function panBy(view: Range, dt: number, full: Range): Range {
  const span = view[1] - view[0];
  const a = Math.min(Math.max(view[0] + dt, full[0]), full[1] - span);
  return [a, a + span];
}

/** A preset window ending at the data end ("last 30 days"); null days = all. */
export function presetView(days: number | null, full: Range): Range {
  if (days === null) return full;
  return clampView([full[1] - days * DAY, full[1]], full);
}

export const isFull = (v: Range, full: Range) => v[0] <= full[0] && v[1] >= full[1];

export type Pt = [t: number, v: number | null];

/**
 * Min/max ("M4") decimation: when there are more than ~2 samples per pixel column, keep
 * per column the first, min, max and last sample (in time order), so spikes and the
 * envelope survive while the path stays a few thousand points at most. Gaps (null) inside
 * a column become a break after it. Below the threshold the raw samples are returned.
 */
export function decimate(
  t: number[],
  v: (number | null)[],
  i0: number,
  i1: number,
  px: (ms: number) => number,
  plotWidth: number,
): Pt[] {
  const n = i1 - i0 + 1;
  const out: Pt[] = [];
  if (n <= 0) return out;
  if (n <= plotWidth * 2) {
    for (let i = i0; i <= i1; i += 1) out.push([t[i]!, finite(v[i])]);
    return out;
  }
  let col = NaN;
  let first = -1;
  let last = -1;
  let min = -1;
  let max = -1;
  let gap = false;
  const flush = () => {
    if (first >= 0) {
      const idx = [...new Set([first, min, max, last])].sort((a, b) => a - b);
      for (const i of idx) out.push([t[i]!, v[i]!]);
    }
    if (gap) out.push([t[last >= 0 ? last : i0]!, null]);
    first = last = min = max = -1;
    gap = false;
  };
  for (let i = i0; i <= i1; i += 1) {
    const c = Math.floor(px(t[i]!));
    if (c !== col) {
      flush();
      col = c;
    }
    const y = finite(v[i]);
    if (y === null) {
      gap = true;
      continue;
    }
    if (first < 0) first = i;
    last = i;
    if (min < 0 || y < (v[min] as number)) min = i;
    if (max < 0 || y > (v[max] as number)) max = i;
  }
  flush();
  return out;
}

export type BandPt = [t: number, low: number | null, high: number | null];

/** Band decimation: per pixel column the lowest low and the highest high. */
export function decimateBand(
  t: number[],
  low: (number | null)[],
  high: (number | null)[],
  i0: number,
  i1: number,
  px: (ms: number) => number,
  plotWidth: number,
): BandPt[] {
  const out: BandPt[] = [];
  const n = i1 - i0 + 1;
  if (n <= 0) return out;
  if (n <= plotWidth * 2) {
    for (let i = i0; i <= i1; i += 1) out.push([t[i]!, finite(low[i]), finite(high[i])]);
    return out;
  }
  let col = NaN;
  let lo: number | null = null;
  let hi: number | null = null;
  let tSum = 0;
  let k = 0;
  const flush = () => {
    if (k) out.push([tSum / k, lo, hi]);
    lo = hi = null;
    tSum = 0;
    k = 0;
  };
  for (let i = i0; i <= i1; i += 1) {
    const c = Math.floor(px(t[i]!));
    if (c !== col) {
      flush();
      col = c;
    }
    const l = finite(low[i]);
    const h = finite(high[i]);
    if (l !== null) lo = lo === null ? l : Math.min(lo, l);
    if (h !== null) hi = hi === null ? h : Math.max(hi, h);
    tSum += t[i]!;
    k += 1;
  }
  flush();
  return out;
}

/** Runs [start, end] of indices where values[i] is outside [low[i], high[i]]. */
export function outsideRuns(
  values: (number | null)[],
  low: (number | null)[],
  high: (number | null)[],
): [number, number][] {
  const runs: [number, number][] = [];
  let s = -1;
  for (let i = 0; i <= values.length; i += 1) {
    const v = finite(values[i]);
    const l = finite(low[i]);
    const h = finite(high[i]);
    const out = v !== null && ((l !== null && v < l) || (h !== null && v > h));
    if (out && s < 0) s = i;
    if (!out && s >= 0) {
      runs.push([s, i - 1]);
      s = -1;
    }
  }
  return runs;
}

/** Robust scale (1.4826 x MAD) of `a - b`; null if fewer than 10 paired values. */
export function robustSigma(a: (number | null)[], b: (number | null)[]): number | null {
  const r: number[] = [];
  a.forEach((v, i) => {
    const w = b[i];
    if (v !== null && w !== null && w !== undefined && Number.isFinite(v) && Number.isFinite(w))
      r.push(v - w);
  });
  if (r.length < 10) return null;
  const med = median(r);
  const mad = median(r.map((x) => Math.abs(x - med)));
  return mad > 0 ? 1.4826 * mad : null;
}

function median(a: number[]) {
  const s = [...a].sort((x, y) => x - y);
  const m = s.length >> 1;
  return s.length % 2 ? s[m]! : (s[m - 1]! + s[m]!) / 2;
}

function finite(v: number | null | undefined): number | null {
  return v === null || v === undefined || !Number.isFinite(v) ? null : v;
}

/** Runs [i0, i1] (inclusive) where `mask` is true (e.g. the `gap_mask` of a Series). */
export function maskRuns(mask: readonly (boolean | null | undefined)[]): [number, number][] {
  const runs: [number, number][] = [];
  let s = -1;
  for (let i = 0; i <= mask.length; i += 1) {
    const on = mask[i] === true;
    if (on && s < 0) s = i;
    if (!on && s >= 0) {
      runs.push([s, i - 1]);
      s = -1;
    }
  }
  return runs;
}

/**
 * Values with every gap bin set to null, so the line breaks there instead of being drawn
 * (interpolated) across the gap. Returns the input unchanged when there is no gap.
 */
export function applyGapMask(
  values: (number | null)[],
  mask: readonly (boolean | null | undefined)[] | null | undefined,
): (number | null)[] {
  if (!mask || !mask.some((m) => m === true)) return values;
  return values.map((v, i) => (mask[i] === true ? null : v));
}
