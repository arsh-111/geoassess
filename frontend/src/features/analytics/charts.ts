import { useMemo } from 'react';
import type { AlertTimeline, Series } from '../../api/types';
import {
  robustSigma,
  type TimeSeriesChartProps,
  type TsAlert,
  type TsEvent,
  type TsSeries,
} from '../../components/viz';

export const shortDate = (iso: string) => iso.slice(0, 10);

/** Width of the "typical scatter" band around the expectation, in robust sigmas. */
export const BAND_SIGMAS = 2;

export type ReadingChartProps = Pick<
  TimeSeriesChartProps,
  'timestamps' | 'series' | 'unit' | 'band' | 'residual' | 'outsideOf' | 'alerts' | 'events'
>;

/**
 * Props for a "reading vs expected" TimeSeriesChart: measured + expected lines, a band of
 * expected +/- 2 robust sigma of the residuals (frontend-derived: the contract has no
 * interval for readings), days outside it, this sensor's alert episodes, ground-truth
 * incidents naming it and residual changepoints as event markers.
 */
export function readingChartProps(
  r: Series | undefined,
  alerts: AlertTimeline | undefined,
  code: string,
  changepoints: string[] = [],
): ReadingChartProps | null {
  if (!r || !r.timestamps.length) return null;
  const series: TsSeries[] = [
    { id: 'reading', label: 'Reading', values: r.values, role: 'primary' },
  ];
  const expected = r.expected ?? null;
  let band: ReadingChartProps['band'];
  let sigma: number | null = null;
  if (expected) {
    series.push({ id: 'expected', label: 'Expected', values: expected, role: 'expected' });
    sigma = robustSigma(r.values, expected);
    if (sigma)
      band = {
        label: `Typical range (±${BAND_SIGMAS}σ)`,
        low: expected.map((v) => (v === null ? null : v - BAND_SIGMAS * sigma!)),
        high: expected.map((v) => (v === null ? null : v + BAND_SIGMAS * sigma!)),
      };
  }
  const eps: TsAlert[] = (alerts?.episodes ?? [])
    .filter((e) => e.sensor_code === code)
    .map((e) => ({ id: e.id, start: e.start, end: e.end, level: e.level, label: e.title }));
  const events: TsEvent[] = [
    ...(alerts?.events ?? [])
      .filter((e) => e.sensors.length === 0 || e.sensors.includes(code))
      .map((e) => ({ id: e.event_id, at: e.start, label: `${e.event_id}: ${e.description}` })),
    ...changepoints.map((c, i) => ({ id: `cp-${i}`, at: c, label: 'Changepoint in the residual' })),
  ];
  return {
    timestamps: r.timestamps,
    series,
    unit: r.unit,
    band,
    residual: expected ? { of: 'reading', minus: 'expected', sigma } : undefined,
    outsideOf: band ? 'reading' : undefined,
    alerts: eps,
    events,
  };
}

export function useReadingChart(
  r: Series | undefined,
  alerts: AlertTimeline | undefined,
  code: string,
  changepoints?: string[],
) {
  return useMemo(
    () => readingChartProps(r, alerts, code, changepoints),
    [r, alerts, code, changepoints],
  );
}
