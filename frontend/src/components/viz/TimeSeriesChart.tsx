import {
  memo,
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type ReactElement,
} from 'react';
import { scaleLinear, scaleUtc, type ScaleTime } from 'd3-scale';
import { area, line } from 'd3-shape';
import { AxisBottom, AxisLeft, ChartFrame, TimeCursor, type VizBaseProps } from './core';
import {
  applyGapMask,
  clampView,
  DAY,
  decimate,
  decimateBand,
  isFull,
  maskRuns,
  outsideRuns,
  panBy,
  presetView,
  visibleIndices,
  zoomAt,
  type BandPt,
  type Pt,
  type Range,
} from './timeseries';
import { categorical, fmt, fmtDate, nearestIndex, useTimeDomain } from './utils';

// ------------------------------------------------------------------ public types
export interface TsSeries {
  id: string;
  label: string;
  values: (number | null)[];
  /** primary = accent solid (the reading), expected = grey dashed, secondary = categorical. */
  role?: 'primary' | 'expected' | 'secondary';
  /** Overrides the colour of a secondary series. */
  color?: string;
}

export interface TsBand {
  label: string;
  low: (number | null)[];
  high: (number | null)[];
}

export interface TsAlert {
  id: string;
  start: string;
  end: string | null;
  level: 'WATCH' | 'ALERT';
  label: string;
}

export interface TsEvent {
  id: string;
  at: string;
  label: string;
}

/** A point at its own time (e.g. a hand-taken reading), drawn as a hollow marker. */
export interface TsMarker {
  id: string;
  at: string;
  value: number;
  label: string;
  /** Extra tooltip lines (reader, probe, notes). */
  detail?: string[];
}

export interface TimeSeriesChartProps extends VizBaseProps {
  timestamps: string[];
  series: TsSeries[];
  /** Unit of the y axis and of every value in the tooltip. */
  unit?: string;
  /** Shaded band (e.g. expected +/- 2 sigma). */
  band?: TsBand;
  /** Tooltip residual = series `of` minus series `minus` (+ in sigma when `sigma` is given). */
  residual?: { of: string; minus: string; sigma?: number | null };
  /** Shade where series `outsideOf` leaves the band. */
  outsideOf?: string;
  alerts?: TsAlert[];
  events?: TsEvent[];
  /**
   * True where a bin lies inside a long gap (Series.gap_mask). Those bins are drawn as a gap
   * (line break + shaded column), never interpolated. Expected series are not masked.
   */
  gapMask?: (boolean | null)[] | null;
  /** Point markers at their own times (manual readings). */
  markers?: TsMarker[];
  /** Known instrument changes (certificate / probe changes): labelled dashed lines. */
  changes?: TsEvent[];
  /** Initial zoom window (ms). Ignored when linked to a shared zoom that is already set. */
  initialRange?: Range | null;
  /** Share zoom with other charts through TimeDomainContext (when it offers a zoom channel). */
  linkZoom?: boolean;
  /** Show the 30 d / 90 d / 1 y / All buttons (default true). */
  presets?: boolean;
  /** Mini overview strip under the plot to pan the zoom window (default true). */
  overview?: boolean;
  /** Called whenever the visible window changes. */
  onRangeChange?: (range: Range) => void;
  /** Click on the plot (not a drag): nearest timestamp. */
  onSelectTime?: (iso: string) => void;
}

const M = { top: 8, right: 12, bottom: 24, left: 52 };
const LANE = 9; // alert lane height above the plot
const OVERVIEW_H = 30;
const PRESETS: { label: string; days: number | null }[] = [
  { label: '30 d', days: 30 },
  { label: '90 d', days: 90 },
  { label: '1 y', days: 365 },
  { label: 'All', days: null },
];

type LayerKey = 'band' | 'outside' | 'alerts' | 'events' | 'gaps' | 'markers' | 'changes';
export const CHANGE_LABEL = 'known instrument change';

function seriesColor(s: TsSeries, i: number) {
  if (s.role === 'expected') return 'var(--viz-neutral)';
  if (s.role === 'secondary' || (s.role === undefined && i > 0)) return s.color ?? categorical(i);
  return 'var(--accent)';
}

const DATE_FMT = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  timeZone: 'UTC',
});
const fmtRange = (r: Range) => `${DATE_FMT.format(r[0])} – ${DATE_FMT.format(r[1])}`;

