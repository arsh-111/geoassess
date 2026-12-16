import type { ReportNarrative, ReportSchedule, ReportScheduleCreate } from '../api/types';

/** Mock reports (dev / tests only). */
export const mockSchedules: ReportSchedule[] = [];

export function buildNarrative(assetId: string, name: string, assistant: boolean): ReportNarrative {
  return {
    asset_id: assetId,
    kind: 'status',
    generated_at: new Date().toISOString(),
    author: assistant ? 'assistant' : 'template',
    note: assistant ? 'rephrased by the assistant; numbers checked against the analyses' : '',
    sections: [
      {
        heading: 'Summary',
        text: `${name} has 6 response instruments. Statistical signal: 1 ALERT.`,
      },
      { heading: 'Data and review', text: 'An engineer must review it before it is relied on.' },
    ],
  };
}

export function scheduleFrom(assetId: string, b: ReportScheduleCreate): ReportSchedule {
  return {
    id: `rs-${Math.random().toString(16).slice(2, 14)}`,
    asset_id: assetId,
    kind: b.kind ?? 'status',
    cadence: b.cadence,
    hour_utc: b.hour_utc ?? 6,
    use_assistant: b.use_assistant ?? false,
    next_run: new Date(Date.now() + 86_400_000).toISOString(),
    last_run: null,
    last_error: null,
    created_at: new Date().toISOString(),
  };
}
