import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, unwrap } from '../client';
import { qk } from '../keys';
import type { AlertAck, AlertEpisode, AlertTimeline, AskResponse, Driver } from '../types';

/** Analytics are expensive and only change when data changes: cache for >= 5 min. */
const ANALYTICS_STALE = 5 * 60 * 1000;

const path = (assetId: string, code: string) => ({ asset_id: assetId, code });

export function useTimeline(assetId: string) {
  return useQuery({
    queryKey: qk.timeline(assetId),
    staleTime: ANALYTICS_STALE,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/timeline', {
          params: { path: { asset_id: assetId } },
        }),
      ),
  });
}

export function useHealth(assetId: string, code: string) {
  return useQuery({
    queryKey: qk.sensor(assetId, code, 'health'),
    staleTime: ANALYTICS_STALE,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/sensors/{code}/health', {
          params: { path: path(assetId, code) },
        }),
      ),
  });
}

export function useQuality(assetId: string, code: string, days = 60) {
  return useQuery({
    queryKey: qk.sensor(assetId, code, 'quality', days),
    staleTime: ANALYTICS_STALE,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/sensors/{code}/quality', {
          params: { path: path(assetId, code), query: { days } },
        }),
      ),
  });
}

export function useRootCause(assetId: string, code: string) {
  return useQuery({
    queryKey: qk.sensor(assetId, code, 'rca'),
    staleTime: ANALYTICS_STALE,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/sensors/{code}/rca', {
          params: { path: path(assetId, code) },
        }),
      ),
  });
}

export function useLag(assetId: string, code: string, driver: Driver | undefined) {
  return useQuery({
    queryKey: qk.sensor(assetId, code, 'lag', driver),
    enabled: Boolean(driver),
    staleTime: ANALYTICS_STALE,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/sensors/{code}/lag', {
          params: { path: path(assetId, code), query: { driver: driver ?? 'rainfall' } },
        }),
      ),
  });
}

export function useChangepoints(assetId: string, code: string) {
  return useQuery({
    queryKey: qk.sensor(assetId, code, 'changepoints'),
    staleTime: ANALYTICS_STALE,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/sensors/{code}/changepoints', {
          params: { path: path(assetId, code), query: { on: 'residual' } },
        }),
      ),
  });
}

export function useHysteresis(assetId: string, code: string, load: Driver | undefined) {
  return useQuery({
    queryKey: qk.sensor(assetId, code, 'hysteresis', load),
    enabled: Boolean(load),
    staleTime: ANALYTICS_STALE,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/sensors/{code}/hysteresis', {
          params: {
            path: path(assetId, code),
            query: { load: load ?? 'water_level', include_loop: true },
          },
        }),
      ),
  });
}

export function useForecast(assetId: string, code: string, horizonHours = 72, enabled = true) {
  return useQuery({
    queryKey: qk.sensor(assetId, code, 'forecast', horizonHours),
    enabled,
    staleTime: ANALYTICS_STALE,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/sensors/{code}/forecast', {
          params: { path: path(assetId, code), query: { horizon_hours: horizonHours } },
        }),
      ),
  });
}

/** Cross-feature consensus of lag, hysteresis and forecast for one sensor. */
export function useSynthesis(assetId: string, code: string) {
  return useQuery({
    queryKey: qk.sensor(assetId, code, 'synthesis'),
    staleTime: ANALYTICS_STALE,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/sensors/{code}/synthesis', {
          params: { path: path(assetId, code) },
        }),
      ),
  });
}

/** Alert episodes of the whole asset (+ ground-truth markers on demo assets). */
export function useAlerts(assetId: string) {
  return useQuery({
    queryKey: qk.alerts(assetId),
    staleTime: 60 * 1000,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/alerts', {
          params: { path: { asset_id: assetId } },
        }),
      ),
  });
}

