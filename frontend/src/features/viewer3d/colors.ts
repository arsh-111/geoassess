import type { Sensor, Status } from '../../api/types';

/** Status tokens (kept in sync with theme.css) as hex for Cesium. */
export const STATUS_HEX: Record<Status, string> = {
  OK: '#0ca30c',
  WATCH: '#fab219',
  ALERT: '#d03b3b',
  UNKNOWN: '#8a9099',
};
export const DRIVER_HEX = '#4c8dff';

/** Residual z on a day -> status bucket (|z| < 2 OK, < 3 WATCH, else ALERT). */
export function statusFromZ(z: number | null | undefined): Status {
  if (z === null || z === undefined || !Number.isFinite(z)) return 'UNKNOWN';
  const a = Math.abs(z);
  if (a < 2) return 'OK';
  if (a < 3) return 'WATCH';
  return 'ALERT';
}

export function cssVar(name: string, fallback: string) {
  if (typeof document === 'undefined') return fallback;
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || fallback;
}

/** Day status of a sensor: residual z on the selected day; drivers get a neutral colour. */
export function dayStatus(sensor: Sensor, z: (number | null)[] | undefined, day: number) {
  if (sensor.role === 'driver') return 'DRIVER' as const;
  if (!z) return sensor.status;
  return statusFromZ(z[day]);
}
