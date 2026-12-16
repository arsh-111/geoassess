// Round-4 fixtures: the plain-language layer of the behaviour assessment (summary, findings
// with feature changes, departure matrix, track record), shaped like the output of
// `src/sensorsense/analytics/explain.py` and aligned with a real demo-dam response
// (R-review-14b): hashed `al-<hex>` ids shared across findings, thresholds 4.4-7.7, z clipped
// at +-25, negative leads, `summary.since` = earliest finding start (not the headline date).
// Deterministic for tests and /dev/components.
import type {
  BehaviourAssessment,
  BehaviourFinding,
  BehaviourSummary,
  DepartureMatrix,
  FeatureChange,
  Sensor,
  TrackRecord,
  Verdict,
} from '../api/types';
import { DATA_END, DAYS, rng } from './fixtures';

const DAY_MS = 86_400_000;
const iso = (ms: number) => new Date(ms).toISOString();
const round = (v: number, d = 2) => Math.round(v * 10 ** d) / 10 ** d;
const LONG = new Intl.DateTimeFormat('en-GB', {
  day: '2-digit',
  month: 'short',
  year: 'numeric',
  timeZone: 'UTC',
});
/** Day (from the data start) where the alerting sensor starts to depart. */
export const FINDING_ONSET_DAY = 298;
/** Day the storm-like WATCH finding starts: earlier than the headline finding, as on the real dam. */
const WATCH_ONSET_DAY = 250;
/** Day the single-instrument "first sign" finding starts (later, like GN-01 on the real dam). */
const FIRST_SIGN_DAY = 330;
/** The analysis clips robust z at +-25 (feature changes and departure scores). */
export const Z_CLIP = 25;

/**
 * Deterministic `al-<12 hex>` alert id, shaped like the backend's hashed ids
 * (`analytics/alerts.py::_hid`), so mocks never rely on readable ids.
 */
export function alertId(assetId: string, key: string): string {
  const s = `${assetId}|${key}`;
  let h1 = 0x811c9dc5;
  let h2 = 0x9747b28c;
  for (let i = 0; i < s.length; i += 1) {
    const c = s.charCodeAt(i);
    h1 = Math.imul(h1 ^ c, 16_777_619);
    h2 = Math.imul(h2 ^ c, 0x5bd1e995);
    h2 ^= h2 >>> 15;
  }
  const hex = (h: number) => (h >>> 0).toString(16).padStart(8, '0');
  return `al-${hex(h1)}${hex(h2).slice(0, 4)}`;
}

/** Early-warning id (`ew-<hex>`) of the asset's behaviour warning. */
export const warningId = (assetId: string) => `ew-${alertId(assetId, 'warning').slice(3)}`;

/**
 * The instruments the mock findings are about. Shared by the alert timeline
 * (`buildAlerts`) and the findings so related ids resolve to real episodes.
 */
export function findingCast(resp: Sensor[]) {
  const alertSensor = resp.find((s) => s.status === 'ALERT');
  const watchSensor = resp.find((s) => s.status === 'WATCH');
  const neighbour = alertSensor
    ? (resp.find(
        (s) => s !== alertSensor && s.zone !== alertSensor.zone && s.kind === alertSensor.kind,
      ) ?? resp.find((s) => s !== alertSensor))
    : undefined;
  const firstSign = alertSensor
    ? resp.find(
        (s) => s !== alertSensor && s !== neighbour && s !== watchSensor && s.status === 'OK',
      )
    : undefined;
  // The storm-like WATCH finding (no behaviour episode): the WATCH sensor, else a spare one.
  const stormSensor =
    watchSensor ??
    resp.find((s) => s !== alertSensor && s !== neighbour && s !== firstSign && s.status === 'OK');
  return { alertSensor, watchSensor, stormSensor, neighbour, firstSign };
}

/**
 * Alert-episode keys (hashed with `alertId`) that `buildAlerts` creates for the findings:
 * the behaviour episode is SHARED by the headline finding and the single-instrument
 * "first sign" finding (as al-3dcf51e14f5c is on the real dam), the WATCH finding has no
 * behaviour episode at all, and the neighbour's health episode is already acknowledged by
 * someone else.
 */
export const EPISODE_KEY = {
  behaviour: 'behaviour:1',
  mspc: 'mspc:1',
  self: 'self:1',
  watch: (code: string) => `${code}:watch`,
  alert: (code: string) => `${code}:alert`,
  neighbourWatch: (code: string) => `${code}:watch-nb`,
  firstSignAlert: (code: string) => `${code}:alert-first`,
  quality: (code: string) => `${code}:quality`,
  hist: (code: string, i: number) => `${code}:hist-${i}`,
};

