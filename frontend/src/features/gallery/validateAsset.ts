import type { AssetCreate, AssetType } from '../../api/types';

export type Errors = Partial<
  Record<'name' | 'type' | 'latitude' | 'longitude' | 'description', string>
>;

export interface AssetFormValues {
  name: string;
  type: AssetType | '';
  latitude: string;
  longitude: string;
  description: string;
  withDemoData: boolean;
}

/** Client-side validation mirroring AssetCreate constraints in the contract. */
export function validateAsset(v: AssetFormValues): { errors: Errors; body?: AssetCreate } {
  const errors: Errors = {};
  const name = v.name.trim();
  if (!name) errors.name = 'Name is required';
  else if (name.length > 80) errors.name = 'At most 80 characters';
  if (!v.type) errors.type = 'Choose an asset type';
  if (v.description.length > 500) errors.description = 'At most 500 characters';
  const hasLat = v.latitude.trim() !== '';
  const hasLon = v.longitude.trim() !== '';
  const lat = Number(v.latitude);
  const lon = Number(v.longitude);
  if (hasLat !== hasLon) {
    errors[hasLat ? 'longitude' : 'latitude'] = 'Enter both latitude and longitude, or neither';
  }
  if (hasLat && (!Number.isFinite(lat) || lat < -90 || lat > 90))
    errors.latitude = 'Between -90 and 90';
  if (hasLon && (!Number.isFinite(lon) || lon < -180 || lon > 180))
    errors.longitude = 'Between -180 and 180';
  if (Object.keys(errors).length || !v.type) return { errors };
  return {
    errors,
    body: {
      name,
      type: v.type,
      description: v.description.trim(),
      with_demo_data: v.withDemoData,
      location: hasLat && hasLon ? { latitude: lat, longitude: lon, height: 0 } : null,
    },
  };
}