/** Zoom window state, optionally shared through the TimeDomainContext zoom channel. */
function useView(full: Range, linked: boolean, initial: Range | null | undefined) {
  const ctx = useTimeDomain();
  const channel = linked && ctx?.setZoom && ctx.subscribeZoom ? ctx : null;
  const [raw, setRaw] = useState<Range | null>(
    () => (channel?.getZoom?.() ?? initial ?? null) as Range | null,
  );
  useEffect(() => {
    if (!channel?.subscribeZoom) return;
    return channel.subscribeZoom((z) => setRaw(z));
  }, [channel]);
  const set = useCallback(
    (v: Range | null) => {
      const next = v && !isFull(clampView(v, full), full) ? clampView(v, full) : null;
      if (channel?.setZoom) channel.setZoom(next);
      else setRaw(next);
    },
    [channel, full],
  );
  const view = useMemo<Range>(() => (raw ? clampView(raw, full) : full), [raw, full]);
  return [view, set] as const;
}

/**
 * Reusable time-series chart (d3 scales + SVG): lines, a band, shading where a series
 * leaves the band, alert-episode lane, event markers. Drag = zoom to the dragged span,
 * shift+drag or the overview strip = pan, ctrl/cmd+wheel = zoom at the cursor,
 * shift+wheel = pan, double-click / "Reset zoom" = full range, keyboard + / - / arrows / 0.
 * Hover shows a crosshair with every value, the residual and the band. Lines are min/max
 * decimated above ~2 samples per pixel; wheel / pan updates are coalesced to animation
 * frames and the crosshair is a separate layer, so hovering never re-renders the lines.
 */
