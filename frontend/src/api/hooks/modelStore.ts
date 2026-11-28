import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState } from 'react';
import { api, unwrap } from '../client';
import { qk } from '../keys';
import type { ModelKind, ModelStoreSummary, RetrainRequest, RetrainResult } from '../types';

/** The store changes only on refits; one minute is fresh enough between polls. */
const STORE_STALE = 60 * 1000;
export const RETRAIN_POLL_MS = 3000;
export const RETRAIN_TIMEOUT_MS = 2 * 60 * 1000;

const modelsQuery = (assetId: string) => ({
  queryKey: qk.modelStore(assetId),
  queryFn: async (): Promise<ModelStoreSummary> =>
    unwrap(
      await api.GET('/api/v1/assets/{asset_id}/models', {
        params: { path: { asset_id: assetId } },
      }),
    ),
});

/** Fitted models persisted for an asset (versions, freshness, metrics). */
export function useModels(assetId: string, enabled = true) {
  return useQuery({ ...modelsQuery(assetId), enabled, staleTime: STORE_STALE });
}

/** True when any artifact still needs a refit. */
export const hasStale = (s: ModelStoreSummary | undefined) =>
  !!s && (s.stale > 0 || s.artifacts.some((a) => a.status === 'stale'));

/** Stale reasons of a refit that is queued or running (backend answer to R-frontend-1). */
const IN_PROGRESS = new Set(['manual', 'refit_due']);

/**
 * True while the retrain is still in progress:
 * - with `queued_kinds`: some artifact of a queued kind is stale, except `sensor_deleted`
 *   (models of a deleted instrument stay stale for history and are never refit);
 * - with no `queued_kinds` (a job was already running): some artifact is stale with reason
 *   `manual` or `refit_due`.
 */
export function retrainInProgress(s: ModelStoreSummary, queuedKinds: readonly ModelKind[]) {
  return s.artifacts.some((a) => {
    if (a.status !== 'stale') return false;
    const reason = a.stale_reason ?? '';
    if (!queuedKinds.length) return IN_PROGRESS.has(reason);
    return queuedKinds.includes(a.kind) && reason !== 'sensor_deleted';
  });
}

/** Results that depend on fitted models are recomputed once a refit has finished. */
function invalidateDependents(client: QueryClient, assetId: string) {
  void client.invalidateQueries({ queryKey: qk.assetStatus(assetId) });
  void client.invalidateQueries({ queryKey: ['asset', assetId, 'behaviour'] });
  void client.invalidateQueries({ queryKey: qk.alerts(assetId) });
}

/**
 * - `queued`: the server accepted the retrain (202), first poll not back yet;
 * - `running`: polling, the refit is still in progress (see `retrainInProgress`);
 * - `done`: the queued refit has been written (or ended as failed);
 * - `timeout`: still stale after the timeout (the refit may still finish later);
 * - `error`: the POST failed.
 */
export type RetrainPhase = 'idle' | 'queued' | 'running' | 'done' | 'timeout' | 'error';

/**
 * Queue a refit, then poll `/models` every `pollMs` until `retrainInProgress` is false or
 * `timeoutMs` has passed; then invalidate the status, behaviour and alert queries.
 */
export function useRetrainModels(
  assetId: string,
  { pollMs = RETRAIN_POLL_MS, timeoutMs = RETRAIN_TIMEOUT_MS } = {},
) {
  const client = useQueryClient();
  const [phase, setPhase] = useState<RetrainPhase>('idle');
  const [result, setResult] = useState<RetrainResult | null>(null);
  const [tick, setTick] = useState(0);
  const startedAt = useRef(0);
  const queuedKinds = useRef<readonly ModelKind[]>([]);

  const mutation = useMutation({
    mutationFn: async (body: RetrainRequest) =>
      unwrap(
        await api.POST('/api/v1/assets/{asset_id}/models/retrain', {
          params: { path: { asset_id: assetId } },
          body,
        }),
      ),
    onMutate: () => {
      setResult(null);
      setPhase('idle');
    },
    onSuccess: (res) => {
      setResult(res);
      queuedKinds.current = res.queued_kinds;
      startedAt.current = Date.now();
      setPhase('queued');
    },
    onError: () => setPhase('error'),
  });

  const polling = phase === 'queued' || phase === 'running';
  useEffect(() => {
    if (!polling) return;
    let cancelled = false;
    const timer = setTimeout(() => {
      void (async () => {
        let summary: ModelStoreSummary | undefined;
        try {
          summary = await client.fetchQuery({ ...modelsQuery(assetId), staleTime: 0 });
        } catch {
          summary = undefined; // transient: keep polling until the timeout
        }
        if (cancelled) return;
        if (summary && !retrainInProgress(summary, queuedKinds.current)) {
          setPhase('done');
          invalidateDependents(client, assetId);
        } else if (Date.now() - startedAt.current >= timeoutMs) {
          setPhase('timeout');
          invalidateDependents(client, assetId);
        } else {
          // The tick re-arms this effect for the next poll.
          setPhase((p) => (p === 'queued' ? 'running' : p));
          setTick((t) => t + 1);
        }
      })();
    }, pollMs);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [polling, tick, assetId, client, pollMs, timeoutMs]);

  const reset = useCallback(() => {
    setPhase('idle');
    setResult(null);
    mutation.reset();
  }, [mutation]);

  return {
    retrain: mutation.mutate,
    phase,
    result,
    error: mutation.error,
    isPending: mutation.isPending || polling,
    reset,
  };
}
