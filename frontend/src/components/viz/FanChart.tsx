import { useMemo, useState } from 'react';
import { scaleLinear, scaleUtc } from 'd3-scale';
import { area, line } from 'd3-shape';
import {
  AxisBottom,
  AxisLeft,
  ChartFrame,
  LegendItem,
  Tooltip,
  type TipState,
  type VizBaseProps,
} from './core';
import { fmtDateTime, localPoint, nearestIndex, withUnit } from './utils';

export interface FanPoint {
  timestamp: string;
  horizon_hours?: number;
  yhat: number;
  lower: number;
  upper: number;
  quantiles?: Record<string, number> | null;
}

export interface FanChartProps extends VizBaseProps {
  points: FanPoint[];
  history?: { timestamps: string[]; values: (number | null)[] } | null;
  unit?: string;
  /** Nominal coverage of lower/upper when no quantiles are given (e.g. 0.9). */
  coverage?: number;
}

const M = { top: 10, right: 12, bottom: 30, left: 46 };
const PAIRS: [string, string, number][] = [
  ['0.05', '0.95', 0.18],
  ['0.1', '0.9', 0.26],
  ['0.25', '0.75', 0.38],
];

interface Band {
  lo: string;
  hi: string;
  opacity: number;
  label: string;
}

/** Probabilistic forecast: nested quantile bands, median line, recent history. */
export function FanChart({
  points,
  history,
  unit = '',
  coverage = 0.9,
  title,
  caption = 'The line is the most likely path; shaded bands show where the reading will fall with 90 %, 80 % and 50 % probability. Wider bands mean more uncertainty.',
  ...base
}: FanChartProps) {
  const [tip, setTip] = useState<TipState | null>(null);
  const height = base.height ?? 220;
  const hasQ = points.some((p) => p.quantiles && Object.keys(p.quantiles).length);
  const bands: Band[] = useMemo(
    () =>
      hasQ
        ? PAIRS.filter(([lo, hi]) =>
            points.every((p) => p.quantiles?.[lo] !== undefined && p.quantiles?.[hi] !== undefined),
          ).map(([lo, hi, opacity]) => ({
            lo,
            hi,
            opacity,
            label: `${Math.round((Number(hi) - Number(lo)) * 100)} % band`,
          }))
        : [
            {
              lo: 'lower',
              hi: 'upper',
              opacity: 0.25,
              label: `${Math.round(coverage * 100)} % interval`,
            },
          ],
    [hasQ, points, coverage],
  );
  const q = (p: FanPoint, k: string) =>
    k === 'lower' ? p.lower : k === 'upper' ? p.upper : (p.quantiles?.[k] ?? p.yhat);
  const hist = useMemo(() => {
    if (!history) return [];
    return history.timestamps.flatMap((t, i) => {
      const v = history.values[i];
      return typeof v === 'number' ? [{ t: Date.parse(t), v }] : [];
    });
  }, [history]);
  const fc = useMemo(() => points.map((p) => ({ t: Date.parse(p.timestamp), p })), [points]);
  const allT = useMemo(() => [...hist.map((h) => h.t), ...fc.map((f) => f.t)], [hist, fc]);
  const yExt = useMemo(() => {
    const vals = [
      ...hist.map((h) => h.v),
      ...points.flatMap((p) => [p.lower, p.upper, p.yhat, ...Object.values(p.quantiles ?? {})]),
    ].filter(Number.isFinite);
    return [Math.min(...vals), Math.max(...vals)] as [number, number];
  }, [hist, points]);
  const table = {
    columns: [
      'Time',
      'Horizon (h)',
      `Median${unit ? ` (${unit})` : ''}`,
      ...bands.flatMap((b) => [`q${b.lo}`, `q${b.hi}`]),
    ],
    rows: points.map((p) => [
      fmtDateTime(p.timestamp),
      p.horizon_hours ?? null,
      p.yhat,
      ...bands.flatMap((b) => [q(p, b.lo), q(p, b.hi)]),
    ]),
  };
  return (
    <ChartFrame
      {...base}
      title={title}
      caption={caption}
      height={height}
      empty={!points.length}
      table={table}
      legend={
        <>
          {hist.length > 0 && <LegendItem color="var(--viz-neutral)" label="Observed" />}
          <LegendItem color="var(--accent)" label="Median forecast" />
          {bands.map((b) => (
            <span key={b.lo} className="viz-legend-item">
              <svg width="16" height="10" aria-hidden="true">
                <rect
                  x="2"
                  y="1"
                  width="12"
                  height="8"
                  fill="var(--accent)"
                  opacity={b.opacity + 0.1}
                />
              </svg>
              {b.label}
            </span>
          ))}
        </>
      }
    >
      {(w) => {
        const x = scaleUtc()
          .domain([Math.min(...allT), Math.max(...allT)])
          .range([M.left, w - M.right]);
        const y = scaleLinear()
          .domain(yExt)
          .range([height - M.bottom, M.top])
          .nice();
        const mkArea = (b: Band) =>
          area<{ t: number; p: FanPoint }>()
            .x((d) => x(d.t))
            .y0((d) => y(q(d.p, b.lo)))
            .y1((d) => y(q(d.p, b.hi)))(fc) ?? '';
        const median = line<{ t: number; p: FanPoint }>()
          .x((d) => x(d.t))
          .y((d) => y(d.p.yhat))(fc);
        const histPath = line<{ t: number; v: number }>()
          .x((d) => x(d.t))
          .y((d) => y(d.v))(hist);
        const ticks = x.ticks(Math.max(2, Math.floor(w / 90)));
        const fmtTick = x.tickFormat(ticks.length);
        const fcT = fc.map((f) => f.t);
        return (
          <>
            <svg
              width={w}
              height={height}
              onMouseMove={(e) => {
                const pt = localPoint(e);
                const i = nearestIndex(fcT, x.invert(pt.x).getTime());
                const f = fc[i];
                if (!f) return;
                setTip({
                  x: x(f.t),
                  y: y(f.p.yhat),
                  content: (
                    <>
                      <strong>{fmtDateTime(f.p.timestamp)}</strong>
                      {f.p.horizon_hours !== undefined && (
                        <div className="muted">+{f.p.horizon_hours} h</div>
                      )}
                      <div>median {withUnit(f.p.yhat, unit)}</div>
                      {bands.map((b) => (
                        <div key={b.lo} className="muted">
                          {b.label}: {withUnit(q(f.p, b.lo), unit)} – {withUnit(q(f.p, b.hi), unit)}
                        </div>
                      ))}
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
                label={unit || undefined}
              />
              {bands.map((b) => (
                <path key={b.lo} d={mkArea(b)} fill="var(--accent)" opacity={b.opacity} />
              ))}
              {histPath && <path d={histPath} className="viz-line is-neutral" />}
              {median && <path d={median} className="viz-line" />}
              {fc[0] && (
                <line
                  className="viz-ref"
                  x1={x(fc[0].t)}
                  x2={x(fc[0].t)}
                  y1={M.top}
                  y2={height - M.bottom}
                />
              )}
              {tip && (
                <line
                  className="viz-crosshair"
                  x1={tip.x}
                  x2={tip.x}
                  y1={M.top}
                  y2={height - M.bottom}
                />
              )}
              <AxisBottom
                scale={x as unknown as (v: number) => number}
                y={height - M.bottom}
                x0={M.left}
                x1={w - M.right}
                ticks={ticks.map((t) => t.getTime())}
                format={(v) => fmtTick(new Date(v))}
              />
            </svg>
            <Tooltip tip={tip} width={w} />
          </>
        );
      }}
    </ChartFrame>
  );
}
