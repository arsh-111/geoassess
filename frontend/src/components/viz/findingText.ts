import type { TrackRecord, Verdict } from '../../api/types';

export const VERDICT_LABEL: Record<Verdict, string> = {
  confirmed: 'Confirmed',
  false_alarm: 'False alarm',
  known_cause: 'Known cause',
};

const DATE_FMT = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  timeZone: 'UTC',
});
export const longDate = (iso: string) => DATE_FMT.format(new Date(iso));

/** "Verdict: Confirmed by Ana, 25 Nov 2026" (author and date when known). */
export function verdictText(verdict: Verdict, by?: string | null, at?: string | null): string {
  return `Verdict: ${VERDICT_LABEL[verdict]}${by ? ` by ${by}` : ''}${at ? `, ${longDate(at)}` : ''}`;
}

export const BASIS_LABEL: Record<TrackRecord['basis'], string> = {
  ground_truth: 'Validated against simulated incidents',
  analyst_verdicts: 'Based on your verdicts',
  none: 'No history yet',
};
