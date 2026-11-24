// Convenience aliases over the generated contract types. Never hand-write response shapes.
import type { components, paths } from './schema';

type S = components['schemas'];

export type AssetType = S['AssetSummary']['type'];
export type Status = S['AssetSummary']['overall_status'];
export type Driver = S['AssetTypeInfo']['drivers'][number];
export type AssetSummary = S['AssetSummary'];
export type AssetDetail = S['AssetDetail'];
export type AssetPage = S['AssetPage'];
export type AssetCreate = S['AssetCreate'];
export type AssetUpdate = S['AssetUpdate'];
export type AssetTypeInfo = S['AssetTypeInfo'];
export type SensorKindInfo = S['SensorKindInfo'];
export type BimModel = S['BimModel'];
export type BimElement = S['BimElement'];
export type Sensor = S['Sensor'];
export type SensorCreate = S['SensorCreate'];
export type SensorUpdate = S['SensorUpdate'];
export type LocalPosition = S['LocalPosition'];
export type Series = S['Series'];
export type AssetStatus = S['AssetStatus'];
export type Timeline = S['Timeline'];
export type Health = S['Health'];
export type QualityReport = S['QualityReport'];
export type RootCause = S['RootCause'];
export type LagResult = S['LagResult'];
export type Changepoints = S['Changepoints'];
export type HysteresisResult = S['HysteresisResult'];
export type Forecast = S['Forecast'];
export type AskRequest = S['AskRequest'];
export type AskResponse = S['AskResponse'];
export type Problem = S['Problem'];
export type StatusCounts = S['StatusCounts'];
export type { paths, components };

export const ASSET_TYPES: AssetType[] = ['dam', 'mine', 'lake', 'metro_station', 'airport'];
export const DRIVERS: Driver[] = [
  'rainfall',
  'water_level',
  'temperature',
  'excavation',
  'traffic',
];
export const STATUS_ORDER: Record<Status, number> = { ALERT: 0, WATCH: 1, UNKNOWN: 2, OK: 3 };
