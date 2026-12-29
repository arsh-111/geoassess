import type { AssetType } from './types';

/** Query keys per the api-contract skill. */
export const qk = {
  assetTypes: () => ['asset-types'] as const,
  sensorKinds: (assetType?: AssetType) => ['sensor-kinds', assetType ?? 'all'] as const,
  assets: () => ['assets'] as const,
  asset: (id: string) => ['asset', id] as const,
  assetModel: (id: string) => ['asset', id, 'model'] as const,
  assetScene: (id: string) => ['asset', id, 'scene'] as const,
  /** Model store (fitted model artifacts). Not under 'model' (the BIM geometry). */
  modelStore: (id: string) => ['asset', id, 'model-store'] as const,
  assetStatus: (id: string) => ['asset', id, 'status'] as const,
  timeline: (id: string) => ['asset', id, 'timeline'] as const,
  alerts: (id: string) => ['asset', id, 'alerts'] as const,
  escalations: (id: string) => ['asset', id, 'escalations'] as const,
  zones: (id: string) => ['asset', id, 'zones'] as const,
  insar: (id: string) => ['asset', id, 'insar'] as const,
  insarPoint: (id: string, pid: string) => ['asset', id, 'insar', pid] as const,
  inspections: (id: string) => ['asset', id, 'inspections'] as const,
  reports: (id: string, ...args: unknown[]) => ['asset', id, 'reports', ...args] as const,
  audit: (id: string, ...args: unknown[]) => ['asset', id, 'audit', ...args] as const,
  behaviour: (id: string, windowDays: number) => ['asset', id, 'behaviour', windowDays] as const,
  modelLibrary: (assetType?: AssetType) => ['model-library', assetType ?? 'all'] as const,
  sensors: (assetId: string) => ['sensors', assetId] as const,
  sensor: (assetId: string, code: string, part: string, ...args: unknown[]) =>
    ['sensor', assetId, code, part, ...args] as const,
};
