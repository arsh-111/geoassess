import type { QueryClient } from '@tanstack/react-query';
import { create } from 'zustand';
import { api, unwrap } from '../client';
import { qk } from '../keys';
import type { ModelKind, ModelStoreSummary, RetrainRequest, RetrainResult } from '../types';

export const RETRAIN_POLL_MS = 3000;
export const RETRAIN_TIMEOUT_MS = 2 * 60 * 1000;
/** After the timeout: slow polling, doubling from 15 s up to 60 s, until done or dismissed. */
export const RETRAIN_SLOW_POLL_MS = 15 * 1000;
export const RETRAIN_SLOW_MAX_MS = 60 * 1000;

export interface RetrainPollOptions {
  pollMs?: number;
  timeoutMs?: number;
  slowPollMs?: number;
  slowMaxMs?: number;
}

/**
 * - `queued`: the server accepted the retrain (202), first poll not back yet;
 * - `running`: polling, the refit is still in progress (see `retrainInProgress`);
 * - `done`: the queued refit has been written (or ended as failed);
 * - `timeout`: still in progress after the timeout; polling continues slowly (15 s, backing off
 *   to 60 s) until the refit finishes (-> `done`) or the job is dismissed;
 * - `error`: the POST failed.
 */
export type RetrainPhase = 'idle' | 'queued' | 'running' | 'done' | 'timeout' | 'error';

export interface RetrainJob {
  assetId: string;
  /** Guards a polling loop against a newer job / dismiss for the same asset. */
  token: number;
  phase: RetrainPhase;
  /** POST in flight. */
  posting: boolean;
  result: RetrainResult | null;
  error: unknown;
  startedAt: number;
  queuedKinds: readonly ModelKind[];
  /** Polling paused because the tab is hidden; resumes when it becomes visible. */
  paused: boolean;
}

export const modelsQuery = (assetId: string) => ({
  queryKey: qk.modelStore(assetId),
  queryFn: async (): Promise<ModelStoreSummary> =>
    unwrap(
      await api.GET('/api/v1/assets/{asset_id}/models', {
        params: { path: { asset_id: assetId } },
      }),
    ),
});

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
    const reason = (a.stale_reason ?? '').split(':')[0]!.trim();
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

interface RetrainState {
  jobs: Record<string, RetrainJob>;
  start: (
    client: QueryClient,
    assetId: string,
    body: RetrainRequest,
    opts?: RetrainPollOptions,
  ) => Promise<void>;
  /** Forget the job of an asset (stops its polling). */
  dismiss: (assetId: string) => void;
}

const timers = new Map<string, ReturnType<typeof setTimeout>>();
/** Polling context per asset, kept so a hidden tab can resume its loops. */
interface Loop {
  client: QueryClient;
  token: number;
  pollMs: number;
  timeoutMs: number;
  slowPollMs: number;
  slowMaxMs: number;
  /** Next delay once slow (after the timeout). */
  slowNext: number;
}
const loops = new Map<string, Loop>();
let nextToken = 1;

function clearTimer(assetId: string) {
  const t = timers.get(assetId);
  if (t !== undefined) clearTimeout(t);
  timers.delete(assetId);
}

const tabHidden = () => typeof document !== 'undefined' && document.visibilityState === 'hidden';

/**
 * App-level retrain tracker: one job per asset. Polling lives here, outside React, so it keeps
 * running when the Models view closes, the mode changes or the user navigates within (or away
 * from) the asset. Completion rule: `retrainInProgress` false -> `done`; past the timeout ->
 * `timeout` and slow polling (backoff 15 s -> 60 s) until done or dismissed. Status, behaviour
 * and alert queries are invalidated at the timeout and when done. While the tab is hidden no
 * poll is made; the loop resumes when the tab is visible again.
 */
