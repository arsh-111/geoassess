// Deterministic mock data typed from the generated contract (src/api/schema.d.ts), so the
// mocks cannot drift from the API without a type error.
import type {
  AssetDetail,
  AssetType,
  AssetTypeInfo,
  BimElement,
  BimModel,
  Driver,
  Sensor,
  SensorKindInfo,
  Series,
  Status,
  StatusCounts,
  Timeline,
} from '../api/types';

export const DAYS = 365;
const DAY_MS = 86_400_000;
export const DATA_END = Date.UTC(2026, 10, 1);
export const DATA_START = DATA_END - (DAYS - 1) * DAY_MS;

export function rng(seed: number) {
  let s = seed >>> 0 || 1;
  return () => {
    s = (s * 1664525 + 1013904223) >>> 0;
    return s / 2 ** 32;
  };
}

export const assetTypes: AssetTypeInfo[] = [
  {
    type: 'dam',
    label: 'Dam',
    description: 'Embankment dam with reservoir',
    icon: 'dam',
    drivers: ['water_level', 'rainfall', 'temperature'],
  },
  {
    type: 'mine',
    label: 'Mining site',
    description: 'Open-pit mine slopes',
    icon: 'mine',
    drivers: ['rainfall', 'excavation', 'temperature'],
  },
  {
    type: 'lake',
    label: 'Lake site',
    description: 'Lakeside slope and retaining wall',
    icon: 'lake',
    drivers: ['water_level', 'rainfall', 'temperature'],
  },
  {
    type: 'metro_station',
    label: 'Metro station',
    description: 'Cut-and-cover metro station box',
    icon: 'metro',
    drivers: ['excavation', 'rainfall', 'traffic'],
  },
  {
    type: 'airport',
    label: 'Airport',
    description: 'Runway pavement and embankment',
    icon: 'airport',
    drivers: ['traffic', 'temperature', 'rainfall'],
  },
  {
    type: 'tailings',
    label: 'Tailings facility',
    description:
      'Tailings storage facility: raised embankment retaining tailings and a decant pond.',
    icon: 'tailings',
    drivers: ['rainfall', 'water_level', 'temperature'],
  },
];

export const sensorKinds: (SensorKindInfo & { assetTypes: AssetType[] })[] = [
  {
    kind: 'piezometer',
    label: 'Piezometer',
    unit: 'kPa',
    category: 'hydraulic',
    prefix: 'PZ',
    role: 'response',
    default_drivers: ['water_level', 'rainfall'],
    assetTypes: ['dam', 'mine', 'lake', 'metro_station', 'airport'],
  },
  {
    kind: 'inclinometer',
    label: 'Inclinometer',
    unit: 'mm',
    category: 'deformation',
    prefix: 'IN',
    role: 'response',
    default_drivers: ['rainfall'],
    assetTypes: ['dam', 'mine', 'lake', 'metro_station'],
  },
  {
    kind: 'settlement_point',
    label: 'Settlement point',
    unit: 'mm',
    category: 'deformation',
    prefix: 'SP',
    role: 'response',
    default_drivers: ['traffic', 'temperature'],
    assetTypes: ['dam', 'metro_station', 'airport'],
  },
  {
    kind: 'strain_gauge',
    label: 'Strain gauge',
    unit: 'µε',
    category: 'structural',
    prefix: 'SG',
    role: 'response',
    default_drivers: ['excavation', 'temperature'],
    assetTypes: ['metro_station', 'mine'],
  },
  {
    kind: 'level_gauge',
    label: 'Water level gauge',
    unit: 'm',
    category: 'hydraulic',
    prefix: 'RL',
    role: 'driver',
    default_drivers: [],
    assetTypes: ['dam', 'lake'],
  },
  {
    kind: 'rain_gauge',
    label: 'Rain gauge',
    unit: 'mm',
    category: 'environmental',
    prefix: 'RG',
    role: 'driver',
    default_drivers: [],
    assetTypes: ['dam', 'mine', 'lake', 'metro_station', 'airport'],
  },
  // v0.6 reduction layer
  {
    kind: 'inclinometer_profile',
    label: 'Inclinometer (traversing probe profile)',
    unit: 'mm',
    category: 'deformation',
    prefix: 'IP',
    role: 'response',
    default_drivers: ['rainfall', 'water_level'],
    data_type: 'profile',
    assetTypes: ['dam', 'mine', 'lake', 'metro_station'],
  },
  {
    kind: 'vw_piezometer',
    label: 'Vibrating-wire piezometer',
    unit: 'kPa',
    category: 'hydraulic',
    prefix: 'VW',
    role: 'response',
    default_drivers: ['rainfall', 'water_level'],
    data_type: 'vibrating_wire',
    assetTypes: ['dam', 'mine', 'lake', 'metro_station', 'airport'],
  },
];

