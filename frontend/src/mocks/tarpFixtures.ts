import type {
  AuditEvent,
  DesignEnvelope,
  Escalation,
  Sensor,
  TarpCrossing,
  TarpLevelDef,
  TarpPlan,
  TarpStatus,
} from '../api/types';
import { DATA_END, DATA_START } from './fixtures';

/**
 * v0.6 Phase 2 mock data: TARP plans, design envelopes, crossings, escalations and audit
 * events. Deterministic (anchored on DATA_END), except the live escalation deadlines, which
 * are relative to "now" so the countdown shows both "due in" and "overdue".
 *
 * Alpine Dam (the first seed) carries the interesting cases:
 *  - PZ-02: statistical OK but design Amber (reading above its design envelope);
 *  - PZ-03: statistical ALERT and design Red (crossing with a data-quality caveat);
 *  - PZ-01: plan defined, Green; every other instrument: no plan.
 */

const DAY = 86_400_000;
const HOUR = 3_600_000;
const iso = (ms: number) => new Date(ms).toISOString();

export const DEFAULT_LEVELS = ['Green', 'Amber', 'Red', 'Black'];

export function planLevels(unit: string): TarpLevelDef[] {
  const levels: TarpLevelDef[] = [
    {
      name: 'Green',
      rank: 0,
      triggers: [],
      required_actions: ['Routine monitoring at the normal frequency'],
      responsible_role: 'Monitoring technician',
      response_time_h: null,
      escalation_chain: [],
    },
    {
      name: 'Amber',
      rank: 1,
      triggers: [
        {
          kind: 'value',
          basis: 'reading',
          operator: '>=',
          threshold: 60,
          window_days: null,
          persistence_hours: 24,
        },
        {
          kind: 'value',
          basis: 'envelope_margin',
          operator: '<=',
          threshold: 0,
          window_days: null,
          persistence_hours: 48,
        },
      ],
      required_actions: [
        'Verify the reading with a manual dip',
        'Increase reading frequency to every 6 h',
        'Inform the dam safety engineer',
      ],
      responsible_role: 'Dam safety engineer',
      response_time_h: 24,
      escalation_chain: ['Senior geotechnical engineer', 'Dam owner representative'],
    },
    {
      name: 'Red',
      rank: 2,
      triggers: [
        {
          kind: 'value',
          basis: 'reading',
          operator: '>=',
          threshold: 75,
          window_days: null,
          persistence_hours: 12,
        },
        {
          kind: 'rate',
          basis: 'reading',
          operator: '>=',
          threshold: 2,
          window_days: 7,
          persistence_hours: 0,
        },
      ],
      required_actions: [
        'Site inspection of the downstream toe within 12 h',
        'Lower the reservoir drawdown rate',
        'Notify the regulator',
      ],
      responsible_role: 'Senior geotechnical engineer',
      response_time_h: 12,
      escalation_chain: ['Dam owner representative'],
    },
    {
      name: 'Black',
      rank: 3,
      triggers: [
        {
          kind: 'value',
          basis: 'reading',
          operator: '>=',
          threshold: 90,
          window_days: null,
          persistence_hours: 0,
        },
      ],
      required_actions: ['Activate the emergency action plan', 'Evacuate the downstream zone'],
      responsible_role: 'Dam owner representative',
      response_time_h: 2,
      escalation_chain: [],
    },
  ];
  return levels.map((l) => ({
    ...l,
    required_actions: (l.required_actions ?? []).map((a) => a.replace('kPa', unit)),
  }));
}

const actionsOf = (i: number) => planLevels('kPa')[i]?.required_actions ?? [];

interface Seeded {
  plans: Map<string, TarpPlan>;
  envelopes: Map<string, DesignEnvelope>;
  crossings: Map<string, TarpCrossing[]>;
  escalations: Escalation[];
  audit: AuditEvent[];
}

function plan(code: string, unit: string, version: number): TarpPlan {
  return {
    sensor_code: code,
    version,
    updated_at: iso(DATA_START + 5 * DAY),
    updated_by: 'J. Meier',
    source: 'Dam safety TARP rev. C (2025), table 4.2',
    levels: planLevels(unit),
  };
}

