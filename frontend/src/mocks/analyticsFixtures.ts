// Round-2 fixtures (synthesis, alerts, behaviour, model library), typed from the generated
// contract. Deterministic so tests and the /dev/components catalogue are stable.
import type {
  AlertEpisode,
  AlertTimeline,
  AnalysisSynthesis,
  BehaviourAssessment,
  Verdict,
  ClusterTransition,
  ConsistencyCheck,
  Driver,
  EmbeddingPoint,
  Forecast,
  HysteresisResult,
  LagResult,
  LibraryModel,
  Sensor,
  SensorTrack,
} from '../api/types';
import {
  alertId,
  buildExplanations,
  EPISODE_KEY,
  findingCast,
  warningId,
} from './behaviourFixtures';
import { DATA_END, DAYS, rng, timestamps } from './fixtures';

const DAY_MS = 86_400_000;
const iso = (ms: number) => new Date(ms).toISOString();
const round = (v: number, d = 3) => Math.round(v * 10 ** d) / 10 ** d;

// ------------------------------------------------------------------ lag
export function buildLag(code: string, driver: Driver): LagResult {
  const base = driver === 'rainfall' ? 36 : driver === 'temperature' ? 72 : 6;
  const r = rng(code.charCodeAt(0) * 13 + driver.length);
  const methods: LagResult['methods'] = {
    xcorr_prewhitened: { lag_hours: base, ci_low_hours: base - 6, ci_high_hours: base + 8 },
    impulse_response: { lag_hours: base - 2, ci_low_hours: base - 10, ci_high_hours: base + 4 },
    distributed_lag: { lag_hours: base + 4, ci_low_hours: base - 4, ci_high_hours: base + 14 },
    granger: { lag_hours: base + 18, ci_low_hours: base + 2, ci_high_hours: base + 40 },
  };
  const step = driver === 'water_level' ? 1 : 6;
  const lags = Array.from({ length: 25 }, (_, i) => i * step * 2);
  const values = lags.map((l) => {
    const peak = Math.exp(-((l - base) ** 2) / (2 * (base / 2 + 6) ** 2));
    return round(0.62 * peak + (r() - 0.5) * 0.08, 3);
  });
  return {
    code,
    driver,
    resolution: driver === 'water_level' ? 'h' : 'D',
    lag_hours: base,
    accepted: true,
    agreement: '3/4 methods',
    agreeing_methods: ['xcorr_prewhitened', 'impulse_response', 'distributed_lag'],
    methods,
    consensus_ci_hours: [base - 5, base + 7],
    confidence: 'high',
    correlogram: { lags_hours: lags, values, significance: 0.11 },
  };
}

// ------------------------------------------------------------------ hysteresis
export function buildHysteresis(code: string, load: Driver): HysteresisResult {
  const ts = timestamps().slice(-180);
  const loadValues = ts.map((_, i) => round(30 + 6 * Math.sin((2 * Math.PI * i) / 90), 2));
  const response = loadValues.map((v, i) =>
    round(40 + 1.5 * v + 3 * Math.cos((2 * Math.PI * i) / 90) + i * 0.01, 2),
  );
  return {
    code,
    load,
    metrics: { loop_area: 12.4, rising_slope: 1.8, falling_slope: 1.3, lag_days: 3 },
    descriptions: {
      loop_area: 'Area enclosed by the load-response loop',
      rising_slope: 'Response per unit load while the load rises',
      falling_slope: 'Response per unit load while the load falls',
      lag_days: 'Phase lag between load and response',
    },
    n_cycles: 2,
    loop: { load: loadValues, response, timestamps: ts },
    note: null,
    indices: { lloyd_hi: 0.21, zuecco_ratio: 0.34, normalized_area: 0.18 },
    consensus: {
      hysteretic: true,
      direction: 'clockwise',
      agreement: '3/3 indices',
      phase_lag_hours: 72,
    },
  };
}

// ------------------------------------------------------------------ forecast
export const QUANTILE_LEVELS = ['0.05', '0.1', '0.25', '0.5', '0.75', '0.9', '0.95'] as const;

