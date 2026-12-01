// v0.6 reduction-layer mock data typed from the generated contract: a traversing
// inclinometer (IP-01, 60 depths, monthly surveys, slip at ~12.5 m) and a vibrating-wire
// piezometer (VW-01, digits, a probe swap with a new calibration certificate, a logger gap,
// monthly manual readings).
import type {
  Calibration,
  InclinometerProfile,
  ManualReading,
  Provenance,
  ReadingLayer,
  ReducedSurvey,
  Sensor,
  Series,
} from '../api/types';
import { DATA_END, DATA_START, DAYS, driverSeries, rng, timestamps } from './fixtures';

const DAY_MS = 86_400_000;
export const REDUCTION_VERSION = '0.6.0';
const COMPUTED_AT = new Date(DATA_END + 3_600_000).toISOString();
const iso = (ms: number) => new Date(ms).toISOString();
const r2 = (v: number) => Math.round(v * 100) / 100;

// ------------------------------------------------------------------ IP-01 profile
export const IP_INTERVAL_M = 0.5;
export const IP_DEPTHS = Array.from({ length: 60 }, (_, i) => r2((i + 1) * IP_INTERVAL_M));
export const IP_SLIP_DEPTH_M = 12.5;
const IP_AZIMUTH = (30 * Math.PI) / 180;
/** Survey days since DATA_START: monthly, the first is the baseline. */
const SURVEY_DAYS = Array.from({ length: 12 }, (_, k) => Math.min(DAYS - 1, k * 30 + 4));
const CHECKSUM_SURVEY = 7;
const BIAS_SURVEY = 4;

/** Slip displacement (mm) at day d: slow creep that accelerates in the last months. */
function slipMm(d: number) {
  return 0.035 * d + 1.6e-7 * d ** 3;
}

function buildSurveys(): ReducedSurvey[] {
  const r = rng(4242);
  const noise = () => (r() - 0.5) * 0.08;
  return SURVEY_DAYS.map((day, k) => {
    const D = k === 0 ? 0 : slipMm(day - SURVEY_DAYS[0]!);
    // Incremental displacement per interval, concentrated around the slip surface.
    const w = IP_DEPTHS.map((z) => Math.exp(-(((z - IP_SLIP_DEPTH_M) / 0.45) ** 2)));
    const wSum = w.reduce((a, b) => a + b, 0);
    const shallow = (z: number) => (z < IP_SLIP_DEPTH_M ? 0.002 * D * (1 - z / 12) : 0);
    const incA = IP_DEPTHS.map((z, i) =>
      k === 0 ? 0 : r2(((D * w[i]!) / wSum) * Math.cos(IP_AZIMUTH) + shallow(z) + noise()),
    );
    const incB = IP_DEPTHS.map((z, i) =>
      k === 0 ? 0 : r2(((D * w[i]!) / wSum) * Math.sin(IP_AZIMUTH) + shallow(z) * 0.5 + noise()),
    );
    const cum = (inc: number[]) => {
      const out = new Array<number>(inc.length);
      let s = 0;
      for (let i = inc.length - 1; i >= 0; i -= 1) {
        s += inc[i]!;
        out[i] = r2(s);
      }
      return out;
    };
    const cumA = cum(incA);
    const cumB = cum(incB);
    const csA = IP_DEPTHS.map((_, i) =>
      r2(24 + (r() - 0.5) * 4 + (k === CHECKSUM_SURVEY && i >= 20 && i <= 23 ? 60 : 0)),
    );
    const csB = IP_DEPTHS.map(() => r2(-18 + (r() - 0.5) * 4));
    const flags: string[] = [];
    const corrections: Record<string, number> = {};
    if (k === CHECKSUM_SURVEY) flags.push('checksum_outlier');
    if (k === BIAS_SURVEY) {
      flags.push('bias_shift_corrected');
      corrections.bias_shift_a = 0.012;
      corrections.bias_shift_b = -0.004;
    }
    return {
      timestamp: iso(DATA_START + day * DAY_MS),
      probe_serial: k < 9 ? 'GK-604-1187' : 'GK-604-2210',
      checksum_a: csA,
      checksum_b: csB,
      incremental_a: incA,
      incremental_b: incB,
      cumulative_a: cumA,
      cumulative_b: cumB,
      resultant: cumA.map((a, i) => r2(Math.hypot(a, cumB[i]!))),
      azimuth_deg: cumA.map((a, i) => r2(((Math.atan2(cumB[i]!, a) * 180) / Math.PI + 360) % 360)),
      corrections,
      flags,
    };
  });
}

function shearDisp(s: ReducedSurvey, i: number) {
  return Math.hypot(s.incremental_a[i] ?? 0, s.incremental_b[i] ?? 0);
}