/** Acknowledge an episode; the cached timeline is patched in place (no refetch flash). */
export function useAckAlert(assetId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async ({ alertId, body }: { alertId: string; body: AlertAck }) =>
      unwrap(
        await api.POST('/api/v1/assets/{asset_id}/alerts/{alert_id}/ack', {
          params: { path: { asset_id: assetId, alert_id: alertId } },
          body,
        }),
      ),
    onSuccess: (episode) => {
      client.setQueryData<AlertTimeline>(qk.alerts(assetId), (prev) =>
        prev
          ? { ...prev, episodes: prev.episodes.map((e) => (e.id === episode.id ? episode : e)) }
          : prev,
      );
      void client.invalidateQueries({ queryKey: qk.alerts(assetId) });
    },
  });
}

/**
 * Record an analyst verdict on a behaviour finding: one AlertAck (with `verdict`) per target
 * episode. The caller chooses the targets (the finding's `source == "behaviour"` episodes) and
 * the body of each ack (see `features/asset/findingVerdict.ts`), so other people's
 * acknowledgements on health alerts are never touched. The alerts cache is patched with the
 * returned episodes; the behaviour result (track record) is marked stale without forcing a
 * slow recomputation now.
 */
export function useFindingVerdict(assetId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (acks: { alertId: string; body: AlertAck }[]) =>
      Promise.all(
        acks.map(async ({ alertId, body }) =>
          unwrap(
            await api.POST('/api/v1/assets/{asset_id}/alerts/{alert_id}/ack', {
              params: { path: { asset_id: assetId, alert_id: alertId } },
              body,
            }),
          ),
        ),
      ),
    onSuccess: (episodes: AlertEpisode[]) => {
      const byId = new Map(episodes.map((e) => [e.id, e]));
      client.setQueryData<AlertTimeline>(qk.alerts(assetId), (prev) =>
        prev ? { ...prev, episodes: prev.episodes.map((e) => byId.get(e.id) ?? e) } : prev,
      );
      void client.invalidateQueries({ queryKey: qk.alerts(assetId) });
      void client.invalidateQueries({
        queryKey: ['asset', assetId, 'behaviour'],
        refetchType: 'none',
      });
    },
  });
}

/**
 * Asset-wide behavioural assessment (summary, findings, departure matrix, track record,
 * MSPC, embeddings, clusters, warnings). The first (cold) computation can take ~30 s on the backend: no client timeout, no automatic retry
 * (a retry would start another multi-minute computation), cached for 30 min.
 */
export function useBehaviour(assetId: string, windowDays = 14, enabled = true) {
  return useQuery({
    queryKey: qk.behaviour(assetId, windowDays),
    enabled,
    staleTime: 30 * 60 * 1000,
    gcTime: 60 * 60 * 1000,
    retry: false,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/behaviour', {
          params: { path: { asset_id: assetId }, query: { window_days: windowDays } },
        }),
      ),
  });
}

/** One server-sent event of POST /assets/{id}/ask/stream. */
export type AskEvent =
  | { type: 'tool_start'; tool: string; args: Record<string, unknown> }
  | { type: 'tool_end'; tool: string; args: Record<string, unknown>; ok: boolean }
  | ({ type: 'answer' } & AskResponse)
  | { type: 'error'; detail: string };

/**
 * Ask the assistant with live progress: `onEvent` gets every tool call as it starts and ends;
 * the mutation resolves with the final answer.
 */
export function useAskStream(assetId: string, onEvent: (e: AskEvent) => void) {
  return useMutation({
    mutationFn: async (question: string): Promise<AskResponse> => {
      const res = await api.POST('/api/v1/assets/{asset_id}/ask/stream', {
        params: { path: { asset_id: assetId } },
        body: { question },
        parseAs: 'stream',
      });
      if (!res.response.ok || !res.response.body) unwrap(res);
      const reader = res.response.body!.pipeThrough(new TextDecoderStream()).getReader();
      let buf = '';
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += value;
        const parts = buf.split('\n\n');
        buf = parts.pop() ?? '';
        for (const part of parts) {
          if (!part.startsWith('data: ')) continue;
          const ev = JSON.parse(part.slice(6)) as AskEvent;
          onEvent(ev);
          if (ev.type === 'answer') return ev;
          if (ev.type === 'error') throw new Error(`Assistant failed: ${ev.detail}`);
        }
      }
      throw new Error('Assistant stream ended without an answer');
    },
  });
}