export function TimeSeriesChart({
  timestamps,
  series: seriesIn,
  unit = '',
  band,
  residual,
  outsideOf,
  alerts = [],
  events = [],
  gapMask,
  markers = [],
  changes = [],
  initialRange,
  linkZoom = false,
  presets = true,
  overview = true,
  onRangeChange,
  onSelectTime,
  title,
  caption = 'Drag across the plot to zoom into a period, double-click or "Reset zoom" to see everything. Hover for values; shaded columns mark days outside the band.',
  ...base
}: TimeSeriesChartProps) {
  const height = base.height ?? 220;
  const series = useMemo(
    () =>
      gapMask
        ? seriesIn.map((s) =>
            s.role === 'expected' ? s : { ...s, values: applyGapMask(s.values, gapMask) },
          )
        : seriesIn,
    [seriesIn, gapMask],
  );
  const gaps = useMemo(() => (gapMask ? maskRuns(gapMask) : []), [gapMask]);
  const t = useMemo(() => timestamps.map((s) => Date.parse(s)), [timestamps]);
  const full = useMemo<Range>(() => [t[0] ?? 0, t[t.length - 1] ?? 1], [t]);
  const [view, setView] = useView(full, linkZoom, initialRange);
  const [hidden, setHidden] = useState<Set<string>>(() => new Set());
  const toggle = (k: string) =>
    setHidden((h) => {
      const n = new Set(h);
      if (n.has(k)) n.delete(k);
      else n.add(k);
      return n;
    });

  useEffect(() => {
    onRangeChange?.(view);
  }, [view, onRangeChange]);

  const zoomed = !isFull(view, full);
  const zoomBy = (f: number) => setView(zoomAt(view, (view[0] + view[1]) / 2, f, full));
  // Unzoomed = "All" (even when the data is exactly one year long).
  const activePreset = PRESETS.find((p) => {
    if (!zoomed) return p.days === null;
    const pv = presetView(p.days, full);
    return Math.abs(pv[0] - view[0]) < DAY / 2 && Math.abs(pv[1] - view[1]) < DAY / 2;
  });

  const primary = series.find((s) => s.role === 'primary') ?? series[0];
  const visibleSeries = useMemo(() => series.filter((s) => !hidden.has(s.id)), [series, hidden]);
  const outside = useMemo(() => {
    const s = series.find((x) => x.id === outsideOf);
    return s && band ? outsideRuns(s.values, band.low, band.high) : [];
  }, [series, outsideOf, band]);
  const layers: Record<LayerKey, boolean> = {
    band: Boolean(band) && !hidden.has('band'),
    outside: outside.length > 0 && !hidden.has('outside'),
    alerts: alerts.length > 0 && !hidden.has('alerts'),
    events: events.length > 0 && !hidden.has('events'),
    gaps: gaps.length > 0 && !hidden.has('gaps'),
    markers: markers.length > 0 && !hidden.has('markers'),
    changes: changes.length > 0 && !hidden.has('changes'),
  };

  // The "Show data" table is only built when asked for (it is a full copy of the data).
  const [wantTable, setWantTable] = useState(false);
  const table = useMemo(
    () =>
      wantTable
        ? {
            columns: ['Date', ...series.map((s) => `${s.label}${unit ? ` (${unit})` : ''}`)],
            rows: timestamps.map((ts, i) => [
              fmtDate(ts),
              ...series.map((s) => s.values[i] ?? null),
            ]),
          }
        : { columns: ['Date'], rows: [] },
    [wantTable, series, timestamps, unit],
  );

  const legendBtn = (key: string, label: string, swatch: ReactElement) => (
    <button
      key={key}
      type="button"
      className="ts-legend-btn"
      aria-pressed={!hidden.has(key)}
      title={hidden.has(key) ? `Show ${label}` : `Hide ${label}`}
      onClick={() => toggle(key)}
    >
      {swatch}
      {label}
    </button>
  );

  return (
    <ChartFrame
      {...base}
      title={title}
      caption={caption}
      height={height + (overview ? OVERVIEW_H + 6 : 0)}
      empty={!timestamps.length || !series.length}
      table={table}
      onShowData={setWantTable}
      plotRole="group"
      actions={
        <span className="ts-actions" role="group" aria-label="Zoom">
          {presets &&
            PRESETS.map((p) => (
              <button
                key={p.label}
                type="button"
                className="btn btn-ghost ts-btn"
                aria-pressed={activePreset === p}
                onClick={() => setView(presetView(p.days, full))}
              >
                {p.label}
              </button>
            ))}
          <button
            type="button"
            className="btn btn-ghost ts-btn"
            aria-label="Zoom in"
            onClick={() => zoomBy(0.5)}
          >
            +
          </button>
          <button
            type="button"
            className="btn btn-ghost ts-btn"
            aria-label="Zoom out"
            disabled={!zoomed}
            onClick={() => zoomBy(2)}
          >
            −
          </button>
          <button
            type="button"
            className="btn btn-ghost ts-btn"
            disabled={!zoomed}
            onClick={() => setView(null)}
          >
            Reset zoom
          </button>
        </span>
      }
      legend={
        <>
          {series.map((s, i) =>
            legendBtn(
              s.id,
              s.label,
              <svg width="16" height="10" aria-hidden="true">
                <line
                  x1="1"
                  x2="15"
                  y1="5"
                  y2="5"
                  stroke={seriesColor(s, i)}
                  strokeWidth="2"
                  strokeDasharray={s.role === 'expected' ? '4 3' : undefined}
                />
              </svg>,
            ),
          )}
          {band &&
            legendBtn(
              'band',
              band.label,
              <svg width="16" height="10" aria-hidden="true">
                <rect x="1" y="1" width="14" height="8" rx="2" className="ts-band" />
              </svg>,
            )}
          {outside.length > 0 &&
            legendBtn(
              'outside',
              `outside band (${outside.length})`,
              <svg width="16" height="10" aria-hidden="true">
                <rect x="1" y="0" width="14" height="10" className="ts-outside" />
              </svg>,
            )}
          {alerts.length > 0 &&
            legendBtn(
              'alerts',
              `alert episodes (${alerts.length})`,
              <svg width="16" height="10" aria-hidden="true">
                <rect x="1" y="2" width="7" height="6" className="ts-alert is-WATCH" />
                <rect x="8" y="2" width="7" height="6" className="ts-alert is-ALERT" />
              </svg>,
            )}
          {gaps.length > 0 &&
            legendBtn(
              'gaps',
              `gap (${gaps.length})`,
              <svg width="16" height="10" aria-hidden="true">
                <rect x="1" y="0.5" width="14" height="9" className="ts-gap ts-gap-swatch" />
              </svg>,
            )}
          {markers.length > 0 &&
            legendBtn(
              'markers',
              `manual readings (${markers.length})`,
              <svg width="16" height="10" aria-hidden="true">
                <circle cx="8" cy="5" r="3.5" className="ts-marker" />
              </svg>,
            )}
          {changes.length > 0 &&
            legendBtn(
              'changes',
              `${CHANGE_LABEL} (${changes.length})`,
              <svg width="16" height="10" aria-hidden="true">
                <line x1="8" x2="8" y1="0" y2="10" className="ts-change-swatch" />
              </svg>,
            )}
          {events.length > 0 &&
            legendBtn(
              'events',
              `events (${events.length})`,
              <svg width="16" height="10" aria-hidden="true">
                <path d="M8,1 L12,5 L8,9 L4,5 z" className="ts-event-mark" />
              </svg>,
            )}
          <span className="muted ts-range" aria-live="polite">
            {fmtRange(view)}
            {zoomed ? ' (zoomed)' : ''}
          </span>
        </>
      }
    >
      {(w) => (
        <PlotArea
          width={w}
          height={height}
          t={t}
          timestamps={timestamps}
          full={full}
          view={view}
          setView={setView}
          series={visibleSeries}
          allSeries={series}
          primary={primary}
          unit={unit}
          band={layers.band ? band : undefined}
          bandForTip={band}
          residual={residual}
          outside={layers.outside ? outside : []}
          alerts={layers.alerts ? alerts : []}
          laneReserved={alerts.length > 0}
          events={layers.events ? events : []}
          gaps={layers.gaps ? gaps : []}
          markers={layers.markers ? markers : []}
          changes={layers.changes ? changes : []}
          overview={overview}
          label={base.ariaLabel ?? title ?? 'Time series'}
          onSelectTime={onSelectTime}
        />
      )}
    </ChartFrame>
  );
}

