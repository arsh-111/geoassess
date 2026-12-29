import { create } from 'zustand';
import type { LibraryModel, LocalPosition } from '../../api/types';

/**
 * Fast-changing UI state of the workspace (slider day, hover, placement, x-ray, 3D
 * inspection). The 3D layers subscribe to it imperatively (`useWorkspace.subscribe`) instead
 * of receiving these values as props, so a slider drag never re-renders React trees around
 * the Cesium viewer.
 */
export interface Hover {
  code: string;
  x: number;
  y: number;
}

export type SectionAxis = 'e' | 'n' | 'u';
export interface AxisSection {
  on: boolean;
  /** Plane position in local metres along the axis. */
  value: number;
  /** false: keep the part below/west/south of the plane; true: keep the other side. */
  flip: boolean;
}
export type SectionState = Record<SectionAxis, AxisSection>;

export type NavMode = 'orbit' | 'free';
export type ViewPreset = 'top' | 'bottom' | 'front' | 'back' | 'left' | 'right' | 'iso' | 'reset';

export type PlacingKind = 'sensor' | 'model';

/** Sensor colouring in 3D: residual status of the day, or behaviour departure of its window. */
export type ColorBy = 'status' | 'departure';
/** Departure scores per sensor and window (from /behaviour), for the 3D departure layer. */
export interface DepartureLayer {
  assetId: string;
  /** Window end times (ms), ascending. */
  windowEnds: number[];
  scores: Record<string, (number | null)[]>;
  threshold: number;
}

interface WorkspaceState {
  dayIndex: number;
  dayCount: number;
  playing: boolean;
  speed: 1 | 4 | 16;
  hover: Hover | null;
  placing: boolean;
  placingKind: PlacingKind;
  /** Library model being placed (placingKind === 'model'). */
  placingModel: LibraryModel | null;
  pendingPosition: LocalPosition | null;
  pendingModel: { model: LibraryModel; position: LocalPosition } | null;
  xray: boolean;
  /** Realistic 3D scene (3D Tiles) instead of the schematic BIM, when one is built. */
  realistic: boolean;
  shadows: boolean;
  /** Tint geometry by provenance (synthetic / design / surveyed). */
  showProvenance: boolean;
  /** A realistic scene is loaded and shown (the schematic BIM hides itself). */
  sceneShown: boolean;
  flyRequest: { code: string; n: number } | null;
  /** Instrument the assistant is analysing right now (highlighted in 3D). */
  aiFocus: string | null;
  // ------------------------------------------------ 3D inspection
  navMode: NavMode;
  viewRequest: { preset: ViewPreset; n: number } | null;
  section: SectionState;
  underground: boolean;
  /** Show the globe surface (ellipsoid) as a ground reference. */
  showGlobe: boolean;
  exaggeration: number;
  colorBy: ColorBy;
  departure: DepartureLayer | null;
  /** v0.7: zone state markers (worst status / TARP level per zone) in the 3D view. */
  showZones: boolean;
  /** v0.8 satellite InSAR layer and its selected point. */
  showInsar: boolean;
  insarPid: string | null;
  // ------------------------------------------------ Replay (simulation)
  /** Replay range as inclusive day indices; null = the whole timeline. */
  replayRange: [number, number] | null;
  /** true: playback wraps to the range start; false: it stops at the range end. */
  loop: boolean;

  reset: (dayCount: number) => void;
  setDay: (i: number) => void;
  setPlaying: (p: boolean) => void;
  setSpeed: (s: 1 | 4 | 16) => void;
  setHover: (h: Hover | null) => void;
  startPlacing: () => void;
  startPlacingModel: (m: LibraryModel) => void;
  cancelPlacing: () => void;
  placeAt: (p: LocalPosition) => void;
  clearPending: () => void;
  clearPendingModel: () => void;
  toggleXray: () => void;
  setRealistic: (on: boolean) => void;
  setShadows: (on: boolean) => void;
  setShowProvenance: (on: boolean) => void;
  setSceneShown: (on: boolean) => void;
  flyTo: (code: string) => void;
  setAiFocus: (code: string | null) => void;
  setNavMode: (m: NavMode) => void;
  requestView: (preset: ViewPreset) => void;
  setSection: (axis: SectionAxis, patch: Partial<AxisSection>) => void;
  clearSections: () => void;
  setUnderground: (on: boolean) => void;
  setShowGlobe: (on: boolean) => void;
  setExaggeration: (k: number) => void;
  /** Reset inspection state when another asset opens. */
  resetInspection: () => void;
  setColorBy: (c: ColorBy) => void;
  setDeparture: (d: DepartureLayer | null) => void;
  setShowZones: (on: boolean) => void;
  setShowInsar: (on: boolean) => void;
  setInsarPid: (pid: string | null) => void;
  setReplayRange: (r: [number, number] | null) => void;
  setLoop: (on: boolean) => void;
  /** Leave any time travel: stop playback and show the latest day ("now"). */
  goNow: () => void;
}

