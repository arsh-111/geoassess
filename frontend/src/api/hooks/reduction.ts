import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, unwrap } from '../client';
import { qk } from '../keys';
import type { Calibration, CalibrationCreate } from '../types';

/**
 * v0.6 instrument data reduction: inclinometer profiles, calibration certificates and
 * manual (hand-taken) readings of one instrument.
 */

const STALE = 5 * 60 * 1000;

/** Reduced traversing-inclinometer profile (only for `data_type == "profile"` sensors). */
export function useProfile(
  assetId: string,
  code: string | undefined,
  enabled = true,
  maxSurveys = 12,
) {
  return useQuery({
    queryKey: qk.sensor(assetId, code ?? '', 'profile', maxSurveys),
    enabled: Boolean(code) && enabled,
    staleTime: STALE,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/sensors/{code}/profile', {
          params: { path: { asset_id: assetId, code: code! }, query: { max_surveys: maxSurveys } },
        }),
      ),
  });
}

/** Calibration certificates, oldest first. */
export function useCalibrations(assetId: string, code: string | undefined) {
  return useQuery({
    queryKey: qk.sensor(assetId, code ?? '', 'calibrations'),
    enabled: Boolean(code),
    staleTime: STALE,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/sensors/{code}/calibrations', {
          params: { path: { asset_id: assetId, code: code! } },
        }),
      ),
  });
}

export function useAddCalibration(assetId: string, code: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (body: CalibrationCreate) =>
      unwrap(
        await api.POST('/api/v1/assets/{asset_id}/sensors/{code}/calibrations', {
          params: { path: { asset_id: assetId, code } },
          body,
        }),
      ),
    onSuccess: (cal: Calibration) => {
      client.setQueryData<Calibration[]>(qk.sensor(assetId, code, 'calibrations'), (list) =>
        [...(list ?? []), cal].sort((a, b) => Date.parse(a.valid_from) - Date.parse(b.valid_from)),
      );
      // Reduced values change with the certificate set.
      void client.invalidateQueries({ queryKey: ['sensor', assetId, code] });
    },
  });
}

/** Hand-taken readings (reader, probe, notes) for chart markers, oldest first. */
export function useManualReadings(assetId: string, code: string | undefined) {
  return useQuery({
    queryKey: qk.sensor(assetId, code ?? '', 'manual'),
    enabled: Boolean(code),
    staleTime: STALE,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/sensors/{code}/readings/manual', {
          params: { path: { asset_id: assetId, code: code! } },
        }),
      ),
  });
}
