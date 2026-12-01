import type { Calibration, ManualReading } from '../../api/types';
import type { TsEvent, TsMarker } from '../../components/viz';
import { fmtDate } from '../../components/viz';

/**
 * Known instrument changes for the readings chart (data-reduction skill): every calibration
 * certificate boundary after the first one, and every probe-serial change between
 * consecutive manual readings. A step at one of these times is an instrument change, not a
 * structural signal.
 */
export function knownChanges(
  calibrations: Calibration[] | undefined,
  manual: ManualReading[] | undefined,
): TsEvent[] {
  const out: TsEvent[] = [];
  const cals = [...(calibrations ?? [])].sort(
    (a, b) => Date.parse(a.valid_from) - Date.parse(b.valid_from),
  );
  cals.slice(1).forEach((c, i) => {
    const prev = cals[i]!;
    out.push({
      id: `cal-${c.id}`,
      at: c.valid_from,
      label:
        prev.serial !== c.serial
          ? `probe / certificate change ${prev.serial} → ${c.serial}`
          : `new calibration certificate ${c.serial}`,
    });
  });
  const readings = [...(manual ?? [])].sort(
    (a, b) => Date.parse(a.timestamp) - Date.parse(b.timestamp),
  );
  for (let i = 1; i < readings.length; i += 1) {
    const a = readings[i - 1]!.probe_serial;
    const b = readings[i]!.probe_serial;
    if (!a || !b || a === b) continue;
    // Already covered by a certificate change within a month: keep one marker.
    const at = Date.parse(readings[i]!.timestamp);
    const covered = out.some((e) => Math.abs(Date.parse(e.at) - at) <= 31 * 86_400_000);
    if (!covered)
      out.push({
        id: `probe-${readings[i]!.timestamp}`,
        at: readings[i]!.timestamp,
        label: `probe change ${a} → ${b} (manual readings)`,
      });
  }
  return out.sort((x, y) => Date.parse(x.at) - Date.parse(y.at));
}

/** Manual readings as chart markers with reader, probe and notes in the tooltip. */
export function manualMarkers(manual: ManualReading[] | undefined): TsMarker[] {
  return (manual ?? []).map((m) => ({
    id: `manual-${m.timestamp}`,
    at: m.timestamp,
    value: m.value,
    label: 'Manual reading',
    detail: [
      `Reader: ${m.reader_id}`,
      ...(m.probe_serial ? [`Probe: ${m.probe_serial}`] : []),
      ...(m.notes ? [`Notes: ${m.notes}`] : []),
    ],
  }));
}

export const certPeriod = (c: Calibration) =>
  `${fmtDate(c.valid_from)} – ${c.valid_to ? fmtDate(c.valid_to) : 'open'}`;
