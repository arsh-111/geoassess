import { http, HttpResponse, delay } from 'msw';
import type {
  AskResponse,
  AssetCreate,
  AssetDetail,
  AssetPage,
  AssetStatus,
  AssetSummary,
  Changepoints,
  Driver,
  Forecast,
  Health,
  HysteresisResult,
  LagResult,
  Problem,
  QualityReport,
  RootCause,
  Sensor,
  SensorCreate,
  SensorUpdate,
  Series,
} from '../api/types';
import {
  DAYS,
  assetTypes,
  buildAsset,
  buildTimeline,
  counts,
  driverSeries,
  kindInfo,
  overall,
  residualSeries,
  seeds,
  sensorKinds,
  timestamps,
  toKindInfo,
  type MockAsset,
} from './fixtures';

const BASE = '*/api/v1';
const CODE_RE = /^[A-Z]{2,3}-\d{2,3}$/;

// ------------------------------------------------------------------ in-memory database
let db = new Map<string, MockAsset>();
let latencyMs = 0;

export function resetMockDb(options: { latencyMs?: number } = {}) {
  latencyMs = options.latencyMs ?? 0;
  db = new Map(seeds.map((s, i) => [s.id, buildAsset(s, i)]));
}
resetMockDb();

export function setMockLatency(ms: number) {
  latencyMs = ms;
}

function problem(status: number, title: string, detail?: string, extra: object = {}) {
  const body: Problem & Record<string, unknown> = {
    type: 'about:blank',
    title,
    status,
    detail: detail ?? null,
    instance: null,
    ...extra,
  };
  return HttpResponse.json(body, {
    status,
    headers: { 'Content-Type': 'application/problem+json' },
  });
}

function validation(errors: { loc: (string | number)[]; msg: string }[]) {
  return problem(422, 'Validation error', errors.map((e) => e.msg).join('; '), {
    errors: errors.map((e) => ({ ...e, type: 'value_error' })),
  });
}

function detailOf(a: MockAsset): AssetDetail {
  const c = counts(a.sensors);
  return {
    ...a.detail,
    sensor_count: a.sensors.length,
    status_counts: c,
    overall_status: overall(c),
  };
}

function summaryOf(a: MockAsset): AssetSummary {
  const d = detailOf(a);
  return {
    id: d.id,
    name: d.name,
    type: d.type,
    location: d.location,
    description: d.description,
    sensor_count: d.sensor_count,
    status_counts: d.status_counts,
    overall_status: d.overall_status,
    updated_at: d.updated_at,
  };
}

function slugify(name: string) {
  return (
    name
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '')
      .slice(0, 60) || 'asset'
  );
}

function getAsset(id: string | readonly string[] | undefined) {
  return typeof id === 'string' ? db.get(id) : undefined;
}

function getSensor(a: MockAsset, code: string | readonly string[] | undefined) {
  return a.sensors.find((s) => s.code === code);
}

const notFoundAsset = (id: unknown) => problem(404, 'Asset not found', `No asset '${String(id)}'.`);
const notFoundSensor = (code: unknown) =>
  problem(404, 'Sensor not found', `No sensor '${String(code)}'.`);

function nextCode(a: MockAsset, prefix: string) {
  for (let n = 1; n < 1000; n += 1) {
    const code = `${prefix}-${String(n).padStart(2, '0')}`;
    if (!a.sensors.some((s) => s.code === code)) return code;
  }
  return `${prefix}-999`;
}

