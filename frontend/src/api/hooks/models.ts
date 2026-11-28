import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, unwrap } from '../client';
import { qk } from '../keys';
import type { AssetType, BimModel, ExternalModelCreate } from '../types';

const LIBRARY_STALE = 30 * 60 * 1000;

/** Freely licensed models that can be placed on an asset (optionally filtered by type). */
export function useModelLibrary(assetType?: AssetType, enabled = true) {
  return useQuery({
    queryKey: qk.modelLibrary(assetType),
    enabled,
    staleTime: LIBRARY_STALE,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/model-library', {
          params: { query: assetType ? { asset_type: assetType } : {} },
        }),
      ),
  });
}

/**
 * Place / remove library models. The BIM model query is patched in place so only
 * `external_models` changes; structural sharing keeps `elements` referentially stable and
 * the 3D layers do not rebuild the BIM geometry.
 */
export function useAddExternalModel(assetId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (body: ExternalModelCreate) =>
      unwrap(
        await api.POST('/api/v1/assets/{asset_id}/external-models', {
          params: { path: { asset_id: assetId } },
          body,
        }),
      ),
    onSuccess: (created) => {
      client.setQueryData<BimModel>(qk.assetModel(assetId), (prev) =>
        prev ? { ...prev, external_models: [...(prev.external_models ?? []), created] } : prev,
      );
      void client.invalidateQueries({ queryKey: qk.assetModel(assetId) });
    },
  });
}

export function useRemoveExternalModel(assetId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (modelId: string) => {
      unwrap(
        await api.DELETE('/api/v1/assets/{asset_id}/external-models/{model_id}', {
          params: { path: { asset_id: assetId, model_id: modelId } },
        }),
      );
      return modelId;
    },
    onSuccess: (modelId) => {
      client.setQueryData<BimModel>(qk.assetModel(assetId), (prev) =>
        prev
          ? {
              ...prev,
              external_models: (prev.external_models ?? []).filter((m) => m.id !== modelId),
            }
          : prev,
      );
      void client.invalidateQueries({ queryKey: qk.assetModel(assetId) });
    },
  });
}