const NO_SECTION: SectionState = {
  e: { on: false, value: 0, flip: false },
  n: { on: false, value: 0, flip: false },
  u: { on: false, value: 0, flip: false },
};

export const useWorkspace = create<WorkspaceState>((set, get) => ({
  dayIndex: 0,
  dayCount: 0,
  playing: false,
  speed: 4,
  hover: null,
  placing: false,
  placingKind: 'sensor',
  placingModel: null,
  pendingPosition: null,
  pendingModel: null,
  xray: false,
  realistic: true,
  shadows: true,
  showProvenance: false,
  sceneShown: false,
  flyRequest: null,
  aiFocus: null,
  navMode: 'orbit',
  viewRequest: null,
  section: NO_SECTION,
  underground: false,
  showGlobe: false,
  exaggeration: 1,
  colorBy: 'status',
  departure: null,
  showZones: false,
  showInsar: false,
  insarPid: null,
  replayRange: null,
  loop: true,

  reset: (dayCount) =>
    set({
      dayCount,
      dayIndex: Math.max(0, dayCount - 1),
      playing: false,
      replayRange: null,
      hover: null,
      placing: false,
      pendingPosition: null,
      pendingModel: null,
      insarPid: null,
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
  startPlacing: () =>
    set({
      placing: true,
      placingKind: 'sensor',
      placingModel: null,
      pendingPosition: null,
      hover: null,
    }),
  startPlacingModel: (m) =>
    set({ placing: true, placingKind: 'model', placingModel: m, pendingModel: null, hover: null }),
  cancelPlacing: () => set({ placing: false, placingModel: null }),
  placeAt: (p) => {
    const { placingKind, placingModel } = get();
    if (placingKind === 'model' && placingModel)
      set({
        placing: false,
        placingModel: null,
        pendingModel: { model: placingModel, position: p },
      });
    else set({ placing: false, pendingPosition: p });
  },
  clearPending: () => set({ pendingPosition: null }),
  clearPendingModel: () => set({ pendingModel: null }),
  toggleXray: () => set({ xray: !get().xray }),
  setRealistic: (realistic) => set({ realistic }),
  setShadows: (shadows) => set({ shadows }),
  setShowProvenance: (showProvenance) => set({ showProvenance }),
  setSceneShown: (sceneShown) => set({ sceneShown }),
  flyTo: (code) => set({ flyRequest: { code, n: (get().flyRequest?.n ?? 0) + 1 } }),
  setAiFocus: (aiFocus) => set({ aiFocus }),
  setNavMode: (navMode) => set({ navMode }),
  requestView: (preset) => set({ viewRequest: { preset, n: (get().viewRequest?.n ?? 0) + 1 } }),
  setSection: (axis, patch) =>
    set({ section: { ...get().section, [axis]: { ...get().section[axis], ...patch } } }),
  clearSections: () =>
    set({
      section: {
        e: { ...get().section.e, on: false },
        n: { ...get().section.n, on: false },
        u: { ...get().section.u, on: false },
      },
    }),
  setUnderground: (underground) => set({ underground }),
  setShowZones: (showZones) => set({ showZones }),
  setShowInsar: (showInsar) => set(showInsar ? { showInsar } : { showInsar, insarPid: null }),
  setInsarPid: (insarPid) => set({ insarPid }),
  setShowGlobe: (showGlobe) => set({ showGlobe }),
  setExaggeration: (k) => set({ exaggeration: Math.min(10, Math.max(1, k)) }),
  resetInspection: () =>
    set({
      section: NO_SECTION,
      underground: false,
      showGlobe: false,
      exaggeration: 1,
      xray: false,
      colorBy: 'status',
    }),
  setColorBy: (colorBy) => set({ colorBy }),
  setDeparture: (departure) =>
    set(departure ? { departure } : { departure: null, colorBy: 'status' }),
  setReplayRange: (r) => {
    if (!r) return set({ replayRange: null });
    const max = Math.max(0, get().dayCount - 1);
    const a = Math.min(max, Math.max(0, Math.round(Math.min(r[0], r[1]))));
    const b = Math.min(max, Math.max(0, Math.round(Math.max(r[0], r[1]))));
    set({ replayRange: [a, b] });
  },
  setLoop: (loop) => set({ loop }),
  goNow: () => set({ playing: false, dayIndex: Math.max(0, get().dayCount - 1) }),
}));

/** Inclusive replay range in day indices (whole timeline when unset). */
export function replayBounds(s: { replayRange: [number, number] | null; dayCount: number }) {
  return s.replayRange ?? ([0, Math.max(0, s.dayCount - 1)] as [number, number]);
}
