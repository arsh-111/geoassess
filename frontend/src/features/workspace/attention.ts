import type { AssetStatus, Sensor, Status } from '../../api/types';

export interface AttentionItem {
  code: string;
  kind: string;
  status: Exclude<Status, 'OK' | 'UNKNOWN'>;
  /** One plain-language line: why this instrument needs attention. */
  reason: string;
  z: number | null;
}

export interface Attention {
  /** Worst status among the instruments (OK when nothing needs attention). */
  level: Status;
  /** Headline, e.g. "All normal" or "3 instruments need attention". */
  headline: string;
  /** Second line with the counts by level. */
  detail: string;
  items: AttentionItem[];
}

const SEV: Record<Status, number> = { ALERT: 0, WATCH: 1, UNKNOWN: 2, OK: 3 };

function plural(n: number, one: string, many = `${one}s`) {
  return `${n} ${n === 1 ? one : many}`;
}

/**
 * The calm one-line answer of Monitor mode (exception-based: "All normal" unless something
 * is abnormal). Uses GET /status rows (with reasons) when present, else the sensor list.
 */
export function attentionOf(status: AssetStatus | undefined, sensors: Sensor[]): Attention {
  const rows = status?.sensors.length
    ? status.sensors.map((r) => ({
        code: r.code,
        kind: r.kind,
        status: r.status,
        reason: r.reasons[0] ?? '',
        z: r.residual_z_30d ?? null,
      }))
    : sensors
        .filter((s) => s.role === 'response')
        .map((s) => ({ code: s.code, kind: s.kind, status: s.status, reason: '', z: null }));
  const items = rows
    .filter((r): r is AttentionItem => r.status === 'ALERT' || r.status === 'WATCH')
    .sort(
      (a, b) =>
        SEV[a.status] - SEV[b.status] ||
        Math.abs(b.z ?? 0) - Math.abs(a.z ?? 0) ||
        a.code.localeCompare(b.code),
    )
    .map((r) => ({
      ...r,
      reason:
        r.reason ||
        (r.status === 'ALERT'
          ? 'Reading outside its expected range'
          : 'Reading drifting from its expected range'),
    }));
  const alerts = items.filter((i) => i.status === 'ALERT').length;
  const watch = items.length - alerts;
  const total = rows.length;
  if (!total) return { level: 'UNKNOWN', headline: 'No instruments yet', detail: '', items: [] };
  if (!items.length)
    return {
      level: 'OK',
      headline: 'All normal',
      detail: `${plural(total, 'instrument')} within their expected range`,
      items: [],
    };
  const parts = [alerts ? plural(alerts, 'alert') : '', watch ? `${watch} watch` : ''].filter(
    Boolean,
  );
  return {
    level: alerts ? 'ALERT' : 'WATCH',
    headline: `${plural(items.length, 'instrument')} need${items.length === 1 ? 's' : ''} attention`,
    detail: `${parts.join(' · ')} of ${plural(total, 'instrument')}`,
    items,
  };
}

/** One-line reason for a gallery tile, from the status counts only. */
export function tileReason(counts: Partial<Record<Status, number>>, sensorCount: number) {
  if (!sensorCount) return 'No instruments yet';
  const a = counts.ALERT ?? 0;
  const w = counts.WATCH ?? 0;
  if (!a && !w) return `All ${plural(sensorCount, 'instrument')} normal`;
  const parts = [a ? plural(a, 'alert') : '', w ? `${w} on watch` : ''].filter(Boolean);
  return `${parts.join(', ')} of ${plural(sensorCount, 'instrument')}`;
}
