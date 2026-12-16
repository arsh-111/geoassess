import type { TabDef } from '../../components/Tabs';

export type DetailTab =
  | 'overview'
  | 'rca'
  | 'analysis'
  | 'design'
  | 'whatif'
  | 'quality'
  | 'calibrations'
  | 'settings';
/** Sections of the Analysis tab (also reachable from legacy ?tab=lag|hysteresis|forecast). */
export type AnalysisSection = 'consensus' | 'lag' | 'hysteresis' | 'forecast';

export const DETAIL_TABS: TabDef<DetailTab>[] = [
  { id: 'overview', label: 'Overview' },
  { id: 'rca', label: 'Root cause' },
  { id: 'analysis', label: 'Analysis' },
  { id: 'design', label: 'Design / TARP' },
  { id: 'whatif', label: 'What-if' },
  { id: 'quality', label: 'Data quality' },
  { id: 'calibrations', label: 'Calibrations' },
  { id: 'settings', label: 'Settings' },
];

const LEGACY: Record<string, AnalysisSection> = {
  lag: 'lag',
  hysteresis: 'hysteresis',
  forecast: 'forecast',
};

export function isDetailTab(v: string | null): v is DetailTab {
  return DETAIL_TABS.some((t) => t.id === v);
}

export function isAnalysisSection(v: string | null): v is AnalysisSection {
  return v === 'consensus' || v === 'lag' || v === 'hysteresis' || v === 'forecast';
}

/**
 * URL `tab` (+ optional `section`) -> tab and Analysis section. Old shared links with
 * `tab=lag|hysteresis|forecast` open the matching section of the Analysis tab.
 */
export function resolveTab(
  tab: string | null,
  section: string | null,
): { tab: DetailTab; section: AnalysisSection | null } {
  if (tab && LEGACY[tab]) return { tab: 'analysis', section: LEGACY[tab]! };
  if (isDetailTab(tab))
    return { tab, section: tab === 'analysis' && isAnalysisSection(section) ? section : null };
  return { tab: 'overview', section: null };
}

/**
 * Round 5: the focused sensor panel shows a summary and the reading chart first ("overview");
 * the other tabs live behind "More analysis" (progressive disclosure, one level deep).
 */
export const MORE_TABS: TabDef<Exclude<DetailTab, 'overview'>>[] = [
  { id: 'rca', label: 'Root cause' },
  { id: 'analysis', label: 'Lag · hysteresis · forecast' },
  { id: 'design', label: 'Design / TARP' },
  { id: 'whatif', label: 'What-if' },
  { id: 'quality', label: 'Data quality' },
  { id: 'calibrations', label: 'Calibrations' },
  { id: 'settings', label: 'Settings' },
];

/** What-if varies drivers, so it is offered on response instruments only. */
export function moreTabsFor(role: string) {
  return role === 'driver' ? MORE_TABS.filter((t) => t.id !== 'whatif') : MORE_TABS;
}
