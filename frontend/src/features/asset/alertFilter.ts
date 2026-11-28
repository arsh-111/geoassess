import type { AlertEpisode, AlertSource } from '../../api/types';

export interface AlertFilter {
  level: 'all' | 'ALERT' | 'WATCH';
  sources: AlertSource[];
  openOnly: boolean;
  unackedOnly: boolean;
}

export const DEFAULT_FILTER: AlertFilter = {
  level: 'all',
  sources: [],
  openOnly: false,
  unackedOnly: false,
};

export function filterEpisodes(list: AlertEpisode[], f: AlertFilter) {
  return list.filter(
    (e) =>
      (f.level === 'all' || e.level === f.level) &&
      (!f.sources.length || f.sources.includes(e.source)) &&
      (!f.openOnly || !e.end) &&
      (!f.unackedOnly || !e.acknowledged),
  );
}
