import type { InsarLayer, InsarPointDetail } from '../api/types';

/**
 * Mock InSAR layer (dev / tests only; illustrative values, not EGMS data): a 6 x 6 grid of
 * points around the dam, the downstream ones subsiding a little faster.
 */
export const INSAR_ASSET = 'alpine-dam';
const DATES = Array.from({ length: 30 }, (_, k) => {
  const d = new Date(Date.UTC(2023, 0, 1) + k * 12 * 86_400_000);
  return d.toISOString().slice(0, 10);
});

export function buildInsar(assetId: string): InsarLayer {
  if (assetId !== INSAR_ASSET) return { asset_id: assetId, points: [], velocity_unit: 'mm/year' };
  const points = [];
  for (let i = 0; i < 6; i++) {
    for (let j = 0; j < 6; j++) {
      const v = -0.5 - 0.6 * j + 0.2 * Math.sin(i);
      points.push({
        pid: `EG${i}${j}`,
        position: { east: -150 + 60 * i, north: -150 + 60 * j, up: 0 },
        latitude: 46.5 + j * 0.0005,
        longitude: 8.1 + i * 0.0008,
        mean_velocity: Math.round(v * 100) / 100,
        velocity_std: 0.3,
        coherence: 0.9 - 0.02 * j,
        n_epochs: DATES.length,
        first: DATES[0]!,
        last: DATES[DATES.length - 1]!,
      });
    }
  }
  return {
    asset_id: assetId,
    product: 'mock ortho vertical',
    source_ref: 'mock data',
    velocity_unit: 'mm/year',
    points,
  };
}

export function buildInsarPoint(assetId: string, pid: string): InsarPointDetail | null {
  const p = buildInsar(assetId).points.find((x) => x.pid === pid);
  if (!p) return null;
  return {
    point: p,
    product: 'mock ortho vertical',
    series: DATES.map((date, k) => ({
      date,
      value: Math.round(((p.mean_velocity * k * 12) / 365.25) * 100) / 100,
    })),
    nearest_instruments: [
      { code: 'PZ-01', kind: 'piezometer', distance_m: 42 },
      { code: 'IN-01', kind: 'inclinometer', distance_m: 77 },
    ],
  };
}
