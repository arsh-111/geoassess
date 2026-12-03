import { useId, useRef, useState } from 'react';
import { ApiError, errorMessage } from '../../api/client';
import { isOpenEscalation, useEscalations, useUpdateEscalation } from '../../api/hooks/tarp';
import type { Escalation, EscalationUpdate } from '../../api/types';
import { ErrorBox } from '../../components/Feedback';
import { DesignBadge } from '../../components/SignalBadges';
import { fmtDateTime } from '../../components/viz';
import { readAckName, saveAckName } from '../asset/ackName';
import {
  deadlineState,
  doneActions,
  HISTORY_LABEL,
  levelOnly,
  sortEscalations,
  STATE_LABEL,
  useNow,
} from './escalationText';
import './tarp.css';

function EscalationCard({
  assetId,
  esc,
  now,
  actor,
  onNeedActor,
  showSensor,
  onSelectSensor,
}: {
  assetId: string;
  esc: Escalation;
  now: number;
  actor: string;
  onNeedActor: () => void;
  showSensor: boolean;
  onSelectSensor?: (code: string) => void;
}) {
  const update = useUpdateEscalation(assetId);
  const [text, setText] = useState('');
  const [localError, setLocalError] = useState<string | null>(null);
  const textId = useId();
  const deadline = deadlineState(esc, now);
  const done = doneActions(esc);
  const closed = esc.status === 'closed';
  const busy = update.isPending;

  const send = (action: EscalationUpdate['action'], body = text) => {
    setLocalError(null);
    if (!actor.trim()) {
      setLocalError('Enter your name first: every escalation step is recorded in the audit log.');
      onNeedActor();
      return;
    }
    if ((action === 'close' || action === 'note' || action === 'record_action') && !body.trim()) {
      setLocalError(
        action === 'close'
          ? 'A closing note is required.'
          : action === 'note'
            ? 'Write the note first.'
            : 'Describe the action taken.',
      );
      return;
    }
    update.mutate(
      { id: esc.id, body: { actor: actor.trim(), action, text: body.trim() } },
      { onSuccess: () => setText('') },
    );
  };

  const err = update.error;
  const errText =
    localError ??
    (err instanceof ApiError && err.status === 409
      ? `Not allowed now: ${err.problem.detail ?? err.problem.title}`
      : err
        ? errorMessage(err)
        : null);

  return (
    <li
      className={`esc-card is-${esc.status}${deadline.overdue ? ' is-overdue' : ''}`}
      aria-label={`Escalation ${esc.level} on ${esc.sensor_code}`}
    >
      <header className="esc-head">
        <DesignBadge design={levelOnly(esc.sensor_code, esc.level)} />
        {showSensor &&
          (onSelectSensor ? (
            <button
              type="button"
              className="btn btn-ghost btn-sm mono"
              onClick={() => onSelectSensor(esc.sensor_code)}
            >
              {esc.sensor_code}
            </button>
          ) : (
            <strong className="mono">{esc.sensor_code}</strong>
          ))}
        <span className={`esc-state is-${esc.status}`}>{STATE_LABEL[esc.status]}</span>
        {esc.historical && <span className="esc-hist">historical (replayed)</span>}
      </header>
      <p className="esc-meta small">
        <span>
          Assigned to <strong>{esc.assignee_role || '—'}</strong>
        </span>
        <span className={`esc-deadline${deadline.overdue ? ' is-overdue' : ''}`} role="timer">
          {deadline.overdue ? '⚠ ' : '⏱ '}
          {deadline.text}
        </span>
        <span className="muted">triggered {fmtDateTime(esc.triggered_at)}</span>
      </p>

      {esc.required_actions.length > 0 && (
        <fieldset className="esc-actions" disabled={closed || busy}>
          <legend className="small">Required actions</legend>
          <ul>
            {esc.required_actions.map((a) => {
              const isDone = done.has(a);
              return (
                <li key={a}>
                  <label>
                    <input
                      type="checkbox"
                      checked={isDone}
                      disabled={isDone}
                      onChange={() => send('record_action', a)}
                    />
                    <span className={isDone ? 'esc-done' : undefined}>{a}</span>
                  </label>
                </li>
              );
            })}
          </ul>
        </fieldset>
      )}

      {!closed && (
        <div className="esc-form">
          <label htmlFor={textId} className="visually-hidden">
            Action taken, note or closing note for {esc.sensor_code}
          </label>
          <textarea
            id={textId}
            className="input"
            rows={2}
            maxLength={2000}
            placeholder="Action taken, note or closing note…"
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
          <div className="esc-buttons">
            <button
              type="button"
              className="btn btn-sm btn-primary"
              disabled={busy}
              onClick={() => send('acknowledge')}
            >
              Acknowledge
            </button>
            <button
              type="button"
              className="btn btn-sm"
              disabled={busy}
              onClick={() => send('record_action')}
            >
              Record action
            </button>
            <button
              type="button"
              className="btn btn-sm"
              disabled={busy}
              onClick={() => send('note')}
            >
              Add note
            </button>
            <button
              type="button"
              className="btn btn-sm"
              disabled={busy}
              onClick={() => send('close')}
            >
              Close with note
            </button>
          </div>
        </div>
      )}
      {errText && (
        <p className="esc-error small" role="alert">
          {errText}
        </p>
      )}

      {(esc.history ?? []).length > 0 && (
        <details className="esc-history">
          <summary className="small">History ({(esc.history ?? []).length})</summary>
          <ol>
            {(esc.history ?? []).map((h, i) => (
              <li key={`${h.at}-${i}`} className={`small is-${h.kind}`}>
                <span className="mono muted">{fmtDateTime(h.at)}</span> <strong>{h.actor}</strong>{' '}
                {HISTORY_LABEL[h.kind]}
                {h.text ? `: ${h.text}` : ''}
              </li>
            ))}
          </ol>
        </details>
      )}
    </li>
  );
}

