import type { AssetType } from '../api/types';

const PATHS: Record<AssetType, string> = {
  dam: 'M3 20h18M5 20l3-12h8l3 12M8 8h8M3 6c2 1.3 4 1.3 6 0s4-1.3 6 0 4 1.3 6 0',
  mine: 'M3 20h18M5 20l3-5h8l3 5M8 15l2-4h4l2 4M10 11l1-3h2l1 3',
  lake: 'M3 9c2 1.3 4 1.3 6 0s4-1.3 6 0 4 1.3 6 0M3 14c2 1.3 4 1.3 6 0s4-1.3 6 0 4 1.3 6 0M3 19c2 1.3 4 1.3 6 0s4-1.3 6 0 4 1.3 6 0',
  metro_station:
    'M6 4h12a2 2 0 0 1 2 2v9a3 3 0 0 1-3 3H7a3 3 0 0 1-3-3V6a2 2 0 0 1 2-2zM4 11h16M8 21l2-3M16 21l-2-3M8 15h.01M16 15h.01',
  airport:
    'M12 3c1 0 1.5 1 1.5 2.5V9l7 4v2l-7-2v4l2 1.5V20l-3.5-1L8.5 20v-1.5l2-1.5v-4l-7 2v-2l7-4V5.5C10.5 4 11 3 12 3z',
  // raised embankment (stepped) with the pond behind it
  tailings: 'M3 20h18M4 20l2-4h3l1-3h3l1-3h3l3 10M14 10c1.5.8 3 .8 4.5 0M13 7c1.5.8 3 .8 4.5 0',
};

export function TypeIcon({ type, size = 22 }: { type: AssetType; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <path
        d={PATHS[type]}
        fill="none"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinejoin="round"
      />
    </svg>
  );
}
