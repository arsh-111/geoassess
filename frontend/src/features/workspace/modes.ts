/**
 * Workspace modes (Round 5): one task per mode, one primary action each.
 * - monitor: the current state (latest day) and what needs attention. Primary: open the top issue.
 * - investigate: one focused panel for a sensor, finding or alert. Primary: understand "why".
 * - replay: the simulation over time, opened explicitly. Primary: play.
 */
export type Mode = 'monitor' | 'investigate' | 'replay';

export const MODES: { id: Mode; label: string; hint: string }[] = [
  { id: 'monitor', label: 'Monitor', hint: 'Current state and what needs attention' },
  { id: 'investigate', label: 'Investigate', hint: 'Why a sensor, finding or alert is abnormal' },
  { id: 'replay', label: 'Replay', hint: 'Play the asset through time' },
];

export const isMode = (v: string | null | undefined): v is Mode =>
  v === 'monitor' || v === 'investigate' || v === 'replay';

/** Per-asset UI preferences remembered in the browser (never shared, never required). */
export interface WorkspacePrefs {
  /** Last non-replay mode. Replay is never restored on open: an asset opens on "now". */
  mode: Exclude<Mode, 'replay'>;
  xray: boolean;
  showGlobe: boolean;
  /** Instrument list shown next to the model in Monitor. */
  showList: boolean;
}

export const DEFAULT_PREFS: WorkspacePrefs = {
  mode: 'monitor',
  xray: false,
  showGlobe: false,
  showList: true,
};

const KEY = (assetId: string) => `sensorsense:ws-prefs:${assetId}`;

export function readPrefs(assetId: string): WorkspacePrefs {
  try {
    const raw = localStorage.getItem(KEY(assetId));
    if (!raw) return DEFAULT_PREFS;
    const p = JSON.parse(raw) as Partial<WorkspacePrefs>;
    return {
      mode: p.mode === 'investigate' ? 'investigate' : 'monitor',
      xray: p.xray === true,
      showGlobe: p.showGlobe === true,
      showList: p.showList !== false,
    };
  } catch {
    return DEFAULT_PREFS;
  }
}

export function savePrefs(assetId: string, patch: Partial<WorkspacePrefs>) {
  try {
    const next = { ...readPrefs(assetId), ...patch };
    localStorage.setItem(KEY(assetId), JSON.stringify(next));
  } catch {
    /* private mode: not remembered */
  }
}

/** URL date for a replay day (YYYY-MM-DD) and back. */
export const isoDay = (iso: string | undefined) => (iso ? iso.slice(0, 10) : '');

export function dayIndexOf(timestamps: string[], day: string | null): number {
  if (!day || !/^\d{4}-\d{2}-\d{2}$/.test(day)) return -1;
  const target = Date.parse(`${day}T00:00:00Z`);
  if (!Number.isFinite(target) || !timestamps.length) return -1;
  let best = 0;
  let bestD = Infinity;
  for (let i = 0; i < timestamps.length; i += 1) {
    const d = Math.abs(Date.parse(timestamps[i]!) - target);
    if (d < bestD) {
      bestD = d;
      best = i;
    }
  }
  return best;
}
