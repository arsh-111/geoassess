import { useMemo, useRef, useState } from 'react';
import type { DepartureMatrix } from '../../api/types';
import { ChartFrame, TimeCursor, Tooltip, type TipState, type VizBaseProps } from './core';
import { departureColor, windowIndexAt } from './departure';
import { fmt, fmtDate } from './utils';

export interface DepartureHeatmapProps extends VizBaseProps {
  matrix: DepartureMatrix;
  /** Window end dates (BehaviourAssessment.windows), one per column. */
  windows: string[];
  /** Fallback zone per sensor when `matrix.zones` is not one entry per sensor. */
  zoneOf?: Record<string, string>;
  selectedSensor?: string | null;
  onSelect?: (sensor: string, windowEnd: string) => void;
}

const LABEL_W = 64;
const ROW_H = 16;
const ZONE_H = 18;
const AXIS_H = 18;

interface Row {
  kind: 'zone' | 'sensor';
  label: string;
  index: number; // sensor row index in the matrix
}

export function DepartureHeatmap({
  matrix,
  windows,
  zoneOf,
  selectedSensor,
  onSelect,
  title,
  caption = 'Each row is a sensor, each column a window; colour = how far its behaviour is from its own normal (robust z). Warm cells are above the threshold. Click a cell to select the sensor and move the 3D date.',
  ...base
}: DepartureHeatmapProps) {
  const [tip, setTip] = useState<TipState | null>(null);
  const [focus, setFocus] = useState<{ r: number; c: number } | null>(null);
  /** Text of the keyboard-focused cell for the polite live region (R-review-14a). */
  const [announce, setAnnounce] = useState('');
  const svgRef = useRef<SVGSVGElement>(null);
  const ends = useMemo(() => windows.map((w) => Date.parse(w)), [windows]);
  const zones = useMemo(
    () =>
      matrix.sensors.map((s, i) =>
        matrix.zones.length === matrix.sensors.length
          ? (matrix.zones[i] ?? '—')
          : (zoneOf?.[s] ?? '—'),
      ),
    [matrix, zoneOf],
  );
  // Rows grouped by zone (zone order = first appearance), zone header rows in between.
  const rows = useMemo<Row[]>(() => {
    const order: string[] = [];
    zones.forEach((z) => {
      if (!order.includes(z)) order.push(z);
    });
    return order.flatMap((z) => [
      { kind: 'zone' as const, label: z, index: -1 },
      ...matrix.sensors.flatMap((s, i) =>
        zones[i] === z ? [{ kind: 'sensor' as const, label: s, index: i }] : [],
      ),
    ]);
  }, [zones, matrix.sensors]);
  const sensorRows = rows.filter((r) => r.kind === 'sensor');
  const rowY = useMemo(() => {
    const ys: number[] = [];
    let y = 0;
    rows.forEach((r) => {
      ys.push(y);
      y += r.kind === 'zone' ? ZONE_H : ROW_H;
    });
    return { ys, total: y };
  }, [rows]);
  const height = (base.height ?? rowY.total) + AXIS_H;
  const above = matrix.scores.reduce(
    (n, row) => n + row.filter((v) => v !== null && Math.abs(v) >= matrix.threshold).length,
    0,
  );
  const table = {
    columns: ['Sensor', 'Zone', ...windows.map((w) => fmtDate(w))],
    rows: matrix.sensors.map((s, i) => [s, zones[i] ?? '—', ...(matrix.scores[i] ?? [])]),
  };

  return (
    <ChartFrame
      {...base}
      title={title}
      caption={caption}
      height={height}
      empty={!matrix.sensors.length || !windows.length}
      table={table}
      plotRole="group"
      legend={
        <>
          <span className="viz-legend-item">
            <span className="dep-ramp is-low" aria-hidden="true" /> as usual
          </span>
          <span className="viz-legend-item">
            <span className="dep-ramp is-high" aria-hidden="true" /> departed (≥{' '}
            {fmt(matrix.threshold, 1)} σ, outlined)
          </span>
          <span className="viz-legend-item muted">
            {above} cells above threshold · {matrix.sensors.length} sensors
          </span>
        </>
      }
    >
      {(w) => {
        const cw = Math.max(2, (w - LABEL_W - 4) / Math.max(1, windows.length));
        const xOf = (c: number) => LABEL_W + c * cw;
        const cellAt = (r: number, c: number) => {
          const row = sensorRows[r];
          if (!row) return null;
          return { row, c, v: matrix.scores[row.index]?.[c] ?? null };
        };
        const showTip = (r: number, c: number) => {
          const cell = cellAt(r, c);
          if (!cell) return setTip(null);
          const y = rowY.ys[rows.indexOf(cell.row)] ?? 0;
          const end = windows[c];
          const isAbove = cell.v !== null && Math.abs(cell.v) >= matrix.threshold;
          setTip({
            x: xOf(c) + cw / 2,
            y: y + ROW_H,
            content: (
              <>
                <strong className="mono">{cell.row.label}</strong>{' '}
                <span className="muted">{zones[cell.row.index]}</span>
                <div>Window ending {end ? fmtDate(end) : '—'}</div>
                <div className={isAbove ? 'viz-exceed' : undefined}>
                  departure {cell.v === null ? 'no data' : `${fmt(cell.v, 1)} σ`}
                  {isAbove ? ' · ▲ above threshold' : ''}
                </div>
              </>
            ),
          });
        };
        /** Screen-reader text of a cell: sensor, zone, window, score vs threshold. */
        const describe = (r: number, c: number) => {
          const cell = cellAt(r, c);
          if (!cell) return '';
          const end = windows[c];
          const th = `threshold ${fmt(matrix.threshold, 1)} σ`;
          const score =
            cell.v === null
              ? 'no score (window not scored)'
              : `departure ${fmt(cell.v, 1)} σ, ${Math.abs(cell.v) >= matrix.threshold ? 'above' : 'below'} ${th}`;
          return `${cell.row.label}, ${zones[cell.row.index] ?? ''}, window ending ${end ? fmtDate(end) : 'unknown'}: ${score}. Row ${r + 1} of ${sensorRows.length}, window ${c + 1} of ${windows.length}.`;
        };
        const pick = (r: number, c: number) => {
          const cell = cellAt(r, c);
          const end = windows[c];
          if (cell && end) onSelect?.(cell.row.label, end);
        };
        let lastLabel = -Infinity;
        return (
          <>
            <svg
              ref={svgRef}
              width={w}
              height={height}
              className={onSelect ? 'is-clickable dep-svg' : 'dep-svg'}
              tabIndex={0}
              role="group"
              aria-label={`${base.ariaLabel ?? title ?? 'Departure heatmap'}: arrow keys move between cells, Enter selects`}
              onMouseLeave={() => setTip(null)}
              onKeyDown={(e) => {
                const cur = focus ?? { r: 0, c: windows.length - 1 };
                let { r, c } = cur;
                if (e.key === 'ArrowUp') r = Math.max(0, r - 1);
                else if (e.key === 'ArrowDown') r = Math.min(sensorRows.length - 1, r + 1);
                else if (e.key === 'ArrowLeft') c = Math.max(0, c - 1);
                else if (e.key === 'ArrowRight') c = Math.min(windows.length - 1, c + 1);
                else if (e.key === 'Enter' || e.key === ' ') {
                  pick(r, c);
                  e.preventDefault();
                  return;
                } else if (e.key === 'Escape') {
                  setTip(null);
                  return;
                } else return;
                e.preventDefault();
                setFocus({ r, c });
                showTip(r, c);
                setAnnounce(describe(r, c));
              }}
              onFocus={() => {
                const cur = focus ?? { r: 0, c: windows.length - 1 };
                if (!focus) setFocus(cur);
                setAnnounce(describe(cur.r, cur.c));
              }}
              onBlur={() => setTip(null)}
            >
              {rows.map((row, ri) => {
                const y = rowY.ys[ri]!;
                if (row.kind === 'zone')
                  return (
                    <text key={`z-${row.label}`} className="dep-zone" x={2} y={y + ZONE_H - 5}>
                      {row.label}
                    </text>
                  );
                const r = sensorRows.indexOf(row);
                const sel = selectedSensor === row.label;
                const scores = matrix.scores[row.index] ?? [];
                return (
                  <g key={row.label} className={sel ? 'dep-row is-selected' : 'dep-row'}>
                    <text
                      className="dep-label mono"
                      x={LABEL_W - 6}
                      y={y + ROW_H - 4}
                      textAnchor="end"
                    >
                      {row.label}
                    </text>
                    {scores.map((v, c) => {
                      const isAbove = v !== null && Math.abs(v) >= matrix.threshold;
                      return (
                        <rect
                          key={c}
                          x={xOf(c) + 0.5}
                          y={y + 1}
                          width={Math.max(1, cw - 1)}
                          height={ROW_H - 2}
                          rx={1.5}
                          fill={v === null ? 'none' : departureColor(v, matrix.threshold)}
                          className={`dep-cell${v === null ? ' is-na' : ''}${isAbove ? ' is-above' : ''}`}
                          onMouseEnter={() => showTip(r, c)}
                          onClick={() => {
                            setFocus({ r, c });
                            pick(r, c);
                          }}
                        />
                      );
                    })}
                    {sel && (
                      <rect
                        className="dep-sel"
                        x={LABEL_W - 2}
                        y={y}
                        width={w - LABEL_W}
                        height={ROW_H}
                        rx={3}
                      />
                    )}
                  </g>
                );
              })}
              {focus && sensorRows[focus.r] && (
                <rect
                  className="dep-focus"
                  x={xOf(focus.c)}
                  y={rowY.ys[rows.indexOf(sensorRows[focus.r]!)]!}
                  width={cw}
                  height={ROW_H}
                />
              )}
              <TimeCursor
                x={(ms) => {
                  const j = windowIndexAt(ends, ms);
                  return j < 0 ? NaN : xOf(j) + cw / 2;
                }}
                y0={0}
                y1={rowY.total}
              />
              <g className="viz-axis" aria-hidden="true">
                {windows.map((wEnd, c) => {
                  const d = new Date(wEnd);
                  const prev = c > 0 ? new Date(windows[c - 1]!) : null;
                  if (prev && prev.getUTCMonth() === d.getUTCMonth()) return null;
                  if (xOf(c) - lastLabel < 46) return null;
                  lastLabel = xOf(c);
                  return (
                    <text key={wEnd} x={xOf(c)} y={rowY.total + 13}>
                      {d.toLocaleString('en-GB', { month: 'short', timeZone: 'UTC' })}
                      {d.getUTCMonth() === 0 || c === 0 ? ` ${d.getUTCFullYear()}` : ''}
                    </text>
                  );
                })}
              </g>
            </svg>
            <Tooltip tip={tip} width={w} />
            <span className="visually-hidden" role="status" aria-live="polite" aria-atomic="true">
              {announce}
            </span>
          </>
        );
      }}
    </ChartFrame>
  );
}
