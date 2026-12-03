import type { AssetStatus, Sensor, Status, TarpStatus } from '../../api/types';
import { designTone } from '../../components/viz/tarp';

export interface AttentionItem {
  code: string;
  kind: string;
  /** Statistical signal (residual health). */
  status: Status;
  /** Design signal (TARP level); independent, never merged with `status`. */
  design: TarpStatus | null;
  /** One plain-language line: why this instrument needs attention. */
  reason: string;
  z: number | null;
}

export interface Attention {
  /** Worst statistical status among the instruments (OK when nothing needs attention). */
  level: Status;
  /** Most severe design (TARP) status among the instruments; null when none above normal. */
  designWorst: TarpStatus | null;
  /** Headline, e.g. "All normal" or "3 instruments need attention". */
  headline: string;
  /** Second line with the counts by level. */
  detail: string;
  items: AttentionItem[];
}

const SEV: Record<Status, number> = { ALERT: 0, WATCH: 1, UNKNOWN: 2, OK: 3 };
const DSEV = { critical: 0, warning: 1, normal: 3 } as const;

const designSev = (d: TarpStatus | null | undefined) =>
  d?.level ? DSEV[designTone(d.level, d.rank, d.levels)] : 3;
const statAbnormal = (s: Status) => s === 'ALERT' || s === 'WATCH';

function plural(n: number, one: string, many = `${one}s`) {
  return `${n} ${n === 1 ? one : many}`;
}

/**
 * The calm one-line answer of Monitor mode (exception-based: "All normal" unless something
 * is abnormal). Uses GET /status rows (with reasons) when present, else the sensor list.
 */
export function attentionOf(
  status: AssetStatus | undefined,
  sensors: Sensor[],
  design: Record<string, TarpStatus | null | undefined> = {},
): Attention {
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
  const items: AttentionItem[] = rows
    .map((r) => ({ ...r, design: design[r.code] ?? null }))
    .filter((r) => statAbnormal(r.status) || designSev(r.design) < 3)
    // Ordering only (the two signals are still shown separately): the more severe of the
    // two first, then statistical, then design severity, then |z|.
    .sort(
      (a, b) =>
        Math.min(SEV[a.status], designSev(a.design)) -
          Math.min(SEV[b.status], designSev(b.design)) ||
        SEV[a.status] - SEV[b.status] ||
        designSev(a.design) - designSev(b.design) ||
        Math.abs(b.z ?? 0) - Math.abs(a.z ?? 0) ||
        a.code.localeCompare(b.code),
    )
    .map((r) => {
      const last = r.design?.crossings?.[r.design.crossings.length - 1];
      return {
        ...r,
        reason: statAbnormal(r.status)
          ? r.reason ||
            (r.status === 'ALERT'
              ? 'Reading outside its expected range'
              : 'Reading drifting from its expected range')
          : `TARP ${r.design?.level ?? ''}${last ? `: ${last.trigger}` : ''}`,
      };
    });
  const alerts = items.filter((i) => i.status === 'ALERT').length;
  const watch = items.filter((i) => i.status === 'WATCH').length;
  const designItems = items.filter((i) => designSev(i.design) < 3);
  const designWorst =
    [...designItems].sort(
      (a, b) =>
        designSev(a.design) - designSev(b.design) || (b.design?.rank ?? 0) - (a.design?.rank ?? 0),
    )[0]?.design ?? null;
  const level: Status = alerts ? 'ALERT' : watch ? 'WATCH' : 'OK';
  const total = rows.length;
  if (!total)
    return {
      level: 'UNKNOWN',
      designWorst: null,
      headline: 'No instruments yet',
      detail: '',
      items: [],
    };
  if (!items.length)
    return {
      level: 'OK',
      designWorst: null,
      headline: 'All normal',
      detail: `${plural(total, 'instrument')} within their expected range`,
      items: [],
    };
  const parts = [
    alerts ? plural(alerts, 'alert') : '',
    watch ? `${watch} watch` : '',
    designItems.length ? `${designItems.length} above TARP normal` : '',
  ].filter(Boolean);
  return {
    level,
    designWorst,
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
