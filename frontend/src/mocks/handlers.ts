import { buildInsar, buildInsarPoint } from './insarFixtures';
import { buildTof } from './tofFixtures';
import { inspectionFrom, mockFlags, mockInspections, resetField } from './fieldFixtures';
import { buildNarrative, mockSchedules, scheduleFrom } from './reportFixtures';
import { http, HttpResponse, delay } from 'msw';
import type {
  AskResponse,
  InspectionCreate,
  AssetCreate,
  AssetDetail,
  AssetPage,
  AssetStatus,
  AssetSummary,
  AlertAck,
  AlertEpisode,
  Changepoints,
  Driver,
  ExternalModel,
  ExternalModelCreate,
  ModelArtifact,
  RetrainRequest,
  Health,
  Problem,
  QualityReport,
  RootCause,
  Sensor,
  SensorCreate,
  SensorUpdate,
  Calibration,
  CalibrationCreate,
  IngestResult,
  ReadingLayer,
  AuditEvent,
  AuditPage,
  DesignEnvelopeCreate,
  Escalation,
  EscalationUpdate,
  TarpPlanCreate,
  FieldReport,
  Status,
  WhatIfRequest,
  WhatIfResult,
  ZoneState,
  ReportScheduleCreate,
  ZoneSummary,
} from '../api/types';
import {
  DATA_START,
  assetTypes,
  buildAsset,
  buildTimeline,
  counts,
  kindInfo,
  overall,
  readingsSeries,
  seeds,
  sensorKinds,
  timestamps,
  toKindInfo,
  type MockAsset,
} from './fixtures';
import {
  buildAlerts,
  buildBehaviour,
  buildForecast,
  buildHysteresis,
  buildLag,
  buildSynthesis,
  modelLibrary,
} from './analyticsFixtures';
import { buildModelArtifacts, refitArtifacts, storeSummary } from './modelStoreFixtures';
import {
  buildProfile,
  identityProvenance,
  reductionSeries,
  seedCalibrations,
  seedManualReadings,
} from './reductionFixtures';
import { seedTarp, statusOf } from './tarpFixtures';
import { boxMesh, buildGlb, type GltfMesh } from '../features/viewer3d/gltf';

const BASE = '*/api/v1';
const CODE_RE = /^[A-Z]{2,3}-\d{2,3}$/;

// ------------------------------------------------------------------ in-memory database
let db = new Map<string, MockAsset>();
let latencyMs = 0;
/** Acknowledgements per alert id (alerts are derived, acks are state). */
let acks = new Map<
  string,
  Pick<
    AlertEpisode,
    | 'acknowledged_by'
    | 'acknowledged_at'
    | 'acknowledgement_note'
    | 'verdict'
    | 'verdict_by'
    | 'verdict_at'
    | 'field_cause'
    | 'inspected_at'
  >
>();
let modelSeq = 0;
/** Calibration certificates per `${assetId}/${code}` (seeded lazily). */
let calibrations = new Map<string, Calibration[]>();
/** Model store per asset (built lazily) and pending retrain jobs. */
let modelStore = new Map<string, ModelArtifact[]>();
let retrainJobs = new Map<
  string,
  { kinds: RetrainRequest['kinds']; reason: string; polls: number }
>();
/** A queued retrain finishes on this many GET /models polls (deterministic for tests). */
const RETRAIN_POLLS = 2;

/** v0.6 Phase 2 design signal per asset (seeded lazily). */
let tarp = new Map<string, ReturnType<typeof seedTarp>>();

function tarpOf(a: MockAsset) {
  let t = tarp.get(a.detail.id);
  if (!t) {
    t = seedTarp(a.detail.id, a.sensors, a.detail.id === seeds[0]!.id);
    tarp.set(a.detail.id, t);
  }
  return t;
}

function appendAudit(a: MockAsset, e: Omit<AuditEvent, 'id' | 'at'>) {
  const t = tarpOf(a);
  const id = t.audit.reduce((m, x) => Math.max(m, x.id), 0) + 1;
  t.audit.push({ id, at: new Date().toISOString(), ...e });
}

/** Test hook: replace an asset's escalations. */
export function setMockEscalations(assetId: string, list: Escalation[]) {
  const a = db.get(assetId);
  if (a) tarpOf(a).escalations = list;
}

export function resetMockDb(options: { latencyMs?: number } = {}) {
  latencyMs = options.latencyMs ?? 0;
  resetField();
  db = new Map(seeds.map((s, i) => [s.id, buildAsset(s, i)]));
  acks = new Map();
  modelSeq = 0;
  modelStore = new Map();
  retrainJobs = new Map();
  calibrations = new Map();
  tarp = new Map();
}

function calibrationsOf(a: MockAsset, code: string) {
  const key = `${a.detail.id}/${code}`;
  let list = calibrations.get(key);
  if (!list) {
    list = seedCalibrations(code);
    calibrations.set(key, list);
  }
  return list;
}

function storeOf(a: MockAsset) {
  let arts = modelStore.get(a.detail.id);
  if (!arts) {
    arts = buildModelArtifacts(a.detail.id, a.sensors);
    modelStore.set(a.detail.id, arts);
  }
  return arts;
}

/** Test hook: replace an asset's stored artifacts (e.g. `[]` for the empty state). */
export function setMockModelStore(assetId: string, artifacts: ModelArtifact[]) {
  modelStore.set(assetId, artifacts);
}

