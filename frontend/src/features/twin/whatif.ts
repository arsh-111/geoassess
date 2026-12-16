import type { Driver, DriverAdjustment, WhatIfRequest, WhatIfResult } from '../../api/types';

/** Pure helpers of the What-if panel: form defaults, validation and the result headline. */

export type Mode = DriverAdjustment['mode'];

export interface WhatIfForm {
  driver: Driver | '';
  mode: Mode;
  value: string;
  ramp: boolean;
  days: string;
}

export const DRIVER_UNIT: Record<string, string> = {
  water_level: 'm',
  rainfall: 'mm/h',
  temperature: '°C',
  excavation: 'm',
  traffic: 'movements/h',
  barometric_pressure: 'kPa',
};

/** A sensible first scenario per driver (reservoir +2 m, rain doubled, +5 °C …). */
const DEFAULTS: Record<string, { mode: Mode; value: string }> = {
  water_level: { mode: 'offset', value: '2' },
  rainfall: { mode: 'scale', value: '2' },
  temperature: { mode: 'offset', value: '5' },
  excavation: { mode: 'offset', value: '5' },
  traffic: { mode: 'scale', value: '1.5' },
  barometric_pressure: { mode: 'offset', value: '1' },
};

export function defaultForm(drivers: Driver[]): WhatIfForm {
  const driver = drivers.includes('water_level') ? 'water_level' : (drivers[0] ?? '');
  const d = DEFAULTS[driver] ?? { mode: 'offset' as Mode, value: '1' };
  return { driver, mode: d.mode, value: d.value, ramp: true, days: '30' };
}

export function withDriver(form: WhatIfForm, driver: Driver): WhatIfForm {
  const d = DEFAULTS[driver] ?? { mode: form.mode, value: form.value };
  return { ...form, driver, mode: d.mode, value: d.value };
}

export const MODE_LABEL: Record<Mode, string> = {
  offset: 'Add',
  scale: 'Multiply by',
  set: 'Set to',
};

export interface Validated {
  errors: Partial<Record<'driver' | 'value' | 'days', string>>;
  body: WhatIfRequest | null;
}

export function validate(form: WhatIfForm): Validated {
  const errors: Validated['errors'] = {};
  const value = Number(form.value);
  const days = Number(form.days);
  if (!form.driver) errors.driver = 'Choose a driver';
  if (form.value.trim() === '' || !Number.isFinite(value)) errors.value = 'Enter a number';
  else if (form.mode === 'scale' && value < 0) errors.value = 'A factor cannot be negative';
  if (!Number.isInteger(days) || days < 1 || days > 365) errors.days = 'Whole days, 1 to 365';
  if (Object.keys(errors).length || !form.driver) return { errors, body: null };
  return {
    errors,
    body: {
      adjustments: [{ driver: form.driver, mode: form.mode, value, ramp: form.ramp }],
      days,
    },
  };
}

/** "After 30 days: 412.3 kPa (unchanged drivers 405.1 kPa, +7.2 kPa)". */
export function headline(r: WhatIfResult, digits = 2): string {
  const last = r.points[r.points.length - 1];
  if (!last) return 'No prediction.';
  const d = last.scenario - last.baseline;
  const sign = d > 0 ? '+' : d < 0 ? '−' : '±';
  const u = r.unit ? ` ${r.unit}` : '';
  return (
    `After ${r.days} day${r.days === 1 ? '' : 's'}: ${last.scenario.toFixed(digits)}${u} ` +
    `(drivers unchanged ${last.baseline.toFixed(digits)}${u}, ${sign}${Math.abs(d).toFixed(digits)}${u}); ` +
    `${Math.round(r.coverage * 100)} % interval ${last.lower.toFixed(digits)} to ${last.upper.toFixed(digits)}${u}.`
  );
}
