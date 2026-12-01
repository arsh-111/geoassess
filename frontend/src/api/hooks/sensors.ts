import {
  queryOptions,
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
  type QueryClient,
} from '@tanstack/react-query';
import { api, unwrap } from '../client';
import { qk } from '../keys';
import type { ReadingLayer, Sensor, SensorCreate, SensorUpdate } from '../types';

export function useSensors(assetId: string) {
  return useQuery({
    queryKey: qk.sensors(assetId),
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/sensors', {
          params: { path: { asset_id: assetId } },
        }),
      ),
  });
}

type Freq = 'h' | '6h' | 'D';

/**
 * Query options for a sensor's readings; shared by useReadings and useReadingsMany.
 * `layer` (v0.6): `reduced` (default, engineering units) or `raw` (stored units, e.g. digits
 * for vibrating-wire gauges). The default layer is not sent, so older servers keep working.
 */
export function readingsQuery(
  assetId: string,
  code: string,
  freq: Freq = 'D',
  layer: ReadingLayer = 'reduced',
) {
  return queryOptions({
    queryKey:
      layer === 'reduced'
        ? qk.sensor(assetId, code, 'readings', freq)
        : qk.sensor(assetId, code, 'readings', freq, layer),
    staleTime: 5 * 60 * 1000,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/sensors/{code}/readings', {
          params: {
            path: { asset_id: assetId, code },
            query: layer === 'reduced' ? { freq } : { freq, layer },
          },
        }),
      ),
  });
}

export function useReadings(
  assetId: string,
  code: string | undefined,
  freq: Freq = 'D',
  layer: ReadingLayer = 'reduced',
) {
  return useQuery({ ...readingsQuery(assetId, code ?? '', freq, layer), enabled: Boolean(code) });
}

function combineData<T>(results: { data?: T }[]) {
  return results.map((r) => r.data);
}

/**
 * Readings of several sensors (e.g. the level sensors driving water surfaces). Returns the
 * data array in `codes` order; `combine` keeps it structurally stable as a memo dependency.
 */
export function useReadingsMany(assetId: string, codes: string[], freq: Freq = 'D') {
  return useQueries({
    queries: codes.map((code) => readingsQuery(assetId, code, freq)),
    combine: combineData,
  });
}

/** Everything that depends on the sensor set of an asset (but not the BIM model). */
function invalidateAssetSensors(client: QueryClient, assetId: string) {
  void client.invalidateQueries({ queryKey: qk.sensors(assetId) });
  void client.invalidateQueries({ queryKey: qk.asset(assetId), exact: true });
  void client.invalidateQueries({ queryKey: qk.assetStatus(assetId) });
  void client.invalidateQueries({ queryKey: qk.timeline(assetId) });
  void client.invalidateQueries({ queryKey: qk.assets() });
}

export const OPTIMISTIC_PREFIX = 'NEW-';

export function isOptimistic(sensor: Sensor) {
  return sensor.code.startsWith(OPTIMISTIC_PREFIX);
}

export function useCreateSensor(assetId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (body: SensorCreate) =>
      unwrap(
        await api.POST('/api/v1/assets/{asset_id}/sensors', {
          params: { path: { asset_id: assetId } },
          body,
        }),
      ),
    // Optimistic marker so the instrument appears in 3D and in the list immediately.
    onMutate: async (body) => {
      await client.cancelQueries({ queryKey: qk.sensors(assetId) });
      const previous = client.getQueryData<Sensor[]>(qk.sensors(assetId));
      const optimistic: Sensor = {
        code: `${OPTIMISTIC_PREFIX}${body.code ?? Date.now()}`,
        asset_id: assetId,
        kind: body.kind,
        unit: '',
        role: 'response',
        description: body.description ?? '',
        position: body.position,
        zone: body.zone ?? '',
        host_element: body.host_element ?? null,
        drivers: body.drivers ?? [],
        alert_level: body.alert_level ?? null,
        data_source: body.data_source ?? 'simulated',
        status: 'UNKNOWN',
        latest_value: null,
        latest_timestamp: null,
        created_at: new Date().toISOString(),
      };
      if (previous) client.setQueryData<Sensor[]>(qk.sensors(assetId), [...previous, optimistic]);
      return { previous };
    },
    onSuccess: (sensor, _body, ctx) => {
      client.setQueryData<Sensor[]>(qk.sensors(assetId), [...(ctx?.previous ?? []), sensor]);
    },
    onError: (_err, _body, ctx) => {
      if (ctx?.previous) client.setQueryData(qk.sensors(assetId), ctx.previous);
    },
    onSettled: () => invalidateAssetSensors(client, assetId),
  });
}

export function useUpdateSensor(assetId: string, code: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (body: SensorUpdate) =>
      unwrap(
        await api.PATCH('/api/v1/assets/{asset_id}/sensors/{code}', {
          params: { path: { asset_id: assetId, code } },
          body,
        }),
      ),
    onSuccess: (sensor) => {
      client.setQueryData<Sensor[]>(qk.sensors(assetId), (list) =>
        list?.map((s) => (s.code === sensor.code ? sensor : s)),
      );
      void client.invalidateQueries({ queryKey: ['sensor', assetId, code] });
      invalidateAssetSensors(client, assetId);
    },
  });
}

export function useDeleteSensor(assetId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (code: string) => {
      unwrap(
        await api.DELETE('/api/v1/assets/{asset_id}/sensors/{code}', {
          params: { path: { asset_id: assetId, code } },
        }),
      );
      return code;
    },
    onSuccess: (code) => {
      client.setQueryData<Sensor[]>(qk.sensors(assetId), (list) =>
        list?.filter((s) => s.code !== code),
      );
      client.removeQueries({ queryKey: ['sensor', assetId, code] });
      invalidateAssetSensors(client, assetId);
    },
  });
}
