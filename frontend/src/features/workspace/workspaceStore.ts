import { create } from 'zustand';
import type { LocalPosition } from '../../api/types';

/**
 * Fast-changing UI state of the workspace (slider day, hover, placement, x-ray).
 * The 3D layers subscribe to it imperatively (`useWorkspace.subscribe`) instead of
 * receiving these values as props, so a slider drag never re-renders React trees
 * around the Cesium viewer.
 */
export interface Hover {
  code: string;
  x: number;
  y: number;
}

interface WorkspaceState {
  dayIndex: number;
  dayCount: number;
  playing: boolean;
  speed: 1 | 4 | 16;
  hover: Hover | null;
  placing: boolean;
  pendingPosition: LocalPosition | null;
  xray: boolean;
  flyRequest: { code: string; n: number } | null;

  reset: (dayCount: number) => void;
  setDay: (i: number) => void;
  setPlaying: (p: boolean) => void;
  setSpeed: (s: 1 | 4 | 16) => void;
  setHover: (h: Hover | null) => void;
  startPlacing: () => void;
  cancelPlacing: () => void;
  placeAt: (p: LocalPosition) => void;
  clearPending: () => void;
  toggleXray: () => void;
  flyTo: (code: string) => void;
}

export const useWorkspace = create<WorkspaceState>((set, get) => ({
  dayIndex: 0,
  dayCount: 0,
  playing: false,
  speed: 4,
  hover: null,
  placing: false,
  pendingPosition: null,
  xray: false,
  flyRequest: null,

  reset: (dayCount) =>
    set({
      dayCount,
      dayIndex: Math.max(0, dayCount - 1),
      playing: false,
      hover: null,
      placing: false,
      pendingPosition: null,
    }),
  setDay: (i) => {
    const max = Math.max(0, get().dayCount - 1);
    const next = Math.min(max, Math.max(0, Math.round(i)));
    if (next !== get().dayIndex) set({ dayIndex: next });
  },
  setPlaying: (playing) => set({ playing }),
  setSpeed: (speed) => set({ speed }),
  setHover: (hover) => {
    const cur = get().hover;
    if (cur === hover) return;
    if (cur && hover && cur.code === hover.code && cur.x === hover.x && cur.y === hover.y) return;
    set({ hover });
  },
  startPlacing: () => set({ placing: true, pendingPosition: null, hover: null }),
  cancelPlacing: () => set({ placing: false }),
  placeAt: (p) => set({ placing: false, pendingPosition: p }),
  clearPending: () => set({ pendingPosition: null }),
  toggleXray: () => set({ xray: !get().xray }),
  flyTo: (code) => set({ flyRequest: { code, n: (get().flyRequest?.n ?? 0) + 1 } }),
}));
