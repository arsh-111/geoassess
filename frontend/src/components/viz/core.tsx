import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { errorMessage } from '../../api/client';
import { fmt, useTimeDomain, useWidth } from './utils';

/**
 * Shared building blocks of the visualisation library (see the viz-components skill):
 * ChartFrame (title, caption, states, "Show data" table), responsive width, SVG axes,
 * hover tooltip, number/date formatting, the validated categorical palette and the
 * TimeDomainContext that links time charts to the workspace time slider.
 */

// ------------------------------------------------------------------ common props
export interface VizBaseProps {
  /** Visible heading of the chart card. */
  title?: string;
  /** One-line plain-language "how to read" caption. Each component has a default. */
  caption?: string;
  /** Accessible name of the graphic; defaults to the title. */
  ariaLabel?: string;
  /** Plot height in px (excluding title/caption). */
  height?: number;
  /** Fixed width in px; responsive (fills the container) when omitted. */
  width?: number;
  loading?: boolean;
  error?: unknown;
  onRetry?: () => void;
  /**
   * Narrow side panels: legend above the plot, caption clamped to one line (full text in
   * its tooltip and in the plot's accessible description).
   */
  compact?: boolean;
}

export interface TableData {
  columns: string[];
  rows: (string | number | null)[][];
}

// ------------------------------------------------------------------ frame
export function ChartFrame({
  title,
  caption,
  ariaLabel,
  height,
  width,
  loading,
  error,
  onRetry,
  empty,
  emptyText = 'No data to show.',
  table,
  legend,
  actions,
  plotRole = 'img',
  onShowData,
  compact = false,
  children,
}: VizBaseProps & {
  height: number;
  /** Told when "Show data" toggles (lets heavy charts build the table lazily). */
  onShowData?: (on: boolean) => void;
  /** 'group' when the plot contains focusable controls (buttons). */
  plotRole?: 'img' | 'group';
  empty?: boolean;
  emptyText?: string;
  table?: TableData;
  legend?: ReactNode;
  actions?: ReactNode;
  children: (width: number) => ReactNode;
}) {
  const bodyRef = useRef<HTMLDivElement>(null);
  const w = useWidth(bodyRef, width);
  const [showData, setShowData] = useState(false);
  const captionId = useId();
  const label = ariaLabel ?? title ?? 'Chart';
  let body: ReactNode;
  if (loading) {
    body = (
      <div className="viz-state" style={{ height }} role="status" aria-live="polite">
        <span className="viz-skeleton" aria-hidden="true" />
        <span>Loading…</span>
      </div>
    );
  } else if (error) {
    body = (
      <div className="viz-state viz-error" style={{ height }} role="alert">
        <span>{errorMessage(error)}</span>
        {onRetry && (
          <button type="button" className="btn" onClick={onRetry}>
            Retry
          </button>
        )}
      </div>
    );
  } else if (empty) {
    body = (
      <div className="viz-state" style={{ height }} role="status">
        {emptyText}
      </div>
    );
  } else if (showData && table) {
    body = <DataTable table={table} label={label} />;
  } else {
    body = (
      <div
        className="viz-plot"
        role={plotRole}
        aria-label={label}
        aria-describedby={caption ? captionId : undefined}
        style={{ height }}
      >
        {children(w)}
      </div>
    );
  }
  const legendEl =
    legend && !loading && !error && !empty ? (
      <div className={`viz-legend${compact ? ' is-above' : ''}`}>{legend}</div>
    ) : null;
  return (
    <figure className="viz" style={width ? { width } : undefined}>
      {(title || table || actions) && (
        <div className="viz-head">
          {title && <figcaption className="viz-title">{title}</figcaption>}
          <span className="viz-head-actions">
            {actions}
            {table && !loading && !error && !empty && (
              <button
                type="button"
                className="btn btn-ghost viz-toggle"
                aria-pressed={showData}
                onClick={() => {
                  setShowData(!showData);
                  onShowData?.(!showData);
                }}
              >
                {showData ? 'Show chart' : 'Show data'}
              </button>
            )}
          </span>
        </div>
      )}
      {compact && legendEl}
      <div ref={bodyRef} className="viz-body">
        {body}
      </div>
      {!compact && legendEl}
      {caption && (
        <p
          className={`viz-caption${compact ? ' is-one-line' : ''}`}
          id={captionId}
          title={compact ? caption : undefined}
        >
          {caption}
        </p>
      )}
    </figure>
  );
}

