import { useQuery } from '@tanstack/react-query';
import { api, unwrap } from '../client';
import { qk } from '../keys';
import type { AssetType } from '../types';

const CATALOG_STALE = 60 * 60 * 1000;

export function useAssetTypes() {
  return useQuery({
    queryKey: qk.assetTypes(),
    queryFn: async () => unwrap(await api.GET('/api/v1/asset-types')),
    staleTime: CATALOG_STALE,
  });
}

export function useSensorKinds(assetType?: AssetType) {
  return useQuery({
    queryKey: qk.sensorKinds(assetType),
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/sensor-kinds', {
          params: { query: assetType ? { asset_type: assetType } : {} },
        }),
      ),
    staleTime: CATALOG_STALE,
  });
}