// ------------------------------------------------------------------ plot + interaction
interface PlotProps {
  width: number;
  height: number;
  t: number[];
  timestamps: string[];
  full: Range;
  view: Range;
  setView: (v: Range | null) => void;
  series: TsSeries[];
  allSeries: TsSeries[];
  primary: TsSeries | undefined;
  unit: string;
  band: TsBand | undefined;
  bandForTip: TsBand | undefined;
  residual: TimeSeriesChartProps['residual'];
  outside: [number, number][];
  alerts: TsAlert[];
  laneReserved: boolean;
  events: TsEvent[];
  gaps: [number, number][];
  markers: TsMarker[];
  changes: TsEvent[];
  overview: boolean;
  label: string;
  onSelectTime?: (iso: string) => void;
}

interface Hover {
  i: number;
}

function PlotArea(p: PlotProps) {
  const { width: w, height, t, full, view, setView } = p;
  const ctx = useTimeDomain();
  const svgRef = useRef<SVGSVGElement>(null);
  const selRef = useRef<SVGRectElement>(null);
  const hoverSet = useRef<(h: Hover | null) => void>(() => undefined);
  const top = M.top + (p.laneReserved ? LANE + 4 : 0);
  const clipId = `ts-clip${useId().replace(/:/g, '')}`;
  const plotW = Math.max(10, w - M.left - M.right);

  const x = useMemo(
    () =>
      scaleUtc()
        .domain([view[0], view[1]])
        .range([M.left, w - M.right]),
    [view, w],
  );
  // Live refs for native listeners (wheel) and window drag handlers.
  const live = useRef({ x, view, full, setView });
  live.current = { x, view, full, setView };

  // rAF-coalesced view updates for wheel / pan (at most one re-render per frame).
  const pending = useRef<Range | null>(null);
  const raf = useRef(0);
  const scheduleView = useCallback((v: Range) => {
    pending.current = v;
    if (raf.current) return;
    raf.current = requestAnimationFrame(() => {
      raf.current = 0;
      if (pending.current) live.current.setView(pending.current);
    });
  }, []);
  useEffect(() => () => cancelAnimationFrame(raf.current), []);

  // ctrl/cmd + wheel zooms at the cursor, shift + wheel pans; plain wheel scrolls the page.
  useEffect(() => {
    const svg = svgRef.current;
    if (!svg) return;
    const onWheel = (e: WheelEvent) => {
      const { x: xs, full: f } = live.current;
      const base = pending.current ?? live.current.view;
      if (e.ctrlKey || e.metaKey) {
        e.preventDefault();
        const px = e.clientX - svg.getBoundingClientRect().left;
        const anchor = xs.invert(Math.min(Math.max(px, M.left), w - M.right)).getTime();
        scheduleView(zoomAt(base, anchor, Math.exp(e.deltaY * 0.0015), f));
      } else if (e.shiftKey) {
        e.preventDefault();
        const d = e.deltaX || e.deltaY;
        scheduleView(panBy(base, (d / plotW) * (base[1] - base[0]), f));
      }
    };
    svg.addEventListener('wheel', onWheel, { passive: false });
    return () => svg.removeEventListener('wheel', onWheel);
  }, [scheduleView, plotW, w]);

  const indexAt = (px: number) => nearestIndex(t, x.invert(px).getTime());

  const onMouseDown = (e: React.MouseEvent<SVGSVGElement>) => {
    if (e.button !== 0) return;
    const svg = svgRef.current;
    if (!svg) return;
    e.preventDefault();
    const left = svg.getBoundingClientRect().left;
    const x0 = e.clientX - left;
    const pan = e.shiftKey;
    const startView = live.current.view;
    const xs = live.current.x;
    let moved = 0;
    hoverSet.current(null);
    const sel = selRef.current;
    const move = (ev: MouseEvent) => {
      const x1 = ev.clientX - left;
      moved = Math.max(moved, Math.abs(x1 - x0));
      if (pan) {
        const dt = xs.invert(x0).getTime() - xs.invert(x1).getTime();
        scheduleView(panBy(startView, dt, live.current.full));
      } else if (sel) {
        const a = Math.max(M.left, Math.min(x0, x1));
        const b = Math.min(w - M.right, Math.max(x0, x1));
        sel.setAttribute('x', String(a));
        sel.setAttribute('width', String(Math.max(0, b - a)));
        sel.style.display = moved > 3 ? '' : 'none';
      }
    };
    const up = (ev: MouseEvent) => {
      window.removeEventListener('mousemove', move);
      window.removeEventListener('mouseup', up);
      if (sel) sel.style.display = 'none';
      const x1 = ev.clientX - left;
      if (pan) return;
      if (Math.abs(x1 - x0) > 4) {
        const a = xs.invert(Math.max(M.left, Math.min(x0, x1))).getTime();
        const b = xs.invert(Math.min(w - M.right, Math.max(x0, x1))).getTime();
        live.current.setView([a, b]);
      } else {
        const i = nearestIndex(t, xs.invert(x0).getTime());
        const iso = p.timestamps[i];
        if (iso === undefined) return;
        p.onSelectTime?.(iso);
        ctx?.selectDate?.(t[i]!);
      }
    };
    window.addEventListener('mousemove', move);
    window.addEventListener('mouseup', up);
  };

  const onKeyDown = (e: React.KeyboardEvent) => {
    const span = view[1] - view[0];
    const mid = (view[0] + view[1]) / 2;
    if (e.key === '+' || e.key === '=') setView(zoomAt(view, mid, 0.5, full));
    else if (e.key === '-' || e.key === '_') setView(zoomAt(view, mid, 2, full));
    else if (e.key === 'ArrowLeft') setView(panBy(view, -span * 0.2, full));
    else if (e.key === 'ArrowRight') setView(panBy(view, span * 0.2, full));
    else if (e.key === '0' || e.key === 'Home') setView(null);
    else return;
    e.preventDefault();
  };

  const clickable = Boolean(p.onSelectTime || ctx?.selectDate);
  return (
    <>
      <svg
        ref={svgRef}
        width={w}
        height={height}
        className={`ts-svg${clickable ? ' is-clickable' : ''}`}
        tabIndex={0}
        role="img"
        aria-label={`${p.label}. ${fmtDate(view[0])} to ${fmtDate(view[1])}. Keys: plus and minus zoom, arrows pan, 0 resets.`}
        data-view-start={fmtDate(view[0])}
        data-view-end={fmtDate(view[1])}
        onMouseDown={onMouseDown}
        onMouseMove={(e) => {
          if (e.buttons) return;
          const px = e.clientX - e.currentTarget.getBoundingClientRect().left;
          if (px < M.left || px > w - M.right) return hoverSet.current(null);
          hoverSet.current({ i: indexAt(px) });
        }}
        onMouseLeave={() => hoverSet.current(null)}
        onDoubleClick={() => setView(null)}
        onKeyDown={onKeyDown}
      >
        <defs>
          <clipPath id={clipId}>
            <rect x={M.left} y={0} width={plotW} height={height} />
          </clipPath>
        </defs>
        <Layers {...p} x={x} top={top} plotW={plotW} clipId={clipId} />
        <rect
          ref={selRef}
          className="ts-sel"
          y={top}
          height={Math.max(0, height - M.bottom - top)}
          style={{ display: 'none' }}
        />
        <TimeCursor
          x={(ms) => (ms < view[0] || ms > view[1] ? NaN : x(ms))}
          y0={top}
          y1={height - M.bottom}
        />
      </svg>
      <Crosshair register={(fn) => (hoverSet.current = fn)} {...p} x={x} top={top} />
      {p.overview && (
        <Overview
          width={w}
          t={t}
          primary={p.primary}
          full={full}
          view={view}
          onPan={scheduleView}
          onSet={setView}
        />
      )}
    </>
  );
}

