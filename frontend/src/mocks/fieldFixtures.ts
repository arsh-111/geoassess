import type { Inspection, InspectionCreate, ReadingFlag } from '../api/types';

/** v0.8 field workflow mock state (reset with the mock DB). */
export const mockFlags = new Map<string, ReadingFlag[]>();
export const mockInspections: Inspection[] = [];

export function resetField() {
  mockFlags.clear();
  mockInspections.length = 0;
}

export function inspectionFrom(assetId: string, body: InspectionCreate): Inspection {
  const now = new Date().toISOString();
  return {
    ...body,
    note: body.note ?? '',
    observed_at: body.observed_at ?? now,
    id: `insp-${mockInspections.length + 1}`,
    asset_id: assetId,
    created_at: now,
    photos: [],
  };
}