export function toKindInfo(k: (typeof sensorKinds)[number]): SensorKindInfo {
  const { assetTypes: _ignored, ...info } = k;
  return info;
}

// ------------------------------------------------------------------ BIM geometry helpers
type Vec3 = [number, number, number];

function box(min: Vec3, max: Vec3) {
  const [x0, y0, z0] = min;
  const [x1, y1, z1] = max;
  const positions = [
    [x0, y0, z0],
    [x1, y0, z0],
    [x1, y1, z0],
    [x0, y1, z0],
    [x0, y0, z1],
    [x1, y0, z1],
    [x1, y1, z1],
    [x0, y1, z1],
  ].flat();
  const indices = [
    0, 2, 1, 0, 3, 2, 4, 5, 6, 4, 6, 7, 0, 1, 5, 0, 5, 4, 1, 2, 6, 1, 6, 5, 2, 3, 7, 2, 7, 6, 3, 0,
    4, 3, 4, 7,
  ];
  return { positions, indices };
}

/** Trapezoidal embankment prism running east-west. */
function embankment(e0: number, e1: number, crestW: number, baseW: number, h: number) {
  const c = crestW / 2;
  const b = baseW / 2;
  const section: [number, number][] = [
    [-b, 0],
    [b, 0],
    [c, h],
    [-c, h],
  ];
  const positions: number[] = [];
  for (const e of [e0, e1]) for (const [n, u] of section) positions.push(e, n, u);
  const indices = [
    0, 1, 5, 0, 5, 4, 1, 2, 6, 1, 6, 5, 2, 3, 7, 2, 7, 6, 3, 0, 4, 3, 4, 7, 0, 3, 2, 0, 2, 1, 4, 5,
    6, 4, 6, 7,
  ];
  return { positions, indices };
}

function ground(size: number, z = 0) {
  return box([-size, -size, z - 2], [size, size, z]);
}

let gid = 0;
function globalId() {
  gid += 1;
  return `0${gid.toString(36).padStart(21, 'x')}`.slice(0, 22);
}

function element(
  id: string,
  ifcClass: string,
  name: string,
  color: string,
  mesh: { positions: number[]; indices: number[] } | null,
  opacity = 1,
): BimElement {
  return {
    id,
    global_id: globalId(),
    ifc_class: ifcClass,
    name,
    color,
    opacity,
    pickable: true,
    properties: { Material: ifcClass === 'IfcGeographicElement' ? 'Soil' : 'Concrete' },
    mesh,
    water_surface: null,
  };
}

function water(id: string, polygon: [number, number][], levelSensor: string, datum: number) {
  return {
    ...element(id, 'IfcGeographicElement', 'Water body', '#2f6fa8', null, 0.7),
    pickable: false,
    water_surface: { polygon, level_sensor: levelSensor, datum_level: datum },
  } satisfies BimElement;
}

// ------------------------------------------------------------------ seeded assets
interface Seed {
  id: string;
  name: string;
  type: AssetType;
  lon: number;
  lat: number;
  datum: number;
  description: string;
}

export const seeds: Seed[] = [
  {
    id: 'alpine-dam',
    name: 'Alpine Dam',
    type: 'dam',
    lon: 8.32,
    lat: 46.6,
    datum: 1800,
    description: 'Earth-fill embankment dam',
  },
  {
    id: 'red-ridge-mine',
    name: 'Red Ridge Mine',
    type: 'mine',
    lon: 121.4,
    lat: -22.3,
    datum: 450,
    description: 'Open-pit iron ore mine',
  },
  {
    id: 'lakeshore-wall',
    name: 'Lakeshore Wall',
    type: 'lake',
    lon: 9.0,
    lat: 45.9,
    datum: 199,
    description: 'Lakeside retaining wall',
  },
  {
    id: 'central-station',
    name: 'Central Station',
    type: 'metro_station',
    lon: 2.35,
    lat: 48.86,
    datum: 35,
    description: 'Cut-and-cover metro box',
  },
  {
    id: 'north-runway',
    name: 'North Runway',
    type: 'airport',
    lon: 4.76,
    lat: 52.31,
    datum: -4,
    description: 'Runway 18R embankment',
  },
];