// ------------------------------------------------------------------ static layers (memo)
type LayerProps = PlotProps & {
  x: ScaleTime<number, number>;
  top: number;
  plotW: number;
  clipId: string;
};

function yDomain(
  p: Pick<PlotProps, 'series' | 'band' | 'markers'>,
  i0: number,
  i1: number,
): [number, number] {
  let lo = Infinity;
  let hi = -Infinity;
  const take = (v: number | null | undefined) => {
    if (v === null || v === undefined || !Number.isFinite(v)) return;
    if (v < lo) lo = v;
    if (v > hi) hi = v;
  };
  for (const s of p.series) for (let i = i0; i <= i1; i += 1) take(s.values[i]);
  if (p.band)
    for (let i = i0; i <= i1; i += 1) {
      take(p.band.low[i]);
      take(p.band.high[i]);
    }
  for (const m of p.markers) take(m.value);
  if (!Number.isFinite(lo)) return [0, 1];
  if (lo === hi) return [lo - 1, hi + 1];
  const pad = (hi - lo) * 0.06;
  return [lo - pad, hi + pad];
}

const Layers = memo(function Layers(p: LayerProps) {
  const { x, height, top, plotW, t, width: w } = p;
  const [i0, i1] = visibleIndices(t, [x.domain()[0]!.getTime(), x.domain()[1]!.getTime()]);
  const y = scaleLinear()
    .domain(yDomain(p, i0, i1))
    .range([height - M.bottom, top])
    .nice();
  const px = (ms: number) => x(ms);
  const mkLine = line<Pt>()
    .defined((d) => d[1] !== null)
    .x((d) => x(d[0]))
    .y((d) => y(d[1] ?? 0));
  const mkArea = area<BandPt>()
    .defined((d) => d[1] !== null && d[2] !== null)
    .x((d) => x(d[0]))
    .y0((d) => y(d[1] ?? 0))
    .y1((d) => y(d[2] ?? 0));
  const ticks = x.ticks(Math.max(2, Math.floor(w / 95)));
  const tickFmt = x.tickFormat(ticks.length);
  const clip = `url(#${p.clipId})`;
  const halfDay = Math.max(1, (x(t[0]! + DAY) - x(t[0]!)) / 2);
  const viewStart = x.domain()[0]!.getTime();
  const viewEnd = x.domain()[1]!.getTime();
  return (
    <>
      <AxisLeft
        scale={y}
        x={M.left}
        ticks={y.ticks(4)}
        grid={w - M.right}
        label={p.unit || undefined}
      />
      <g clipPath={clip}>
        {p.gaps.map(([a, b]) => {
          if (t[b]! < viewStart || t[a]! > viewEnd) return null;
          const xa = x(t[a]!) - halfDay;
          return (
            <rect
              key={`gap-${a}`}
              className="ts-gap"
              data-gap-start={fmtDate(t[a]!)}
              data-gap-end={fmtDate(t[b]!)}
              x={xa}
              width={Math.max(2, x(t[b]!) + halfDay - xa)}
              y={top}
              height={Math.max(0, height - M.bottom - top)}
            >
              <title>
                Gap {fmtDate(t[a]!)} – {fmtDate(t[b]!)}: no readings, not interpolated
              </title>
            </rect>
          );
        })}
        {p.outside.map(([a, b]) => {
          if (t[b]! < viewStart || t[a]! > viewEnd) return null;
          const xa = x(t[a]!) - halfDay;
          return (
            <rect
              key={a}
              className="ts-outside"
              x={xa}
              width={Math.max(2, x(t[b]!) + halfDay - xa)}
              y={top}
              height={Math.max(0, height - M.bottom - top)}
            />
          );
        })}
        {p.band && (
          <path
            className="ts-band"
            d={mkArea(decimateBand(t, p.band.low, p.band.high, i0, i1, px, plotW)) ?? ''}
          />
        )}
        {p.series.map((s) => {
          const i = p.allSeries.indexOf(s);
          return (
            <path
              key={s.id}
              className={`viz-line ts-line${s.role === 'expected' ? ' is-expected' : ''}`}
              style={{ stroke: seriesColor(s, i) }}
              d={mkLine(decimate(t, s.values, i0, i1, px, plotW)) ?? ''}
            />
          );
        })}
        {p.changes.map((c) => {
          const cx = x(Date.parse(c.at));
          if (!Number.isFinite(cx)) return null;
          const right = cx > w * 0.6;
          return (
            <g key={c.id} className="ts-change" data-at={fmtDate(c.at)}>
              <line x1={cx} x2={cx} y1={top} y2={height - M.bottom} />
              <text x={right ? cx - 4 : cx + 4} y={top + 10} textAnchor={right ? 'end' : 'start'}>
                {CHANGE_LABEL}
              </text>
              <title>
                {fmtDate(c.at)}: {c.label}
              </title>
            </g>
          );
        })}
        {p.markers.map((m) => {
          const mx = x(Date.parse(m.at));
          if (!Number.isFinite(mx)) return null;
          const head = `${fmtDate(m.at)} ${m.label}: ${fmt(m.value)}${p.unit ? ` ${p.unit}` : ''}`;
          return (
            <circle key={m.id} className="ts-marker" cx={mx} cy={y(m.value)} r={4}>
              <title>{[head, ...(m.detail ?? [])].join(' · ')}</title>
            </circle>
          );
        })}
        {p.events.map((e) => {
          const ex = x(Date.parse(e.at));
          if (!Number.isFinite(ex)) return null;
          return (
            <g key={e.id} className="ts-event">
              <line x1={ex} x2={ex} y1={top} y2={height - M.bottom} />
              <path d={`M${ex},${top - 1} l4,4 l-4,4 l-4,-4 z`} className="ts-event-mark">
                <title>
                  {fmtDate(e.at)}: {e.label}
                </title>
              </path>
            </g>
          );
        })}
      </g>
      {p.alerts.length > 0 && (
        <g clipPath={clip} aria-hidden="true">
          {p.alerts.map((a) => {
            const xa = x(Date.parse(a.start));
            const xb = a.end ? x(Date.parse(a.end)) : w - M.right;
            return (
              <rect
                key={a.id}
                className={`ts-alert is-${a.level}`}
                x={xa}
                width={Math.max(3, xb - xa)}
                y={M.top}
                height={LANE}
                rx={2}
              >
                <title>
                  {a.level} {fmtDate(a.start)}–{a.end ? fmtDate(a.end) : 'open'}: {a.label}
                </title>
              </rect>
            );
          })}
        </g>
      )}
      <AxisBottom
        scale={x as unknown as (v: number) => number}
        y={height - M.bottom}
        x0={M.left}
        x1={w - M.right}
        ticks={ticks.map((d) => d.getTime())}
        format={(v) => tickFmt(new Date(v))}
      />
    </>
  );
});

