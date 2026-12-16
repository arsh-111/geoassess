import { useEffect, useState } from 'react';
import type { Escalation, EscalationAction, TarpStatus, TarpTrigger } from '../../api/types';
import { fmt } from '../../components/viz/utils';

const MIN = 60_000;
const HOUR = 60 * MIN;
const DAY = 24 * HOUR;

/** "2 d 3 h", "5 h 20 min", "12 min". */
export function durationText(ms: number) {
  const a = Math.abs(ms);
  if (a >= DAY) {
    const d = Math.floor(a / DAY);
    const h = Math.floor((a % DAY) / HOUR);
    return h ? `${d} d ${h} h` : `${d} d`;
  }
  if (a >= HOUR) {
    const h = Math.floor(a / HOUR);
    const m = Math.floor((a % HOUR) / MIN);
    return m ? `${h} h ${m} min` : `${h} h`;
  }
  return `${Math.max(1, Math.floor(a / MIN))} min`;
}

export interface DeadlineState {
  text: string;
  overdue: boolean;
}

/** Deadline countdown of one escalation relative to `now`. */
export function deadlineState(e: Escalation, now: number): DeadlineState {
  if (e.status === 'closed') return { text: 'closed', overdue: false };
  if (!e.deadline) return { text: 'no deadline', overdue: false };
  const due = Date.parse(e.deadline);
  if (e.historical)
    return {
      text: `deadline ${new Date(due).toISOString().slice(0, 16).replace('T', ' ')} UTC (historical, not escalated in real time)`,
      overdue: false,
    };
  const left = due - now;
  return left > 0
    ? { text: `due in ${durationText(left)}`, overdue: false }
    : { text: `overdue by ${durationText(left)}`, overdue: true };
}

const norm = (s: string) => s.trim().toLowerCase();

/** Required actions already recorded (an `action` history entry with the same text). */
export function doneActions(e: Escalation): Set<string> {
  const recorded = new Set(
    (e.history ?? []).filter((h) => h.kind === 'action').map((h) => norm(h.text ?? '')),
  );
  return new Set(e.required_actions.filter((a) => recorded.has(norm(a))));
}

export const STATE_LABEL: Record<Escalation['status'], string> = {
  open: 'Open',
  acknowledged: 'Acknowledged',
  actioned: 'Actioned',
  closed: 'Closed',
  escalated: 'Escalated',
};

export const HISTORY_LABEL: Record<EscalationAction['kind'], string> = {
  acknowledged: 'acknowledged',
  action: 'action',
  note: 'note',
  escalated: 'escalated',
  closed: 'closed',
  notified: 'notified',
  notify_failed: 'notification failed',
};

/** A level-only design status, so an escalation's level renders with the Design badge. */
export function levelOnly(code: string, level: string): TarpStatus {
  return {
    sensor_code: code,
    level,
    rank: null,
    since: null,
    envelope: 'none',
    envelope_margin: null,
    crossings: [],
    levels: [],
  };
}

/** Open escalations first (overdue, then soonest deadline), closed / historical after. */
export function sortEscalations(list: Escalation[]) {
  const key = (e: Escalation) => (e.deadline ? Date.parse(e.deadline) : Infinity);
  return [...list].sort(
    (a, b) => key(a) - key(b) || Date.parse(b.triggered_at) - Date.parse(a.triggered_at),
  );
}

/** Current time, refreshed every 30 s (deadline countdowns). */
export function useNow(intervalMs = 30_000) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), intervalMs);
    return () => window.clearInterval(id);
  }, [intervalMs]);
  return now;
}

export function triggerText(t: TarpTrigger, unit: string) {
  const basis = t.basis === 'envelope_margin' ? 'envelope margin' : 'reading';
  const what =
    t.kind === 'tof'
      ? `time to failure ${t.operator} ${fmt(t.threshold)} days (inverse velocity${t.window_days ? ` over ${fmt(t.window_days)} days` : ''})`
      : t.kind === 'rate'
      ? `rate ${t.operator} ${fmt(t.threshold)} ${unit}/day${t.window_days ? ` over ${fmt(t.window_days)} days` : ''}`
      : `${basis} ${t.operator} ${fmt(t.threshold)} ${unit}`;
  const persist = t.persistence_hours ? ` for ${fmt(t.persistence_hours)} h` : '';
  return `${what}${persist}`.replace(/\s+/g, ' ').trim();
}
