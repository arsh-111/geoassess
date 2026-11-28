import { createContext, useContext, useLayoutEffect, useState, type RefObject } from 'react';

/** Non-component helpers of the viz library (formatting, palette, scales, time domain). */

// ------------------------------------------------------------------ formatting
export function fmt(v: number | null | undefined, digits?: number): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—';
  if (digits !== undefined) return v.toFixed(digits);
  const a = Math.abs(v);
  if (a === 0) return '0';
  if (a >= 1000) return v.toFixed(0);
  if (a >= 100) return v.toFixed(1);
  if (a >= 1) return v.toFixed(2);
  return v.toPrecision(2);
}

export const fmtDate = (v: string | number | Date) => new Date(v).toISOString().slice(0, 10);
export const fmtDateTime = (v: string | number | Date) =>
  new Date(v).toISOString().slice(0, 16).replace('T', ' ');

export function withUnit(v: number | null | undefined, unit?: string, digits?: number) {
  const s = fmt(v, digits);
  return unit && s !== '—' ? `${s} ${unit}` : s;
}

// ------------------------------------------------------------------ palette
/** Validated categorical order (dataviz skill); first three are safe all-pairs. */
export const CATEGORICAL = [
  'var(--series-1)',
  'var(--series-2)',
  'var(--series-3)',
  'var(--series-4)',
  'var(--series-5)',
  'var(--series-6)',
  'var(--series-7)',
  'var(--series-8)',
];
export const categorical = (i: number | null | undefined) =>
  i === null || i === undefined || i < 0 ? 'var(--viz-neutral)' : CATEGORICAL[i % 8]!;

/** Sequential blue ramp old -> new for time encodings (t in 0..1). */
const RAMP = ['#b7d3f6', '#86b6ef', '#5598e7', '#2a78d6', '#1c5cab', '#104281'];
export function sequential(t: number) {
  const x = Math.min(1, Math.max(0, t)) * (RAMP.length - 1);
  return RAMP[Math.round(x)]!;
}

// ------------------------------------------------------------------ size
/** Width of a container element (ResizeObserver), or the fixed width if given. */
export function useWidth(ref: RefObject<HTMLElement>, fixed?: number, fallback = 360) {
  const [w, setW] = useState(fixed ?? fallback);
  useLayoutEffect(() => {
    if (fixed) {
      setW(fixed);
      return;
    }
    const el = ref.current;
    if (!el) return;
    const read = () => {
      const cw = el.clientWidth;
      if (cw > 0) setW((prev) => (Math.abs(prev - cw) > 0.5 ? cw : prev));
    };
    read();
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(read);
    ro.observe(el);
    return () => ro.disconnect();
  }, [ref, fixed]);
  return w;
}

/** Pointer position relative to an SVG element. */
export function localPoint(e: { clientX: number; clientY: number; currentTarget: Element }) {
  const r = e.currentTarget.getBoundingClientRect();
  return { x: e.clientX - r.left, y: e.clientY - r.top };
}

/** Index of the value in a sorted array closest to `v` (binary search). */
export function nearestIndex(sorted: number[], v: number) {
  let lo = 0;
  let hi = sorted.length - 1;
  if (hi < 0) return -1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (sorted[mid]! < v) lo = mid + 1;
    else hi = mid;
  }
  if (lo > 0 && Math.abs(sorted[lo - 1]! - v) <= Math.abs(sorted[lo]! - v)) return lo - 1;
  return lo;
}

// ------------------------------------------------------------------ time domain
/**
 * Links time charts on a page to the workspace time slider. The selected date changes fast
 * (slider drag, playback), so it is NOT a React value: charts subscribe and move their
 * cursor line imperatively. Clicking a time chart calls `selectDate`.
 */
export interface TimeDomain {
  /** Shared x domain (ms) for time charts on the page, if they should align. */
  domain?: [number, number];
  getSelected: () => number | null;
  subscribe: (cb: (ms: number | null) => void) => () => void;
  selectDate?: (ms: number) => void;
  /** Shared zoom of linked time charts (null = full range). Optional. */
  getZoom?: () => [number, number] | null;
  subscribeZoom?: (cb: (zoom: [number, number] | null) => void) => () => void;
  setZoom?: (zoom: [number, number] | null) => void;
}

/** A small observable zoom channel to spread into a TimeDomain (linked chart zoom). */
export function createZoomChannel(): Pick<TimeDomain, 'getZoom' | 'subscribeZoom' | 'setZoom'> {
  let zoom: [number, number] | null = null;
  const listeners = new Set<(z: [number, number] | null) => void>();
  return {
    getZoom: () => zoom,
    subscribeZoom: (cb) => {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
    setZoom: (z) => {
      zoom = z;
      listeners.forEach((cb) => cb(z));
    },
  };
}

export const TimeDomainContext = createContext<TimeDomain | null>(null);
export const useTimeDomain = () => useContext(TimeDomainContext);

/** A static TimeDomain (catalogue, tests). */
export function staticTimeDomain(selected: number | null, domain?: [number, number]): TimeDomain {
  return {
    domain,
    getSelected: () => selected,
    subscribe: () => () => undefined,
  };
}

/** Exponentially weighted moving average; carries the last value over gaps. */
export function ewma(values: (number | null)[], lambda: number): (number | null)[] {
  let s: number | null = null;
  return values.map((v) => {
    if (v === null || !Number.isFinite(v)) return s;
    s = s === null ? v : lambda * v + (1 - lambda) * s;
    return s;
  });
}

/** Embedding projections returned by `/behaviour` (keys of `embeddings`). */
export type Projection = 'pca' | 'umap';

/** Toggle / title labels. The UMAP map comes from an approximate numpy implementation. */
export const PROJECTION_LABEL: Record<Projection, string> = {
  pca: 'PCA',
  umap: 'UMAP (approx.)',
};

/** Short note explaining a projection, shown under the scatter (null = none needed). */
export const PROJECTION_NOTE: Record<Projection, string | null> = {
  pca: null,
  umap:
    'UMAP (approx.) is an approximate numpy implementation of UMAP (umap_lite), fitted on the ' +
    'reference windows; later windows are placed with transform. Positions are for display ' +
    'only — clusters and transitions are computed on the PCA embedding.',
};
