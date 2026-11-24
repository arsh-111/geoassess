import { describe, expect, it } from 'vitest';
import { alignLevels } from './levels';
import { statusFromZ } from '../viewer3d/colors';

describe('alignLevels', () => {
  it('aligns by day and carries values forward over gaps', () => {
    const ts = [
      '2026-01-01T00:00:00Z',
      '2026-01-02T00:00:00Z',
      '2026-01-03T00:00:00Z',
      '2026-01-04T00:00:00Z',
    ];
    const series = {
      sensor_code: 'RL-01',
      unit: 'm',
      freq: 'D' as const,
      timestamps: ['2026-01-02T00:00:00Z', '2026-01-04T00:00:00Z'],
      values: [101, null],
    };
    expect(alignLevels(ts, series)).toEqual([101, 101, 101, 101]);
    expect(alignLevels(ts, undefined)).toEqual([null, null, null, null]);
  });
});

describe('statusFromZ', () => {
  it('buckets residual z', () => {
    expect(statusFromZ(0.5)).toBe('OK');
    expect(statusFromZ(-2.5)).toBe('WATCH');
    expect(statusFromZ(3.2)).toBe('ALERT');
    expect(statusFromZ(null)).toBe('UNKNOWN');
  });
});

describe('triangulate', () => {
  it('triangulates convex and concave outlines in either winding', async () => {
    const { triangulate } = await import('../viewer3d/triangulate');
    const square: [number, number][] = [
      [0, 0],
      [10, 0],
      [10, 10],
      [0, 10],
    ];
    expect(triangulate(square)).toHaveLength(6);
    expect(triangulate([...square].reverse())).toHaveLength(6);
    const ell: [number, number][] = [
      [0, 0],
      [20, 0],
      [20, 10],
      [10, 10],
      [10, 20],
      [0, 20],
    ];
    expect(triangulate(ell)).toHaveLength(12);
  });
});

describe('fit policy', () => {
  it('fits on open, refits once when sensors arrive late, never after user input', async () => {
    const { initialFitState, shouldFit } = await import('../viewer3d/fitPolicy');
    const m1 = {};
    const s = initialFitState<object>();
    expect(shouldFit(s, m1, false)).toBe(true); // open, no sensors yet
    expect(shouldFit(s, m1, false)).toBe(false);
    expect(shouldFit(s, m1, true)).toBe(true); // sensors arrived -> refit once
    expect(shouldFit(s, m1, true)).toBe(false); // add/delete later: no camera jump

    const late = initialFitState<object>();
    expect(shouldFit(late, m1, false)).toBe(true);
    late.userMoved = true;
    expect(shouldFit(late, m1, true)).toBe(false); // user already moved the camera

    const m2 = {};
    expect(shouldFit(late, m2, true)).toBe(true); // new model resets
    expect(shouldFit(late, m2, true)).toBe(false);
  });
});
