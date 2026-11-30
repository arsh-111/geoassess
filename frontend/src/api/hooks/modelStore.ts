import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback } from 'react';
import type { ModelStoreSummary, RetrainRequest } from '../types';
import { isActivePhase, modelsQuery, useRetrainJobs, type RetrainPollOptions } from './retrainJobs';

export {
  RETRAIN_POLL_MS,
  RETRAIN_TIMEOUT_MS,
  retrainInProgress,
  type RetrainPhase,
} from './retrainJobs';

/** The store changes only on refits; one minute is fresh enough between polls. */
const STORE_STALE = 60 * 1000;

/** Fitted models persisted for an asset (versions, freshness, metrics). */
export function useModels(assetId: string, enabled = true) {
  return useQuery({ ...modelsQuery(assetId), enabled, staleTime: STORE_STALE });
}

/** True when any artifact still needs a refit. */
export const hasStale = (s: ModelStoreSummary | undefined) =>
  !!s && (s.stale > 0 || s.artifacts.some((a) => a.status === 'stale'));

/**
 * Queue a refit of an asset and follow it. The job and its polling live in the app-level
 * tracker (`useRetrainJobs`), so closing the view that started it does not stop it; this hook
 * only reads the asset's job and starts new ones.
 */
export function useRetrainModels(
  assetId: string,
  { pollMs, timeoutMs, slowPollMs, slowMaxMs }: RetrainPollOptions = {},
) {
  const client = useQueryClient();
  const job = useRetrainJobs((s) => s.jobs[assetId]);
  const retrain = useCallback(
    (body: RetrainRequest) =>
      void useRetrainJobs
        .getState()
        .start(client, assetId, body, { pollMs, timeoutMs, slowPollMs, slowMaxMs }),
    [client, assetId, pollMs, timeoutMs, slowPollMs, slowMaxMs],
  );
  const reset = useCallback(() => useRetrainJobs.getState().dismiss(assetId), [assetId]);
  const phase = job?.phase ?? 'idle';
  return {
    retrain,
    phase,
    result: job?.result ?? null,
    error: job?.error ?? null,
    isPending: !!job && (job.posting || isActivePhase(phase)),
    reset,
  };
}