export function buildForecast(code: string, horizon = 72, latest = 60): Forecast {
  const origin = Date.parse(timestamps()[DAYS - 1] ?? '');
  const z: Record<string, number> = {
    '0.05': -1.645,
    '0.1': -1.282,
    '0.25': -0.674,
    '0.5': 0,
    '0.75': 0.674,
    '0.9': 1.282,
    '0.95': 1.645,
  };
  const points = Array.from({ length: Math.max(1, Math.round(horizon / 6)) }, (_, i) => {
    const h = (i + 1) * 6;
    const yhat = round(latest + h * 0.05, 3);
    const sd = 1.1 + h * 0.018;
    const quantiles = Object.fromEntries(
      QUANTILE_LEVELS.map((q) => [q, round(yhat + (z[q] ?? 0) * sd, 3)]),
    );
    return {
      timestamp: iso(origin + h * 3_600_000),
      horizon_hours: h,
      yhat,
      lower: quantiles['0.05'] ?? yhat - 2,
      upper: quantiles['0.95'] ?? yhat + 2,
      quantiles,
    };
  });
  return {
    code,
    method: 'QRA combination + conformal calibration',
    coverage_target: 0.9,
    origin: iso(origin),
    latest,
    points,
    members: [
      { name: 'hst_baseline', description: 'Driver-based regression baseline', weight: 0.46 },
      { name: 'lightgbm', description: 'Gradient-boosted residual model', weight: 0.38 },
      { name: 'persistence', description: 'Last value carried forward', weight: 0.16 },
    ],
    evaluation: {
      coverage: 0.89,
      pinball_loss: 0.42,
      winkler_score: 5.1,
      crps: 0.71,
      pit_histogram: [0.11, 0.09, 0.1, 0.1, 0.12, 0.1, 0.09, 0.1, 0.09, 0.1],
      reliability: [
        [0.05, 0.06],
        [0.1, 0.11],
        [0.25, 0.24],
        [0.5, 0.52],
        [0.75, 0.73],
        [0.9, 0.88],
        [0.95, 0.94],
      ],
    },
  };
}

// ------------------------------------------------------------------ synthesis
export function buildSynthesis(
  sensor: Pick<Sensor, 'code' | 'drivers' | 'status' | 'latest_value'>,
) {
  const lag: AnalysisSynthesis['lag'] = {};
  for (const d of sensor.drivers) lag[d] = buildLag(sensor.code, d);
  const load = sensor.drivers.find((d) => d === 'water_level' || d === 'temperature');
  const hysteresis = load ? buildHysteresis(sensor.code, load) : null;
  const forecast = buildForecast(sensor.code, 72, sensor.latest_value ?? 60);
  const checks: ConsistencyCheck[] = [
    {
      check: 'lag_vs_hysteresis_phase',
      title: 'Lag agrees with hysteresis phase',
      passed: hysteresis ? true : null,
      detail: hysteresis
        ? 'Water-level lag 6 h vs loop phase lag 72 h at daily resolution: consistent within one step.'
        : 'No load driver: hysteresis not applicable.',
    },
    {
      check: 'lag_methods_agree',
      title: 'Lag methods agree',
      passed: true,
      detail: '3 of 4 methods fall inside the consensus interval.',
    },
    {
      check: 'forecast_calibrated',
      title: 'Forecast is calibrated',
      passed: true,
      detail: 'Held-out coverage 0.89 for a 0.90 target; PIT histogram close to flat.',
    },
    {
      check: 'forecast_uses_lag',
      title: 'Forecast responds with the estimated lag',
      passed: sensor.status === 'ALERT' ? false : true,
      detail:
        sensor.status === 'ALERT'
          ? 'Recent residuals exceed the forecast band: behaviour changed after the lag was estimated.'
          : 'Forecast peaks follow driver peaks after the consensus lag.',
    },
  ];
  const failed = checks.filter((c) => c.passed === false).length;
  const body: AnalysisSynthesis = {
    code: sensor.code,
    lag,
    hysteresis,
    forecast,
    checks,
    confidence: failed ? 'medium' : 'high',
    summary: failed
      ? `${sensor.code}: lag and hysteresis agree, but recent readings leave the forecast band - treat the response model with caution.`
      : `${sensor.code}: lag, hysteresis and forecast tell a consistent story.`,
  };
  return body;
}

