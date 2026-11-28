import { useMemo, useState } from 'react';
import { scaleUtc } from 'd3-scale';
import {
  AxisBottom,
  ChartFrame,
  LegendItem,
  TimeCursor,
  Tooltip,
  type TipState,
  type VizBaseProps,
} from './core';
import { categorical, fmtDate, useTimeDomain } from './utils';

export interface SwimlaneTrack {
  sensor_code: string;
  zone?: string;
  reference_cluster?: number | null;
  clusters: (number | null)[];
}

export interface SwimlaneTransition {
  sensor_code: string;
  from_cluster: number | null;
  to_cluster: number | null;
  at: string;
  persistence_windows?: number;
}

export interface ClusterSwimlaneProps extends VizBaseProps {
  tracks: SwimlaneTrack[];
  /** Window end dates (ISO), same length as each track's clusters. */
  windows: string[];
  clusters?: { id: number; label: string }[];
  transitions?: SwimlaneTransition[];
  selectedSensor?: string | null;
  /** Click on a cell or transition: the sensor and the window end date. */
  onSelect?: (sensor: string, at: string) => void;
}

const ROW_H = 18;
const M = { top: 4, right: 12, bottom: 26, left: 74 };

/** Behaviour cluster per sensor and window; ▼ marks persistent transitions. */
export function ClusterSwimlane({
  tracks,
  windows,
  clusters = [],
  transitions = [],
  selectedSensor,
  onSelect,
  title,
  caption = 'One row per sensor, one cell per time window, coloured by behaviour cluster. ▼ marks where a sensor switched cluster and stayed there. Click a cell to select the sensor and date.',
  ...base
}: ClusterSwimlaneProps) {
  const [tip, setTip] = useState<TipState | null>(null);
  const ctx = useTimeDomain();
  const height = base.height ?? M.top + M.bottom + Math.max(1, tracks.length) * ROW_H;
  const wt = useMemo(() => windows.map((w) => Date.parse(w)), [windows]);
  const step = wt.length > 1 ? wt[1]! - wt[0]! : 14 * 86_400_000;
  const domain: [number, number] = ctx?.domain ?? [(wt[0] ?? 0) - step, wt[wt.length - 1] ?? 1];
  const labelOf = (c: number | null | undefined) =>
    c === null || c === undefined
      ? 'unclustered'
      : (clusters.find((k) => k.id === c)?.label ?? `cluster ${c}`);
  const usedClusters = useMemo(
    () => [...new Set(tracks.flatMap((t) => t.clusters))].sort((a, b) => (a ?? 99) - (b ?? 99)),
    [tracks],
  );
  const table = {
    columns: ['Sensor', ...windows.map(fmtDate)],
    rows: tracks.map((t) => [t.sensor_code, ...t.clusters.map((c) => labelOf(c))]),
  };
  return (
    <ChartFrame
      {...base}
      title={title}
      caption={caption}
      height={height}
      empty={!tracks.length || !windows.length}
      table={table}
      legend={
        <>
          {usedClusters.map((c) => (
            <LegendItem key={String(c)} color={categorical(c)} shape="box" label={labelOf(c)} />
          ))}
          <span className="viz-legend-item">
            <span aria-hidden="true">▼</span> transition
          </span>
        </>
      }
    >
      {(w) => {
        const x = scaleUtc()
          .domain(domain)
          .range([M.left, w - M.right]);
        const ticks = x.ticks(Math.max(2, Math.floor(w / 100)));
        const fmtTick = x.tickFormat(ticks.length);
        const bottom = M.top + tracks.length * ROW_H;
        return (
          <>
            <svg width={w} height={height} onMouseLeave={() => setTip(null)}>
              {tracks.map((t, r) => {
                const y0 = M.top + r * ROW_H;
                const sel = t.sensor_code === selectedSensor;
                return (
                  <g key={t.sensor_code} className={sel ? 'viz-lane is-selected' : 'viz-lane'}>
                    {sel && <rect x={0} y={y0} width={w} height={ROW_H} className="viz-lane-bg" />}
                    <text
                      x={M.left - 6}
                      y={y0 + ROW_H / 2}
                      dy="0.32em"
                      textAnchor="end"
                      className="viz-row-label mono"
                    >
                      {t.sensor_code}
                    </text>
                    {t.clusters.map((c, i) => {
                      const end = wt[i];
                      if (end === undefined) return null;
                      const x0 = x(end - step);
                      const x1 = x(end);
                      return (
                        <rect
                          key={i}
                          x={x0 + 0.5}
                          y={y0 + 2}
                          width={Math.max(1, x1 - x0 - 1)}
                          height={ROW_H - 4}
                          fill={categorical(c)}
                          opacity={c === null ? 0.35 : 0.85}
                          className={onSelect ? 'is-clickable' : undefined}
                          onClick={
                            onSelect ? () => onSelect(t.sensor_code, windows[i]!) : undefined
                          }
                          onMouseMove={() =>
                            setTip({
                              x: (x0 + x1) / 2,
                              y: y0,
                              content: (
                                <>
                                  <strong className="mono">{t.sensor_code}</strong>
                                  {t.zone && <span className="muted"> · {t.zone}</span>}
                                  <div>window ending {fmtDate(windows[i]!)}</div>
                                  <div>{labelOf(c)}</div>
                                  {t.reference_cluster !== undefined && (
                                    <div className="muted">
                                      reference: {labelOf(t.reference_cluster)}
                                    </div>
                                  )}
                                </>
                              ),
                            })
                          }
                        />
                      );
                    })}
                  </g>
                );
              })}
              {transitions.map((tr) => {
                const r = tracks.findIndex((t) => t.sensor_code === tr.sensor_code);
                if (r < 0) return null;
                const px = x(Date.parse(tr.at));
                const y0 = M.top + r * ROW_H;
                return (
                  <g
                    key={`${tr.sensor_code}-${tr.at}`}
                    className={onSelect ? 'viz-transition is-clickable' : 'viz-transition'}
                    transform={`translate(${px},${y0 + 1})`}
                    onClick={onSelect ? () => onSelect(tr.sensor_code, tr.at) : undefined}
                    onMouseMove={() =>
                      setTip({
                        x: px,
                        y: y0,
                        content: (
                          <>
                            <strong className="mono">{tr.sensor_code}</strong> changed behaviour
                            <div>{fmtDate(tr.at)}</div>
                            <div>
                              {labelOf(tr.from_cluster)} → {labelOf(tr.to_cluster)}
                            </div>
                            {tr.persistence_windows !== undefined && (
                              <div className="muted">
                                persisted {tr.persistence_windows} windows
                              </div>
                            )}
                          </>
                        ),
                      })
                    }
                  >
                    <rect x={-6} y={-1} width={12} height={10} fill="transparent" />
                    <path d="M-5,0 L5,0 L0,8 z" />
                  </g>
                );
              })}
              <TimeCursor
                x={(ms) => (ms < domain[0] || ms > domain[1] ? NaN : x(ms))}
                y0={M.top}
                y1={bottom}
              />
              <AxisBottom
                scale={x as unknown as (v: number) => number}
                y={bottom}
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