function seriesFor(a: MockAsset, s: Sensor): Series {
  const ts = timestamps();
  if (s.kind === 'level_gauge') {
    const lvl = driverSeries('water_level', 7);
    const values = lvl.map((v) =>
      a.detail.type === 'dam' ? a.detail.datum_level + v : a.detail.datum_level + 3 + (v - 30) / 4,
    );
    return { sensor_code: s.code, unit: s.unit, freq: 'D', timestamps: ts, values, expected: null };
  }
  if (s.role === 'driver') {
    return {
      sensor_code: s.code,
      unit: s.unit,
      freq: 'D',
      timestamps: ts,
      values: driverSeries('rainfall', 8),
      expected: null,
    };
  }
  const z = residualSeries(s.code, s.status);
  const expected = ts.map((_, i) => 50 + 20 * Math.sin((2 * Math.PI * (i - 20)) / 365));
  const values = expected.map((e, i) => {
    const zi = z[i];
    return zi === null || zi === undefined ? null : Math.round((e + zi * 4) * 100) / 100;
  });
  return {
    sensor_code: s.code,
    unit: s.unit,
    freq: 'D',
    timestamps: ts,
    values,
    expected: expected.map((e) => Math.round(e * 100) / 100),
  };
}

const wait = () => (latencyMs > 0 ? delay(latencyMs) : Promise.resolve());