// ------------------------------------------------------------------ crosshair (own state)
function Crosshair(
  p: PlotProps & {
    x: ScaleTime<number, number>;
    top: number;
    register: (fn: (h: Hover | null) => void) => void;
  },
) {
  const [hover, setHover] = useState<Hover | null>(null);
  const frame = useRef(0);
  const next = useRef<Hover | null>(null);
  const { register } = p;
  useEffect(() => {
    register((h) => {
      next.current = h;
      if (frame.current) return;
      frame.current = requestAnimationFrame(() => {
        frame.current = 0;
        setHover((cur) => (cur?.i === next.current?.i ? cur : next.current));
      });
    });
    return () => {
      register(() => undefined);
      cancelAnimationFrame(frame.current);
    };
  }, [register]);

  const { x, t, height, top, width: w } = p;
  if (!hover) return null;
  const i = hover.i;
  const ms = t[i];
  if (ms === undefined) return null;
  const cx = x(ms);
  if (cx < M.left || cx > w - M.right) return null;
  // Same y scale as the static layer (same inputs -> same domain).
  const [i0, i1] = visibleIndices(t, [x.domain()[0]!.getTime(), x.domain()[1]!.getTime()]);
  const y = scaleLinear()
    .domain(yDomain(p, i0, i1))
    .range([height - M.bottom, top])
    .nice();
  const u = p.unit ? ` ${p.unit}` : '';
  const val = (id: string) => p.allSeries.find((s) => s.id === id)?.values[i] ?? null;
  const res =
    p.residual && val(p.residual.of) !== null && val(p.residual.minus) !== null
      ? (val(p.residual.of) as number) - (val(p.residual.minus) as number)
      : null;
  const low = p.bandForTip?.low[i] ?? null;
  const high = p.bandForTip?.high[i] ?? null;
  const reading = p.primary ? (p.primary.values[i] ?? null) : null;
  const out =
    reading !== null && ((low !== null && reading < low) || (high !== null && reading > high));
  const iso = p.timestamps[i]!;
  const activeAlerts = p.alerts.filter(
    (a) => Date.parse(a.start) <= ms && (a.end === null || Date.parse(a.end) >= ms),
  );
  const nearEvents = p.events.filter((e) => Math.abs(Date.parse(e.at) - ms) <= DAY);
  const nearChanges = p.changes.filter((e) => Math.abs(Date.parse(e.at) - ms) <= DAY);
  const nearMarkers = p.markers.filter((m) => Math.abs(Date.parse(m.at) - ms) <= DAY / 2);
  const inGap = p.gaps.some(([a, b]) => i >= a && i <= b);
  const right = cx > w * 0.6;
  return (
    <>
      <svg className="ts-overlay" width={w} height={height} aria-hidden="true">
        <line className="viz-crosshair" x1={cx} x2={cx} y1={top} y2={height - M.bottom} />
        {p.series.map((s) => {
          const v = s.values[i];
          if (v === null || v === undefined || !Number.isFinite(v)) return null;
          return (
            <circle
              key={s.id}
              cx={cx}
              cy={y(v)}
              r={3.5}
              className="ts-dot"
              style={{ fill: seriesColor(s, p.allSeries.indexOf(s)) }}
            />
          );
        })}
      </svg>
      <div
        className="viz-tip ts-tip"
        role="tooltip"
        style={{
          left: right ? undefined : cx + 12,
          right: right ? w - cx + 12 : undefined,
          top: top,
        }}
      >
        <strong>{fmtDate(iso)}</strong>
        {p.series.map((s) => (
          <div key={s.id} className="ts-tip-row">
            <span
              className="ts-tip-key"
              style={{ background: seriesColor(s, p.allSeries.indexOf(s)) }}
            />
            {s.label} <b className="mono">{fmt(s.values[i] ?? null)}</b>
            {u}
          </div>
        ))}
        {p.residual && (
          <div className="ts-tip-row">
            Residual{' '}
            <b className="mono">
              {res === null ? '—' : `${res >= 0 ? '+' : ''}${fmt(res)}`}
              {res !== null ? u : ''}
            </b>
            {res !== null && p.residual.sigma ? (
              <span className="muted">
                {' '}
                ({res / p.residual.sigma >= 0 ? '+' : ''}
                {fmt(res / p.residual.sigma, 1)} σ)
              </span>
            ) : null}
          </div>
        )}
        {p.bandForTip && (
          <div className={`ts-tip-row${out ? ' viz-exceed' : ' muted'}`}>
            {p.bandForTip.label} {fmt(low)} – {fmt(high)}
            {u}
            {out ? ' · ▲ outside' : ''}
          </div>
        )}
        {activeAlerts.map((a) => (
          <div key={a.id} className={`ts-tip-row ts-tip-alert is-${a.level}`}>
            <span aria-hidden="true">{a.level === 'ALERT' ? '●' : '▲'}</span> {a.level}: {a.label}
          </div>
        ))}
        {inGap && <div className="ts-tip-row muted">Gap: no readings (not interpolated)</div>}
        {nearMarkers.map((m) => (
          <div key={m.id} className="ts-tip-row">
            <span aria-hidden="true">○</span> {m.label} <b className="mono">{fmt(m.value)}</b>
            {u}
            {(m.detail ?? []).map((d) => (
              <div key={d} className="muted">
                {d}
              </div>
            ))}
          </div>
        ))}
        {nearChanges.map((c) => (
          <div key={c.id} className="ts-tip-row">
            <span aria-hidden="true">┆</span> {CHANGE_LABEL}: {c.label}
          </div>
        ))}
        {nearEvents.map((e) => (
          <div key={e.id} className="ts-tip-row">
            <span aria-hidden="true">◆</span> {e.label}
          </div>
        ))}
      </div>
    </>
  );
}