/**
 * Summary, findings, departure matrix and track record for a mock asset. The alerting
 * sensor's finding links the alert ids produced by `buildAlerts`, so verdicts can be posted
 * against the mock alert store. `verdicts` (recorded via the ack endpoint) turn a track record
 * without ground truth into one "based on your verdicts".
 */
export function buildExplanations(
  assetId: string,
  resp: Sensor[],
  windows: string[],
  windowDays: number,
  verdicts: Verdict[] = [],
): Pick<BehaviourAssessment, 'summary' | 'findings' | 'departure' | 'track_record'> {
  const start = DATA_END - (DAYS - 1) * DAY_MS;
  const r = rng(assetId.length * 104_729 + 17);
  const { alertSensor, watchSensor, stormSensor, neighbour, firstSign } = findingCast(resp);
  const id = (key: string) => alertId(assetId, key);
  const onsetMs = start + FINDING_ONSET_DAY * DAY_MS;
  // Per-asset quantile threshold of the reference scores: 4.4-7.7 on the real assets.
  const threshold = round(4.4 + (assetId.length % 7) * 0.55, 3);

  // ---- departure matrix (robust z per sensor and window)
  const scores = resp.map((s) =>
    windows.map((w, j) => {
      const endDay = (Date.parse(w) - start) / DAY_MS;
      if (j % 11 === 7 && s === resp[1]) return null; // reconstructed window: not scored
      const blip = j % 9 === 3 && s === resp[resp.length - 1] ? 1.2 : 0;
      const base = 0.24 + r() * 2.4 + blip * 2;
      // Departures grow fast and saturate at the analysis clip (real dam: max 25.0).
      const grow = (onsetDay: number, perWindow: number) =>
        Math.max(0, (endDay - onsetDay) / windowDays) * perWindow;
      let ramp = 0;
      if (s === alertSensor) ramp = grow(FINDING_ONSET_DAY, 6);
      else if (s === neighbour) ramp = grow(FINDING_ONSET_DAY + 10, 4);
      else if (s === stormSensor) ramp = grow(WATCH_ONSET_DAY, 2.5);
      else if (s === firstSign) ramp = grow(FIRST_SIGN_DAY, 5);
      return round(Math.min(Z_CLIP, base + ramp));
    }),
  );
  const departure: DepartureMatrix = {
    sensors: resp.map((s) => s.code),
    zones: resp.map((s) => s.zone),
    scores,
    threshold,
  };

  // ---- findings (ordered like the real backend: instrument count before confidence)
  const findings: BehaviourFinding[] = [];
  const behaviourEp = id(EPISODE_KEY.behaviour);
  if (alertSensor) {
    const a = alertSensor;
    const nb = neighbour;
    const hydraulic = a.kind === 'piezometer' && a.drivers.includes('water_level');
    const zone = nb?.zone ?? a.zone;
    const changes: FeatureChange[] = [
      {
        sensor_code: a.code,
        feature: 'trend',
        driver: null,
        label: 'Trend of the unexplained part',
        before: 0.1,
        after: 6.4,
        unit: `${a.unit}/month`,
        z: Z_CLIP,
      },
      {
        sensor_code: a.code,
        feature: 'driver_correlation',
        driver: hydraulic ? 'water_level' : (a.drivers[0] ?? null),
        label: hydraulic ? 'Correlation with water level' : 'Correlation with its driver',
        before: 0.98,
        after: -0.35,
        unit: '',
        z: -Z_CLIP,
      },
    ];
    if (nb)
      changes.push(
        {
          sensor_code: nb.code,
          feature: 'level',
          driver: null,
          label: 'Level vs load-based expectation',
          before: -0.8,
          after: 9.94,
          unit: nb.unit,
          z: 15.72,
        },
        {
          sensor_code: nb.code,
          feature: 'driver_sensitivity',
          driver: hydraulic ? 'water_level' : (nb.drivers[0] ?? null),
          label: hydraulic ? 'Response to water level (13 d later)' : 'Response to its driver',
          before: 2.33,
          after: 4.63,
          unit: hydraulic ? `${nb.unit}/m` : nb.unit,
          z: 12.38,
        },
      );
    const date = LONG.format(onsetMs);
    findings.push({
      id: `bf-${alertId(assetId, 'finding-1').slice(3)}`,
      level: 'ALERT',
      zone,
      sensors: nb ? [a.code, nb.code] : [a.code],
      started: iso(onsetMs),
      headline: hydraulic
        ? `${zone}: seepage and ${a.code} rising, no longer following reservoir level since ${date}`
        : `${zone}: ${a.code} rising without a load cause${nb ? ` and ${nb.code} above its expectation` : ''} since ${date}`,
      changes,
      confidence: 'medium',
      confidence_reasons: [
        nb
          ? `+ 2 instruments of ${new Set([a.kind, nb.kind]).size} kind(s) departed within 30 days`
          : '+ one instrument, strongly departed',
        '+ persistent: 5 consecutive weekly windows (~35 days)',
        `+ MSPC (asset-level PCA) out of control from ${iso(onsetMs + 9 * DAY_MS).slice(0, 10)} with ${a.code} as top contributor`,
        `+ health check ALERT on ${a.code} (first ${iso(onsetMs + 20 * DAY_MS).slice(0, 10)})`,
        `+ behaviour-cluster transition of ${a.code}`,
        '+ no data-quality fault or correction on these instruments',
        '- behaviour model health is retrain recommended',
      ],
      warning_id: warningId(assetId),
      related_alert_ids: [
        id(EPISODE_KEY.watch(a.code)),
        id(EPISODE_KEY.alert(a.code)),
        ...(nb ? [id(EPISODE_KEY.neighbourWatch(nb.code))] : []),
        id(EPISODE_KEY.mspc),
        behaviourEp,
      ],
      suggested_checks: [
        hydraulic
          ? 'drain_blockage: Blocked or clogged drainage. Inspect and flush the drain outlets and check the filter.'
          : 'progressive_movement: Progressive movement. Compare with the latest survey profiles.',
        `Take manual readings of ${[a.code, nb?.code].filter(Boolean).join(', ')} to confirm the instrument values.`,
        `Visual inspection of the ${[...new Set([a.zone, zone])].join(' / ').toLowerCase()} (wet patches, cracks, turbid seepage, deformation).`,
        'Check the maintenance and site-works log for the start date.',
      ],
    });
  }
  if (alertSensor && firstSign) {
    // Single instrument, same early warning as the headline finding: the SAME behaviour
    // episode (shared verdict target, as on the real dam - R-review-11e).
    const fs = firstSign;
    const fsMs = start + FIRST_SIGN_DAY * DAY_MS;
    findings.push({
      id: `bf-${alertId(assetId, 'finding-first').slice(3)}`,
      level: 'ALERT',
      zone: fs.zone,
      sensors: [fs.code],
      started: iso(fsMs),
      headline: `${fs.zone}: ${fs.kind.replace(/_/g, ' ')} above the load-based expectation (+7.1 ${fs.unit}, ${fs.code}) and rising without a load cause (+14.9 ${fs.unit}/month, ${fs.code}) (single instrument) since ${LONG.format(fsMs)}`,
      changes: [
        {
          sensor_code: fs.code,
          feature: 'level',
          driver: null,
          label: 'Level vs load-based expectation',
          before: 0.04,
          after: 7.13,
          unit: fs.unit,
          z: 9.03,
        },
        {
          sensor_code: fs.code,
          feature: 'trend',
          driver: null,
          label: 'Trend of the unexplained part',
          before: 0.24,
          after: 14.89,
          unit: `${fs.unit}/month`,
          z: 8.37,
        },
      ],
      confidence: 'low',
      confidence_reasons: [
        `+ health check ALERT on ${fs.code} (first ${iso(fsMs - DAY_MS).slice(0, 10)})`,
        '+ no data-quality fault or correction on these instruments',
        '- only one instrument changed: an instrument fault is as likely as a physical change',
        '- short: 2 windows so far',
        '- no behaviour-cluster transition',
      ],
      warning_id: warningId(assetId),
      related_alert_ids: [
        behaviourEp,
        id(EPISODE_KEY.firstSignAlert(fs.code)),
        id(EPISODE_KEY.mspc),
      ],
      suggested_checks: [
        'instrument_drift: a lone instrument changed; rule out the instrument first (calibration, logger, cable) before a physical cause',
        `Take manual readings of ${fs.code} to confirm the instrument values.`,
      ],
    });
  }
  if (stormSensor) {
    // No early warning and no behaviour episode: the card says verdicts are unavailable.
    const w = stormSensor;
    const startedMs = start + WATCH_ONSET_DAY * DAY_MS;
    findings.push({
      id: `bf-${alertId(assetId, 'finding-watch').slice(3)}`,
      level: 'WATCH',
      zone: w.zone,
      sensors: [w.code],
      started: iso(startedMs),
      headline: `${w.zone}: ${w.kind.replace(/_/g, ' ')} noisier (${w.code}) after the storm (likely storm response) (single instrument) since ${LONG.format(startedMs)}`,
      changes: [
        {
          sensor_code: w.code,
          feature: 'noise',
          driver: null,
          label: 'Short-term scatter (noise)',
          before: 0.1,
          after: 1.27,
          unit: w.unit,
          z: 9.5,
        },
        {
          sensor_code: w.code,
          feature: 'autocorrelation',
          driver: null,
          label: 'Day-to-day persistence (autocorrelation)',
          before: 0.75,
          after: -0.27,
          unit: '',
          z: -4.56,
        },
      ],
      confidence: 'low',
      confidence_reasons: [
        '+ no data-quality fault or correction on these instruments',
        '- short: 2 windows so far',
        '- health check (load-corrected residual) shows no ALERT for these instruments',
        '- only the short-term scatter changed, after rainfall beyond anything in the reference: most likely a storm response',
      ],
      warning_id: null,
      related_alert_ids: [
        ...(w === watchSensor ? [id(EPISODE_KEY.watch(w.code))] : []),
        id(EPISODE_KEY.quality(w.code)),
      ],
      suggested_checks: [
        `Take manual readings of ${w.code} to confirm the instrument values.`,
        'Check the drain outlets and the seepage measuring weir for blockage or debris.',
      ],
    });
  }

  // ---- summary: the headline leads with the top-ranked finding, `since` is the EARLIEST
  // finding start (real dam: headline "since 14 Sep 2026", summary.since 2026-06-22).
  const departed = new Set(findings.flatMap((f) => f.sensors));
  const lastWin = windows[windows.length - 1] ?? iso(DATA_END);
  const top = findings[0];
  const summary: BehaviourSummary = top
    ? {
        status: findings.some((f) => f.level === 'ALERT') ? 'abnormal' : 'changing',
        since: findings.map((f) => f.started).sort()[0] ?? null,
        headline:
          `${departed.size} of ${resp.length} instruments behave differently from their reference. ` +
          `${top.headline}${findings.length > 1 ? ` (+${findings.length - 1} more finding(s))` : ''}.`,
        sensors_departed: departed.size,
        sensors_total: resp.length,
      }
    : {
        status: resp.length ? 'normal' : 'unknown',
        since: null,
        headline: resp.length
          ? `All ${resp.length} instruments behave as in their reference period (last window to ${LONG.format(Date.parse(lastWin))}).`
          : 'Not enough data to compare behaviour with a reference period.',
        sensors_departed: 0,
        sensors_total: resp.length,
      };

  // ---- track record (honest basis)
  const refEnd = iso(start + 180 * DAY_MS);
  let track_record: TrackRecord;
  if (alertSensor) {
    track_record = {
      basis: 'ground_truth',
      period_start: refEnd,
      period_end: iso(DATA_END),
      warnings: 2,
      confirmed: 2,
      false_alarms: 0,
      missed: 0,
      // Real demo-dam: warnings come after the health ALERT and after the onset.
      median_lead_days_vs_health_alert: -17.5,
      median_lead_days_vs_onset: -33,
      notes: [
        'counts early-warning episodes (a WATCH and its MSPC-confirmed ALERT on the same instruments are one episode) after the first-year reference',
        'ground truth: 2 structural incident(s) in the synthetic record; 2 warned',
        'lead vs onset is <= 0 by construction (a warning needs data after the onset); it is the detection delay with a minus sign',
      ],
    };
  } else if (verdicts.length) {
    track_record = {
      basis: 'analyst_verdicts',
      period_start: refEnd,
      period_end: iso(DATA_END),
      warnings: verdicts.length,
      confirmed: verdicts.filter((v) => v === 'confirmed').length,
      false_alarms: verdicts.filter((v) => v === 'false_alarm').length,
      missed: 0,
      median_lead_days_vs_health_alert: null,
      median_lead_days_vs_onset: null,
      notes: ['known-cause verdicts are not counted as false alarms'],
    };
  } else {
    track_record = {
      basis: 'none',
      period_start: null,
      period_end: null,
      warnings: 0,
      confirmed: 0,
      false_alarms: 0,
      missed: 0,
      median_lead_days_vs_health_alert: null,
      median_lead_days_vs_onset: null,
      notes: [],
    };
  }
  return { summary, findings, departure, track_record };
}
