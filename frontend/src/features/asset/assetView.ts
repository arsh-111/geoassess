export type AssetView = 'alerts' | 'behaviour' | 'models';
export const isAssetView = (v: string | null): v is AssetView =>
  v === 'alerts' || v === 'behaviour' || v === 'models';
