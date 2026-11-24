import {
  DRIVERS,
  type Driver,
  type Sensor,
  type SensorCreate,
  type SensorKindInfo,
  type SensorUpdate,
} from '../../api/types';

export const CODE_PATTERN = /^[A-Z]{2,3}-\d{2,3}$/;

export interface SensorFormValues {
  kind: string;
  code: string;
  description: string;
  east: string;
  north: string;
  up: string;
  zone: string;
  drivers: Driver[];
  alertLevel: string;
  dataSource: 'simulated' | 'manual';
}

export type SensorField = keyof SensorFormValues | 'position';
export type SensorErrors = Partial<Record<SensorField, string>>;

function num(v: string): number | null {
  if (v.trim() === '') return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : Number.NaN;
}

/** Mirrors SensorCreate / SensorUpdate constraints of the contract (client-side first pass). */
export function validateSensor(
  v: SensorFormValues,
  mode: 'create' | 'edit',
  existingCodes: string[] = [],
): { errors: SensorErrors; create?: SensorCreate; update?: SensorUpdate } {
  const errors: SensorErrors = {};
  if (mode === 'create') {
    if (!v.kind) errors.kind = 'Choose an instrument kind';
    const code = v.code.trim();
    if (code && !CODE_PATTERN.test(code))
      errors.code = 'Use 2-3 capitals, a dash and 2-3 digits, e.g. PZ-07';
    else if (code && existingCodes.includes(code))
      errors.code = `${code} already exists on this asset`;
  }
  const east = num(v.east);
  const north = num(v.north);
  const up = num(v.up);
  for (const [k, val] of [
    ['east', east],
    ['north', north],
    ['up', up],
  ] as const) {
    if (val === null) errors[k] = 'Required';
    else if (Number.isNaN(val)) errors[k] = 'Must be a number';
  }
  if (v.description.length > 200) errors.description = 'At most 200 characters';
  if (v.zone.length > 40) errors.zone = 'At most 40 characters';
  const alert = num(v.alertLevel);
  if (alert !== null && Number.isNaN(alert)) errors.alertLevel = 'Must be a number';
  if (v.drivers.some((d) => !DRIVERS.includes(d))) errors.drivers = 'Unknown driver';

  if (Object.keys(errors).length) return { errors };
  const position = { east: east as number, north: north as number, up: up as number };
  const common = {
    description: v.description.trim(),
    position,
    zone: v.zone.trim(),
    drivers: v.drivers,
    alert_level: alert,
  };
  if (mode === 'edit') return { errors, update: common };
  return {
    errors,
    create: {
      ...common,
      kind: v.kind,
      code: v.code.trim() || null,
      data_source: v.dataSource,
    },
  };
}

/** Next free code for a kind prefix, e.g. PZ-05. */
export function suggestCode(prefix: string, existing: string[]) {
  for (let n = 1; n < 1000; n += 1) {
    const code = `${prefix}-${String(n).padStart(2, '0')}`;
    if (!existing.includes(code)) return code;
  }
  return '';
}

export function valuesFromSensor(s: Sensor): SensorFormValues {
  return {
    kind: s.kind,
    code: s.code,
    description: s.description,
    east: String(s.position.east),
    north: String(s.position.north),
    up: String(s.position.up),
    zone: s.zone,
    drivers: [...s.drivers],
    alertLevel: s.alert_level === null || s.alert_level === undefined ? '' : String(s.alert_level),
    dataSource: s.data_source,
  };
}

export function emptyValues(
  position: { east: number; north: number; up: number },
  kind?: SensorKindInfo,
  existing: string[] = [],
): SensorFormValues {
  return {
    kind: kind?.kind ?? '',
    code: kind ? suggestCode(kind.prefix, existing) : '',
    description: '',
    east: String(position.east),
    north: String(position.north),
    up: String(position.up),
    zone: '',
    drivers: kind ? [...kind.default_drivers] : [],
    alertLevel: '',
    dataSource: 'simulated',
  };
}

/** Map server field paths (e.g. "position.east", "alert_level") to form fields. */
export function fieldFromServer(path: string): SensorField | null {
  const last = path.split('.').pop() ?? '';
  const map: Record<string, SensorField> = {
    kind: 'kind',
    code: 'code',
    description: 'description',
    east: 'east',
    north: 'north',
    up: 'up',
    position: 'position',
    zone: 'zone',
    drivers: 'drivers',
    alert_level: 'alertLevel',
    data_source: 'dataSource',
  };
  return map[last] ?? null;
}
