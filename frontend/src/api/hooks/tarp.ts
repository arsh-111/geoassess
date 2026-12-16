import {
  keepPreviousData,
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query';
import { useMemo } from 'react';
import { ApiError, api, unwrap } from '../client';
import { qk } from '../keys';
import type { AuditPage, Escalation, EscalationUpdate, TarpStatus } from '../types';

/**
 * v0.6 Phase 2: the design signal (envelopes + TARP levels), escalations and the audit log.
 * The design signal is independent of the statistical health signal and never merged with it.
 */

const STALE = 60 * 1000;

/** GET that maps a 404 ("none defined") to `null` instead of an error. */
async function orNull<T>(p: Promise<{ data?: T; error?: unknown; response: Response }>) {
  const r = await p;
  // The contract uses 404 for "none defined"; the instrument itself is known to exist here
  // (it comes from the sensor list), so any 404 reads as "no plan / no envelope".
  if (r.response.status === 404) return null;
  return unwrap(r);
}

/** Current TARP level, envelope position and crossings of one instrument. */
export function useTarpStatus(assetId: string, code: string | undefined, enabled = true) {
  return useQuery({
    queryKey: qk.sensor(assetId, code ?? '', 'tarp-status'),
    enabled: Boolean(code) && enabled,
    staleTime: STALE,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/sensors/{code}/tarp/status', {
          params: { path: { asset_id: assetId, code: code! } },
        }),
      ),
  });
}

/**
 * Design signal of many instruments (instrument list, Monitor cards). One request per
 * instrument until the status endpoint carries the design level (R-frontend-3).
 * Returns code -> status (undefined while loading or on error).
 */
export function useTarpStatuses(assetId: string, codes: string[]) {
  const results = useQueries({
    queries: codes.map((code) => ({
      queryKey: qk.sensor(assetId, code, 'tarp-status'),
      staleTime: STALE,
      queryFn: async () =>
        unwrap(
          await api.GET('/api/v1/assets/{asset_id}/sensors/{code}/tarp/status', {
            params: { path: { asset_id: assetId, code } },
          }),
        ),
    })),
  });
  const stamp = results.map((r) => r.dataUpdatedAt).join(',');
  return useMemo(() => {
    const out: Record<string, TarpStatus | undefined> = {};
    codes.forEach((c, i) => {
      out[c] = results[i]?.data;
    });
    return out;
    // `results` is a new array each render; the data stamps identify a change.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [codes, stamp]);
}

/** TARP plan of an instrument; `null` when none is defined. */
export function useTarpPlan(assetId: string, code: string | undefined) {
  return useQuery({
    queryKey: qk.sensor(assetId, code ?? '', 'tarp-plan'),
    enabled: Boolean(code),
    staleTime: STALE,
    queryFn: () =>
      orNull(
        api.GET('/api/v1/assets/{asset_id}/sensors/{code}/tarp', {
          params: { path: { asset_id: assetId, code: code! } },
        }),
      ),
  });
}

/** Design envelope of an instrument; `null` when none is defined. */
export function useEnvelope(assetId: string, code: string | undefined) {
  return useQuery({
    queryKey: qk.sensor(assetId, code ?? '', 'envelope'),
    enabled: Boolean(code),
    staleTime: STALE,
    queryFn: () =>
      orNull(
        api.GET('/api/v1/assets/{asset_id}/sensors/{code}/envelope', {
          params: { path: { asset_id: assetId, code: code! } },
        }),
      ),
  });
}

/** All escalations of the asset (open, closed and replayed historical ones). */
export function useEscalations(assetId: string) {
  return useQuery({
    queryKey: qk.escalations(assetId),
    staleTime: 30 * 1000,
    refetchInterval: 60 * 1000,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/escalations', {
          params: { path: { asset_id: assetId }, query: { include_historical: true } },
        }),
      ),
  });
}

/** Open = needs someone now: not closed and not a replayed historical escalation. */
export const isOpenEscalation = (e: Escalation) => e.status !== 'closed' && !e.historical;

/** Acknowledge / record action / note / close. A 409 (invalid transition) is thrown as ApiError. */
export function useUpdateEscalation(assetId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async ({ id, body }: { id: string; body: EscalationUpdate }) =>
      unwrap(
        await api.POST('/api/v1/assets/{asset_id}/escalations/{escalation_id}', {
          params: { path: { asset_id: assetId, escalation_id: id } },
          body,
        }),
      ),
    onSuccess: (updated: Escalation) => {
      client.setQueryData<Escalation[]>(qk.escalations(assetId), (list) =>
        list?.map((e) => (e.id === updated.id ? updated : e)),
      );
      void client.invalidateQueries({ queryKey: qk.escalations(assetId) });
      void client.invalidateQueries({ queryKey: qk.audit(assetId) });
    },
    onError: (err) => {
      // A conflict means our copy is stale: refresh it so the panel shows the real state.
      if (err instanceof ApiError && err.status === 409)
        void client.invalidateQueries({ queryKey: qk.escalations(assetId) });
    },
  });
}

/** One page of the append-only audit log, newest first. */
export function useAudit(
  assetId: string,
  { limit, offset, entityType }: { limit: number; offset: number; entityType?: string | null },
) {
  return useQuery<AuditPage>({
    queryKey: qk.audit(assetId, limit, offset, entityType ?? 'all'),
    staleTime: 30 * 1000,
    placeholderData: keepPreviousData,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/audit', {
          params: {
            path: { asset_id: assetId },
            query: { limit, offset, ...(entityType ? { entity_type: entityType } : {}) },
          },
        }),
      ),
  });
}

/** v0.8 inverse-velocity time of failure; fetched on demand (`enabled`), not on every view. */
export function useTimeOfFailure(assetId: string, code: string, enabled: boolean) {
  return useQuery({
    queryKey: qk.sensor(assetId, code, 'tof'),
    enabled,
    staleTime: STALE,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/sensors/{code}/tof', {
          params: { path: { asset_id: assetId, code } },
        }),
      ),
  });
}
