import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, unwrap } from '../client';
import { qk } from '../keys';
import type { ReportKind, ReportScheduleCreate } from '../types';

/** v0.8 reports: narrative preview (on demand), schedules and generated PDFs. */

export function useReportNarrative(
  assetId: string,
  kind: ReportKind,
  assistant: boolean,
  enabled: boolean,
) {
  return useQuery({
    queryKey: qk.reports(assetId, 'narrative', kind, assistant),
    enabled,
    staleTime: 60_000,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/report/narrative', {
          params: { path: { asset_id: assetId }, query: { kind, assistant } },
        }),
      ),
  });
}

export function useReportSchedules(assetId: string) {
  return useQuery({
    queryKey: qk.reports(assetId, 'schedules'),
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/report-schedules', {
          params: { path: { asset_id: assetId } },
        }),
      ),
  });
}

export function useGeneratedReports(assetId: string) {
  return useQuery({
    queryKey: qk.reports(assetId, 'generated'),
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/reports', {
          params: { path: { asset_id: assetId } },
        }),
      ),
  });
}

export function useCreateReportSchedule(assetId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (body: ReportScheduleCreate) =>
      unwrap(
        await api.POST('/api/v1/assets/{asset_id}/report-schedules', {
          params: { path: { asset_id: assetId } },
          body,
        }),
      ),
    onSuccess: () => qc.invalidateQueries({ queryKey: qk.reports(assetId, 'schedules') }),
  });
}

export function useDeleteReportSchedule(assetId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (scheduleId: string) => {
      unwrap(
        await api.DELETE('/api/v1/assets/{asset_id}/report-schedules/{schedule_id}', {
          params: { path: { asset_id: assetId, schedule_id: scheduleId } },
        }),
      );
      return scheduleId;
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: qk.reports(assetId, 'schedules') }),
  });
}