// ------------------------------------------------------------------ overview strip
function Overview({
  width: w,
  t,
  primary,
  full,
  view,
  onPan,
  onSet,
}: {
  width: number;
  t: number[];
  primary: TsSeries | undefined;
  full: Range;
  view: Range;
  onPan: (v: Range) => void;
  onSet: (v: Range | null) => void;
}) {
  const ref = useRef<SVGSVGElement>(null);
  const plotW = Math.max(10, w - M.left - M.right);
  const x = useMemo(
    () =>
      scaleUtc()
        .domain([full[0], full[1]])
        .range([M.left, w - M.right]),
    [full, w],
  );
  const path = useMemo(() => {
    if (!primary || !t.length) return '';
    const pts = decimate(t, primary.values, 0, t.length - 1, (ms) => x(ms), plotW);
    let lo = Infinity;
    let hi = -Infinity;
    for (const [, v] of pts)
      if (v !== null) {
        lo = Math.min(lo, v);
        hi = Math.max(hi, v);
      }
    if (!Number.isFinite(lo)) return '';
    const y = scaleLinear()
      .domain([lo, hi === lo ? lo + 1 : hi])
      .range([OVERVIEW_H - 3, 3]);
    return (
      line<Pt>()
        .defined((d) => d[1] !== null)
        .x((d) => x(d[0]))
        .y((d) => y(d[1] ?? 0))(pts) ?? ''
    );
  }, [primary, t, x, plotW]);
  const zoomed = !isFull(view, full);
  const xa = x(view[0]);
  const xb = x(view[1]);
  const onDown = (e: React.MouseEvent<SVGSVGElement>) => {
    if (e.button !== 0 || !ref.current) return;
    e.preventDefault();
    const left = ref.current.getBoundingClientRect().left;
    const span = view[1] - view[0];
    const centreAt = (clientX: number) => {
      const ms = x.invert(clientX - left).getTime();
      onPan(clampView([ms - span / 2, ms + span / 2], full));
    };
    centreAt(e.clientX);
    const move = (ev: MouseEvent) => centreAt(ev.clientX);
    const up = () => {
      window.removeEventListener('mousemove', move);
      window.removeEventListener('mouseup', up);
    };
    window.addEventListener('mousemove', move);
    window.addEventListener('mouseup', up);
  };
  return (
    <svg
      ref={ref}
      className="ts-overview"
      width={w}
      height={OVERVIEW_H}
      aria-hidden="true"
      onMouseDown={zoomed ? onDown : undefined}
      onDoubleClick={() => onSet(null)}
    >
      <rect className="ts-overview-bg" x={M.left} y={0} width={plotW} height={OVERVIEW_H} rx={3} />
      <path d={path} className="ts-overview-line" />
      {zoomed && (
        <>
          <rect
            className="ts-overview-mask"
            x={M.left}
            y={0}
            width={Math.max(0, xa - M.left)}
            height={OVERVIEW_H}
          />
          <rect
            className="ts-overview-mask"
            x={xb}
            y={0}
            width={Math.max(0, w - M.right - xb)}
            height={OVERVIEW_H}
          />
          <rect
            className="ts-overview-win"
            x={xa}
            y={0.5}
            width={Math.max(2, xb - xa)}
            height={OVERVIEW_H - 1}
            rx={3}
          />
        </>
      )}
    </svg>
  );
}
