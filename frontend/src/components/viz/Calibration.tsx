import { useState } from 'react';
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
import { fmt } from './utils';

const M = { top: 10, right: 12, bottom: 34, left: 40 };

export interface PitHistogramProps extends VizBaseProps {
  /** Relative frequency per equal-width PIT bin (sums to ~1). */
  frequencies: number[];
}

/** Probability integral transform histogram: flat = calibrated. */
export function PitHistogram({
  frequencies,
  title,
  caption = 'Where observed values fell inside the forecast distribution. Flat bars = well calibrated; U-shape = intervals too narrow; hump = too wide.',
  ...base
}: PitHistogramProps) {
  const [tip, setTip] = useState<TipState | null>(null);
  const height = base.height ?? 150;
  const n = frequencies.length;
  const uniform = n ? 1 / n : 0;
  const table = {
    columns: ['PIT bin', 'Frequency', 'Uniform'],
    rows: frequencies.map((f, i) => [`${fmt(i / n, 2)}–${fmt((i + 1) / n, 2)}`, f, uniform]),
  };
  return (
    <ChartFrame
      {...base}
      title={title}
      caption={caption}
      height={height}
      empty={!n}
      table={table}
      legend={<LegendItem color="var(--viz-neutral)" dashed label="Perfect calibration" />}
    >
      {(w) => {
        const x = scaleLinear()
          .domain([0, 1])
          .range([M.left, w - M.right]);
        const y = scaleLinear()
          .domain([0, Math.max(uniform * 1.6, ...frequencies)])
          .range([height - M.bottom, M.top])
          .nice();
        const bw = (w - M.left - M.right) / Math.max(1, n);
        return (
          <>
            <svg width={w} height={height} onMouseLeave={() => setTip(null)}>
              <AxisLeft
                scale={y}
                x={M.left}
                ticks={y.ticks(3)}
                grid={w - M.right}
                format={(v) => fmt(v, 2)}
              />
              {frequencies.map((f, i) => (
                <rect
                  key={i}
                  className="viz-bar"
                  x={x(i / n) + 1}
                  width={Math.max(1, bw - 2)}
                  y={y(f)}
                  height={Math.max(0, y(0) - y(f))}
                  onMouseMove={() =>
                    setTip({
                      x: x((i + 0.5) / n),
                      y: y(f),
                      content: (
                        <>
                          <strong>
                            PIT {fmt(i / n, 2)}–{fmt((i + 1) / n, 2)}
                          </strong>
                          <div>{fmt(f * 100, 1)} % of observations</div>
                          <div className="muted">uniform {fmt(uniform * 100, 1)} %</div>
                        </>
                      ),
                    })
                  }
                />
              ))}
              <line
                className="viz-ref"
                x1={M.left}
                x2={w - M.right}
                y1={y(uniform)}
                y2={y(uniform)}
              />
              <AxisBottom
                scale={x}
                y={height - M.bottom}
                x0={M.left}
                x1={w - M.right}
                ticks={[0, 0.25, 0.5, 0.75, 1]}
                format={(v) => fmt(v, 2)}
                label="PIT value"
              />
            </svg>
            <Tooltip tip={tip} width={w} />
          </>
        );
      }}
    </ChartFrame>
  );
}

export interface ReliabilityDiagramProps extends VizBaseProps {
  /** (nominal, observed) quantile levels. */
  pairs: [number, number][];
}

/** Nominal vs observed quantile frequency; on the diagonal = reliable. */
export function ReliabilityDiagram({
  pairs,
  title,
  caption = 'For each forecast quantile, how often the observation was below it. Points on the dashed diagonal mean the stated probabilities can be trusted.',
  ...base
}: ReliabilityDiagramProps) {
  const [tip, setTip] = useState<TipState | null>(null);
  const height = base.height ?? 200;
  const table = {
    columns: ['Nominal', 'Observed', 'Difference'],
    rows: pairs.map(([a, b]) => [a, b, b - a]),
  };
  return (
    <ChartFrame
      {...base}
      title={title}
      caption={caption}
      height={height}
      empty={!pairs.length}
      table={table}
      legend={
        <>
          <LegendItem color="var(--accent)" shape="dot" label="Observed frequency" />
          <LegendItem color="var(--viz-neutral)" dashed label="Perfect reliability" />
        </>
      }
    >
      {(w) => {
        const side = Math.min(w - M.left - M.right, height - M.top - M.bottom);
        const x = scaleLinear()
          .domain([0, 1])
          .range([M.left, M.left + side]);
        const y = scaleLinear()
          .domain([0, 1])
          .range([M.top + side, M.top]);
        const sorted = [...pairs].sort((a, b) => a[0] - b[0]);
        const d = sorted.map(([a, b], i) => `${i ? 'L' : 'M'}${x(a)},${y(b)}`).join('');
        return (
          <>
            <svg width={w} height={height} onMouseLeave={() => setTip(null)}>
              <AxisLeft
                scale={y}
                x={M.left}
                ticks={[0, 0.5, 1]}
                grid={M.left + side}
                format={(v) => fmt(v, 1)}
              />
              <line className="viz-ref" x1={x(0)} y1={y(0)} x2={x(1)} y2={y(1)} />
              <path d={d} className="viz-line" />
              {sorted.map(([a, b]) => (
                <circle
                  key={a}
                  className="viz-dot"
                  cx={x(a)}
                  cy={y(b)}
                  r={4}
                  onMouseMove={() =>
                    setTip({
                      x: x(a),
                      y: y(b),
                      content: (
                        <>
                          <strong>quantile {fmt(a, 2)}</strong>
                          <div>observed {fmt(b, 2)}</div>
                          <div className="muted">
                            {b > a ? 'over' : b < a ? 'under' : 'exact'} by{' '}
                            {fmt(Math.abs(b - a), 2)}
                          </div>
                        </>
                      ),
                    })
                  }
                />
              ))}
              <AxisBottom
                scale={x}
                y={M.top + side}
                x0={M.left}
                x1={M.left + side}
                ticks={[0, 0.5, 1]}
                format={(v) => fmt(v, 1)}
                label="Nominal"
              />
            </svg>
            <Tooltip tip={tip} width={w} />
          </>
        );
      }}
    </ChartFrame>
  );
}