export function DataTable({ table, label }: { table: TableData; label: string }) {
  return (
    <div className="viz-table-wrap">
      <table className="table viz-table" aria-label={`${label} (data)`}>
        <thead>
          <tr>
            {table.columns.map((c) => (
              <th key={c} scope="col">
                {c}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {table.rows.map((r, i) => (
            <tr key={i}>
              {r.map((c, j) => (
                <td key={j} className={typeof c === 'number' ? 'mono' : undefined}>
                  {typeof c === 'number' ? fmt(c) : (c ?? '—')}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function LegendItem({
  color,
  label,
  dashed,
  shape = 'line',
}: {
  color: string;
  label: ReactNode;
  dashed?: boolean;
  shape?: 'line' | 'box' | 'dot';
}) {
  return (
    <span className="viz-legend-item">
      <svg width="16" height="10" aria-hidden="true">
        {shape === 'line' && (
          <line
            x1="1"
            x2="15"
            y1="5"
            y2="5"
            stroke={color}
            strokeWidth="2"
            strokeDasharray={dashed ? '4 3' : undefined}
          />
        )}
        {shape === 'box' && <rect x="2" y="1" width="12" height="8" rx="2" fill={color} />}
        {shape === 'dot' && <circle cx="8" cy="5" r="4" fill={color} />}
      </svg>
      {label}
    </span>
  );
}

// ------------------------------------------------------------------ axes
type Scale = ((v: number) => number) & { ticks?: (n?: number) => number[] };

export function AxisBottom({
  scale,
  y,
  ticks,
  format = (v) => fmt(v),
  label,
  x0,
  x1,
}: {
  scale: Scale;
  y: number;
  ticks: number[];
  format?: (v: number) => string;
  label?: string;
  x0: number;
  x1: number;
}) {
  return (
    <g className="viz-axis" aria-hidden="true">
      <line x1={x0} x2={x1} y1={y} y2={y} />
      {ticks.map((t) => (
        <g key={t} transform={`translate(${scale(t)},${y})`}>
          <line y2="4" />
          <text y="15" textAnchor="middle">
            {format(t)}
          </text>
        </g>
      ))}
      {label && (
        <text className="viz-axis-label" x={(x0 + x1) / 2} y={y + 30} textAnchor="middle">
          {label}
        </text>
      )}
    </g>
  );
}

export function AxisLeft({
  scale,
  x,
  ticks,
  format = (v) => fmt(v),
  label,
  grid,
}: {
  scale: Scale;
  x: number;
  ticks: number[];
  format?: (v: number) => string;
  label?: string;
  /** Right edge for horizontal grid lines. */
  grid?: number;
}) {
  return (
    <g className="viz-axis" aria-hidden="true">
      {ticks.map((t) => (
        <g key={t} transform={`translate(${x},${scale(t)})`}>
          {grid !== undefined && <line className="viz-grid" x2={grid - x} />}
          <line x2="-4" />
          <text x="-7" dy="0.32em" textAnchor="end">
            {format(t)}
          </text>
        </g>
      ))}
      {label && (
        <text className="viz-axis-label" x={x} y={8} textAnchor="start" dx="-6">
          {label}
        </text>
      )}
    </g>
  );
}

// ------------------------------------------------------------------ tooltip
export interface TipState {
  x: number;
  y: number;
  content: ReactNode;
}

export function Tooltip({ tip, width }: { tip: TipState | null; width: number }) {
  if (!tip) return null;
  const left = tip.x > width * 0.6 ? undefined : tip.x + 12;
  const right = tip.x > width * 0.6 ? width - tip.x + 12 : undefined;
  return (
    <div className="viz-tip" role="tooltip" style={{ left, right, top: Math.max(0, tip.y - 8) }}>
      {tip.content}
    </div>
  );
}

/**
 * Vertical cursor at the selected date. Positioned imperatively from the TimeDomain
 * subscription, so slider drags / playback never re-render the chart.
 */
export function TimeCursor({
  x,
  y0,
  y1,
}: {
  /** Maps ms to px; return NaN when outside the plot. */
  x: (ms: number) => number;
  y0: number;
  y1: number;
}) {
  const ref = useRef<SVGLineElement>(null);
  const ctx = useTimeDomain();
  const xRef = useRef(x);
  xRef.current = x;
  useEffect(() => {
    const line = ref.current;
    if (!ctx || !line) return;
    let raf = 0;
    let pending: number | null = null;
    const draw = () => {
      raf = 0;
      const px = pending === null ? NaN : xRef.current(pending);
      if (!Number.isFinite(px)) {
        line.style.display = 'none';
        return;
      }
      line.style.display = '';
      line.setAttribute('x1', String(px));
      line.setAttribute('x2', String(px));
    };
    const apply = (ms: number | null) => {
      pending = ms;
      if (!raf) raf = requestAnimationFrame(draw);
    };
    pending = ctx.getSelected();
    draw();
    const unsub = ctx.subscribe(apply);
    return () => {
      unsub();
      if (raf) cancelAnimationFrame(raf);
    };
  }, [ctx, x]);
  return (
    <line
      ref={ref}
      className="viz-cursor"
      y1={y0}
      y2={y1}
      style={{ display: 'none' }}
      aria-hidden="true"
    />
  );
}