// ------------------------------------------------------------------ alerts
export function buildAlerts(assetId: string, sensors: Sensor[]): AlertTimeline {
  const start = DATA_END - (DAYS - 1) * DAY_MS;
  const episodes: AlertEpisode[] = [];
  // Hashed `al-<hex>` ids like the backend (R-review-14b); keys in EPISODE_KEY.
  const id = (key: string) => alertId(assetId, key);
  const resp = sensors.filter((s) => s.role === 'response');
  resp.forEach((s, i) => {
    // One historical, closed WATCH episode on every third instrument.
    if (i % 3 === 0) {
      const a = start + (60 + i * 17) * DAY_MS;
      episodes.push({
        id: id(EPISODE_KEY.hist(s.code, i)),
        sensor_code: s.code,
        source: i % 2 ? 'quality' : 'health',
        level: 'WATCH',
        start: iso(a),
        end: iso(a + 9 * DAY_MS),
        title: i % 2 ? 'Data gap / spike' : 'Residual above 2 sigma',
        reasons: [i % 2 ? '3 missing days' : 'Residual z 2.4 for 5 days'],
        peak_z: i % 2 ? null : 2.4,
        acknowledged: true,
        acknowledged_by: 'ops',
        acknowledged_at: iso(a + 10 * DAY_MS),
        acknowledgement_note: 'Logger reset on site; values back to normal.',
      });
    }
    if (s.status === 'ALERT' || s.status === 'WATCH') {
      const onset = start + (s.status === 'ALERT' ? 300 : 320) * DAY_MS;
      episodes.push({
        id: id(EPISODE_KEY.watch(s.code)),
        sensor_code: s.code,
        source: 'health',
        level: 'WATCH',
        start: iso(onset),
        end: s.status === 'ALERT' ? iso(onset + 18 * DAY_MS) : null,
        title: 'Residual above 2 sigma',
        reasons: ['Residual z above 2 for 5 consecutive days'],
        peak_z: 2.8,
        acknowledged: false,
      });
      if (s.status === 'ALERT') {
        episodes.push({
          id: id(EPISODE_KEY.alert(s.code)),
          sensor_code: s.code,
          source: 'health',
          level: 'ALERT',
          start: iso(onset + 18 * DAY_MS),
          end: null,
          title: 'Residual above 3 sigma',
          reasons: ['Residual z 3.6 (30 d)', 'Trend independent of drivers'],
          peak_z: 4.1,
          acknowledged: false,
        });
      }
    }
  });
  const alerting = sensors.filter((s) => s.status === 'ALERT').map((s) => s.code);
  if (alerting.length) {
    episodes.push({
      id: id(EPISODE_KEY.mspc),
      sensor_code: null,
      source: 'mspc',
      level: 'WATCH',
      start: iso(start + 292 * DAY_MS),
      end: null,
      title: 'SPE above the 99 % limit',
      reasons: [`Correlation structure broken; largest contribution ${alerting[0]}`],
      peak_z: null,
      acknowledged: false,
    });
  }
  episodes.push({
    id: id(EPISODE_KEY.self),
    sensor_code: null,
    source: 'self_check',
    level: 'WATCH',
    start: iso(start + 150 * DAY_MS),
    end: iso(start + 154 * DAY_MS),
    title: 'Reference model drift check',
    reasons: ['Explained variance fell to 0.71 (reference 0.82)'],
    peak_z: null,
    acknowledged: false,
  });
  const { alertSensor, stormSensor, neighbour, firstSign } = findingCast(resp);
  if (alertSensor) {
    // The asset-level behaviour episode of the early warning (sensor_code null, like
    // `analytics/alerts.py::asset_episodes`); shared by two findings.
    episodes.push({
      id: id(EPISODE_KEY.behaviour),
      sensor_code: null,
      source: 'behaviour',
      level: 'ALERT',
      start: iso(DATA_END - 70 * DAY_MS),
      end: null,
      title: `${alertSensor.code} left its reference behaviour cluster`,
      reasons: ['cluster transition persisted 4 windows', 'SPE above the 99 % limit'],
      peak_z: null,
      acknowledged: false,
    });
  }
  if (alertSensor && neighbour) {
    // Someone already acknowledged this health alert: a finding verdict must not replace it.
    const a = start + 310 * DAY_MS;
    episodes.push({
      id: id(EPISODE_KEY.neighbourWatch(neighbour.code)),
      sensor_code: neighbour.code,
      source: 'health',
      level: 'WATCH',
      start: iso(a),
      end: null,
      title: 'Residual above 2 sigma',
      reasons: ['Residual z above 2 for 5 consecutive days'],
      peak_z: 2.6,
      acknowledged: true,
      acknowledged_by: 'Site engineer',
      acknowledged_at: iso(a + 3 * DAY_MS),
      acknowledgement_note: 'Manual dip reading agrees; monitoring weekly.',
    });
  }
  if (alertSensor && firstSign) {
    const a = start + 329 * DAY_MS;
    episodes.push({
      id: id(EPISODE_KEY.firstSignAlert(firstSign.code)),
      sensor_code: firstSign.code,
      source: 'health',
      level: 'ALERT',
      start: iso(a),
      end: null,
      title: 'Residual above 3 sigma',
      reasons: ['Residual z 9.0 (30 d)', 'Trend independent of drivers'],
      peak_z: 9.03,
      acknowledged: false,
    });
  }
  if (stormSensor) {
    const a = start + 255 * DAY_MS;
    episodes.push({
      id: id(EPISODE_KEY.quality(stormSensor.code)),
      sensor_code: stormSensor.code,
      source: 'quality',
      level: 'WATCH',
      start: iso(a),
      end: iso(a + 4 * DAY_MS),
      title: 'Data gap / spike',
      reasons: ['Short-term scatter 12x the reference after heavy rain'],
      peak_z: null,
      acknowledged: false,
    });
  }
  return {
    asset_id: assetId,
    start: iso(start),
    end: iso(DATA_END),
    episodes,
    events: alerting.length
      ? [
          {
            event_id: 'EV-01',
            category: 'internal_erosion',
            start: iso(start + 296 * DAY_MS),
            description: 'Synthetic seepage path develops below the embankment crest',
            sensors: alerting,
          },
        ]
      : [],
  };
}

