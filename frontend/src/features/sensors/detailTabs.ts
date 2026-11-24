import type { TabDef } from '../../components/Tabs';

export type DetailTab =
  | 'overview'
  | 'rca'
  | 'lag'
  | 'hysteresis'
  | 'forecast'
  | 'quality'
  | 'settings';

export const DETAIL_TABS: TabDef<DetailTab>[] = [
  { id: 'overview', label: 'Overview' },
  { id: 'rca', label: 'Root cause' },
  { id: 'lag', label: 'Lag' },
  { id: 'hysteresis', label: 'Hysteresis' },
  { id: 'forecast', label: 'Forecast' },
  { id: 'quality', label: 'Data quality' },
  { id: 'settings', label: 'Settings' },
];

export function isDetailTab(v: string | null): v is DetailTab {
  return DETAIL_TABS.some((t) => t.id === v);
}
