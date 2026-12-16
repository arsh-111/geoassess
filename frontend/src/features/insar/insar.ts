import type { InsarPoint } from '../../api/types';

/**
 * Velocity colours of the InSAR layer: a diverging scale centred on 0 (grey), red for negative
 * velocity (away from the satellite / downward, depending on the product), blue for positive.
 * Symmetric around 0 so that the colour never exaggerates one direction; the scale's end is
 * the 95th percentile of |v| (at least 2 mm/year) so one outlier does not wash out the rest.
 */
const NEG = [208, 59, 59];
const POS = [47, 111, 208];
const MID = [150, 156, 163];

export function velocityScale(points: Pick<InsarPoint, 'mean_velocity'>[]): number {
  const a = points.map((p) => Math.abs(p.mean_velocity)).sort((x, y) => x - y);
  if (!a.length) return 2;
  const p95 = a[Math.min(a.length - 1, Math.floor(0.95 * (a.length - 1)))] ?? 0;
  return Math.max(2, p95);
}

export function velocityHex(v: number, scale: number): string {
  const t = Math.max(-1, Math.min(1, v / scale));
  const end = t < 0 ? NEG : POS;
  const k = Math.abs(t);
  const c = MID.map((m, i) => Math.round(m + (end[i]! - m) * k));
  return `#${c.map((x) => x.toString(16).padStart(2, '0')).join('')}`;
}

export function velocityText(v: number): string {
  return `${v > 0 ? '+' : v < 0 ? '−' : '±'}${Math.abs(v).toFixed(1)} mm/yr`;
}

/** The fastest-moving points first (by |velocity|). */
export function fastest<T extends Pick<InsarPoint, 'mean_velocity'>>(points: T[], n: number): T[] {
  return [...points]
    .sort((a, b) => Math.abs(b.mean_velocity) - Math.abs(a.mean_velocity))
    .slice(0, n);
}