export function buildModel(seed: Seed): BimModel {
  const elements: BimElement[] = [];
  switch (seed.type) {
    case 'dam':
      elements.push(
        element('ground', 'IfcGeographicElement', 'Valley floor', '#a7a98f', ground(400, 0)),
      );
      elements.push(
        element(
          'embankment',
          'IfcEarthworksFill',
          'Embankment',
          '#b9a27a',
          embankment(-180, 180, 10, 120, 40),
        ),
      );
      elements.push(
        element('spillway', 'IfcWall', 'Spillway', '#9ea4a8', box([185, -20, 0], [205, 20, 42])),
      );
      elements.push(
        water(
          'reservoir',
          [
            [-180, 20],
            [180, 20],
            [180, 380],
            [-180, 380],
          ],
          'RL-01',
          seed.datum,
        ),
      );
      break;
    case 'mine':
      elements.push(
        element(
          'pit-floor',
          'IfcGeographicElement',
          'Pit floor',
          '#a5785a',
          box([-120, -120, -62], [120, 120, -60]),
        ),
      );
      elements.push(
        element(
          'north-wall',
          'IfcGeographicElement',
          'North wall',
          '#b98863',
          box([-200, 120, -60], [200, 200, 0]),
        ),
      );
      elements.push(
        element(
          'south-wall',
          'IfcGeographicElement',
          'South wall',
          '#b98863',
          box([-200, -200, -60], [200, -120, 0]),
        ),
      );
      elements.push(
        element(
          'haul-road',
          'IfcCivilElement',
          'Haul road',
          '#7d7f7c',
          box([120, -120, -60], [200, 120, -40]),
        ),
      );
      break;
    case 'lake':
      elements.push(
        element(
          'ground',
          'IfcGeographicElement',
          'Shore',
          '#a7a98f',
          box([-300, -300, -2], [300, 0, 6]),
        ),
      );
      elements.push(
        element('wall', 'IfcWall', 'Retaining wall', '#9ea4a8', box([-250, 0, -4], [250, 4, 10])),
      );
      elements.push(
        water(
          'lake',
          [
            [-300, 4],
            [300, 4],
            [300, 300],
            [-300, 300],
          ],
          'RL-01',
          seed.datum,
        ),
      );
      break;
    case 'metro_station':
      elements.push(
        element('ground', 'IfcGeographicElement', 'Street level', '#9b9b92', ground(200, 0), 0.9),
      );
      elements.push(
        element(
          'box',
          'IfcWall',
          'Station box',
          '#9ea4a8',
          box([-90, -15, -25], [90, 15, 0]),
          0.85,
        ),
      );
      elements.push(
        element('slab', 'IfcSlab', 'Platform slab', '#c4c7c9', box([-85, -12, -20], [85, 12, -19])),
      );
      break;
    case 'airport':
      elements.push(
        element('ground', 'IfcGeographicElement', 'Airfield', '#93a07f', ground(500, 0)),
      );
      elements.push(
        element(
          'runway',
          'IfcCourse',
          'Runway 18R',
          '#4d5156',
          box([-30, -450, 0], [30, 450, 1.5]),
        ),
      );
      break;
  }
  return {
    project: { name: seed.name, global_id: globalId(), schema_name: 'IFC4X3' },
    site: {
      origin: { longitude: seed.lon, latitude: seed.lat, height: 0 },
      datum_level: seed.datum,
      frame: 'local-enu-m',
    },
    elements,
  };
}

type SensorSeed = [code: string, kind: string, e: number, n: number, u: number, zone: string];

