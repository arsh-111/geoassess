import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query';
import { api, unwrap } from '../client';
import { qk } from '../keys';
import type { AssetCreate, AssetUpdate } from '../types';

const MODEL_STALE = 30 * 60 * 1000;

export const assetQueries = {
  detail: (id: string) => ({
    queryKey: qk.asset(id),
    queryFn: async () =>
      unwrap(await api.GET('/api/v1/assets/{asset_id}', { params: { path: { asset_id: id } } })),
  }),
  model: (id: string) => ({
    queryKey: qk.assetModel(id),
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/model', { params: { path: { asset_id: id } } }),
      ),
    staleTime: MODEL_STALE,
  }),
  status: (id: string) => ({
    queryKey: qk.assetStatus(id),
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/status', { params: { path: { asset_id: id } } }),
      ),
  }),
};

export function useAssets(enabled = true) {
  return useQuery({
    enabled,
    queryKey: qk.assets(),
    queryFn: async () => unwrap(await api.GET('/api/v1/assets')),
  });
}

export function useAsset(id: string) {
  return useQuery(assetQueries.detail(id));
}

export function useAssetModel(id: string) {
  return useQuery(assetQueries.model(id));
}

/** Realistic scene manifest; null when none is built for the asset type (404). */
export function useAssetScene(id: string) {
  return useQuery({
    queryKey: qk.assetScene(id),
    queryFn: async () => {
      const res = await api.GET('/api/v1/assets/{asset_id}/scene', {
        params: { path: { asset_id: id } },
      });
      if (res.response.status === 404) return null;
      return unwrap(res);
    },
    staleTime: MODEL_STALE,
    retry: false,
  });
}

export function useAssetStatus(id: string) {
  return useQuery(assetQueries.status(id));
}

/** Warm the cache when the user hovers a tile (detail + model + status). */
export function prefetchAsset(client: QueryClient, id: string) {
  void client.prefetchQuery(assetQueries.detail(id));
  void client.prefetchQuery(assetQueries.model(id));
  void client.prefetchQuery(assetQueries.status(id));
}

export function useCreateAsset() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (body: AssetCreate) => unwrap(await api.POST('/api/v1/assets', { body })),
    onSuccess: (asset) => {
      client.setQueryData(qk.asset(asset.id), asset);
      void client.invalidateQueries({ queryKey: qk.assets() });
    },
  });
}

export function useUpdateAsset(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (body: AssetUpdate) =>
      unwrap(
        await api.PATCH('/api/v1/assets/{asset_id}', { params: { path: { asset_id: id } }, body }),
      ),
    onSuccess: (asset) => {
      client.setQueryData(qk.asset(id), asset);
      void client.invalidateQueries({ queryKey: qk.assets() });
    },
  });
}

export function useDeleteAsset() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (id: string) => {
      unwrap(await api.DELETE('/api/v1/assets/{asset_id}', { params: { path: { asset_id: id } } }));
      return id;
    },
    onSuccess: (id) => {
      client.removeQueries({ queryKey: qk.asset(id) });
      client.removeQueries({ queryKey: qk.sensors(id) });
      void client.invalidateQueries({ queryKey: qk.assets() });
    },
  });
}
