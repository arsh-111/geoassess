import { useMemo, useState } from 'react';
import { scaleLinear } from 'd3-scale';
import {
  AxisBottom,
  AxisLeft,
  ChartFrame,
  Tooltip,
  type TipState,
  type VizBaseProps,
} from './core';
import { fmt, fmtDate, localPoint, sequential, withUnit } from './utils';

export interface HysteresisLoopProps extends VizBaseProps {
  load: (number | null)[];
  response: (number | null)[];
  /** ISO timestamps, same length as load/response. */
  time: string[];
  /** Consensus direction, shown as a label. */
  direction?: 'clockwise' | 'anticlockwise' | 'none' | 'mixed' | null;
  loadLabel?: string;
  loadUnit?: string;
  responseLabel?: string;
  responseUnit?: string;
}

const M = { top: 10, right: 12, bottom: 38, left: 46 };

/**
 * Load (x) vs response (y) path coloured old -> new on a sequential ramp, with arrows
 * showing the direction of travel.
 */
export function HysteresisLoop({
  load,
  response,
  time,
  direction,
  loadLabel = 'Load',
  loadUnit = '',
  responseLabel = 'Response',
  responseUnit = '',
  title,
  caption = 'Each point is one day: load on the x-axis, response on the y-axis. Light = older, dark = newer; arrows show the direction. A wide loop means the response lags the load.',
  ...base
}: HysteresisLoopProps) {
  const [tip, setTip] = useState<TipState | null>(null);
  const height = base.height ?? 240;
  const pts = useMemo(
    () =>
      load.flatMap((lx, i) => {
        const ry = response[i];
        return typeof lx === 'number' && typeof ry === 'number' ? [{ x: lx, y: ry, i }] : [];
      }),
    [load, response],
  );
  const ext = useMemo(() => {
    const xs = pts.map((p) => p.x);
    const ys = pts.map((p) => p.y);
    return {
      x: [Math.min(...xs), Math.max(...xs)] as [number, number],
      y: [Math.min(...ys), Math.max(...ys)] as [number, number],
    };
  }, [pts]);
  const table = {
    columns: [
      'Date',
      `${loadLabel}${loadUnit ? ` (${loadUnit})` : ''}`,
      `${responseLabel}${responseUnit ? ` (${responseUnit})` : ''}`,
    ],
    rows: pts.map((p) => [time[p.i] ? fmtDate(time[p.i]!) : '', p.x, p.y]),
  };
  const dirText =
    direction === 'clockwise'
      ? '↻ clockwise'
      : direction === 'anticlockwise'
        ? '↺ anticlockwise'
        : direction === 'mixed'
          ? 'mixed direction'
          : direction === 'none'
            ? 'no loop'
            : null;
  return (
    <ChartFrame
      {...base}
      title={title}
      caption={caption}
      height={height}
      empty={pts.length < 3}
      emptyText="Not enough paired load/response data for a loop."
      table={table}
      legend={
        <>
          <span className="viz-legend-item">
            <span className="viz-ramp" aria-hidden="true" /> older → newer
          </span>
          {dirText && <span className="viz-legend-item">{dirText}</span>}
        </>
      }
    >
      {(w) => {
        const x = scaleLinear()
          .domain(ext.x)
          .range([M.left, w - M.right])
          .nice();
        const y = scaleLinear()
          .domain(ext.y)
          .range([height - M.bottom, M.top])
          .nice();
        const n = pts.length;
        const arrowEvery = Math.max(6, Math.floor(n / 8));
        return (
          <>
            <svg
              width={w}
              height={height}
              onMouseMove={(e) => {
                const p = localPoint(e);
                let best = -1;
                let bd = Infinity;
                pts.forEach((q, k) => {
                  const d = (x(q.x) - p.x) ** 2 + (y(q.y) - p.y) ** 2;
                  if (d < bd) {
                    bd = d;
                    best = k;
                  }
                });
                const q = pts[best];
                if (!q || bd > 900) {
                  setTip(null);
                  return;
                }
                setTip({
                  x: x(q.x),
                  y: y(q.y),
                  content: (
                    <>
                      <strong>{time[q.i] ? fmtDate(time[q.i]!) : `#${q.i}`}</strong>
                      <div>
                        {loadLabel}: {withUnit(q.x, loadUnit)}
                      </div>
                      <div>
                        {responseLabel}: {withUnit(q.y, responseUnit)}
                      </div>
                    </>
                  ),
                });
              }}
              onMouseLeave={() => setTip(null)}
            >
              <AxisLeft
                scale={y}
                x={M.left}
                ticks={y.ticks(5)}
                grid={w - M.right}
                label={responseUnit || undefined}
              />
              {pts.slice(1).map((q, k) => {
                const p = pts[k]!;
                return (
                  <line
                    key={q.i}
                    x1={x(p.x)}
                    y1={y(p.y)}
                    x2={x(q.x)}
                    y2={y(q.y)}
                    stroke={sequential(k / Math.max(1, n - 2))}
                    strokeWidth={2}
                    strokeLinecap="round"
                  />
                );
              })}
              {pts.map((q, k) => {
                if (k === 0 || k % arrowEvery !== 0) return null;
                const p = pts[k - 1]!;
                const ang = (Math.atan2(y(q.y) - y(p.y), x(q.x) - x(p.x)) * 180) / Math.PI;
                return (
                  <path
                    key={`a${q.i}`}
                    d="M-5,-4 L4,0 L-5,4 z"
                    transform={`translate(${x(q.x)},${y(q.y)}) rotate(${ang})`}
                    fill={sequential(k / Math.max(1, n - 1))}
                  />
                );
              })}
              {pts.length > 0 && (
                <circle
                  className="viz-dot"
                  cx={x(pts[pts.length - 1]!.x)}
                  cy={y(pts[pts.length - 1]!.y)}
                  r={4}
                >
                  <title>latest</title>
                </circle>
              )}
              <AxisBottom
                scale={x}
                y={height - M.bottom}
                x0={M.left}
                x1={w - M.right}
                ticks={x.ticks(Math.max(2, Math.floor(w / 80)))}
                label={`${loadLabel}${loadUnit ? ` (${loadUnit})` : ''}`}
                format={(v) => fmt(v)}
              />
            </svg>
            <Tooltip tip={tip} width={w} />
          </>
        );
      }}
    </ChartFrame>
  );
}
