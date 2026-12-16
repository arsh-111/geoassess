import type { Status, ZoneState } from '../../api/types';
import { designTone } from '../../components/viz/tarp';

/**
 * Zone state for the 3D zone layer and the zone list: one tone from the two signals and the
 * adaptive alarms (never merged into a status: the text names each one).
 */
export type ZoneTone = 'normal' | 'warning' | 'critical';

export function zoneTone(z: ZoneState): ZoneTone {
  const design = designTone(z.design_level, z.design_rank);
  if (z.statistical_signal === 'ALERT' || design === 'critical') return 'critical';
  if (z.statistical_signal === 'WATCH' || design === 'warning' || (z.early_warning ?? []).length)
    return 'warning';
  return 'normal';
}

const STATUS_WORD: Record<Status, string> = {
  OK: 'normal',
  WATCH: 'watch',
  ALERT: 'alert',
  UNKNOWN: 'unknown',
};

/** "core · statistical alert · TARP Red · shift: PZ-03" */
export function zoneText(z: ZoneState): string {
  const parts = [z.zone, `statistical ${STATUS_WORD[z.statistical_signal]}`];
  if (z.design_level) parts.push(`TARP ${z.design_level}`);
  const ew = z.early_warning ?? [];
  if (ew.length) parts.push(`shift: ${ew.join(', ')}`);
  return parts.join(' · ');
}

export const ZONE_HEX: Record<ZoneTone, string> = {
  normal: '#6f7780',
  warning: '#fab219',
  critical: '#d03b3b',
};

const PART_LABEL: Record<string, string> = {
  design: 'TARP',
  statistical: 'statistical',
  departure: 'departure',
  shift: 'shift alarms',
};

/** "Criticality 62 (high): TARP 0.67, statistical 0.50, …" — the index with its parts. */
export function criticalityText(z: ZoneState): string | null {
  if (z.criticality == null) return null;
  const parts = Object.entries(z.criticality_parts ?? {})
    .map(([k, v]) => `${PART_LABEL[k] ?? k} ${v.toFixed(2)}`)
    .join(', ');
  return `Criticality ${Math.round(z.criticality)} (${z.criticality_band}): ${parts}`;
}
