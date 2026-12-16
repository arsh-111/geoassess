import type { AlertEpisode, FieldCause } from '../../api/types';
import { fmtDate } from '../../components/viz';

/** Field verification: what an inspection on site confirmed as the cause. */
export const FIELD_CAUSES: { id: FieldCause; label: string }[] = [
  { id: 'structural', label: 'Structural (the asset is moving / leaking)' },
  { id: 'environmental', label: 'Environmental (loads, weather, within design)' },
  { id: 'instrument', label: 'Instrument (sensor fault, damage, drift)' },
  { id: 'telemetry', label: 'Telemetry (logger, transmission, data)' },
  { id: 'unknown', label: 'Unknown after inspection' },
];

export function fieldCauseText(e: Pick<AlertEpisode, 'field_cause' | 'inspected_at'>) {
  if (!e.field_cause) return null;
  const label = FIELD_CAUSES.find((c) => c.id === e.field_cause)?.label.split(' (')[0];
  return `Field check: ${label ?? e.field_cause}${e.inspected_at ? ` · inspected ${fmtDate(e.inspected_at)}` : ''}`;
}
