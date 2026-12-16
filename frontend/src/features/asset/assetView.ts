export type AssetView = 'alerts' | 'behaviour' | 'models' | 'reports' | 'audit';
export const isAssetView = (v: string | null): v is AssetView =>
  v === 'alerts' || v === 'behaviour' || v === 'models' || v === 'reports' || v === 'audit';
