import { useQuery } from '@tanstack/react-query';
import { api, unwrap } from '../client';
import { qk } from '../keys';

/** v0.8 satellite InSAR layer (EGMS points near the asset; imported with the CLI). */
export function useInsarLayer(assetId: string, enabled = true) {
  return useQuery({
    queryKey: qk.insar(assetId),
    enabled,
    staleTime: 30 * 60 * 1000,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/insar', {
          params: { path: { asset_id: assetId } },
        }),
      ),
  });
}

/** One point: displacement series and the nearest instruments. */
export function useInsarPoint(assetId: string, pid: string | null) {
  return useQuery({
    queryKey: qk.insarPoint(assetId, pid ?? ''),
    enabled: pid !== null,
    staleTime: 30 * 60 * 1000,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/insar/{pid}', {
          params: { path: { asset_id: assetId, pid: pid ?? '' } },
        }),
      ),
  });
}