/**
 * Escalations created by TARP crossings: open ones with their deadline countdown, required
 * actions checklist, assignee role and history; acknowledge / record action / note / close.
 * Closed and historical (replayed) escalations sit behind a toggle.
 */
export function EscalationPanel({
  assetId,
  sensorCode,
  onSelectSensor,
  hideWhenEmpty = false,
}: {
  assetId: string;
  /** Only this instrument's escalations (focused panel). */
  sensorCode?: string;
  onSelectSensor?: (code: string) => void;
  /** Render nothing when there is no escalation at all (per-instrument panel). */
  hideWhenEmpty?: boolean;
}) {
  const q = useEscalations(assetId);
  const now = useNow();
  const [actor, setActor] = useState(readAckName);
  const [showPast, setShowPast] = useState(false);
  const actorRef = useRef<HTMLInputElement>(null);
  const headingId = useId();

  if (q.isPending)
    return (
      <p className="muted small" role="status">
        Loading escalations…
      </p>
    );
  if (q.isError) return <ErrorBox error={q.error} onRetry={() => void q.refetch()} />;
  const all = q.data.filter((e) => !sensorCode || e.sensor_code === sensorCode);
  if (hideWhenEmpty && all.length === 0) return null;
  const open = sortEscalations(all.filter(isOpenEscalation));
  const past = [...all.filter((e) => !isOpenEscalation(e))].sort(
    (a, b) => Date.parse(b.triggered_at) - Date.parse(a.triggered_at),
  );
  const historical = past.filter((e) => e.historical).length;
  const cardProps = {
    assetId,
    now,
    actor,
    onNeedActor: () => actorRef.current?.focus(),
    showSensor: !sensorCode,
    onSelectSensor,
  };

  return (
    <section className="esc-panel" aria-labelledby={headingId}>
      <h3 id={headingId} className={sensorCode ? 'focus-h' : undefined}>
        {sensorCode ? 'Escalations' : 'Open escalations'} ({open.length})
      </h3>
      {all.some((e) => e.status !== 'closed') && (
        <label className="esc-actor small">
          Your name
          <input
            ref={actorRef}
            className="input"
            value={actor}
            maxLength={80}
            placeholder="recorded with each step"
            onChange={(e) => {
              setActor(e.target.value);
              saveAckName(e.target.value);
            }}
          />
        </label>
      )}
      {open.length === 0 ? (
        <p className="small muted">No open escalations.</p>
      ) : (
        <ul className="esc-list">
          {open.map((e) => (
            <EscalationCard key={e.id} esc={e} {...cardProps} />
          ))}
        </ul>
      )}
      {past.length > 0 && (
        <>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            aria-expanded={showPast}
            onClick={() => setShowPast(!showPast)}
          >
            {showPast ? 'Hide' : 'Show'} closed and historical (replayed) ({past.length}
            {historical ? `, ${historical} historical` : ''})
          </button>
          {showPast && (
            <ul className="esc-list is-past" aria-label="Closed and historical escalations">
              {past.map((e) => (
                <EscalationCard key={e.id} esc={e} {...cardProps} />
              ))}
            </ul>
          )}
        </>
      )}
    </section>
  );
}
