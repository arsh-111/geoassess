import { useMemo } from 'react';
import { scaleLinear } from 'd3-scale';
import { ChartFrame, type VizBaseProps } from './core';
import { fmt, fmtDate } from './utils';

export interface Contribution {
  sensor: string;
  value: number | null;
}

export interface ContributionBarsProps extends VizBaseProps {
  contributions: Contribution[];
  /** Date the contributions refer to. */
  at?: string | null;
  /** Show at most this many bars (largest first). */
  limit?: number;
  selectedSensor?: string | null;
  onSelectSensor?: (sensor: string) => void;
}

const ROW_H = 24;
const LABEL_W = 70;

/** Which sensors drive an exceedance at one time: largest contribution first. */
export function ContributionBars({
  contributions,
  at,
  limit = 10,
  selectedSensor,
  onSelectSensor,
  title,
  caption = 'Share of the unusual behaviour explained by each sensor at the selected time. Click a bar to select that sensor.',
  ...base
}: ContributionBarsProps) {
  const rows = useMemo(
    () =>
      contributions
        .filter((c): c is { sensor: string; value: number } => typeof c.value === 'number')
        .sort((a, b) => b.value - a.value)
        .slice(0, limit),
    [contributions, limit],
  );
  const total = rows.reduce((s, r) => s + Math.max(0, r.value), 0) || 1;
  const height = base.height ?? Math.max(1, rows.length) * ROW_H + 8;
  const table = {
    columns: ['Sensor', 'Contribution', 'Share'],
    rows: rows.map((r) => [r.sensor, r.value, `${fmt((r.value / total) * 100, 0)} %`]),
  };
  return (
    <ChartFrame
      {...base}
      title={title ?? (at ? `Contributions on ${fmtDate(at)}` : 'Contributions')}
      caption={caption}
      height={height}
      empty={!rows.length}
      emptyText="Select a time on the control chart to see contributions."
      table={table}
      plotRole={onSelectSensor ? 'group' : 'img'}
    >
      {(w) => {
        const x = scaleLinear()
          .domain([0, Math.max(...rows.map((r) => r.value), 1e-9)])
          .range([0, Math.max(10, w - LABEL_W - 60)]);
        return (
          <ul className="viz-bars" style={{ height }}>
            {rows.map((r, i) => {
              const sel = r.sensor === selectedSensor;
              const inner = (
                <>
                  <span className="viz-bars-label mono">{r.sensor}</span>
                  <span className="viz-bars-track">
                    <span
                      className={`viz-bars-fill${i === 0 ? ' is-top' : ''}`}
                      style={{ width: Math.max(2, x(r.value)) }}
                    />
                    <span className="viz-bars-value">{fmt((r.value / total) * 100, 0)} %</span>
                  </span>
                </>
              );
              return (
                <li key={r.sensor} className={sel ? 'is-selected' : undefined}>
                  {onSelectSensor ? (
                    <button
                      type="button"
                      className="viz-bars-btn"
                      aria-pressed={sel}
                      aria-label={`${r.sensor}: ${fmt((r.value / total) * 100, 0)} % of the deviation`}
                      onClick={() => onSelectSensor(r.sensor)}
                    >
                      {inner}
                    </button>
                  ) : (
                    <div className="viz-bars-btn">{inner}</div>
                  )}
                </li>
              );
            })}
          </ul>
        );
      }}
    </ChartFrame>
  );
}