export function buildProfile(code: string, maxSurveys = 12): InclinometerProfile {
  const all = buildSurveys();
  const surveys = all.slice(-Math.max(1, maxSurveys));
  const latest = all[all.length - 1]!;
  let peak = 0;
  latest.incremental_a.forEach((_, i) => {
    if (shearDisp(latest, i) > shearDisp(latest, peak)) peak = i;
  });
  const prev = all[all.length - 3]!;
  const days = (Date.parse(latest.timestamp) - Date.parse(prev.timestamp)) / DAY_MS;
  const since = all.find((s) => shearDisp(s, peak) > 1);
  return {
    sensor_code: code,
    interval_m: IP_INTERVAL_M,
    depths: IP_DEPTHS,
    baseline_timestamp: all[0]!.timestamp,
    surveys,
    shear_zone: {
      depth_m: IP_DEPTHS[peak]!,
      depth_uncertainty_m: IP_INTERVAL_M,
      displacement_mm: r2(shearDisp(latest, peak)),
      rate_mm_per_day: r2((shearDisp(latest, peak) - shearDisp(prev, peak)) / days),
      since: since?.timestamp ?? null,
    },
    provenance: {
      layer: 'reduced',
      method: 'inclinometer_traversing+bias_shift+checksum',
      version: REDUCTION_VERSION,
      parameters: {
        interval_m: IP_INTERVAL_M,
        instrument_constant_K: 25000,
        fixed_end: 'bottom',
        stable_section_m: [26, 30],
        rotation_deg: 0,
      },
      computed_at: COMPUTED_AT,
      inputs: ['GK-604-1187', 'GK-604-2210'],
      notes: [
        'Survey 2026-04 bias shift corrected on the stable section 26-30 m.',
        'Checksum outliers are flagged, not corrected.',
      ],
    },
  };
}

/** Daily shear-zone displacement series of IP-01 (surveys resampled, gap-aware). */
function profileSeries(s: Sensor, layer: ReadingLayer): Series {
  const all = buildSurveys();
  const peak = IP_DEPTHS.indexOf(IP_SLIP_DEPTH_M);
  const pts = all.map((sv) => [Date.parse(sv.timestamp), shearDisp(sv, peak)] as const);
  const ts = timestamps();
  const MAX_GAP_DAYS = 45;
  const values = ts.map((t) => {
    const ms = Date.parse(t);
    const j = pts.findIndex(([pt]) => pt >= ms);
    if (j === 0) return ms === pts[0]![0] ? r2(pts[0]![1]) : null;
    if (j < 0) return null; // after the last survey: no extrapolation
    const [t0, v0] = pts[j - 1]!;
    const [t1, v1] = pts[j]!;
    if (layer === 'raw') return ms === t1 ? r2(v1) : null;
    return r2(v0 + ((v1 - v0) * (ms - t0)) / (t1 - t0));
  });
  // Before the first and after the last survey there is nothing to resample from.
  const gap_mask = values.map((v) => layer === 'reduced' && v === null);
  return {
    sensor_code: s.code,
    unit: 'mm',
    freq: 'D',
    timestamps: ts,
    values,
    expected: null,
    layer,
    gap_mask,
    provenance: {
      layer,
      method:
        layer === 'raw' ? 'shear_zone_displacement' : 'shear_zone_displacement+irregular_resample',
      version: REDUCTION_VERSION,
      parameters: {
        shear_zone_depth_m: IP_SLIP_DEPTH_M,
        max_gap_days: MAX_GAP_DAYS,
        interpolation: 'time-weighted linear within max_gap only',
      },
      computed_at: COMPUTED_AT,
      inputs: [`${s.code} surveys`],
      notes: [],
    },
  };
}

// ------------------------------------------------------------------ VW-01 piezometer
export const VW_SWAP_DAY = 200;
const GAP = [120, 131] as const; // logger outage (inclusive days)
const CERT_1: Omit<Calibration, 'id' | 'sensor_code' | 'created_at'> = {
  serial: 'VW-4411',
  method: 'polynomial',
  coefficients: [2.0e-7, -0.0525, 455],
  zero_reading: null,
  thermal_factor: 0.12,
  zero_temperature_c: 9.5,
  zero_barometric_kpa: 101.3,
  valid_from: iso(DATA_START - 30 * DAY_MS),
  valid_to: iso(DATA_START + VW_SWAP_DAY * DAY_MS),
  source: 'Certificate GK-4500 #VW-4411 (2025-09)',
};
const CERT_2: Omit<Calibration, 'id' | 'sensor_code' | 'created_at'> = {
  serial: 'VW-5120',
  method: 'polynomial',
  coefficients: [2.1e-7, -0.0531, 470],
  zero_reading: null,
  thermal_factor: 0.11,
  zero_temperature_c: 10.1,
  zero_barometric_kpa: 101.1,
  valid_from: iso(DATA_START + VW_SWAP_DAY * DAY_MS),
  valid_to: null,
  source: 'Certificate GK-4500 #VW-5120 (probe swap)',
};

export function seedCalibrations(code: string): Calibration[] {
  if (!code.startsWith('VW')) return [];
  return [CERT_1, CERT_2].map((c, i) => ({
    ...c,
    id: `cal-${code}-${i + 1}`,
    sensor_code: code,
    created_at: c.valid_from,
  }));
}

