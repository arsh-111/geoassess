import { useMutation, useQuery } from '@tanstack/react-query';
import { api, unwrap } from '../client';
import { qk } from '../keys';
import type { Driver } from '../types';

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

export function useForecast(assetId: string, code: string, horizonHours = 72) {
  return useQuery({
    queryKey: qk.sensor(assetId, code, 'forecast', horizonHours),
    staleTime: ANALYTICS_STALE,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/sensors/{code}/forecast', {
          params: { path: path(assetId, code), query: { horizon_hours: horizonHours } },
        }),
      ),
  });
}

export function useAsk(assetId: string) {
  return useMutation({
    mutationFn: async (question: string) =>
      unwrap(
        await api.POST('/api/v1/assets/{asset_id}/ask', {
          params: { path: { asset_id: assetId } },
          body: { question },
        }),
      ),
  });
}
