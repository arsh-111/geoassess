import type { Driver, LagResult } from '../../api/types';
import type { ForestRow } from '../../components/viz';

export const DRIVER_LABEL: Record<Driver, string> = {
  rainfall: 'Rainfall',
  water_level: 'Water level',
  temperature: 'Temperature',
  excavation: 'Excavation',
  traffic: 'Traffic',
  barometric_pressure: 'Barometric pressure',
};

export const DRIVER_UNIT: Partial<Record<Driver, string>> = {
  rainfall: 'mm',
  water_level: 'm',
  temperature: '°C',
  excavation: 'm',
};

const METHOD_LABEL: Record<string, string> = {
  xcorr: 'Cross-correlation',
  xcorr_prewhitened: 'Cross-corr. (prewhitened)',
  prewhitened_xcorr: 'Cross-corr. (prewhitened)',
  impulse_response: 'Impulse response',
  distributed_lag: 'Distributed lag',
  granger: 'Granger causality',
  dtw: 'Dynamic time warping',
  transfer_function: 'Transfer function',
  mutual_information: 'Mutual information',
};

export const methodLabel = (m: string) =>
  METHOD_LABEL[m] ?? m.replace(/_/g, ' ').replace(/^\w/, (c) => c.toUpperCase());

/** Forest-plot rows from a lag result: one per method, agreeing methods highlighted. */
export function lagRows(lag: LagResult): ForestRow[] {
  return Object.entries(lag.methods).map(([m, v]) => ({
    label: methodLabel(m),
    estimate: Number.isFinite(v.lag_hours) ? v.lag_hours : null,
    low: v.ci_low_hours ?? null,
    high: v.ci_high_hours ?? null,
    highlight: lag.agreeing_methods.includes(m),
    note: lag.agreeing_methods.includes(m) ? 'agrees with consensus' : 'outside consensus',
  }));
}
