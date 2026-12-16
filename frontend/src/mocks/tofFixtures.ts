import type { TimeOfFailure } from '../api/types';

/** Mock inverse-velocity result (dev / tests only): a clean Fukuzono trend, failure in ~12 d. */
const NOW = Date.UTC(2026, 9, 1);
const DAY = 86_400_000;

export function buildTof(code: string): TimeOfFailure {
  const iso = (ms: number) => new Date(ms).toISOString();
  const iv = (d: number) => 0.4 * (12 - d); // d = days relative to now; zero at +12 d
  const series = Array.from({ length: 31 }, (_, k) => {
    const d = k - 30;
    return { t: iso(NOW + d * DAY), inverse_velocity: iv(d) };
  });
  const windows = [7, 14, 30].map((w) => ({
    window_days: w,
    smoothing_days: Math.max(1, w / 3),
    status: 'accelerating' as const,
    predicted_failure: iso(NOW + 12 * DAY),
    days_to_failure: 12,
    r2: 0.97,
    slope: -0.4,
    n_points: w * 24,
    fit_line: [
      { t: iso(NOW - w * DAY), inverse_velocity: iv(-w) },
      { t: iso(NOW), inverse_velocity: iv(0) },
    ],
  }));
  return {
    sensor_code: code,
    method: 'inverse_velocity',
    as_of: iso(NOW),
    windows,
    spread_days: 0,
    series,
    caveats: [
      'The prediction depends on the fit window: compare the windows, do not pick the convenient one.',
      'Use it to support a TARP decision, never as a guarantee of the failure time.',
    ],
  };
}
