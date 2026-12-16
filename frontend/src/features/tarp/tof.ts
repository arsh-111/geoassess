import type { TimeOfFailure } from '../../api/types';
import { fmt, type TsSeries } from '../../components/viz';

/** Observed inverse velocity plus each window's fitted line, on the observed timestamps. */
export function tofChart(r: TimeOfFailure): { timestamps: string[]; series: TsSeries[] } {
  const obs = r.series ?? [];
  const timestamps = obs.map((p) => p.t);
  const ms = timestamps.map((t) => Date.parse(t));
  const series: TsSeries[] = [
    { id: 'iv', label: 'Inverse velocity', values: obs.map((p) => p.inverse_velocity) },
  ];
  for (const w of r.windows) {
    const [a, b] = w.fit_line ?? [];
    if (!a || !b) continue;
    const ta = Date.parse(a.t);
    const tb = Date.parse(b.t);
    series.push({
      id: `fit-${w.window_days}`,
      label: `${fmt(w.window_days)}-day fit`,
      role: 'secondary',
      values: ms.map((t) =>
        t < ta || t > tb || tb === ta
          ? null
          : a.inverse_velocity + ((b.inverse_velocity - a.inverse_velocity) * (t - ta)) / (tb - ta),
      ),
    });
  }
  return { timestamps, series };
}