// ------------------------------------------------------------------ behaviour
export function buildBehaviour(
  assetId: string,
  sensors: Sensor[],
  windowDays = 14,
  verdicts: Verdict[] = [],
): BehaviourAssessment {
  const resp = sensors.filter((s) => s.role === 'response');
  const ts = timestamps();
  const nWin = Math.max(2, Math.floor(DAYS / windowDays));
  const windows = Array.from({ length: nWin }, (_, w) =>
    iso(Date.parse(ts[0] ?? '') + ((w + 1) * windowDays - 1) * DAY_MS),
  );
  const alerting = new Set(resp.filter((s) => s.status !== 'OK').map((s) => s.code));
  const r = rng(assetId.length * 7919);
  const t2: (number | null)[] = [];
  const spe: (number | null)[] = [];
  const contributions: Record<string, (number | null)[]> = {};
  resp.forEach((s) => (contributions[s.code] = []));
  ts.forEach((_, i) => {
    const drift = alerting.size ? Math.max(0, (i - 290) / 12) : 0;
    const gap = i % 113 === 50;
    t2.push(gap ? null : round(4 + r() * 5 + drift * 1.5, 2));
    spe.push(gap ? null : round(1 + r() * 2.2 + drift * 2.2, 2));
    resp.forEach((s) => {
      const extra = alerting.has(s.code) ? drift * 1.8 : 0;
      contributions[s.code]?.push(gap ? null : round(r() * 0.6 + extra, 3));
    });
  });
  const clusters = [
    { id: 0, size: 0, label: 'stable driver-following response' },
    { id: 1, size: 0, label: 'seasonal lag dominated' },
    { id: 2, size: 0, label: 'trend independent of drivers' },
  ];
  const tracks: SensorTrack[] = [];
  const transitions: ClusterTransition[] = [];
  const pca: EmbeddingPoint[] = [];
  const umap: EmbeddingPoint[] = [];
  resp.forEach((s, si) => {
    const ref = si % 2;
    const seq: (number | null)[] = [];
    const turn = s.status === 'ALERT' ? nWin - 4 : s.status === 'WATCH' ? nWin - 2 : -1;
    for (let w = 0; w < nWin; w += 1) {
      const c = turn >= 0 && w >= turn ? 2 : w % 9 === 4 && si % 3 === 0 ? null : ref;
      seq.push(c);
      if (c !== null) clusters[c]!.size += 1;
      const cx = c === 2 ? 3 : c === 1 ? -1.5 : 0;
      const cy = c === 2 ? 2 : c === 1 ? 1 : -1;
      const jitter = () => (r() - 0.5) * 1.1;
      pca.push({
        sensor_code: s.code,
        window: w,
        x: round(cx + jitter() + w * 0.01),
        y: round(cy + jitter()),
        cluster: c,
      });
      umap.push({
        sensor_code: s.code,
        window: w,
        x: round(cx * 2 + jitter()),
        y: round(cy * 2 + jitter()),
        cluster: c,
      });
    }
    tracks.push({
      sensor_code: s.code,
      zone: s.zone ?? 'main',
      reference_cluster: ref,
      clusters: seq,
      transitioned: turn >= 0,
    });
    if (turn >= 0) {
      transitions.push({
        sensor_code: s.code,
        zone: s.zone ?? 'main',
        from_cluster: ref,
        to_cluster: 2,
        at: windows[turn] ?? windows[windows.length - 1]!,
        persistence_windows: nWin - turn,
      });
    }
  });
  const first = [...alerting][0];
  const explain = buildExplanations(assetId, resp, windows, windowDays, verdicts);
  return {
    ...explain,
    asset_id: assetId,
    // Wording of the `method` string in src/sensorsense/analytics/behaviour.py, with the
    // details from its module docstring (BIC range 2-8, UMAP via numpy `umap_lite`).
    method:
      'MSPC (PCA T2/SPE, empirical 99 % limits, EWMA 0.2, RBC) on HST residuals; ' +
      'PCA + UMAP embeddings of window features (UMAP: approximate numpy implementation ' +
      'umap_lite); Gaussian-mixture clusters (components by BIC, 2-8) ' +
      'with cross-validated novelty; coupled transitions; PCA reconstruction of ' +
      'faulty sensors',
    window_days: windowDays,
    windows,
    mspc: {
      variables: resp.map((s) => s.code),
      n_components: 3,
      explained_variance: [0.46, 0.22, 0.14],
      timestamps: ts,
      t2,
      spe,
      t2_limit: 11.3,
      spe_limit: 4.6,
      contributions,
    },
    embeddings: { pca, umap },
    clusters,
    tracks,
    transitions,
    warnings: first
      ? [
          {
            id: warningId(assetId),
            level: 'WATCH',
            raised_at: iso(DATA_END - 70 * DAY_MS),
            title: `${first} left its reference behaviour cluster`,
            detail:
              'Moved from a driver-following cluster to "trend independent of drivers" and stayed for 4 windows; SPE rose at the same time.',
            sensors: [first],
            evidence: [
              'cluster transition persisted 4 windows',
              'SPE above the 99 % limit',
              'largest SPE contribution',
            ],
          },
        ]
      : [],
    corrections: resp[1]
      ? [
          {
            sensor_code: resp[1].code,
            start: iso(DATA_END - 140 * DAY_MS),
            end: iso(DATA_END - 132 * DAY_MS),
            reason: 'Logger spike / stuck values',
            method: 'pca_reconstruction',
            validity_index: 0.93,
          },
        ]
      : [],
    model_health: {
      status: alerting.size ? 'degraded' : 'healthy',
      reference_start: ts[0] ?? iso(DATA_END),
      reference_end: ts[180] ?? iso(DATA_END),
      explained_variance_ratio: 0.82,
      reference_false_alarm_rate: 0.012,
      last_updated: iso(DATA_END),
      notes: alerting.size
        ? [
            'SPE limit exceeded on recent windows; re-check after the incident is resolved before retraining.',
          ]
        : ['Reference period still representative.'],
    },
  };
}