// ------------------------------------------------------------------ handlers
export const handlers = [
  http.get(`${BASE}/asset-types`, async () => {
    await wait();
    return HttpResponse.json(assetTypes);
  }),

  http.get(`${BASE}/sensor-kinds`, async ({ request }) => {
    await wait();
    const t = new URL(request.url).searchParams.get('asset_type');
    const list = sensorKinds.filter((k) => !t || k.assetTypes.includes(t as never));
    return HttpResponse.json(list.map(toKindInfo));
  }),

  http.get(`${BASE}/assets`, async ({ request }) => {
    await wait();
    const params = new URL(request.url).searchParams;
    const type = params.get('type');
    const q = params.get('q')?.toLowerCase();
    const items = [...db.values()]
      .filter((a) => !type || a.detail.type === type)
      .filter((a) => !q || a.detail.name.toLowerCase().includes(q))
      .map(summaryOf);
    const page: AssetPage = { items, total: items.length };
    return HttpResponse.json(page);
  }),

  http.post(`${BASE}/assets`, async ({ request }) => {
    await wait();
    const body = (await request.json()) as AssetCreate;
    const errors: { loc: string[]; msg: string }[] = [];
    if (!body.name || body.name.trim().length === 0 || body.name.length > 80)
      errors.push({ loc: ['body', 'name'], msg: 'Name must be 1-80 characters' });
    if (!assetTypes.some((t) => t.type === body.type))
      errors.push({ loc: ['body', 'type'], msg: 'Unknown asset type' });
    if (errors.length) return validation(errors);
    const id = slugify(body.name);
    if (db.has(id)) return problem(409, 'Asset exists', `An asset with id '${id}' already exists.`);
    const loc = body.location ?? { longitude: 0, latitude: 0, height: 0 };
    const seed = {
      id,
      name: body.name,
      type: body.type,
      lon: loc.longitude,
      lat: loc.latitude,
      datum: 100,
      description: body.description ?? '',
    };
    const asset = buildAsset(seed, db.size, body.with_demo_data ?? true);
    asset.detail.updated_at = new Date().toISOString();
    db.set(id, asset);
    return HttpResponse.json(detailOf(asset), { status: 201 });
  }),

  http.get(`${BASE}/assets/:assetId`, async ({ params }) => {
    await wait();
    const a = getAsset(params.assetId);
    return a ? HttpResponse.json(detailOf(a)) : notFoundAsset(params.assetId);
  }),

  http.patch(`${BASE}/assets/:assetId`, async ({ params, request }) => {
    await wait();
    const a = getAsset(params.assetId);
    if (!a) return notFoundAsset(params.assetId);
    const body = (await request.json()) as Partial<AssetDetail>;
    if (body.name) a.detail.name = body.name;
    if (body.description !== undefined && body.description !== null)
      a.detail.description = body.description;
    if (body.location) a.detail.location = body.location;
    a.detail.updated_at = new Date().toISOString();
    return HttpResponse.json(detailOf(a));
  }),

  http.delete(`${BASE}/assets/:assetId`, async ({ params }) => {
    await wait();
    if (!getAsset(params.assetId)) return notFoundAsset(params.assetId);
    db.delete(params.assetId as string);
    return new HttpResponse(null, { status: 204 });
  }),

  http.get(`${BASE}/assets/:assetId/model`, async ({ params }) => {
    await wait();
    const a = getAsset(params.assetId);
    return a ? HttpResponse.json(a.model) : notFoundAsset(params.assetId);
  }),

  http.get(`${BASE}/assets/:assetId/status`, async ({ params }) => {
    await wait();
    const a = getAsset(params.assetId);
    if (!a) return notFoundAsset(params.assetId);
    const body: AssetStatus = {
      asset_id: a.detail.id,
      counts: counts(a.sensors),
      sensors: a.sensors.map((s) => ({
        code: s.code,
        kind: s.kind,
        status: s.status,
        reasons: s.status === 'OK' ? [] : ['Residual above 2 sigma for 5 days'],
        residual_z_30d: s.role === 'response' ? (s.status === 'ALERT' ? 3.6 : 0.4) : null,
      })),
    };
    return HttpResponse.json(body);
  }),

  http.get(`${BASE}/assets/:assetId/timeline`, async ({ params }) => {
    await wait();
    const a = getAsset(params.assetId);
    return a ? HttpResponse.json(buildTimeline(a)) : notFoundAsset(params.assetId);
  }),

  http.get(`${BASE}/assets/:assetId/sensors`, async ({ params }) => {
    await wait();
    const a = getAsset(params.assetId);
    return a ? HttpResponse.json(a.sensors) : notFoundAsset(params.assetId);
  }),

  http.post(`${BASE}/assets/:assetId/sensors`, async ({ params, request }) => {
    await wait();
    const a = getAsset(params.assetId);
    if (!a) return notFoundAsset(params.assetId);
    const body = (await request.json()) as SensorCreate;
    const info = kindInfo(body.kind);
    const errors: { loc: string[]; msg: string }[] = [];
    if (!info) errors.push({ loc: ['body', 'kind'], msg: `Unknown sensor kind '${body.kind}'` });
    if (body.code && !CODE_RE.test(body.code))
      errors.push({ loc: ['body', 'code'], msg: 'Code must look like PZ-01' });
    const p = body.position;
    if (!p || ![p.east, p.north, p.up].every((v) => Number.isFinite(v)))
      errors.push({ loc: ['body', 'position'], msg: 'Position must be three numbers' });
    if (errors.length || !info) return validation(errors);
    const code = body.code ?? nextCode(a, info.prefix);
    if (getSensor(a, code))
      return problem(
        409,
        'Duplicate sensor code',
        `Sensor '${code}' already exists on this asset.`,
      );
    const sensor: Sensor = {
      code,
      asset_id: a.detail.id,
      kind: info.kind,
      unit: info.unit,
      role: info.role,
      description: body.description ?? '',
      position: body.position,
      zone: body.zone ?? '',
      host_element: body.host_element ?? null,
      drivers: body.drivers ?? info.default_drivers,
      alert_level: body.alert_level ?? null,
      data_source: body.data_source ?? 'simulated',
      status: 'UNKNOWN',
      latest_value: null,
      latest_timestamp: null,
      created_at: new Date().toISOString(),
    };
    a.sensors.push(sensor);
    return HttpResponse.json(sensor, { status: 201 });
  }),

  http.get(`${BASE}/assets/:assetId/sensors/:code`, async ({ params }) => {
    await wait();
    const a = getAsset(params.assetId);
    if (!a) return notFoundAsset(params.assetId);
    const s = getSensor(a, params.code);
    return s ? HttpResponse.json(s) : notFoundSensor(params.code);
  }),

  http.patch(`${BASE}/assets/:assetId/sensors/:code`, async ({ params, request }) => {
    await wait();
    const a = getAsset(params.assetId);
    if (!a) return notFoundAsset(params.assetId);
    const s = getSensor(a, params.code);
    if (!s) return notFoundSensor(params.code);
    const body = (await request.json()) as SensorUpdate;
    if (body.description !== undefined && body.description !== null) {
      if (body.description.length > 200)
        return validation([{ loc: ['body', 'description'], msg: 'At most 200 characters' }]);
      s.description = body.description;
    }
    if (body.zone !== undefined && body.zone !== null) s.zone = body.zone;
    if (body.position) s.position = body.position;
    if (body.drivers) s.drivers = body.drivers;
    if (body.alert_level !== undefined) s.alert_level = body.alert_level;
    if (body.host_element !== undefined) s.host_element = body.host_element;
    return HttpResponse.json(s);
  }),

  http.delete(`${BASE}/assets/:assetId/sensors/:code`, async ({ params }) => {
    await wait();
    const a = getAsset(params.assetId);
    if (!a) return notFoundAsset(params.assetId);
    const s = getSensor(a, params.code);
    if (!s) return notFoundSensor(params.code);
    const usedBy = a.model.elements.find((e) => e.water_surface?.level_sensor === s.code);
    if (usedBy || Object.values(a.detail.drivers).includes(s.code)) {
      return problem(
        409,
        'Sensor in use',
        `${s.code} drives ${usedBy ? `the ${usedBy.name.toLowerCase()} level` : 'other sensors'}; reassign the driver before deleting it.`,
      );
    }
    a.sensors = a.sensors.filter((x) => x.code !== s.code);
    return new HttpResponse(null, { status: 204 });
  }),

  http.get(`${BASE}/assets/:assetId/sensors/:code/readings`, async ({ params }) => {
    await wait();
    const a = getAsset(params.assetId);
    if (!a) return notFoundAsset(params.assetId);
    const s = getSensor(a, params.code);
    return s ? HttpResponse.json(seriesFor(a, s)) : notFoundSensor(params.code);
  }),

  http.get(`${BASE}/assets/:assetId/sensors/:code/health`, async ({ params }) => {
    await wait();
    const a = getAsset(params.assetId);
    const s = a && getSensor(a, params.code);
    if (!a || !s) return notFoundSensor(params.code);
    const body: Health = {
      code: s.code,
      status: s.status,
      reasons: s.status === 'OK' ? ['Within expected band'] : ['Residual above 2 sigma for 5 days'],
      latest: s.latest_value,
      unit: s.unit,
      alert_level: s.alert_level,
      residual_z_30d: s.role === 'response' ? (s.status === 'ALERT' ? 3.6 : 0.4) : null,
      residual_sigma: s.role === 'response' ? 4 : null,
    };
    return HttpResponse.json(body);
  }),

  http.get(`${BASE}/assets/:assetId/sensors/:code/quality`, async ({ params, request }) => {
    await wait();
    const days = Number(new URL(request.url).searchParams.get('days') ?? 60);
    const body: QualityReport = {
      code: String(params.code),
      window_days: days,
      issues: params.code === 'PZ-02' ? ['3 missing days', '1 spike removed'] : [],
    };
    return HttpResponse.json(body);
  }),

  http.get(`${BASE}/assets/:assetId/sensors/:code/rca`, async ({ params }) => {
    await wait(); // analytics are slow on the real backend
    const a = getAsset(params.assetId);
    const s = a && getSensor(a, params.code);
    if (!a || !s) return notFoundSensor(params.code);
    const body: RootCause = {
      code: s.code,
      status: s.status,
      summary:
        s.status === 'OK'
          ? `${s.code} behaves as expected from its drivers.`
          : `${s.code} departs from its expected response since mid-September.`,
      most_likely: s.status === 'OK' ? 'normal' : 'internal_erosion',
      onset: s.status === 'OK' ? null : new Date(Date.UTC(2026, 8, 15)).toISOString(),
      hypotheses: [
        {
          hypothesis: 'internal_erosion',
          title: 'Internal erosion / seepage path',
          category: 'hydraulic',
          score: 0.71,
          support: 0.71,
          evidence_for: [
            'Residual rises independently of reservoir level',
            'Neighbouring PZ-02 stable',
          ],
          evidence_against: ['No turbidity reported'],
          recommended_actions: ['Inspect downstream toe for seepage', 'Increase reading frequency'],
        },
        {
          hypothesis: 'sensor_drift',
          title: 'Instrument drift',
          category: 'instrument',
          score: 0.22,
          support: 0.22,
          evidence_for: ['Smooth monotonic trend'],
          evidence_against: ['Daily cycle still present'],
          recommended_actions: ['Manual check reading'],
        },
      ],
      runbook_citations: [
        {
          source: 'runbook.md',
          heading: 'Piezometer anomaly',
          text: 'Compare with neighbours first.',
        },
      ],
    };
    return HttpResponse.json(body);
  }),

  http.get(`${BASE}/assets/:assetId/sensors/:code/lag`, async ({ params, request }) => {
    await wait();
    const driver = (new URL(request.url).searchParams.get('driver') ?? 'rainfall') as Driver;
    const body: LagResult = {
      code: String(params.code),
      driver,
      resolution: 'h',
      lag_hours: driver === 'rainfall' ? 36 : 6,
      accepted: true,
      agreement: 'strong',
      agreeing_methods: ['xcorr', 'impulse_response'],
      methods: {
        xcorr: { lag_hours: 36 },
        impulse_response: { lag_hours: 34 },
        granger: { lag_hours: 48 },
      },
    };
    return HttpResponse.json(body);
  }),

  http.get(`${BASE}/assets/:assetId/sensors/:code/changepoints`, async ({ params }) => {
    await wait();
    const a = getAsset(params.assetId);
    const s = a && getSensor(a, params.code);
    const body: Changepoints = {
      code: String(params.code),
      on: 'residual',
      mode: 'level',
      changepoints: s && s.status !== 'OK' ? [timestamps()[300] ?? ''] : [],
    };
    return HttpResponse.json(body);
  }),

  http.get(`${BASE}/assets/:assetId/sensors/:code/hysteresis`, async ({ params, request }) => {
    await wait();
    const load = (new URL(request.url).searchParams.get('load') ?? 'water_level') as Driver;
    const ts = timestamps().slice(-120);
    const loadValues = ts.map((_, i) => 30 + 6 * Math.sin((2 * Math.PI * i) / 60));
    const body: HysteresisResult = {
      code: String(params.code),
      load,
      metrics: { loop_area: 12.4, rising_slope: 1.8, falling_slope: 1.3, lag_days: 3 },
      descriptions: { loop_area: 'Area enclosed by the load-response loop' },
      n_cycles: 2,
      loop: {
        load: loadValues,
        response: loadValues.map((v, i) => 40 + 1.5 * v + 3 * Math.cos((2 * Math.PI * i) / 60)),
        timestamps: ts,
      },
      note: null,
    };
    return HttpResponse.json(body);
  }),

  http.get(`${BASE}/assets/:assetId/sensors/:code/forecast`, async ({ params, request }) => {
    await wait();
    const horizon = Number(new URL(request.url).searchParams.get('horizon_hours') ?? 72);
    const origin = Date.parse(timestamps()[DAYS - 1] ?? '');
    const points = Array.from({ length: horizon / 6 }, (_, i) => {
      const h = (i + 1) * 6;
      const yhat = 60 + h * 0.05;
      return {
        timestamp: new Date(origin + h * 3_600_000).toISOString(),
        horizon_hours: h,
        yhat,
        lower: yhat - 2 - h * 0.03,
        upper: yhat + 2 + h * 0.03,
      };
    });
    const body: Forecast = {
      code: String(params.code),
      method: 'conformal-ridge',
      coverage_target: 0.9,
      origin: new Date(origin).toISOString(),
      latest: 60,
      points,
    };
    return HttpResponse.json(body);
  }),

  http.post(`${BASE}/assets/:assetId/ask`, async ({ request }) => {
    await wait();
    const { question } = (await request.json()) as { question: string };
    const body: AskResponse = {
      mode: 'offline',
      answer: `Offline mock answer to "${question}": PZ-03 is the only instrument in ALERT.`,
      tool_calls: [{ tool: 'asset_status', args: {} }],
      sources: [],
    };
    return HttpResponse.json(body);
  }),
];