const sensorSeeds: Record<AssetType, SensorSeed[]> = {
  tailings: [
    ['PL-01', 'level_gauge', 0, 80, 30, 'Decant pond'],
    ['RG-01', 'rain_gauge', 150, -60, 2, 'Crest'],
    ['PZ-01', 'piezometer', -40, 0, 10, 'Embankment'],
    ['PZ-02', 'piezometer', 40, 0, 10, 'Embankment'],
    ['SW-01', 'seepage_weir', 0, -60, 0, 'Toe'],
    ['IN-01', 'inclinometer', 0, -30, 18, 'Downstream slope'],
  ],
  dam: [
    ['RL-01', 'level_gauge', 0, 60, 35, 'Reservoir'],
    ['RG-01', 'rain_gauge', 200, -80, 2, 'Crest'],
    ['PZ-01', 'piezometer', -60, 0, 10, 'Core'],
    ['PZ-02', 'piezometer', 0, 0, 10, 'Core'],
    ['PZ-03', 'piezometer', 60, 10, 8, 'Core'],
    ['PZ-04', 'piezometer', 0, -40, 4, 'Downstream toe'],
    ['IN-01', 'inclinometer', -40, -30, 20, 'Downstream slope'],
    // v0.6 reduction layer; kept before SP-01 so fixture sensor picks stay stable.
    ['IP-01', 'inclinometer_profile', 40, -35, 18, 'Downstream slope'],
    ['VW-01', 'vw_piezometer', -20, 5, 6, 'Core'],
    ['SP-01', 'settlement_point', 20, 0, 40, 'Crest'],
  ],
  mine: [
    ['RG-01', 'rain_gauge', 180, 0, 0, 'Office'],
    ['PZ-01', 'piezometer', -100, 150, -20, 'North wall'],
    ['IN-01', 'inclinometer', 0, 160, -10, 'North wall'],
    ['IN-02', 'inclinometer', 0, -160, -10, 'South wall'],
    ['SG-01', 'strain_gauge', 150, 50, -45, 'Haul road'],
  ],
  lake: [
    ['RL-01', 'level_gauge', 0, 50, 0, 'Lake'],
    ['RG-01', 'rain_gauge', -200, -200, 6, 'Shore'],
    ['PZ-01', 'piezometer', -100, -10, 0, 'Behind wall'],
    ['PZ-02', 'piezometer', 100, -10, 0, 'Behind wall'],
    ['IN-01', 'inclinometer', 0, 2, 5, 'Wall'],
  ],
  metro_station: [
    ['RG-01', 'rain_gauge', 150, 100, 0, 'Street'],
    ['PZ-01', 'piezometer', -60, 20, -15, 'East side'],
    ['IN-01', 'inclinometer', 0, 16, -12, 'Diaphragm wall'],
    ['SG-01', 'strain_gauge', -40, 0, -20, 'Platform'],
    ['SG-02', 'strain_gauge', 40, 0, -20, 'Platform'],
    ['SP-01', 'settlement_point', 0, 30, 0, 'Street'],
  ],
  airport: [
    ['RG-01', 'rain_gauge', 100, 0, 0, 'Apron'],
    ['SP-01', 'settlement_point', 0, -300, 1.5, 'North threshold'],
    ['SP-02', 'settlement_point', 0, 0, 1.5, 'Mid runway'],
    ['SP-03', 'settlement_point', 0, 300, 1.5, 'South threshold'],
    ['PZ-01', 'piezometer', 40, 0, -3, 'Embankment'],
  ],
};

export function kindInfo(kind: string) {
  return sensorKinds.find((k) => k.kind === kind);
}

export function makeSensor(
  assetId: string,
  [code, kind, east, north, up, zone]: SensorSeed,
  status: Status,
): Sensor {
  const info = kindInfo(kind);
  return {
    code,
    asset_id: assetId,
    kind,
    unit: info?.unit ?? '',
    role: info?.role ?? 'response',
    description: `${info?.label ?? kind} ${code}`,
    position: { east, north, up },
    zone,
    host_element: null,
    drivers: info?.default_drivers ?? [],
    alert_level: info?.role === 'response' ? 100 : null,
    data_source: 'simulated',
    status,
    latest_value: Math.round(rng(code.length * 31 + east)() * 1000) / 10,
    latest_timestamp: new Date(DATA_END).toISOString(),
    created_at: new Date(DATA_START).toISOString(),
    data_type: info?.data_type ?? 'scalar',
  };
}

function statusFor(seedIndex: number, sensorIndex: number, role: string): Status {
  if (role === 'driver') return 'OK';
  if (seedIndex === 0 && sensorIndex === 4) return 'ALERT';
  if (seedIndex === 1 && sensorIndex === 2) return 'WATCH';
  if (seedIndex === 3 && sensorIndex === 1) return 'ALERT';
  return 'OK';
}