/** True pore pressure (kPa) at day i. */
function vwPressure(i: number) {
  return 48 + 6 * Math.sin((2 * Math.PI * (i - 30)) / 365) + 0.01 * i;
}

/** Digits R from pressure P by inverting P = A R^2 + B R + C (root near 8000 digits). */
function digitsFor(P: number, [A, B, C]: number[]) {
  const disc = B! * B! - 4 * A! * (C! - P);
  return (-B! - Math.sqrt(disc)) / (2 * A!);
}

function vwSeries(s: Sensor, layer: ReadingLayer, cals: Calibration[]): Series {
  const ts = timestamps();
  const temp = driverSeries('temperature', 9);
  const baro = driverSeries('barometric_pressure', 11);
  const r = rng(808);
  const gap_mask = ts.map((_, i) => i >= GAP[0] && i <= GAP[1]);
  const certAt = (ms: number) =>
    cals.find(
      (c) => Date.parse(c.valid_from) <= ms && (!c.valid_to || ms < Date.parse(c.valid_to)),
    );
  const values = ts.map((t, i) => {
    if (gap_mask[i]) return null;
    const P = vwPressure(i) + (r() - 0.5) * 0.4;
    const cert = certAt(Date.parse(t));
    if (!cert) return null;
    // Gauge reads what the calibration would turn back into P after thermal + barometric terms.
    const T = (temp[i] ?? 10) * 0.3 + 7;
    const Bp = baro[i] ?? 101.3;
    const pGauge =
      P -
      (cert.thermal_factor ?? 0) * (T - (cert.zero_temperature_c ?? T)) +
      (Bp - (cert.zero_barometric_kpa ?? Bp));
    if (layer === 'raw') return Math.round(digitsFor(pGauge, cert.coefficients) * 10) / 10;
    return r2(P);
  });
  const expected = layer === 'reduced' ? ts.map((_, i) => r2(vwPressure(i))) : null;
  const provenance: Provenance =
    layer === 'raw'
      ? {
          layer: 'raw',
          method: 'identity',
          version: REDUCTION_VERSION,
          parameters: { unit: 'digits', digits: 'f^2 / 1000' },
          computed_at: COMPUTED_AT,
          inputs: [],
          notes: ['Stored readings, never modified.'],
        }
      : {
          layer: 'reduced',
          method: 'vw_polynomial+thermal+barometric',
          version: REDUCTION_VERSION,
          parameters: {
            calibration: 'certificate valid at each timestamp',
            thermal: 'P += K (T - T0)',
            barometric: 'P -= (B - B0), unvented gauge',
            max_gap_days: 3,
          },
          computed_at: COMPUTED_AT,
          inputs: [...cals.map((c) => `calibration ${c.serial} (${c.id})`), 'BP-01 barometer'],
          notes: [
            `Probe swap on ${iso(DATA_START + VW_SWAP_DAY * DAY_MS).slice(0, 10)}: new certificate.`,
          ],
        };
  return {
    sensor_code: s.code,
    unit: layer === 'raw' ? 'digits' : 'kPa',
    freq: 'D',
    timestamps: ts,
    values,
    expected,
    layer,
    provenance,
    gap_mask,
  };
}

/** Monthly hand-taken readings of VW-01 with a readout box (reader, probe, notes). */
export function seedManualReadings(code: string): ManualReading[] {
  if (!code.startsWith('VW')) return [];
  const r = rng(77);
  const out: ManualReading[] = [];
  for (let d = 15; d < DAYS; d += 30) {
    if (d >= GAP[0] && d <= GAP[1]) continue;
    out.push({
      timestamp: iso(DATA_START + d * DAY_MS + 10 * 3_600_000),
      value: r2(vwPressure(d) + (r() - 0.5) * 0.8),
      reader_id: d % 60 === 15 ? 'J. Okafor' : 'M. Lindqvist',
      probe_serial: d < VW_SWAP_DAY ? 'VW-4411' : 'VW-5120',
      notes:
        d === 225
          ? 'First manual check after the probe swap'
          : d === 135
            ? 'Logger back online after the outage'
            : null,
    });
  }
  return out;
}

/** Readings of a reduction-layer sensor, or null for an ordinary scalar sensor. */
export function reductionSeries(
  s: Sensor,
  layer: ReadingLayer,
  cals: Calibration[],
): Series | null {
  if (s.data_type === 'profile') return profileSeries(s, layer);
  if (s.data_type === 'vibrating_wire') return vwSeries(s, layer, cals);
  return null;
}

/** Provenance of an ordinary scalar series (raw == reduced). */
export function identityProvenance(layer: ReadingLayer): Provenance {
  return {
    layer,
    method: 'identity',
    version: REDUCTION_VERSION,
    parameters: {},
    computed_at: COMPUTED_AT,
    inputs: [],
    notes: [],
  };
}
