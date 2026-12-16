/**
 * Pure helpers of InclinometerProfile: which values a survey shows for an axis / mode, the
 * shear-zone label and checksum flags. No React, unit-testable.
 */
import type { ReducedSurvey, ShearZone } from '../../api/types';
import { fmt } from './utils';

export type ProfileAxis = 'A' | 'B' | 'resultant';
export type ProfileMode = 'cumulative' | 'incremental';

export const AXIS_LABEL: Record<ProfileAxis, string> = {
  A: 'A axis',
  B: 'B axis',
  resultant: 'Resultant',
};
export const MODE_LABEL: Record<ProfileMode, string> = {
  cumulative: 'Cumulative',
  incremental: 'Incremental',
};

/** Displacement (mm) per depth of one survey for the chosen axis and mode. */
export function surveyValues(s: ReducedSurvey, axis: ProfileAxis, mode: ProfileMode): number[] {
  if (axis === 'A') return mode === 'cumulative' ? s.cumulative_a : s.incremental_a;
  if (axis === 'B') return mode === 'cumulative' ? s.cumulative_b : s.incremental_b;
  if (mode === 'cumulative') return s.resultant;
  // Incremental resultant: magnitude of the per-interval A/B increments.
  return s.incremental_a.map((a, i) => Math.hypot(a, s.incremental_b[i] ?? 0));
}

/** "Shear zone 12.5 m ± 0.5 m, 0.8 mm/day" (rate omitted when unknown). */
export function shearZoneText(sz: ShearZone): string {
  const rate =
    sz.rate_mm_per_day === null || sz.rate_mm_per_day === undefined
      ? ''
      : `, ${fmt(sz.rate_mm_per_day, Math.abs(sz.rate_mm_per_day) >= 10 ? 0 : 1)} mm/day`;
  return `Shear zone ${fmt(sz.depth_m, 1)} m ± ${fmt(sz.depth_uncertainty_m, 1)} m${rate}`;
}

const FLAG_TEXT: Record<string, string> = {
  checksum_outlier: 'checksum outlier',
  bias_shift_corrected: 'bias shift corrected',
  bias_shift_suspected: 'bias shift suspected',
  rotation_corrected: 'rotation corrected',
  missing_depths: 'missing depths',
  depth_count_changed: 'depth count changed',
  stable_section_moving: 'stable section moving',
};

export const flagText = (f: string) => FLAG_TEXT[f] ?? f.replace(/_/g, ' ');

/** Surveys whose flags include a checksum problem (they are flagged, never silently fixed). */
export function checksumFlagged(surveys: ReducedSurvey[]): ReducedSurvey[] {
  return surveys.filter((s) => s.flags?.some((f) => f.startsWith('checksum')));
}

/** Extent of the plotted values, always including zero (the baseline). */
export function valueExtent(lines: number[][]): [number, number] {
  let lo = 0;
  let hi = 0;
  for (const l of lines)
    for (const v of l)
      if (Number.isFinite(v)) {
        if (v < lo) lo = v;
        if (v > hi) hi = v;
      }
  if (lo === hi) return [-1, 1];
  const pad = (hi - lo) * 0.06;
  return [lo - pad, hi + pad];
}

/** Index of the depth closest to `d` in an ascending depth array. */
export function nearestDepthIndex(depths: number[], d: number): number {
  let best = 0;
  for (let i = 1; i < depths.length; i += 1)
    if (Math.abs(depths[i]! - d) < Math.abs(depths[best]! - d)) best = i;
  return best;
}
