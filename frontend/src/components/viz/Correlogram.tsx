import { useMemo, useState } from 'react';
import { scaleLinear } from 'd3-scale';
import {
  AxisBottom,
  AxisLeft,
  ChartFrame,
  LegendItem,
  Tooltip,
  type TipState,
  type VizBaseProps,
} from './core';
import { fmt, localPoint, nearestIndex } from './utils';

export interface CorrelogramProps extends VizBaseProps {
  lags: number[];
  values: number[];
  /** |r| above this is significant. */
  significance: number;
  /** Lag to mark (e.g. the consensus lag). */
  markLag?: number | null;
  unit?: string;
}

const M = { top: 10, right: 12, bottom: 34, left: 40 };

/** Cross-correlation per lag as stems with the significance band. */
export function Correlogram({
  lags,
  values,
  significance,
  markLag,
  unit = 'h',
  title,
  caption = 'Bars show how strongly the response follows the driver after each delay; bars outside the dashed band are significant, the tallest one is the most likely lag.',
  ...base
}: CorrelogramProps) {
  const [tip, setTip] = useState<TipState | null>(null);
  const height = base.height ?? 180;
  const yMax = useMemo(
    () => Math.max(significance * 1.2, ...values.map((v) => Math.abs(v)), 0.1),
    [values, significance],
  );
  const peak = useMemo(() => {
    let best = -1;
    values.forEach((v, i) => {
      if (best < 0 || v > values[best]!) best = i;
    });
    return best;
  }, [values]);
  const table = {
    columns: [`Lag (${unit})`, 'Correlation', 'Significant'],
    rows: lags.map((l, i) => [
      l,
      values[i] ?? null,
      Math.abs(values[i] ?? 0) > significance ? 'yes' : 'no',
    ]),
  };
  return (
    <ChartFrame
      {...base}
      title={title}
      caption={caption}
      height={height}
      empty={!lags.length}
      table={table}
      legend={
        <>
          <LegendItem color="var(--accent)" shape="box" label="Significant" />
          <LegendItem color="var(--viz-neutral)" shape="box" label="Not significant" />
          <LegendItem color="var(--viz-neutral)" dashed label={`± ${fmt(significance)} band`} />
        </>
      }
    >
      {(w) => {
        const x = scaleLinear()
          .domain([Math.min(0, ...lags), Math.max(1, ...lags)])
          .range([M.left + 4, w - M.right - 4]);
        const y = scaleLinear()
          .domain([-yMax, yMax])
          .range([height - M.bottom, M.top])
          .nice();
        const bw = Math.max(
          2,
          Math.min(10, ((w - M.left - M.right) / Math.max(1, lags.length)) * 0.6),
        );
        return (
          <>
            <svg
              width={w}
              height={height}
              onMouseMove={(e) => {
                const p = localPoint(e);
                const i = nearestIndex(lags, x.invert(p.x));
                const l = lags[i];
                if (l === undefined) return;
                setTip({
                  x: x(l),
                  y: p.y,
                  content: (
                    <>
                      <strong>
                        lag {fmt(l)} {unit}
                      </strong>
                      <div>r = {fmt(values[i], 3)}</div>
                      <div className="muted">
                        {Math.abs(values[i] ?? 0) > significance
                          ? 'significant'
                          : 'not significant'}
                      </div>
                    </>
                  ),
                });
              }}
              onMouseLeave={() => setTip(null)}
            >
              <AxisLeft scale={y} x={M.left} ticks={y.ticks(4)} grid={w - M.right} />
              <rect
                className="viz-band"
                x={M.left}
                width={w - M.left - M.right}
                y={y(significance)}
                height={Math.max(0, y(-significance) - y(significance))}
              />
              <line
                className="viz-ref"
                x1={M.left}
                x2={w - M.right}
                y1={y(significance)}
                y2={y(significance)}
              />
              <line
                className="viz-ref"
                x1={M.left}
                x2={w - M.right}
                y1={y(-significance)}
                y2={y(-significance)}
              />
              <line className="viz-zero" x1={M.left} x2={w - M.right} y1={y(0)} y2={y(0)} />
              {lags.map((l, i) => {
                const v = values[i] ?? 0;
                const sig = Math.abs(v) > significance;
                return (
                  <rect
                    key={l}
                    className={sig ? 'viz-bar' : 'viz-bar is-muted'}
                    x={x(l) - bw / 2}
                    width={bw}
                    y={Math.min(y(v), y(0))}
                    height={Math.max(1, Math.abs(y(v) - y(0)))}
                    data-peak={i === peak || undefined}
                  />
                );
              })}
              {typeof markLag === 'number' && Number.isFinite(markLag) && (
                <g>
                  <line
                    className="viz-consensus"
                    x1={x(markLag)}
                    x2={x(markLag)}
                    y1={M.top}
                    y2={height - M.bottom}
                  />
                  <text className="viz-annot" x={x(markLag) + 4} y={M.top + 10}>
                    consensus {fmt(markLag)} {unit}
                  </text>
                </g>
              )}
              <AxisBottom
                scale={x}
                y={height - M.bottom}
                x0={M.left}
                x1={w - M.right}
                ticks={x.ticks(Math.max(2, Math.floor(w / 70)))}
                label={`Lag (${unit})`}
              />
            </svg>
            <Tooltip tip={tip} width={w} />
          </>
        );
      }}
    </ChartFrame>
  );
}
