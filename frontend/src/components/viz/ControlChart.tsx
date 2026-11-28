import { useMemo, useState } from 'react';
import { scaleLinear, scaleUtc } from 'd3-scale';
import { line } from 'd3-shape';
import {
  AxisBottom,
  AxisLeft,
  ChartFrame,
  LegendItem,
  TimeCursor,
  Tooltip,
  type TipState,
  type VizBaseProps,
} from './core';
import { ewma, fmt, fmtDate, localPoint, nearestIndex, useTimeDomain } from './utils';

export interface ControlChartProps extends VizBaseProps {
  timestamps: string[];
  values: (number | null)[];
  limit: number;
  limitLabel?: string;
  /** Statistic name for tooltips / y-axis, e.g. "T²" or "SPE". */
  statistic?: string;
  /** Show an exponentially weighted moving average (lambda). 0/undefined = off. */
  ewmaLambda?: number;
  /** Highlighted time (e.g. the one whose contributions are shown). */
  markedTime?: string | null;
  /** Click on the chart: the nearest timestamp. */
  onSelectTime?: (iso: string) => void;
}

const M = { top: 10, right: 12, bottom: 30, left: 46 };

/** MSPC control chart: statistic over time vs its control limit, exceedances marked. */
export function ControlChart({
  timestamps,
  values,
  limit,
  limitLabel = '99 % limit',
  statistic = 'Statistic',
  ewmaLambda,
  markedTime,
  onSelectTime,
  title,
  caption = 'The line is the monitoring statistic over time; points above the dashed control limit are unusual for this asset. Click a point to see which sensors drive it.',
  ...base
}: ControlChartProps) {
  const [tip, setTip] = useState<TipState | null>(null);
  const height = base.height ?? 170;
  const ctx = useTimeDomain();
  const t = useMemo(() => timestamps.map((s) => Date.parse(s)), [timestamps]);
  const smooth = useMemo(
    () => (ewmaLambda ? ewma(values, ewmaLambda) : null),
    [values, ewmaLambda],
  );
  const exceed = useMemo(
    () => values.flatMap((v, i) => (v !== null && v > limit ? [i] : [])),
    [values, limit],
  );
  const domain = useMemo<[number, number]>(
    () => ctx?.domain ?? [t[0] ?? 0, t[t.length - 1] ?? 1],
    [ctx?.domain, t],
  );
  const yMax = useMemo(
    () => Math.max(limit * 1.15, ...values.filter((v): v is number => v !== null)),
    [values, limit],
  );
  const table = {
    columns: ['Date', statistic, `Above ${limitLabel}`],
    rows: timestamps.map((s, i) => [
      fmtDate(s),
      values[i] ?? null,
      (values[i] ?? 0) > limit ? 'yes' : '',
    ]),
  };
  return (
    <ChartFrame
      {...base}
      title={title}
      caption={caption}
      height={height}
      empty={!timestamps.length}
      table={table}
      legend={
        <>
          <LegendItem color="var(--accent)" label={statistic} />
          {smooth && <LegendItem color="var(--series-2)" label={`EWMA (λ = ${ewmaLambda})`} />}
          <LegendItem color="var(--viz-neutral)" dashed label={`${limitLabel} (${fmt(limit)})`} />
          <span className="viz-legend-item">
            <span className="viz-exceed-icon" aria-hidden="true">
              ▲
            </span>
            above limit ({exceed.length})
          </span>
        </>
      }
    >
      {(w) => {
        const x = scaleUtc()
          .domain(domain)
          .range([M.left, w - M.right]);
        const y = scaleLinear()
          .domain([0, yMax])
          .range([height - M.bottom, M.top])
          .nice();
        const mk = (vals: (number | null)[]) =>
          line<number | null>()
            .defined((v) => v !== null && Number.isFinite(v))
            .x((_, i) => x(t[i] ?? 0))
            .y((v) => y(v ?? 0))(vals) ?? '';
        const ticks = x.ticks(Math.max(2, Math.floor(w / 90)));
        const fmtTick = x.tickFormat(ticks.length);
        const mark = markedTime ? Date.parse(markedTime) : null;
        return (
          <>
            <svg
              width={w}
              height={height}
              className={onSelectTime || ctx?.selectDate ? 'is-clickable' : undefined}
              onMouseMove={(e) => {
                const p = localPoint(e);
                const i = nearestIndex(t, x.invert(p.x).getTime());
                const ts = timestamps[i];
                if (ts === undefined) return;
                const v = values[i] ?? null;
                setTip({
                  x: x(t[i]!),
                  y: v === null ? p.y : y(v),
                  content: (
                    <>
                      <strong>{fmtDate(ts)}</strong>
                      <div>
                        {statistic} {fmt(v)}
                      </div>
                      {smooth && <div className="muted">EWMA {fmt(smooth[i])}</div>}
                      <div className={v !== null && v > limit ? 'viz-exceed' : 'muted'}>
                        {v !== null && v > limit ? '▲ above' : 'below'} limit {fmt(limit)}
                      </div>
                    </>
                  ),
                });
              }}
              onMouseLeave={() => setTip(null)}
              onClick={(e) => {
                const p = localPoint(e);
                const i = nearestIndex(t, x.invert(p.x).getTime());
                const ts = timestamps[i];
                if (ts === undefined) return;
                onSelectTime?.(ts);
                ctx?.selectDate?.(t[i]!);
              }}
            >
              <AxisLeft
                scale={y}
                x={M.left}
                ticks={y.ticks(4)}
                grid={w - M.right}
                label={statistic}
              />
              <rect
                className="viz-zone"
                x={M.left}
                width={w - M.left - M.right}
                y={M.top}
                height={Math.max(0, y(limit) - M.top)}
              />
              <line className="viz-ref" x1={M.left} x2={w - M.right} y1={y(limit)} y2={y(limit)} />
              <path d={mk(values)} className="viz-line" />
              {smooth && <path d={mk(smooth)} className="viz-line is-secondary" />}
              {exceed.map((i) => (
                <path
                  key={i}
                  className="viz-exceed-mark"
                  d="M0,-5 L4.5,3 L-4.5,3 z"
                  transform={`translate(${x(t[i]!)},${y(values[i] ?? 0)})`}
                />
              ))}
              {mark !== null && Number.isFinite(mark) && (
                <line
                  className="viz-mark"
                  x1={x(mark)}
                  x2={x(mark)}
                  y1={M.top}
                  y2={height - M.bottom}
                />
              )}
              <TimeCursor
                x={(ms) => (ms < domain[0] || ms > domain[1] ? NaN : x(ms))}
                y0={M.top}
                y1={height - M.bottom}
              />
              <AxisBottom
                scale={x as unknown as (v: number) => number}
                y={height - M.bottom}
                x0={M.left}
                x1={w - M.right}
                ticks={ticks.map((d) => d.getTime())}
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
