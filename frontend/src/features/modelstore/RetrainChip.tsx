import { useEffect, useState } from 'react';
import { useRetrainJobs, type RetrainPhase } from '../../api/hooks/retrainJobs';
import './modelstore.css';

/** Visible chip label per phase (none while idle). */
const CHIP_TEXT: Partial<Record<RetrainPhase, string>> = {
  queued: 'Retraining models…',
  running: 'Retraining models…',
  done: 'Models retrained',
  timeout: 'Retrain still running',
  error: 'Retrain failed',
};

/** What the polite live region announces per phase. */
const ANNOUNCE: Partial<Record<RetrainPhase, string>> = {
  queued: 'Retraining models in the background.',
  running: 'Retraining models in the background.',
  done: 'Models retrained. Status, behaviour and alerts are refreshing.',
  timeout: 'The retrain is still running after 2 minutes. You will be told when it finishes.',
  error: 'The retrain could not be started.',
};

export const CHIP_HIDE_MS = 8000;

/**
 * Small header chip for the asset's retrain job (app-level tracker, so it follows the job even
 * after the Models view is closed). Click opens the Models view. A finished job's chip hides
 * itself after `hideAfterMs`; × dismisses the job (and stops a timed-out job's slow polling).
 * The live region announces every phase change once.
 */
export function RetrainChip({
  assetId,
  onOpen,
  hideAfterMs = CHIP_HIDE_MS,
}: {
  assetId: string;
  onOpen: () => void;
  hideAfterMs?: number;
}) {
  const job = useRetrainJobs((s) => s.jobs[assetId]);
  const [hidden, setHidden] = useState<number | null>(null);
  const phase: RetrainPhase = job ? (job.posting ? 'queued' : job.phase) : 'idle';
  const token = job?.token ?? null;
  const done = phase === 'done';

  useEffect(() => {
    if (!done || token === null) return;
    const t = setTimeout(() => setHidden(token), hideAfterMs);
    return () => clearTimeout(t);
  }, [done, token, hideAfterMs]);

  const text = CHIP_TEXT[phase];
  const show = !!text && token !== null && hidden !== token;
  const busy = phase === 'queued' || phase === 'running';
  return (
    <>
      <span role="status" aria-live="polite" className="visually-hidden">
        {token !== null ? (ANNOUNCE[phase] ?? '') : ''}
      </span>
      {show && (
        <span className={`retrain-chip is-${phase}`} data-testid="retrain-chip">
          <button
            type="button"
            className="retrain-chip-main"
            onClick={onOpen}
            title="Open the Models view"
            aria-label={`${text}. Open Models.`}
          >
            {busy ? (
              <span className="retrain-spin" aria-hidden="true" />
            ) : (
              <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
                {done ? (
                  <path d="M2 6.5 5 9l5-6" fill="none" stroke="currentColor" strokeWidth="1.6" />
                ) : (
                  <path d="M6 2v4.5M6 8.5v1" stroke="currentColor" strokeWidth="1.6" />
                )}
              </svg>
            )}
            {text}
          </button>
          {!busy && (
            <button
              type="button"
              className="retrain-chip-x"
              aria-label="Dismiss retrain status"
              onClick={() => {
                setHidden(token);
                // Dismissing also ends a slow-polling (timed-out) job.
                useRetrainJobs.getState().dismiss(assetId);
              }}
            >
              ×
            </button>
          )}
        </span>
      )}
    </>
  );
}
