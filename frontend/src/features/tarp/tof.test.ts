import { describe, expect, it } from 'vitest';
import { buildTof } from '../../mocks/tofFixtures';
import { triggerText } from './escalationText';
import { tofChart } from './tof';

describe('time of failure', () => {
  it('draws each fit line only inside its window, on the observed timestamps', () => {
    const { timestamps, series } = tofChart(buildTof('PR-01'));
    expect(series.map((s) => s.id)).toEqual(['iv', 'fit-7', 'fit-14', 'fit-30']);
    const fit7 = series[1]!.values;
    expect(fit7.length).toBe(timestamps.length);
    expect(fit7.filter((v) => v !== null)).toHaveLength(8); // days -7..0
    expect(fit7.at(-1)).toBeCloseTo(4.8); // 0.4 * 12 at now
  });
  it('describes a tof trigger', () => {
    expect(
      triggerText(
        { kind: 'tof', operator: '<=', threshold: 10, window_days: 14, persistence_hours: 6 },
        'mm',
      ),
    ).toBe('time to failure <= 10.00 days (inverse velocity over 14.00 days) for 6.00 h');
  });
});
