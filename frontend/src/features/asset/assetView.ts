export type AssetView = 'alerts' | 'behaviour';
export const isAssetView = (v: string | null): v is AssetView =>
  v === 'alerts' || v === 'behaviour';
