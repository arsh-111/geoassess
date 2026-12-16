import { describe, expect, it } from 'vitest';
import { fastest, velocityHex, velocityScale, velocityText } from './insar';

describe('insar helpers', () => {
  it('scale is the p95 of |v| with a 2 mm/yr floor', () => {
    expect(velocityScale([])).toBe(2);
    expect(velocityScale([{ mean_velocity: 0.5 }])).toBe(2);
    const pts = Array.from({ length: 101 }, (_, i) => ({ mean_velocity: -i / 10 }));
    expect(velocityScale(pts)).toBeCloseTo(9.5);
  });
  it('colours: grey at 0, saturated and clamped at the ends', () => {
    expect(velocityHex(0, 5)).toBe('#969ca3');
    expect(velocityHex(-5, 5)).toBe('#d03b3b');
    expect(velocityHex(-50, 5)).toBe('#d03b3b');
    expect(velocityHex(9, 5)).toBe('#2f6fd0');
  });
  it('text and fastest ordering', () => {
    expect(velocityText(-3.21)).toBe('−3.2 mm/yr');
    expect(velocityText(1)).toBe('+1.0 mm/yr');
    const f = fastest([{ mean_velocity: 1 }, { mean_velocity: -4 }, { mean_velocity: 2 }], 2);
    expect(f.map((p) => p.mean_velocity)).toEqual([-4, 2]);
  });
});
