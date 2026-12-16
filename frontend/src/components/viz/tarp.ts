/**
 * Pure helpers for the design signal (TARP levels, design envelopes). Shared by the
 * Design / TARP badge and the TarpTimeline chart; no React, no fetching.
 */

/** Visual tone of a TARP level: grey when normal, amber, red. Never the only cue. */
export type DesignTone = 'normal' | 'warning' | 'critical';

const NAMED: Record<string, DesignTone> = {
  green: 'normal',
  normal: 'normal',
  amber: 'warning',
  yellow: 'warning',
  orange: 'warning',
  red: 'critical',
  black: 'critical',
};

/**
 * Tone of a level by its conventional name (Green / Amber / Red / Black), else by its
 * position in the plan's ordered list: first = normal, second = warning, later = critical.
 */
export function designTone(
  level: string | null | undefined,
  rank?: number | null,
  levels?: string[],
): DesignTone {
  if (!level) return 'normal';
  const named = NAMED[level.trim().toLowerCase()];
  if (named) return named;
  const r = rank ?? (levels ? levels.indexOf(level) : -1);
  if (r <= 0) return 'normal';
  return r === 1 ? 'warning' : 'critical';
}

export function isBlackLevel(level: string | null | undefined) {
  return level?.trim().toLowerCase() === 'black';
}

export interface CrossingLike {
  at: string;
  from_level: string;
  to_level: string;
  trigger: string;
  value?: number | null;
  data_quality_caveat?: boolean;
}

export interface LevelSegment {
  level: string;
  start: number;
  end: number;
}

/**
 * The level band over [t0, t1] from the crossing history: before the first crossing the
 * instrument was at that crossing's `from_level` (or `initial`), then each crossing switches.
 */
export function levelSegments(
  crossings: CrossingLike[],
  t0: number,
  t1: number,
  initial?: string | null,
): LevelSegment[] {
  const sorted = [...crossings].sort((a, b) => Date.parse(a.at) - Date.parse(b.at));
  let level = sorted[0]?.from_level ?? initial ?? null;
  if (!level) return [];
  const out: LevelSegment[] = [];
  let start = t0;
  for (const c of sorted) {
    const at = Date.parse(c.at);
    if (at <= t0) {
      level = c.to_level;
      continue;
    }
    if (at >= t1) break;
    if (c.to_level === level) continue;
    out.push({ level, start, end: at });
    level = c.to_level;
    start = at;
  }
  out.push({ level, start, end: t1 });
  return out;
}

export interface EnvelopePointLike {
  x: number | string;
  expected: number;
  lower: number;
  upper: number;
}

export interface EnvelopeBand {
  expected: (number | null)[];
  lower: (number | null)[];
  upper: (number | null)[];
}

/**
 * Linear interpolation of an envelope at `xs` (ms for a time basis, driver values for a load
 * basis). Outside the envelope's x-range the result is null ("not covered", no extrapolation).
 */
export function interpolateEnvelope(
  points: EnvelopePointLike[],
  xs: (number | null)[],
  basis: 'time' | 'load',
): EnvelopeBand {
  const pts = points
    .map((p) => ({
      x: basis === 'time' ? (typeof p.x === 'number' ? p.x : Date.parse(p.x)) : Number(p.x),
      e: p.expected,
      lo: p.lower,
      hi: p.upper,
    }))
    .filter((p) => Number.isFinite(p.x))
    .sort((a, b) => a.x - b.x);
  const out: EnvelopeBand = { expected: [], lower: [], upper: [] };
  for (const x of xs) {
    const first = pts[0];
    const last = pts[pts.length - 1];
    if (x === null || !first || !last || x < first.x || x > last.x) {
      out.expected.push(null);
      out.lower.push(null);
      out.upper.push(null);
      continue;
    }
    let lo = 0;
    let hi = pts.length - 1;
    while (hi - lo > 1) {
      const mid = (lo + hi) >> 1;
      if (pts[mid]!.x <= x) lo = mid;
      else hi = mid;
    }
    const a = pts[lo]!;
    const b = pts[hi]!;
    const f = b.x === a.x ? 0 : (x - a.x) / (b.x - a.x);
    out.expected.push(a.e + f * (b.e - a.e));
    out.lower.push(a.lo + f * (b.lo - a.lo));
    out.upper.push(a.hi + f * (b.hi - a.hi));
  }
  return out;
}

/** Index runs where the value lies outside [lower, upper] (inclusive index ranges). */
export function envelopeOutsideRuns(
  values: (number | null)[],
  band: EnvelopeBand | null | undefined,
): [number, number][] {
  if (!band) return [];
  const runs: [number, number][] = [];
  let start = -1;
  values.forEach((v, i) => {
    const lo = band.lower[i];
    const hi = band.upper[i];
    const out =
      v !== null &&
      v !== undefined &&
      lo !== null &&
      lo !== undefined &&
      hi !== null &&
      hi !== undefined &&
      (v > hi || v < lo);
    if (out && start < 0) start = i;
    if (!out && start >= 0) {
      runs.push([start, i - 1]);
      start = -1;
    }
  });
  if (start >= 0) runs.push([start, values.length - 1]);
  return runs;
}
