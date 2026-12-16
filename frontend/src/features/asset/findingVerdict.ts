import type {
  AlertAck,
  AlertEpisode,
  AlertTimeline,
  BehaviourFinding,
  Verdict,
} from '../../api/types';

/**
 * Where a finding's analyst verdict is stored. Only related alert episodes with
 * `source == "behaviour"` count for the behaviour track record, so a verdict is posted to and
 * read from those episodes only; health / quality / MSPC episodes of the same finding keep
 * whatever acknowledgement an engineer gave them.
 */
export interface VerdictTarget {
  /** The finding's related episodes with source "behaviour" (resolved via the alert timeline). */
  episodes: AlertEpisode[];
  /** Other findings that point at one of the same behaviour episodes (a shared target). */
  sharedWith: BehaviourFinding[];
  /** Current verdict, read from the behaviour episodes only. */
  verdict: Verdict | null;
  /** Who recorded the verdict (`verdict_by`; older servers: the acknowledger). */
  by: string | null;
  /** When the verdict was recorded (`verdict_at`), if the server reports it. */
  at: string | null;
}

const NOTE_MAX = 500;

/** Resolve each finding's verdict target(s); `undefined` while the alert timeline is unknown. */
export function verdictTargets(
  findings: BehaviourFinding[],
  alerts: AlertTimeline | undefined,
): Map<string, VerdictTarget> | undefined {
  if (!alerts) return undefined;
  const behaviour = new Map(
    alerts.episodes.filter((e) => e.source === 'behaviour').map((e) => [e.id, e]),
  );
  const episodesOf = new Map(
    findings.map((f) => [
      f.id,
      [...new Set(f.related_alert_ids ?? [])].flatMap((id) => {
        const e = behaviour.get(id);
        return e ? [e] : [];
      }),
    ]),
  );
  const findingsOfEpisode = new Map<string, BehaviourFinding[]>();
  findings.forEach((f) =>
    episodesOf.get(f.id)!.forEach((e) => {
      findingsOfEpisode.set(e.id, [...(findingsOfEpisode.get(e.id) ?? []), f]);
    }),
  );
  return new Map(
    findings.map((f) => {
      const episodes = episodesOf.get(f.id)!;
      const shared = new Map<string, BehaviourFinding>();
      episodes.forEach((e) =>
        (findingsOfEpisode.get(e.id) ?? []).forEach((o) => {
          if (o.id !== f.id) shared.set(o.id, o);
        }),
      );
      const withVerdict = episodes.find((e) => e.verdict);
      return [
        f.id,
        {
          episodes,
          sharedWith: [...shared.values()],
          verdict: withVerdict?.verdict ?? null,
          by: withVerdict ? (withVerdict.verdict_by ?? withVerdict.acknowledged_by ?? null) : null,
          at: withVerdict?.verdict_at ?? null,
        },
      ];
    }),
  );
}

/**
 * The AlertAck to post for a verdict on one behaviour episode, always under the analyst's own
 * name (the backend records it as `verdict_by` / `verdict_at`). Backend semantics
 * (`services/analytics/repository.py::upsert_ack`): on an already-acknowledged episode the
 * acknowledgement (name, time, note) is kept and only the verdict fields change, a non-empty
 * note being appended as "<by>: <note>". So the finding note is sent only for an
 * unacknowledged episode; otherwise the note is empty, which appends nothing.
 */
export function verdictAck(
  episode: AlertEpisode,
  finding: BehaviourFinding,
  verdict: Verdict,
  by: string,
): AlertAck {
  if (episode.acknowledged) return { acknowledged_by: by, note: '', verdict };
  const note = `Verdict on finding: ${finding.headline}`;
  return {
    acknowledged_by: by,
    note: note.length > NOTE_MAX ? `${note.slice(0, NOTE_MAX - 1)}…` : note,
    verdict,
  };
}
