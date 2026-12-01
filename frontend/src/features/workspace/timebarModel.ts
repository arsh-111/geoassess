import type { Driver } from '../../api/types';

export const DRIVER_LABEL: Record<Driver, string> = {
  rainfall: 'Rainfall',
  water_level: 'Water level',
  temperature: 'Temperature',
  excavation: 'Excavation depth',
  traffic: 'Traffic',
  barometric_pressure: 'Barometric pressure',
};
/** Fallback units when the asset has no driver sensor carrying one. */
export const DRIVER_UNIT: Record<Driver, string> = {
  rainfall: 'mm/d',
  water_level: 'm',
  temperature: '°C',
  excavation: 'm',
  traffic: 'per day',
  barometric_pressure: 'kPa',
};

const KEY = (assetId: string) => `sensorsense:timebar-driver:${assetId}`;
function readDriver(assetId: string): string | null {
  try {
    return localStorage.getItem(KEY(assetId));
  } catch {
    return null;
  }
}
export function saveDriver(assetId: string, d: Driver) {
  try {
    localStorage.setItem(KEY(assetId), d);
  } catch {
    /* private mode: not remembered */
  }
}

/** Default driver: remembered choice, else water level, else the first available. */
export function initialDriver(assetId: string, available: Driver[]): Driver | undefined {
  const saved = readDriver(assetId);
  if (saved && available.includes(saved as Driver)) return saved as Driver;
  return available.includes('water_level') ? 'water_level' : available[0];
}

const MONTH = new Intl.DateTimeFormat('en-GB', { month: 'short', timeZone: 'UTC' });
/** Month ticks: index of the first day of each month (quarters only when > 24 months). */
export function monthTicks(timestamps: string[]) {
  const ticks: { i: number; label: string }[] = [];
  let prev = -1;
  timestamps.forEach((t, i) => {
    const d = new Date(t);
    const m = d.getUTCFullYear() * 12 + d.getUTCMonth();
    if (m !== prev) {
      if (prev !== -1 || d.getUTCDate() === 1)
        ticks.push({
          i,
          label:
            d.getUTCMonth() === 0 ? `${MONTH.format(d)} ${d.getUTCFullYear()}` : MONTH.format(d),
        });
      prev = m;
    }
  });
  if (ticks.length > 24)
    return ticks.filter((k) => new Date(timestamps[k.i]!).getUTCMonth() % 3 === 0);
  return ticks;
}