export function counts(sensors: Sensor[]): StatusCounts {
  const c: StatusCounts = { OK: 0, WATCH: 0, ALERT: 0, UNKNOWN: 0 };
  for (const s of sensors) c[s.status] = (c[s.status] ?? 0) + 1;
  return c;
}

export function overall(c: StatusCounts): Status {
  if (c.ALERT) return 'ALERT';
  if (c.WATCH) return 'WATCH';
  if (c.OK) return 'OK';
  return 'UNKNOWN';
}

export function timestamps(): string[] {
  return Array.from({ length: DAYS }, (_, i) => new Date(DATA_START + i * DAY_MS).toISOString());
}

export function driverSeries(driver: Driver, seed: number): number[] {
  const r = rng(seed);
  return Array.from({ length: DAYS }, (_, i) => {
    const season = Math.sin((2 * Math.PI * i) / 365);
    switch (driver) {
      case 'water_level':
        return Math.round((30 + 6 * season + r()) * 100) / 100;
      case 'rainfall':
        return r() < 0.7 ? 0 : Math.round(r() * 40 * 10) / 10;
      case 'temperature':
        return Math.round((12 + 10 * season + 2 * r()) * 10) / 10;
      case 'excavation':
        return Math.round(Math.min(25, i / 12) * 10) / 10;
      case 'traffic':
        return Math.round(300 + 50 * r() + (i % 7 < 5 ? 80 : 0));
      case 'barometric_pressure':
        return (
          Math.round((101.3 + 1.2 * Math.sin((2 * Math.PI * i) / 9) + (r() - 0.5)) * 100) / 100
        );
    }
  });
}

export function residualSeries(code: string, status: Status): (number | null)[] {
  const r = rng(code.charCodeAt(0) * 97 + code.charCodeAt(3));
  return Array.from({ length: DAYS }, (_, i) => {
    const base = (r() - 0.5) * 1.6;
    const ramp =
      status === 'ALERT'
        ? Math.max(0, (i - 300) / 15)
        : status === 'WATCH'
          ? Math.max(0, (i - 320) / 20)
          : 0;
    if (i % 97 === 13) return null;
    return Math.round((base + ramp) * 100) / 100;
  });
}

export interface MockAsset {
  detail: Omit<AssetDetail, 'sensor_count' | 'status_counts' | 'overall_status'>;
  model: BimModel;
  sensors: Sensor[];
}

export function buildAsset(seed: Seed, seedIndex: number, withSensors = true): MockAsset {
  const drivers = assetTypes.find((t) => t.type === seed.type)?.drivers ?? [];
  const sensors = withSensors
    ? sensorSeeds[seed.type].map((s, i) =>
        makeSensor(seed.id, s, statusFor(seedIndex, i, kindInfo(s[1])?.role ?? 'response')),
      )
    : [];
  const created = new Date(DATA_START).toISOString();
  return {
    detail: {
      id: seed.id,
      name: seed.name,
      type: seed.type,
      location: { longitude: seed.lon, latitude: seed.lat, height: 0 },
      description: seed.description,
      updated_at: new Date(DATA_END - seedIndex * 3_600_000).toISOString(),
      created_at: created,
      datum_level: seed.datum,
      extent: { east: [-400, 400], north: [-400, 400], up: [-60, 50] },
      drivers: Object.fromEntries(
        drivers.map((d) => [
          d,
          d === 'water_level' ? 'RL-01' : d === 'rainfall' ? 'RG-01' : `${d} feed`,
        ]),
      ),
      data_start: withSensors ? new Date(DATA_START).toISOString() : null,
      data_end: withSensors ? new Date(DATA_END).toISOString() : null,
    },
    model: buildModel(seed),
    sensors,
  };
}

export function buildTimeline(asset: MockAsset): Timeline {
  const drivers: Timeline['drivers'] = {};
  Object.keys(asset.detail.drivers).forEach((d, i) => {
    drivers[d as Driver] = driverSeries(d as Driver, i + 7);
  });
  const residual_z: Timeline['residual_z'] = {};
  for (const s of asset.sensors) {
    if (s.role === 'response') residual_z[s.code] = residualSeries(s.code, s.status);
  }
  return { freq: 'D', timestamps: timestamps(), drivers, residual_z };
}

/** Daily readings (+ expected for response sensors) of a mock sensor. */
export function readingsSeries(a: MockAsset, s: Sensor): Series {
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