/** Time-basis envelope around the mock expectation, narrowed at the end so PZ-02 exceeds. */
export function envelopeFor(code: string, exceedLastDays = 30): DesignEnvelope {
  const points = [];
  const n = 13;
  for (let k = 0; k < n; k += 1) {
    const ms = DATA_START + ((DATA_END - DATA_START) * k) / (n - 1);
    const i = Math.round((ms - DATA_START) / DAY);
    const expected = 50 + 20 * Math.sin((2 * Math.PI * (i - 20)) / 365);
    const drop = ms >= DATA_END - exceedLastDays * DAY ? 9 : 0;
    points.push({
      x: iso(ms),
      expected: Math.round((expected - drop) * 100) / 100,
      lower: Math.round((expected - drop - 6) * 100) / 100,
      upper: Math.round((expected - drop + 6) * 100) / 100,
    });
  }
  return {
    id: `env-${code}`,
    sensor_code: code,
    basis: 'time',
    load_driver: null,
    points,
    source: 'FEM seepage model run 2024-03, section B (design case: normal operation)',
    imported_at: iso(DATA_START + 3 * DAY),
    imported_by: 'J. Meier',
  };
}

export function seedTarp(assetId: string, sensors: Sensor[], rich: boolean): Seeded {
  const out: Seeded = {
    plans: new Map(),
    envelopes: new Map(),
    crossings: new Map(),
    escalations: [],
    audit: [],
  };
  const now = Date.now();
  const has = (c: string) => sensors.some((s) => s.code === c);
  const unitOf = (c: string) => sensors.find((s) => s.code === c)?.unit ?? '';
  let auditId = 0;
  const audit = (at: number, e: Omit<AuditEvent, 'id' | 'at'>) => {
    auditId += 1;
    out.audit.push({ id: auditId, at: iso(at), ...e });
  };

  if (has('PZ-01')) {
    out.plans.set('PZ-01', plan('PZ-01', unitOf('PZ-01'), 1));
    out.crossings.set('PZ-01', []);
    audit(DATA_START + 5 * DAY, {
      actor: 'J. Meier',
      action: 'tarp.create',
      entity_type: 'tarp',
      entity_id: `${assetId}/PZ-01`,
      before: null,
      after: { version: 1, levels: DEFAULT_LEVELS },
      note: 'Initial TARP from the dam safety report',
    });
  }
  if (!rich) return out;

  for (const code of ['PZ-02', 'PZ-03']) {
    if (!has(code)) continue;
    out.plans.set(code, plan(code, unitOf(code), code === 'PZ-03' ? 2 : 1));
    audit(DATA_START + 5 * DAY, {
      actor: 'J. Meier',
      action: 'tarp.create',
      entity_type: 'tarp',
      entity_id: `${assetId}/${code}`,
      before: null,
      after: { version: 1, levels: DEFAULT_LEVELS },
      note: '',
    });
  }
  if (has('PZ-02')) {
    out.envelopes.set('PZ-02', envelopeFor('PZ-02'));
    audit(DATA_START + 3 * DAY, {
      actor: 'J. Meier',
      action: 'envelope.import',
      entity_type: 'envelope',
      entity_id: `${assetId}/PZ-02`,
      before: null,
      after: { basis: 'time', points: 13 },
      note: 'FEM seepage model run 2024-03, section B',
    });
    out.crossings.set('PZ-02', [
      {
        at: iso(DATA_END - 200 * DAY),
        from_level: 'Green',
        to_level: 'Amber',
        trigger: 'envelope margin <= 0 for 48 h',
        value: 63.4,
        data_quality_caveat: false,
      },
      {
        at: iso(DATA_END - 170 * DAY),
        from_level: 'Amber',
        to_level: 'Green',
        trigger: 'condition clear for 48 h (de-escalation)',
        value: 52.1,
        data_quality_caveat: false,
      },
      {
        at: iso(DATA_END - 20 * DAY),
        from_level: 'Green',
        to_level: 'Amber',
        trigger: 'reading >= 60 kPa for 24 h',
        value: 61.2,
        data_quality_caveat: false,
      },
    ]);
    // Historical (replayed) escalation of the first crossing, closed at the time.
    const t0 = DATA_END - 200 * DAY;
    out.escalations.push({
      id: 'esc-pz02-hist',
      asset_id: assetId,
      sensor_code: 'PZ-02',
      level: 'Amber',
      triggered_at: iso(t0),
      required_actions: actionsOf(1),
      assignee_role: 'Dam safety engineer',
      deadline: iso(t0 + 24 * HOUR),
      status: 'closed',
      historical: true,
      history: [
        {
          at: iso(t0 + 2 * HOUR),
          actor: 'replay',
          kind: 'notified',
          text: 'LogNotifier: Dam safety engineer',
        },
        {
          at: iso(t0 + 30 * DAY),
          actor: 'replay',
          kind: 'closed',
          text: 'Level returned to Green',
        },
      ],
    });
    // Live Amber escalation, overdue and not yet acknowledged.
    const t1 = DATA_END - 20 * DAY;
    out.escalations.push({
      id: 'esc-pz02-amber',
      asset_id: assetId,
      sensor_code: 'PZ-02',
      level: 'Amber',
      triggered_at: iso(t1),
      required_actions: actionsOf(1),
      assignee_role: 'Dam safety engineer',
      deadline: iso(now - 3 * HOUR),
      status: 'open',
      historical: false,
      history: [
        {
          at: iso(t1 + 60_000),
          actor: 'system',
          kind: 'notified',
          text: 'LogNotifier: Dam safety engineer',
        },
      ],
    });
  }
  if (has('PZ-03')) {
    const t1 = DATA_END - 60 * DAY;
    const t2 = DATA_END - 12 * DAY;
    out.crossings.set('PZ-03', [
      {
        at: iso(t1),
        from_level: 'Green',
        to_level: 'Amber',
        trigger: 'reading >= 60 kPa for 24 h',
        value: 60.8,
        data_quality_caveat: false,
      },
      {
        at: iso(t2),
        from_level: 'Amber',
        to_level: 'Red',
        trigger: 'rate >= 2 kPa/day over 7 days',
        value: 76.3,
        data_quality_caveat: true,
      },
    ]);
    out.escalations.push({
      id: 'esc-pz03-amber',
      asset_id: assetId,
      sensor_code: 'PZ-03',
      level: 'Amber',
      triggered_at: iso(t1),
      required_actions: actionsOf(1),
      assignee_role: 'Dam safety engineer',
      deadline: iso(t1 + 24 * HOUR),
      status: 'closed',
      historical: false,
      history: [
        { at: iso(t1 + 3 * HOUR), actor: 'A. Rossi', kind: 'acknowledged', text: '' },
        {
          at: iso(t1 + 5 * HOUR),
          actor: 'A. Rossi',
          kind: 'action',
          text: 'Verify the reading with a manual dip',
        },
        {
          at: iso(t2),
          actor: 'A. Rossi',
          kind: 'closed',
          text: 'Superseded by the Red escalation',
        },
      ],
    });
    out.escalations.push({
      id: 'esc-pz03-red',
      asset_id: assetId,
      sensor_code: 'PZ-03',
      level: 'Red',
      triggered_at: iso(t2),
      required_actions: actionsOf(2),
      assignee_role: 'Dam owner representative',
      deadline: iso(now + 5 * HOUR + 20 * 60_000),
      status: 'escalated',
      historical: false,
      history: [
        {
          at: iso(t2 + 60_000),
          actor: 'system',
          kind: 'notified',
          text: 'SmtpNotifier: Senior geotechnical engineer',
        },
        {
          at: iso(t2 + 12 * HOUR),
          actor: 'system',
          kind: 'escalated',
          text: 'Deadline passed without acknowledgement; escalated to Dam owner representative',
        },
        {
          at: iso(t2 + 12 * HOUR + 60_000),
          actor: 'system',
          kind: 'notify_failed',
          text: 'WebhookNotifier: timeout after 3 retries',
        },
      ],
    });
  }
  // Older routine audit rows so the log has several pages.
  for (let k = 0; k < 40; k += 1) {
    const at = DATA_START + (10 + k * 8) * DAY;
    const ack = k % 2 === 0;
    audit(at, {
      actor: ack ? 'A. Rossi' : 'J. Meier',
      action: ack ? 'alert.ack' : 'alert_level.update',
      entity_type: ack ? 'alert' : 'sensor',
      entity_id: ack ? `alert-${k}` : `${assetId}/PZ-0${(k % 4) + 1}`,
      before: ack ? { acknowledged: false } : { alert_level: 100 },
      after: ack ? { acknowledged: true } : { alert_level: 95 + (k % 5) },
      note: ack ? 'Checked on site' : '',
    });
  }
  return out;
}

export function statusOf(
  code: string,
  plans: Map<string, TarpPlan>,
  crossings: Map<string, TarpCrossing[]>,
  envelopes: Map<string, DesignEnvelope>,
): TarpStatus {
  const p = plans.get(code);
  const env = envelopes.get(code);
  if (!p)
    return {
      sensor_code: code,
      level: null,
      rank: null,
      since: null,
      envelope: env ? 'inside' : 'none',
      envelope_margin: null,
      crossings: [],
      levels: [],
    };
  const list = crossings.get(code) ?? [];
  const last = list[list.length - 1];
  const level = last?.to_level ?? p.levels[0]!.name;
  return {
    sensor_code: code,
    level,
    rank: p.levels.find((l) => l.name === level)?.rank ?? 0,
    since: last?.at ?? p.updated_at,
    envelope: env ? (code === 'PZ-02' ? 'above' : 'inside') : 'none',
    envelope_margin: env ? (code === 'PZ-02' ? -3.4 : 4.1) : null,
    crossings: list,
    levels: [...p.levels].sort((a, b) => a.rank - b.rank).map((l) => l.name),
  };
}
