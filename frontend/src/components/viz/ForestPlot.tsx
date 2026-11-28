import { useMemo, useState } from 'react';
import { scaleLinear } from 'd3-scale';
import {
  AxisBottom,
  ChartFrame,
  LegendItem,
  Tooltip,
  type TipState,
  type VizBaseProps,
} from './core';
import { fmt, withUnit } from './utils';

export interface ForestRow {
  label: string;
  estimate: number | null;
  low?: number | null;
  high?: number | null;
  /** Emphasise (e.g. methods that agree with the consensus). */
  highlight?: boolean;
  note?: string;
}

export interface ForestPlotProps extends VizBaseProps {
  rows: ForestRow[];
  consensus?: { estimate: number | null; low?: number | null; high?: number | null } | null;
  unit?: string;
  xLabel?: string;
  /** Called with the row label when a row is clicked (drill-down). */
  onSelectRow?: (label: string) => void;
}

const ROW_H = 28;
const M = { top: 6, right: 16, bottom: 34, left: 128 };

/** Point estimates with interval whiskers per row, plus a shaded consensus band. */
export function ForestPlot({
  rows,
  consensus,
  unit = '',
  xLabel,
  onSelectRow,
  title,
  caption = 'Each row is one method’s estimate with its confidence interval; the shaded band is the consensus interval and the dark line the consensus value.',
  ...base
}: ForestPlotProps) {
  const [tip, setTip] = useState<TipState | null>(null);
  const height = base.height ?? M.top + M.bottom + Math.max(1, rows.length) * ROW_H;
  const domain = useMemo(() => {
    const vals = rows.flatMap((r) => [r.estimate, r.low, r.high]);
    vals.push(consensus?.estimate, consensus?.low, consensus?.high);
    const f = vals.filter((v): v is number => typeof v === 'number' && Number.isFinite(v));
    if (!f.length) return [0, 1] as [number, number];
    const lo = Math.min(0, ...f);
    const hi = Math.max(...f);
    const pad = (hi - lo || 1) * 0.06;
    return [lo - (lo < 0 ? pad : 0), hi + pad] as [number, number];
  }, [rows, consensus]);
  const table = {
    columns: ['Method', `Estimate${unit ? ` (${unit})` : ''}`, 'Low', 'High'],
    rows: [
      ...rows.map((r) => [r.label, r.estimate, r.low ?? null, r.high ?? null]),
      ...(consensus
        ? [['Consensus', consensus.estimate, consensus.low ?? null, consensus.high ?? null]]
        : []),
    ],
  };
  return (
    <ChartFrame
      {...base}
      title={title}
      caption={caption}
      height={height}
      empty={!rows.length}
      table={table}
      legend={
        consensus ? (
          <>
            <LegendItem color="var(--accent)" label="Method estimate ± interval" />
            <LegendItem color="var(--viz-band)" shape="box" label="Consensus interval" />
          </>
        ) : undefined
      }
    >
      {(w) => {
        const x = scaleLinear()
          .domain(domain)
          .range([M.left, w - M.right])
          .nice();
        const y = (i: number) => M.top + i * ROW_H + ROW_H / 2;
        const bottom = M.top + rows.length * ROW_H;
        const cx = (v: number | null | undefined) =>
          typeof v === 'number' && Number.isFinite(v) ? x(v) : null;
        const bandLo = cx(consensus?.low);
        const bandHi = cx(consensus?.high);
        const cEst = cx(consensus?.estimate);
        return (
          <>
            <svg width={w} height={height} onMouseLeave={() => setTip(null)}>
              {bandLo !== null && bandHi !== null && (
                <rect
                  className="viz-band"
                  x={Math.min(bandLo, bandHi)}
                  width={Math.max(1, Math.abs(bandHi - bandLo))}
                  y={M.top}
                  height={bottom - M.top}
                />
              )}
              {cEst !== null && (
                <line className="viz-consensus" x1={cEst} x2={cEst} y1={M.top} y2={bottom} />
              )}
              {rows.map((r, i) => {
                const e = cx(r.estimate);
                const lo = cx(r.low);
                const hi = cx(r.high);
                return (
                  <g
                    key={r.label}
                    className={`viz-row${r.highlight ? ' is-highlight' : ''}${onSelectRow ? ' is-clickable' : ''}`}
                    onClick={onSelectRow ? () => onSelectRow(r.label) : undefined}
                    onMouseMove={(ev) => {
                      const box = (
                        ev.currentTarget.ownerSVGElement ?? ev.currentTarget
                      ).getBoundingClientRect();
                      setTip({
                        x: ev.clientX - box.left,
                        y: y(i),
                        content: (
                          <>
                            <strong>{r.label}</strong>
                            <div>{withUnit(r.estimate, unit)}</div>
                            {(r.low ?? null) !== null && (
                              <div className="muted">
                                interval {fmt(r.low)} – {fmt(r.high)} {unit}
                              </div>
                            )}
                            {r.note && <div className="muted">{r.note}</div>}
                          </>
                        ),
                      });
                    }}
                  >
                    <rect x={0} y={y(i) - ROW_H / 2} width={w} height={ROW_H} className="viz-hit" />
                    <text x={8} y={y(i)} dy="0.32em" className="viz-row-label">
                      {r.label}
                    </text>
                    {lo !== null && hi !== null && (
                      <line className="viz-whisker" x1={lo} x2={hi} y1={y(i)} y2={y(i)} />
                    )}
                    {e !== null ? (
                      <circle className="viz-dot" cx={e} cy={y(i)} r={r.highlight ? 5 : 4} />
                    ) : (
                      <text x={M.left + 4} y={y(i)} dy="0.32em" className="viz-na">
                        no estimate
                      </text>
                    )}
                  </g>
                );
              })}
              <AxisBottom
                scale={x}
                y={bottom}
                x0={M.left}
                x1={w - M.right}
                ticks={x.ticks(Math.max(2, Math.floor((w - M.left) / 70)))}
                label={xLabel ?? (unit ? `Lag (${unit})` : undefined)}
              />
            </svg>
            <Tooltip tip={tip} width={w} />
          </>
        );
      }}
    </ChartFrame>
  );
}