export const useRetrainJobs = create<RetrainState>()((set, get) => {
  const patch = (assetId: string, token: number, p: Partial<RetrainJob>) =>
    set((s) => {
      const job = s.jobs[assetId];
      if (!job || job.token !== token) return s;
      return { jobs: { ...s.jobs, [assetId]: { ...job, ...p } } };
    });
  const current = (assetId: string, token: number) => get().jobs[assetId]?.token === token;

  function schedule(assetId: string, loop: Loop, delay: number) {
    clearTimer(assetId);
    const timer = setTimeout(() => {
      timers.delete(assetId);
      void tick(assetId, loop);
    }, delay);
    timers.set(assetId, timer);
  }

  async function tick(assetId: string, loop: Loop) {
    const { client, token } = loop;
    if (!current(assetId, token)) return;
    if (tabHidden()) {
      patch(assetId, token, { paused: true }); // resumed by the visibilitychange listener
      return;
    }
    let summary: ModelStoreSummary | undefined;
    try {
      summary = await client.fetchQuery({ ...modelsQuery(assetId), staleTime: 0 });
    } catch {
      summary = undefined; // transient: keep polling
    }
    const job = get().jobs[assetId];
    if (!job || job.token !== token) return;
    if (summary && !retrainInProgress(summary, job.queuedKinds)) {
      patch(assetId, token, { phase: 'done', paused: false });
      loops.delete(assetId);
      invalidateDependents(client, assetId);
      return;
    }
    if (job.phase === 'timeout') {
      const delay = loop.slowNext;
      loop.slowNext = Math.min(loop.slowMaxMs, loop.slowNext * 2);
      schedule(assetId, loop, delay);
    } else if (Date.now() - job.startedAt >= loop.timeoutMs) {
      patch(assetId, token, { phase: 'timeout' });
      invalidateDependents(client, assetId);
      loop.slowNext = loop.slowPollMs;
      const delay = loop.slowNext;
      loop.slowNext = Math.min(loop.slowMaxMs, loop.slowNext * 2);
      schedule(assetId, loop, delay);
    } else {
      patch(assetId, token, { phase: 'running' });
      schedule(assetId, loop, loop.pollMs);
    }
  }

  if (typeof document !== 'undefined')
    document.addEventListener('visibilitychange', () => {
      if (tabHidden()) return;
      for (const [assetId, job] of Object.entries(get().jobs)) {
        const loop = loops.get(assetId);
        if (!job.paused || !loop || loop.token !== job.token) continue;
        patch(assetId, job.token, { paused: false });
        void tick(assetId, loop);
      }
    });

  return {
    jobs: {},
    start: async (
      client,
      assetId,
      body,
      {
        pollMs = RETRAIN_POLL_MS,
        timeoutMs = RETRAIN_TIMEOUT_MS,
        slowPollMs = RETRAIN_SLOW_POLL_MS,
        slowMaxMs = RETRAIN_SLOW_MAX_MS,
      } = {},
    ) => {
      clearTimer(assetId);
      loops.delete(assetId);
      const token = nextToken++;
      set((s) => ({
        jobs: {
          ...s.jobs,
          [assetId]: {
            assetId,
            token,
            phase: 'idle',
            posting: true,
            result: null,
            error: null,
            startedAt: Date.now(),
            queuedKinds: [],
            paused: false,
          },
        },
      }));
      try {
        const res = unwrap(
          await api.POST('/api/v1/assets/{asset_id}/models/retrain', {
            params: { path: { asset_id: assetId } },
            body,
          }),
        );
        if (!current(assetId, token)) return;
        patch(assetId, token, {
          posting: false,
          phase: 'queued',
          result: res,
          queuedKinds: res.queued_kinds,
          startedAt: Date.now(),
        });
        const loop: Loop = {
          client,
          token,
          pollMs,
          timeoutMs,
          slowPollMs,
          slowMaxMs,
          slowNext: slowPollMs,
        };
        loops.set(assetId, loop);
        schedule(assetId, loop, pollMs);
      } catch (error) {
        patch(assetId, token, { posting: false, phase: 'error', error });
      }
    },
    dismiss: (assetId) => {
      clearTimer(assetId);
      loops.delete(assetId);
      set((s) => {
        if (!s.jobs[assetId]) return s;
        const jobs = { ...s.jobs };
        delete jobs[assetId];
        return { jobs };
      });
    },
  };
});

/** Stop every loop and forget all jobs (tests). */
export function resetRetrainJobs() {
  for (const id of [...timers.keys()]) clearTimer(id);
  loops.clear();
  useRetrainJobs.setState({ jobs: {} });
}

export const isActivePhase = (p: RetrainPhase | undefined) => p === 'queued' || p === 'running';
