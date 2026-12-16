import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, ApiError, unwrap } from '../client';
import { authHeaders } from '../../app/auth';
import { qk } from '../keys';
import type { InspectionCreate, ManualReading } from '../types';
import { Rejected, type FieldOp } from '../../features/field/queue';

/** v0.8 field workflow: flags, inspections, and the sender of the offline queue. */

export function useReadingFlags(assetId: string, code: string) {
  return useQuery({
    queryKey: qk.sensor(assetId, code, 'flags'),
    enabled: Boolean(code),
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/sensors/{code}/reading-flags', {
          params: { path: { asset_id: assetId, code } },
        }),
      ),
  });
}

export function useSetFlag(assetId: string, code: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (v: { timestamp: string; reason: string; by: string; clear: boolean }) => {
      const body = { timestamps: [v.timestamp], reason: v.reason, by: v.by };
      const params = { path: { asset_id: assetId, code } };
      return unwrap(
        v.clear
          ? await api.POST('/api/v1/assets/{asset_id}/sensors/{code}/reading-flags/clear', {
              params,
              body,
            })
          : await api.POST('/api/v1/assets/{asset_id}/sensors/{code}/reading-flags', {
              params,
              body,
            }),
      );
    },
    onSuccess: () => {
      // flags change what every analysis sees
      void qc.invalidateQueries({ queryKey: qk.asset(assetId) });
      void qc.invalidateQueries({ queryKey: ['sensor', assetId] });
    },
  });
}

export function useInspections(assetId: string) {
  return useQuery({
    queryKey: qk.inspections(assetId),
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/assets/{asset_id}/inspections', {
          params: { path: { asset_id: assetId } },
        }),
      ),
  });
}

/** Network failures throw TypeError (kept in the queue); HTTP 4xx become `Rejected`. */
function check(r: { error?: unknown; response: Response }) {
  if (r.response.ok) return;
  // 401: signed out or token expired; keep the item until the user signs in again
  if (r.response.status !== 401 && r.response.status >= 400 && r.response.status < 500) {
    let msg = `${r.response.status}`;
    try {
      unwrap(r as never);
    } catch (e) {
      msg = e instanceof ApiError ? e.message : msg;
    }
    throw new Rejected(msg);
  }
  throw new TypeError(`server error ${r.response.status}`);
}

async function sendManual(assetId: string, code: string, reading: ManualReading) {
  check(
    await api.POST('/api/v1/assets/{asset_id}/sensors/{code}/readings/manual', {
      params: { path: { asset_id: assetId, code } },
      body: { readings: [reading] },
    }),
  );
}

async function sendInspection(assetId: string, body: InspectionCreate, photos: Blob[]) {
  const r = await api.POST('/api/v1/assets/{asset_id}/inspections', {
    params: { path: { asset_id: assetId } },
    body,
  });
  check(r);
  const id = r.data!.id;
  for (const photo of photos) {
    const form = new FormData();
    form.append('file', photo, 'photo');
    const res = await fetch(
      `/api/v1/assets/${encodeURIComponent(assetId)}/inspections/${id}/photos`,
      { method: 'POST', body: form, headers: authHeaders() },
    );
    // the inspection exists now; a rejected photo is reported, not retried forever
    if (!res.ok) throw new Rejected(`photo ${res.status}`);
  }
}

export function sendOp(op: FieldOp): Promise<void> {
  return op.kind === 'manual'
    ? sendManual(op.assetId, op.code, op.reading)
    : sendInspection(op.assetId, op.inspection, op.photos);
}