// ------------------------------------------------------------------ model library
export const modelLibrary: LibraryModel[] = [
  {
    id: 'tower-crane',
    name: 'Tower crane',
    description: 'Generic tower crane for construction-stage context (low poly).',
    format: 'glb',
    licence: 'CC0-1.0',
    attribution: 'SensorSense sample models (public domain)',
    source_url: 'https://example.org/models/tower-crane',
    suggested_asset_types: ['metro_station', 'dam', 'airport'],
    size_bytes: 18_432,
    available: true,
  },
  {
    id: 'site-office',
    name: 'Site office container',
    description: 'Stacked site office containers (low poly).',
    format: 'glb',
    licence: 'CC-BY-4.0',
    attribution: 'Example Author, "Site containers" (CC BY 4.0)',
    source_url: 'https://example.org/models/site-office',
    suggested_asset_types: ['dam', 'mine', 'lake', 'metro_station', 'airport'],
    size_bytes: 9_216,
    available: true,
  },
  {
    id: 'osm-buildings-block',
    name: 'City block (OpenStreetMap buildings)',
    description: 'Extruded building footprints around the station (3D Tiles).',
    format: '3dtiles',
    licence: 'ODbL-1.0',
    attribution: '© OpenStreetMap contributors (ODbL)',
    source_url: 'https://www.openstreetmap.org/copyright',
    suggested_asset_types: ['metro_station'],
    size_bytes: null,
    available: false,
  },
];