function alertsOf(a: MockAsset) {
  const t = buildAlerts(a.detail.id, a.sensors);
  t.episodes = t.episodes.map((e) => {
    const ack = acks.get(e.id);
    return ack ? { ...e, acknowledged: true, ...ack } : e;
  });
  return t;
}

/** Generated placeholder geometry for mock library models (served as GLB). */
function libraryGlb(id: string) {
  const grey: [number, number, number, number] = [0.55, 0.57, 0.6, 1];
  const yellow: [number, number, number, number] = [0.9, 0.62, 0.05, 1];
  const white: [number, number, number, number] = [0.85, 0.86, 0.88, 1];
  const meshes: GltfMesh[] =
    id === 'tower-crane'
      ? [
          boxMesh('base', [-3, -3, 0], [3, 3, 2], grey),
          boxMesh('mast', [-1, -1, 2], [1, 1, 42], yellow),
          boxMesh('jib', [-12, -0.8, 40], [38, 0.8, 42], yellow),
          boxMesh('counterweight', [-12, -1.5, 37], [-7, 1.5, 40], grey),
        ]
      : [
          boxMesh('container-1', [-6, -1.25, 0], [6, 1.25, 2.6], white),
          boxMesh('container-2', [-6, 1.35, 0], [6, 3.85, 2.6], white),
          boxMesh('container-3', [-6, -1.25, 2.7], [6, 1.25, 5.3], [0.2, 0.45, 0.8, 1]),
        ];
  return buildGlb(meshes);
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

  // Mock mode has no generated scene: the viewer falls back to the schematic BIM.
  http.get(`${BASE}/assets/:assetId/scene`, () =>
    problem(404, 'No scene', 'No realistic scene is built in mock mode.'),
  ),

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
      data_type: info.data_type ?? 'scalar',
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
    // Like the backend: the deleted instrument's models stay, stale, for history.
    const arts = modelStore.get(a.detail.id);
    if (arts)
      modelStore.set(
        a.detail.id,
        arts.map((m) =>
          (m.subject === s.code || m.subject.split('|')[0] === s.code) && m.status !== 'superseded'
            ? { ...m, status: 'stale' as const, stale_reason: 'sensor_deleted' }
            : m,
        ),
      );
    return new HttpResponse(null, { status: 204 });
  }),

  http.get(`${BASE}/assets/:assetId/sensors/:code/readings`, async ({ params, request }) => {
    await wait();
    const a = getAsset(params.assetId);
    if (!a) return notFoundAsset(params.assetId);
    const s = getSensor(a, params.code);
    if (!s) return notFoundSensor(params.code);
    const layerParam = new URL(request.url).searchParams.get('layer') ?? 'reduced';
    if (layerParam !== 'raw' && layerParam !== 'reduced')
      return validation([{ loc: ['query', 'layer'], msg: "layer must be 'raw' or 'reduced'" }]);
    const layer: ReadingLayer = layerParam;
    const reduced = reductionSeries(s, layer, calibrationsOf(a, s.code));
    if (reduced) return HttpResponse.json(reduced);
    const base = readingsSeries(a, s);
    return HttpResponse.json({
      ...base,
      expected: layer === 'raw' ? null : base.expected,
      layer,
      provenance: identityProvenance(layer),
      gap_mask: null,
    });
  }),

  // list_manual_readings (R-frontend-2): oldest first, optional start / end (inclusive).
  http.get(`${BASE}/assets/:assetId/sensors/:code/readings/manual`, async ({ params, request }) => {
    await wait();
    const a = getAsset(params.assetId);
    const s = a && getSensor(a, params.code);
    if (!a || !s) return notFoundSensor(params.code);
    const q = new URL(request.url).searchParams;
    const t0 = q.get('start') ? Date.parse(q.get('start')!) : -Infinity;
    const t1 = q.get('end') ? Date.parse(q.get('end')!) : Infinity;
    if (Number.isNaN(t0) || Number.isNaN(t1))
      return validation([{ loc: ['query', 'start'], msg: 'start / end must be ISO dates' }]);
    const list = seedManualReadings(s.code).filter((m) => {
      const t = Date.parse(m.timestamp);
      return t >= t0 && t <= t1;
    });
    return HttpResponse.json(list);
  }),

  ...(['raw', 'manual', 'profile'] as const).map((kind) =>
    http.post(
      `${BASE}/assets/:assetId/sensors/:code/readings/${kind}`,
      async ({ params, request }) => {
        await wait();
        const a = getAsset(params.assetId);
        const s = a && getSensor(a, params.code);
        if (!a || !s) return notFoundSensor(params.code);
        const body = (await request.json()) as { readings?: unknown[]; surveys?: unknown[] };
        const n = (kind === 'profile' ? body.surveys : body.readings)?.length ?? 0;
        if (!n)
          return validation([
            {
              loc: ['body', kind === 'profile' ? 'surveys' : 'readings'],
              msg: 'At least one item',
            },
          ]);
        const result: IngestResult = { inserted: n, updated: 0 };
        return HttpResponse.json(result);
      },
    ),
  ),

  http.get(`${BASE}/assets/:assetId/sensors/:code/profile`, async ({ params, request }) => {
    await wait();
    const a = getAsset(params.assetId);
    const s = a && getSensor(a, params.code);
    if (!a || !s) return notFoundSensor(params.code);
    if (s.data_type !== 'profile')
      return validation([
        {
          loc: ['path', 'code'],
          msg: `${s.code} is not a profile instrument (data_type ${s.data_type ?? 'scalar'})`,
        },
      ]);
    const max = Number(new URL(request.url).searchParams.get('max_surveys') ?? 12);
    return HttpResponse.json(buildProfile(s.code, Number.isFinite(max) ? max : 12));
  }),

  http.get(`${BASE}/assets/:assetId/sensors/:code/calibrations`, async ({ params }) => {
    await wait();
    const a = getAsset(params.assetId);
    const s = a && getSensor(a, params.code);
    if (!a || !s) return notFoundSensor(params.code);
    return HttpResponse.json(calibrationsOf(a, s.code));
  }),

  http.post(`${BASE}/assets/:assetId/sensors/:code/calibrations`, async ({ params, request }) => {
    await wait();
    const a = getAsset(params.assetId);
    const s = a && getSensor(a, params.code);
    if (!a || !s) return notFoundSensor(params.code);
    const body = (await request.json()) as CalibrationCreate;
    const errors: { loc: string[]; msg: string }[] = [];
    if (!body.serial) errors.push({ loc: ['body', 'serial'], msg: 'Serial is required' });
    const need = body.method === 'linear' ? 1 : 3;
    if (!Array.isArray(body.coefficients) || body.coefficients.length !== need)
      errors.push({
        loc: ['body', 'coefficients'],
        msg: `${body.method} needs ${need} coefficient(s)`,
      });
    if (errors.length) return validation(errors);
    const list = calibrationsOf(a, s.code);
    const from = Date.parse(body.valid_from);
    const to = body.valid_to ? Date.parse(body.valid_to) : Infinity;
    const clash = list.find(
      (c) =>
        from < (c.valid_to ? Date.parse(c.valid_to) : Infinity) && Date.parse(c.valid_from) < to,
    );
    if (clash)
      return problem(
        409,
        'Overlapping calibration',
        `Certificate ${clash.serial} is already valid from ${clash.valid_from.slice(0, 10)}${clash.valid_to ? ` to ${clash.valid_to.slice(0, 10)}` : ' (open-ended)'}. Close it first.`,
      );
    const cal: Calibration = {
      ...body,
      id: `cal-${s.code}-${list.length + 1}`,
      sensor_code: s.code,
      created_at: new Date().toISOString(),
    };
    list.push(cal);
    list.sort((x, y) => Date.parse(x.valid_from) - Date.parse(y.valid_from));
    return HttpResponse.json(cal, { status: 201 });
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
      statistical_signal: s.status,
      early_warning:
        s.role === 'response'
          ? {
              alarm: s.status === 'ALERT',
              since: s.status === 'ALERT' ? '2026-10-01T00:00:00Z' : null,
              direction: s.status === 'ALERT' ? 'up' : null,
              cusum: s.status === 'ALERT' ? 31.2 : 2.1,
              threshold: 24,
              sigma: 4,
              sigma_ratio: 1,
              zone: s.zone || null,
              zone_support: [],
            }
          : null,
      design_signal: (() => {
        const t = tarpOf(a);
        return statusOf(s.code, t.plans, t.crossings, t.envelopes);
      })(),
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
    return HttpResponse.json(buildLag(String(params.code), driver));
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
    return HttpResponse.json(buildHysteresis(String(params.code), load));
  }),

  http.get(`${BASE}/assets/:assetId/sensors/:code/forecast`, async ({ params, request }) => {
    await wait();
    const horizon = Number(new URL(request.url).searchParams.get('horizon_hours') ?? 72);
    return HttpResponse.json(buildForecast(String(params.code), horizon));
  }),

  http.get(`${BASE}/assets/:assetId/sensors/:code/synthesis`, async ({ params }) => {
    await wait();
    const a = getAsset(params.assetId);
    if (!a) return notFoundAsset(params.assetId);
    const s = getSensor(a, params.code);
    return s ? HttpResponse.json(buildSynthesis(s)) : notFoundSensor(params.code);
  }),

  http.get(`${BASE}/assets/:assetId/alerts`, async ({ params }) => {
    await wait();
    const a = getAsset(params.assetId);
    return a ? HttpResponse.json(alertsOf(a)) : notFoundAsset(params.assetId);
  }),

  http.post(`${BASE}/assets/:assetId/alerts/:alertId/ack`, async ({ params, request }) => {
    await wait();
    const a = getAsset(params.assetId);
    if (!a) return notFoundAsset(params.assetId);
    const body = (await request.json()) as Partial<AlertAck>;
    const by = (body.acknowledged_by ?? '').trim();
    if (!by || by.length > 80)
      return validation([
        { loc: ['body', 'acknowledged_by'], msg: 'Name is required (1-80 characters)' },
      ]);
    const ep = alertsOf(a).episodes.find((e) => e.id === params.alertId);
    if (!ep) return problem(404, 'Not Found', `No alert '${String(params.alertId)}'.`);
    const note = (body.note ?? '').trim();
    if (note.length > 500)
      return validation([{ loc: ['body', 'note'], msg: 'Note must be at most 500 characters' }]);
    // Same semantics as the backend (`services/analytics/repository.py::upsert_ack`):
    // - a verdict (value or explicit null) records verdict_by = body name, verdict_at = now;
    // - not yet acknowledged: the acknowledgement comes from the body;
    // - already acknowledged + verdict: name, time and note are kept, a non-empty note is
    //   appended as "<by>: <note>";
    // - already acknowledged, no verdict: re-acknowledgement, the stored verdict is kept.
    const now = new Date().toISOString();
    const hasVerdict = 'verdict' in body;
    const hasField = 'field_cause' in body;
    let ack: NonNullable<ReturnType<typeof acks.get>>;
    if (!ep.acknowledged)
      ack = {
        acknowledged_by: by,
        acknowledged_at: now,
        acknowledgement_note: note || null,
        verdict: null,
        verdict_by: null,
        verdict_at: null,
      };
    else if (!hasVerdict && !hasField)
      ack = {
        acknowledged_by: by,
        acknowledged_at: now,
        acknowledgement_note: note || null,
        verdict: ep.verdict ?? null,
        verdict_by: ep.verdict_by ?? null,
        verdict_at: ep.verdict_at ?? null,
      };
    else {
      const prev = (ep.acknowledgement_note ?? '').trim();
      const line = note ? `${by}: ${note}` : '';
      ack = {
        acknowledged_by: ep.acknowledged_by ?? by,
        acknowledged_at: ep.acknowledged_at ?? now,
        acknowledgement_note:
          (line
            ? prev
              ? `${prev}
${line}`
              : line
            : prev) || null,
        verdict: ep.verdict ?? null,
        verdict_by: ep.verdict_by ?? null,
        verdict_at: ep.verdict_at ?? null,
      };
    }
    if (hasVerdict)
      ack = { ...ack, verdict: body.verdict ?? null, verdict_by: by, verdict_at: now };
    // field verification: omitted keeps the stored one (backend `field` = KEEP)
    ack = hasField
      ? {
          ...ack,
          field_cause: body.field_cause ?? null,
          inspected_at: body.field_cause ? (body.inspected_at ?? now) : null,
        }
      : { ...ack, field_cause: ep.field_cause ?? null, inspected_at: ep.inspected_at ?? null };
    acks.set(ep.id, ack);
    return HttpResponse.json({ ...ep, acknowledged: true, ...ack });
  }),

  // ---------------------------------------------------------------- v0.7 digital twin
  http.get(`${BASE}/assets/:assetId/sensors/:code/tof`, async ({ params }) => {
    await wait();
    if (!getAsset(params.assetId)) return notFoundAsset(params.assetId);
    return HttpResponse.json(buildTof(String(params.code)));
  }),
  http.get(`${BASE}/assets/:assetId/report/narrative`, async ({ params, request }) => {
    await wait();
    const a = getAsset(params.assetId);
    if (!a) return notFoundAsset(params.assetId);
    const assistant = new URL(request.url).searchParams.get('assistant') === 'true';
    return HttpResponse.json(buildNarrative(a.detail.id, a.detail.name, assistant));
  }),
  http.get(`${BASE}/assets/:assetId/report-schedules`, async ({ params }) => {
    await wait();
    if (!getAsset(params.assetId)) return notFoundAsset(params.assetId);
    return HttpResponse.json(mockSchedules.filter((x) => x.asset_id === params.assetId));
  }),
  http.post(`${BASE}/assets/:assetId/report-schedules`, async ({ params, request }) => {
    await wait();
    if (!getAsset(params.assetId)) return notFoundAsset(params.assetId);
    const body = (await request.json()) as ReportScheduleCreate;
    const row = scheduleFrom(String(params.assetId), body);
    mockSchedules.push(row);
    return HttpResponse.json(row, { status: 201 });
  }),
  http.delete(`${BASE}/assets/:assetId/report-schedules/:id`, async ({ params }) => {
    await wait();
    const i = mockSchedules.findIndex((x) => x.id === params.id && x.asset_id === params.assetId);
    if (i < 0) return problem(404, 'Not Found', `report schedule '${params.id}' not found`);
    mockSchedules.splice(i, 1);
    return new HttpResponse(null, { status: 204 });
  }),
  http.get(`${BASE}/assets/:assetId/reports`, async ({ params }) => {
    await wait();
    if (!getAsset(params.assetId)) return notFoundAsset(params.assetId);
    return HttpResponse.json([]);
  }),
  http.get(`${BASE}/assets/:assetId/insar`, async ({ params }) => {
    await wait();
    if (!getAsset(params.assetId)) return notFoundAsset(params.assetId);
    return HttpResponse.json(buildInsar(String(params.assetId)));
  }),
  http.get(`${BASE}/assets/:assetId/insar/:pid`, async ({ params }) => {
    await wait();
    if (!getAsset(params.assetId)) return notFoundAsset(params.assetId);
    const d = buildInsarPoint(String(params.assetId), String(params.pid));
    if (!d) return problem(404, 'Not Found', `InSAR point '${params.pid}' not found`);
    return HttpResponse.json(d);
  }),
  http.get(`${BASE}/assets/:assetId/zones`, async ({ params }) => {
    await wait();
    const a = getAsset(params.assetId);
    if (!a) return notFoundAsset(params.assetId);
    const t = tarpOf(a);
    const groups = new Map<string, Sensor[]>();
    for (const s of a.sensors.filter((x) => x.role === 'response'))
      groups.set(s.zone || 'unzoned', [...(groups.get(s.zone || 'unzoned') ?? []), s]);
    const rank = { OK: 0, UNKNOWN: 1, WATCH: 2, ALERT: 3 } as const;
    const zones: ZoneState[] = [...groups.entries()]
      .sort(([x], [y]) => x.localeCompare(y))
      .map(([zone, list]) => {
        const design = list
          .map((s) => statusOf(s.code, t.plans, t.crossings, t.envelopes))
          .filter((d) => d.rank !== null)
          .sort((x, y) => (y.rank ?? 0) - (x.rank ?? 0))[0];
        const mean = (k: 'east' | 'north' | 'up') =>
          list.reduce((acc, s) => acc + s.position[k], 0) / list.length;
        return {
          zone,
          sensor_codes: list.map((s) => s.code),
          centroid: { east: mean('east'), north: mean('north'), up: mean('up') },
          statistical_signal: list
            .map((s) => s.status)
            .reduce((w, s) => (rank[s] > rank[w] ? s : w), 'OK' as Status),
          design_level: design?.level ?? null,
          design_rank: design?.rank ?? null,
          max_abs_z: Math.max(...list.map((s) => (s.status === 'ALERT' ? 3.6 : 0.4))),
          early_warning: list.filter((s) => s.status === 'ALERT').map((s) => s.code),
        };
      })
      .map((z) => {
        // same weights as analytics/criticality.py
        const parts = {
          design: z.design_rank ? Math.min(1, z.design_rank / 3) : 0,
          statistical: { OK: 0, UNKNOWN: 0.25, WATCH: 0.5, ALERT: 1 }[z.statistical_signal],
          departure: Math.min(1, (z.max_abs_z ?? 0) / 6),
          shift: (z.early_warning ?? []).length / z.sensor_codes.length,
        };
        const score =
          Math.round(
            1000 *
              (0.4 * parts.design +
                0.25 * parts.statistical +
                0.2 * parts.departure +
                0.15 * parts.shift),
          ) / 10;
        const band =
          score < 25 ? 'low' : score < 50 ? 'moderate' : score < 75 ? 'high' : 'critical';
        return {
          ...z,
          criticality: score,
          criticality_band: band as ZoneState['criticality_band'],
          criticality_parts: parts,
        };
      });
    return HttpResponse.json({ asset_id: a.detail.id, zones } satisfies ZoneSummary);
  }),

  http.post(`${BASE}/assets/:assetId/sensors/:code/what-if`, async ({ params, request }) => {
    await wait();
    const a = getAsset(params.assetId);
    const s = a && getSensor(a, params.code);
    if (!a || !s) return notFoundSensor(params.code);
    if (s.role === 'driver')
      return problem(422, 'Unprocessable Entity', `${s.code} measures a driver.`);
    const body = (await request.json()) as WhatIfRequest;
    const adj = body.adjustments[0];
    if (!adj || !Object.keys(a.detail.drivers).includes(adj.driver))
      return problem(422, 'Unprocessable Entity', `asset has no ${adj?.driver ?? ''} driver`);
    const days = body.days ?? 30;
    const base = s.latest_value ?? 0;
    const effect = adj.mode === 'scale' ? (adj.value - 1) * 3 : adj.value * 1.5;
    const start = (a.detail.data_end ? Date.parse(a.detail.data_end) : DATA_START) + 86_400_000;
    const points = Array.from({ length: days }, (_, i) => {
      const w = adj.ramp ? (i + 1) / days : 1;
      const scenario = base + effect * w;
      const half = 1.5 + 0.05 * i;
      return {
        timestamp: new Date(start + i * 86_400_000).toISOString(),
        baseline: base,
        scenario,
        lower: scenario - half,
        upper: scenario + half,
        tarp_level: null,
      };
    });
    const result: WhatIfResult = {
      code: s.code,
      unit: s.unit,
      start: points[0]!.timestamp,
      days,
      points,
      drivers: [],
      coverage: 0.9,
      anchor: 0,
      method: 'mock: linear response to the driver change',
      peak_tarp_level: null,
      alert_level: s.alert_level,
      exceeds_alert_level: s.alert_level !== null && base + effect >= s.alert_level,
      caveats: adj.driver === 'temperature' ? ['mock: temperature has no modelled term'] : [],
    };
    return HttpResponse.json(result);
  }),

  http.get(`${BASE}/assets/:assetId/field-report`, async ({ params }) => {
    await wait();
    const a = getAsset(params.assetId);
    if (!a) return notFoundAsset(params.assetId);
    const t = tarpOf(a);
    const eps = alertsOf(a).episodes.filter((e) => e.acknowledged);
    const counts: Record<string, number> = {};
    for (const e of eps)
      if (e.field_cause) counts[e.field_cause] = (counts[e.field_cause] ?? 0) + 1;
    const report: FieldReport = {
      asset_id: a.detail.id,
      asset_name: a.detail.name,
      generated_at: new Date().toISOString(),
      data_origin: 'synthetic',
      sensors: a.sensors.map((s) => {
        const d = statusOf(s.code, t.plans, t.crossings, t.envelopes);
        return {
          code: s.code,
          zone: s.zone,
          role: s.role,
          statistical_signal: s.status,
          design_level: d.level,
          design_rank: d.rank,
          early_warning: s.status === 'ALERT',
        };
      }),
      open_escalations: [],
      verifications: eps.map((e) => ({
        alert_id: e.id,
        sensor_code: e.sensor_code,
        source: e.source,
        level: e.level,
        start: e.start,
        title: e.title,
        verdict: e.verdict ?? null,
        field_cause: e.field_cause ?? null,
        inspected_at: e.inspected_at ?? null,
        acknowledged_by: e.acknowledged_by ?? null,
        note: e.acknowledgement_note ?? '',
      })),
      cause_counts: counts,
      audit_events: 0,
    };
    return HttpResponse.json(report);
  }),

  http.get(`${BASE}/assets/:assetId/behaviour`, async ({ params, request }) => {
    await wait();
    const a = getAsset(params.assetId);
    if (!a) return notFoundAsset(params.assetId);
    const w = Number(new URL(request.url).searchParams.get('window_days') ?? 14);
    if (!Number.isFinite(w) || w < 3 || w > 90)
      return validation([{ loc: ['query', 'window_days'], msg: 'window_days must be 3-90' }]);
    // Like the backend: only verdicts on behaviour episodes feed the track record.
    const verdicts = alertsOf(a).episodes.flatMap((e) =>
      e.source === 'behaviour' && e.verdict ? [e.verdict] : [],
    );
    return HttpResponse.json(buildBehaviour(a.detail.id, a.sensors, w, verdicts));
  }),

  http.get(`${BASE}/assets/:assetId/models`, async ({ params }) => {
    await wait();
    const a = getAsset(params.assetId);
    if (!a) return notFoundAsset(params.assetId);
    const id = a.detail.id;
    let arts = storeOf(a);
    const job = retrainJobs.get(id);
    if (job) {
      job.polls += 1;
      if (job.polls >= RETRAIN_POLLS) {
        arts = refitArtifacts(arts, job.kinds ?? null);
        modelStore.set(id, arts);
        retrainJobs.delete(id);
      }
    }
    return HttpResponse.json(storeSummary(id, arts));
  }),

  http.post(`${BASE}/assets/:assetId/models/retrain`, async ({ params, request }) => {
    await wait();
    const a = getAsset(params.assetId);
    if (!a) return notFoundAsset(params.assetId);
    const body = (await request.json()) as RetrainRequest;
    const reason = (body.reason ?? 'manual').trim() || 'manual';
    if (reason.length > 200)
      return validation([
        { loc: ['body', 'reason'], msg: 'reason must be at most 200 characters' },
      ]);
    if (retrainJobs.has(a.detail.id))
      return HttpResponse.json(
        {
          asset_id: a.detail.id,
          queued_kinds: [],
          queued_at: new Date().toISOString(),
          message: `A retrain of ${a.detail.id} is already queued or running.`,
        },
        { status: 202 },
      );
    const all = [
      'baseline',
      'behaviour_reference',
      'departure_reference',
      'lag',
      'forecast',
    ] as const;
    const kinds = body.kinds?.length ? body.kinds : null;
    const arts = storeOf(a);
    // Like the backend: a manual retrain marks the selected artifacts stale until refitted.
    modelStore.set(
      a.detail.id,
      arts.map((m) =>
        m.status === 'active' && (!kinds || kinds.includes(m.kind))
          ? { ...m, status: 'stale' as const, stale_reason: 'manual' }
          : m,
      ),
    );
    retrainJobs.set(a.detail.id, { kinds, reason, polls: 0 });
    return HttpResponse.json(
      {
        asset_id: a.detail.id,
        queued_kinds: kinds ?? [...all],
        queued_at: new Date().toISOString(),
        message: `Refit queued for ${kinds ? kinds.join(', ') : 'all model kinds'}.`,
      },
      { status: 202 },
    );
  }),

  http.get(`${BASE}/model-library`, async ({ request }) => {
    await wait();
    const t = new URL(request.url).searchParams.get('asset_type');
    const list = t
      ? modelLibrary.filter((m) => m.suggested_asset_types.some((x) => x === t))
      : modelLibrary;
    return HttpResponse.json(list);
  }),

  http.post(`${BASE}/assets/:assetId/external-models`, async ({ params, request }) => {
    await wait();
    const a = getAsset(params.assetId);
    if (!a) return notFoundAsset(params.assetId);
    const body = (await request.json()) as ExternalModelCreate;
    const lib = modelLibrary.find((m) => m.id === body.library_id);
    if (!lib)
      return validation([
        { loc: ['body', 'library_id'], msg: `Unknown library model '${body.library_id}'` },
      ]);
    if (!lib.available)
      return problem(
        409,
        'Conflict',
        `'${lib.name}' has not been downloaded yet and cannot be placed.`,
      );
    if (body.scale !== undefined && !(body.scale > 0))
      return validation([{ loc: ['body', 'scale'], msg: 'Scale must be greater than 0' }]);
    modelSeq += 1;
    const created: ExternalModel = {
      id: `${lib.id}-${modelSeq}`,
      library_id: lib.id,
      name: lib.name,
      format: lib.format,
      url: `/mock-models/${lib.id}.glb`,
      position: body.position,
      heading_deg: body.heading_deg ?? 0,
      scale: body.scale ?? 1,
      licence: lib.licence,
      attribution: lib.attribution,
    };
    a.model.external_models = [...(a.model.external_models ?? []), created];
    return HttpResponse.json(created, { status: 201 });
  }),

  http.delete(`${BASE}/assets/:assetId/external-models/:modelId`, async ({ params }) => {
    await wait();
    const a = getAsset(params.assetId);
    if (!a) return notFoundAsset(params.assetId);
    const list = a.model.external_models ?? [];
    if (!list.some((m) => m.id === params.modelId))
      return problem(404, 'Not Found', `No placed model '${String(params.modelId)}'.`);
    a.model.external_models = list.filter((m) => m.id !== params.modelId);
    return new HttpResponse(null, { status: 204 });
  }),

  http.get('*/mock-models/:file', ({ params }) => {
    const id = String(params.file).replace(/\.glb$/, '');
    return new HttpResponse(libraryGlb(id), {
      headers: { 'Content-Type': 'model/gltf-binary' },
    });
  }),

  // ---------------------------------------------------------------- design / TARP (v0.6)
  http.get(`${BASE}/assets/:assetId/sensors/:code/envelope`, async ({ params }) => {
    await wait();
    const a = getAsset(params.assetId);
    const s = a && getSensor(a, params.code);
    if (!a || !s) return notFoundSensor(params.code);
    const env = tarpOf(a).envelopes.get(s.code);
    return env
      ? HttpResponse.json(env)
      : problem(404, 'Not Found', `No design envelope for ${s.code}.`);
  }),

  http.put(`${BASE}/assets/:assetId/sensors/:code/envelope`, async ({ params, request }) => {
    await wait();
    const a = getAsset(params.assetId);
    const s = a && getSensor(a, params.code);
    if (!a || !s) return notFoundSensor(params.code);
    const body = (await request.json()) as DesignEnvelopeCreate;
    if (!body.points || body.points.length < 2)
      return validation([{ loc: ['body', 'points'], msg: 'At least 2 points are required' }]);
    const t = tarpOf(a);
    const before = t.envelopes.get(s.code);
    const env = {
      ...body,
      id: `env-${s.code}`,
      sensor_code: s.code,
      imported_at: new Date().toISOString(),
      imported_by: 'mock user',
    };
    t.envelopes.set(s.code, env);
    appendAudit(a, {
      actor: 'mock user',
      action: before ? 'envelope.update' : 'envelope.import',
      entity_type: 'envelope',
      entity_id: `${a.detail.id}/${s.code}`,
      before: before ? { points: before.points.length } : null,
      after: { points: env.points.length },
      note: env.source,
    });
    return HttpResponse.json(env);
  }),

  http.delete(`${BASE}/assets/:assetId/sensors/:code/envelope`, async ({ params }) => {
    await wait();
    const a = getAsset(params.assetId);
    const s = a && getSensor(a, params.code);
    if (!a || !s) return notFoundSensor(params.code);
    if (!tarpOf(a).envelopes.delete(s.code))
      return problem(404, 'Not Found', `No design envelope for ${s.code}.`);
    return new HttpResponse(null, { status: 204 });
  }),

  http.get(`${BASE}/assets/:assetId/sensors/:code/tarp`, async ({ params }) => {
    await wait();
    const a = getAsset(params.assetId);
    const s = a && getSensor(a, params.code);
    if (!a || !s) return notFoundSensor(params.code);
    const p = tarpOf(a).plans.get(s.code);
    return p ? HttpResponse.json(p) : problem(404, 'Not Found', `No TARP plan for ${s.code}.`);
  }),

  http.put(`${BASE}/assets/:assetId/sensors/:code/tarp`, async ({ params, request }) => {
    await wait();
    const a = getAsset(params.assetId);
    const s = a && getSensor(a, params.code);
    if (!a || !s) return notFoundSensor(params.code);
    const body = (await request.json()) as TarpPlanCreate;
    const t = tarpOf(a);
    const prev = t.plans.get(s.code);
    const next = {
      ...body,
      source: body.source ?? '',
      sensor_code: s.code,
      version: (prev?.version ?? 0) + 1,
      updated_at: new Date().toISOString(),
      updated_by: 'mock user',
    };
    t.plans.set(s.code, next);
    return HttpResponse.json(next);
  }),

  http.get(`${BASE}/assets/:assetId/sensors/:code/tarp/status`, async ({ params }) => {
    await wait();
    const a = getAsset(params.assetId);
    const s = a && getSensor(a, params.code);
    if (!a || !s) return notFoundSensor(params.code);
    const t = tarpOf(a);
    return HttpResponse.json(statusOf(s.code, t.plans, t.crossings, t.envelopes));
  }),

  http.get(`${BASE}/assets/:assetId/escalations`, async ({ params, request }) => {
    await wait();
    const a = getAsset(params.assetId);
    if (!a) return notFoundAsset(params.assetId);
    const q = new URL(request.url).searchParams;
    const status = q.get('status');
    const hist = q.get('include_historical') !== 'false';
    const list = tarpOf(a)
      .escalations.filter((e) => (!status || e.status === status) && (hist || !e.historical))
      .sort((x, y) => Date.parse(y.triggered_at) - Date.parse(x.triggered_at));
    return HttpResponse.json(list);
  }),

  http.post(`${BASE}/assets/:assetId/escalations/:escId`, async ({ params, request }) => {
    await wait();
    const a = getAsset(params.assetId);
    if (!a) return notFoundAsset(params.assetId);
    const t = tarpOf(a);
    const e = t.escalations.find((x) => x.id === params.escId);
    if (!e) return problem(404, 'Not Found', `No escalation '${String(params.escId)}'.`);
    const body = (await request.json()) as EscalationUpdate;
    if (!body.actor?.trim())
      return validation([{ loc: ['body', 'actor'], msg: 'Actor is required' }]);
    const conflict = (msg: string) => problem(409, 'Invalid transition', msg);
    const now = new Date().toISOString();
    const before = e.status;
    if (e.status === 'closed') return conflict('The escalation is closed.');
    switch (body.action) {
      case 'acknowledge':
        if (e.status !== 'open' && e.status !== 'escalated')
          return conflict(`Cannot acknowledge an escalation that is ${e.status}.`);
        e.status = 'acknowledged';
        e.history = [
          ...(e.history ?? []),
          { at: now, actor: body.actor, kind: 'acknowledged', text: body.text ?? '' },
        ];
        break;
      case 'record_action':
        if (e.status === 'open' || e.status === 'escalated')
          return conflict('Acknowledge the escalation before recording actions.');
        if (!body.text?.trim())
          return validation([{ loc: ['body', 'text'], msg: 'Describe the action taken' }]);
        e.status = 'actioned';
        e.history = [
          ...(e.history ?? []),
          { at: now, actor: body.actor, kind: 'action', text: body.text },
        ];
        break;
      case 'note':
        if (!body.text?.trim())
          return validation([{ loc: ['body', 'text'], msg: 'The note is empty' }]);
        e.history = [
          ...(e.history ?? []),
          { at: now, actor: body.actor, kind: 'note', text: body.text },
        ];
        break;
      case 'close':
        if (e.status === 'open' || e.status === 'escalated')
          return conflict('Acknowledge the escalation before closing it.');
        if (!body.text?.trim())
          return validation([{ loc: ['body', 'text'], msg: 'A closing note is required' }]);
        e.status = 'closed';
        e.history = [
          ...(e.history ?? []),
          { at: now, actor: body.actor, kind: 'closed', text: body.text },
        ];
        break;
      default:
        return validation([{ loc: ['body', 'action'], msg: 'Unknown action' }]);
    }
    appendAudit(a, {
      actor: body.actor,
      action: `escalation.${body.action}`,
      entity_type: 'escalation',
      entity_id: e.id,
      before: { status: before },
      after: { status: e.status },
      note: body.text ?? '',
    });
    return HttpResponse.json(e);
  }),

  http.get(`${BASE}/assets/:assetId/audit`, async ({ params, request }) => {
    await wait();
    const a = getAsset(params.assetId);
    if (!a) return notFoundAsset(params.assetId);
    const q = new URL(request.url).searchParams;
    const limit = Number(q.get('limit') ?? 100);
    const offset = Number(q.get('offset') ?? 0);
    const type = q.get('entity_type');
    const all = tarpOf(a)
      .audit.filter((e) => !type || e.entity_type === type)
      .sort((x, y) => Date.parse(y.at) - Date.parse(x.at) || y.id - x.id);
    const page: AuditPage = { items: all.slice(offset, offset + limit), total: all.length };
    return HttpResponse.json(page);
  }),

  http.post(`${BASE}/assets/:assetId/ask/stream`, async ({ request }) => {
    await wait();
    const { question } = (await request.json()) as { question: string };
    const call = { tool: 'health_check', args: { sensor_id: 'PZ-03' } };
    const answer: AskResponse = {
      mode: 'offline',
      answer: `Offline mock answer to "${question}": PZ-03 is the only instrument in ALERT.`,
      tool_calls: [call],
      sources: [],
    };
    const events = [
      { type: 'tool_start', ...call },
      { type: 'tool_end', ...call, ok: true },
      { type: 'answer', ...answer },
    ];
    return new HttpResponse(events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join(''), {
      headers: { 'Content-Type': 'text/event-stream' },
    });
  }),
  http.get(`${BASE}/auth/config`, () =>
    HttpResponse.json({ enabled: false, scope: 'openid profile email' }),
  ),
  // v0.8 field workflow
  http.get(`${BASE}/assets/:assetId/sensors/:code/reading-flags`, async ({ params }) => {
    await wait();
    const a = getAsset(params.assetId);
    if (!a || !getSensor(a, params.code)) return notFoundSensor(params.code);
    return HttpResponse.json(mockFlags.get(`${params.assetId}/${params.code}`) ?? []);
  }),
  ...(['', '/clear'] as const).map((suffix) =>
    http.post(
      `${BASE}/assets/:assetId/sensors/:code/reading-flags${suffix}`,
      async ({ params, request }) => {
        await wait();
        const a = getAsset(params.assetId);
        if (!a || !getSensor(a, params.code)) return notFoundSensor(params.code);
        const body = (await request.json()) as { timestamps: string[]; reason: string; by: string };
        const key = `${params.assetId}/${params.code}`;
        const keep = (mockFlags.get(key) ?? []).filter(
          (f) => !body.timestamps.some((t) => Date.parse(t) === Date.parse(f.timestamp)),
        );
        const added = suffix
          ? []
          : body.timestamps.map((t) => ({
              timestamp: t,
              reason: body.reason,
              flagged_by: body.by,
              flagged_at: new Date().toISOString(),
            }));
        const before = mockFlags.get(key)?.length ?? 0;
        mockFlags.set(key, [...keep, ...added]);
        return HttpResponse.json({
          changed: suffix ? before - keep.length : added.length,
          unknown: [],
        });
      },
    ),
  ),
  http.get(`${BASE}/assets/:assetId/inspections`, async ({ params }) => {
    await wait();
    if (!getAsset(params.assetId)) return notFoundAsset(params.assetId);
    return HttpResponse.json(mockInspections.filter((x) => x.asset_id === params.assetId));
  }),
  http.post(`${BASE}/assets/:assetId/inspections`, async ({ params, request }) => {
    await wait();
    if (!getAsset(params.assetId)) return notFoundAsset(params.assetId);
    const row = inspectionFrom(String(params.assetId), (await request.json()) as InspectionCreate);
    mockInspections.unshift(row);
    return HttpResponse.json(row, { status: 201 });
  }),
  http.post(`${BASE}/assets/:assetId/inspections/:id/photos`, async ({ params }) => {
    await wait();
    const row = mockInspections.find((x) => x.id === params.id);
    if (!row) return problem(404, 'Not Found', `inspection '${params.id}' not found`);
    const photo = {
      id: `photo-${(row.photos ?? []).length + 1}`,
      content_type: 'image/jpeg',
      size_bytes: 1,
      created_at: new Date().toISOString(),
    };
    row.photos = [...(row.photos ?? []), photo];
    return HttpResponse.json(photo, { status: 201 });
  }),
];
