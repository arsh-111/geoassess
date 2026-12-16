import { useMemo, useState } from 'react';
import { scaleLinear } from 'd3-scale';
import { ChartFrame, LegendItem, Tooltip, type TipState, type VizBaseProps } from './core';
import { categorical, fmtDate, localPoint, sequential } from './utils';

export interface ScatterPoint {
  sensor_code: string;
  window: number;
  x: number;
  y: number;
  cluster: number | null;
}

export interface EmbeddingScatterProps extends VizBaseProps {
  points: ScatterPoint[];
  clusters?: { id: number; label: string; size?: number }[];
  /** Window end dates (index = ScatterPoint.window). */
  windows?: string[];
  selectedSensor?: string | null;
  onSelectSensor?: (sensor: string) => void;
  /** Label of the projection, e.g. "PCA" or "UMAP (approx.)" (see PROJECTION_LABEL). */
  method?: string;
}

const M = 14;

/**
 * 2-D embedding of sensor behaviour windows, coloured by cluster. The selected sensor's
 * windows are joined in time order (light = old, dark = new) to show its trajectory.
 */
export function EmbeddingScatter({
  points,
  clusters = [],
  windows = [],
  selectedSensor,
  onSelectSensor,
  method = 'Embedding',
  title,
  caption = 'Each dot is one sensor over one time window; dots close together behave alike. Colours are behaviour clusters. The line follows the selected sensor from old (light) to new (dark).',
  ...base
}: EmbeddingScatterProps) {
  const [tip, setTip] = useState<TipState | null>(null);
  const height = base.height ?? 280;
  const ext = useMemo(() => {
    const xs = points.map((p) => p.x);
    const ys = points.map((p) => p.y);
    return {
      x: [Math.min(...xs), Math.max(...xs)] as [number, number],
      y: [Math.min(...ys), Math.max(...ys)] as [number, number],
    };
  }, [points]);
  const track = useMemo(
    () =>
      selectedSensor
        ? points.filter((p) => p.sensor_code === selectedSensor).sort((a, b) => a.window - b.window)
        : [],
    [points, selectedSensor],
  );
  const labelOf = (c: number | null) =>
    c === null ? 'unclustered' : (clusters.find((k) => k.id === c)?.label ?? `cluster ${c}`);
  const table = {
    columns: ['Sensor', 'Window end', 'x', 'y', 'Cluster'],
    rows: points.map((p) => [
      p.sensor_code,
      windows[p.window] ? fmtDate(windows[p.window]!) : String(p.window),
      p.x,
      p.y,
      labelOf(p.cluster),
    ]),
  };
  const clusterIds = useMemo(() => {
    const ids = new Set(points.map((p) => p.cluster));
    return [...ids].sort((a, b) => (a ?? 99) - (b ?? 99));
  }, [points]);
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
          {clusterIds.map((c) => (
            <LegendItem key={String(c)} color={categorical(c)} shape="dot" label={labelOf(c)} />
          ))}
          {selectedSensor && (
            <span className="viz-legend-item">
              <span className="viz-ramp" aria-hidden="true" /> {selectedSensor} old → new
            </span>
          )}
        </>
      }
    >
      {(w) => {
        const x = scaleLinear()
          .domain(ext.x)
          .range([M, w - M])
          .nice();
        const y = scaleLinear()
          .domain(ext.y)
          .range([height - M, M])
          .nice();
        const nearest = (px: number, py: number) => {
          let best: ScatterPoint | null = null;
          let bd = 144;
          for (const p of points) {
            const d = (x(p.x) - px) ** 2 + (y(p.y) - py) ** 2;
            if (d < bd) {
              bd = d;
              best = p;
            }
          }
          return best;
        };
        return (
          <>
            <svg
              width={w}
              height={height}
              className={onSelectSensor ? 'is-clickable' : undefined}
              onMouseMove={(e) => {
                const p = localPoint(e);
                const q = nearest(p.x, p.y);
                setTip(
                  q
                    ? {
                        x: x(q.x),
                        y: y(q.y),
                        content: (
                          <>
                            <strong className="mono">{q.sensor_code}</strong>
                            <div>
                              {method} window{' '}
                              {windows[q.window] ? fmtDate(windows[q.window]!) : q.window}
                            </div>
                            <div className="muted">{labelOf(q.cluster)}</div>
                          </>
                        ),
                      }
                    : null,
                );
              }}
              onMouseLeave={() => setTip(null)}
              onClick={(e) => {
                const p = localPoint(e);
                const q = nearest(p.x, p.y);
                if (q) onSelectSensor?.(q.sensor_code);
              }}
            >
              <rect x={M} y={M} width={w - 2 * M} height={height - 2 * M} className="viz-plotbg" />
              {points.map((p, i) => (
                <circle
                  key={i}
                  cx={x(p.x)}
                  cy={y(p.y)}
                  r={selectedSensor && p.sensor_code === selectedSensor ? 0 : 3.2}
                  fill={categorical(p.cluster)}
                  opacity={selectedSensor ? 0.35 : 0.75}
                />
              ))}
              {track.length > 1 &&
                track.slice(1).map((q, k) => {
                  const p = track[k]!;
                  return (
                    <line
                      key={`t${q.window}`}
                      x1={x(p.x)}
                      y1={y(p.y)}
                      x2={x(q.x)}
                      y2={y(q.y)}
                      stroke={sequential(k / Math.max(1, track.length - 2))}
                      strokeWidth={2}
                    />
                  );
                })}
              {track.map((p, k) => (
                <circle
                  key={`p${p.window}`}
                  cx={x(p.x)}
                  cy={y(p.y)}
                  r={k === track.length - 1 ? 6 : 4}
                  fill={categorical(p.cluster)}
                  stroke="var(--surface-1)"
                  strokeWidth={1.5}
                />
              ))}
              {track.length > 0 && (
                <text
                  className="viz-annot"
                  x={x(track[track.length - 1]!.x) + 8}
                  y={y(track[track.length - 1]!.y) - 6}
                >
                  {selectedSensor} (latest)
                </text>
              )}
            </svg>
            <Tooltip tip={tip} width={w} />
          </>
        );
      }}
    </ChartFrame>
  );
}
