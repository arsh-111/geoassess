import { useMutation, useQuery } from '@tanstack/react-query';
import { api, unwrap } from '../client';
import { qk } from '../keys';
import type { WhatIfRequest } from '../types';

/**
 * v0.7 digital twin: zone states for the 3D view, what-if driver scenarios and the
 * exportable field report.
 */

/** Per-zone worst status, highest TARP level, departure and adaptive alarms. */
export function useZones(assetId: string, enabled = true) {
  return useQuery({
    queryKey: qk.zones(assetId),
    enabled,
    staleTime: 5 * 60 * 1000,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/zones', {
          params: { path: { asset_id: assetId } },
        }),
      ),
  });
}

/** Run a what-if scenario (explicit user action, so a mutation: nothing is cached). */
export function useWhatIf(assetId: string, code: string) {
  return useMutation({
    mutationFn: async (body: WhatIfRequest) =>
      unwrap(
        await api.POST('/api/v1/assets/{asset_id}/sensors/{code}/what-if', {
          params: { path: { asset_id: assetId, code } },
          body,
        }),
      ),
  });
}

/** Fetch the field report and save it as a JSON file. */
export function useExportFieldReport(assetId: string) {
  return useMutation({
    mutationFn: async () => {
      const report = unwrap(
        await api.GET('/api/v1/assets/{asset_id}/field-report', {
          params: { path: { asset_id: assetId } },
        }),
      );
      const blob = new Blob([JSON.stringify(report, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `${assetId}-field-report-${report.generated_at.slice(0, 10)}.json`;
      a.click();
      URL.revokeObjectURL(url);
      return report;
    },
  });
}
