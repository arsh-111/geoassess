import { useId, useMemo, useState } from 'react';
import { scaleLinear } from 'd3-scale';
import { line } from 'd3-shape';
import type { InclinometerProfile as ProfileData, ReducedSurvey } from '../../api/types';
import { AxisBottom, ChartFrame, type VizBaseProps } from './core';
import {
  AXIS_LABEL,
  MODE_LABEL,
  checksumFlagged,
  flagText,
  nearestDepthIndex,
  shearZoneText,
  surveyValues,
  valueExtent,
  type ProfileAxis,
  type ProfileMode,
} from './profile';
import { fmt, fmtDate, sequential } from './utils';

export interface InclinometerProfileProps extends VizBaseProps {
  /** Reduced profile from `GET …/profile` (surveys oldest first). */
  profile: ProfileData;
  defaultAxis?: ProfileAxis;
  defaultMode?: ProfileMode;
  /** Displacement unit (the contract reduces to mm). */
  unit?: string;
}

const M = { top: 12, right: 16, bottom: 34, left: 48 };
const AXES: ProfileAxis[] = ['A', 'B', 'resultant'];
const MODES: ProfileMode[] = ['cumulative', 'incremental'];
const TIP_ROWS = 6;

type Pt = [value: number, depth: number];

/**
 * Traversing-inclinometer profile: displacement (x) against depth (y, increasing downward)
 * for several survey dates. Surveys are coloured old -> new on a single-hue ramp; the latest
 * is drawn thicker and labelled. Toggles: A / B / resultant and cumulative / incremental.
 * The shear zone (peak incremental resultant on the latest survey) is a dashed line with its
 * ± uncertainty band. Hover or focus + arrow keys read the values at a depth.
 */
export function InclinometerProfile({
  profile,
  defaultAxis = 'resultant',
  defaultMode = 'cumulative',
  unit = 'mm',
  title = 'Inclinometer profile',
  caption,
  ...base
}: InclinometerProfileProps) {
  const height = base.height ?? 360;
  const [axis, setAxis] = useState<ProfileAxis>(defaultAxis);
  const [mode, setMode] = useState<ProfileMode>(defaultMode);
  const surveys = profile.surveys;
  const lines = useMemo(
    () => surveys.map((s) => surveyValues(s, axis, mode)),
    [surveys, axis, mode],
  );
  const flagged = useMemo(() => checksumFlagged(surveys), [surveys]);
  const latest = surveys[surveys.length - 1];

  const table = useMemo(
    () => ({
      columns: ['Depth (m)', ...surveys.map((s) => `${fmtDate(s.timestamp)} (${unit})`)],
      rows: profile.depths.map((d, i) => [d, ...lines.map((l) => l[i] ?? null)]),
    }),
    [profile.depths, surveys, lines, unit],
  );

  const seg = <T extends string>(
    label: string,
    options: T[],
    value: T,
    set: (v: T) => void,
    text: Record<T, string>,
  ) => (
    <span className="seg" role="group" aria-label={label}>
      {options.map((o) => (
        <button
          key={o}
          type="button"
          className="btn btn-sm"
          aria-pressed={value === o}
          onClick={() => set(o)}
        >
          {text[o]}
        </button>
      ))}
    </span>
  );

  return (
    <ChartFrame
      {...base}
      title={title}
      caption={
        caption ??
        `${MODE_LABEL[mode]} ${axis === 'resultant' ? 'resultant' : AXIS_LABEL[axis]} displacement against depth (depth increases downward), relative to the ${fmtDate(profile.baseline_timestamp)} baseline survey${mode === 'cumulative' ? ', summed up from the fixed bottom' : ' per interval'}. Light to dark blue = older to newer surveys; the thick line is the latest. Hover or focus the plot and use the arrow keys to read values.`
      }
      height={height}
      empty={!surveys.length || !profile.depths.length}
      emptyText="No surveys yet."
      table={table}
      plotRole="group"
      actions={
        <span className="ip-toggles">
          {seg('Axis', AXES, axis, setAxis, AXIS_LABEL)}
          {seg('Displacement', MODES, mode, setMode, MODE_LABEL)}
        </span>
      }
      legend={
        <>
          {latest && (
            <span className="viz-legend-item">
              <svg width="16" height="10" aria-hidden="true">
                <line x1="1" x2="15" y1="5" y2="5" stroke={sequential(1)} strokeWidth="3" />
              </svg>
              Latest {fmtDate(latest.timestamp)}
            </span>
          )}
          {surveys.length > 1 && (
            <span className="viz-legend-item">
              <svg width="30" height="10" aria-hidden="true">
                {[0, 0.25, 0.5, 0.75].map((t, i) => (
                  <rect key={t} x={1 + i * 7} y="2" width="7" height="6" fill={sequential(t)} />
                ))}
              </svg>
              {surveys.length - 1} earlier survey{surveys.length > 2 ? 's' : ''} (old → new, from{' '}
              {fmtDate(surveys[0]!.timestamp)})
            </span>
          )}
          {profile.shear_zone && (
            <span className="viz-legend-item">
              <svg width="16" height="10" aria-hidden="true">
                <rect x="1" y="1" width="14" height="8" className="ip-shear-band" />
                <line x1="1" x2="15" y1="5" y2="5" className="ip-shear-line" />
              </svg>
              Shear zone ± uncertainty
            </span>
          )}
          {flagged.length > 0 ? (
            <span className="ip-flag" role="note">
              <span aria-hidden="true">⚑</span> Checksum flag on {flagged.length} survey
              {flagged.length > 1 ? 's' : ''}: {flagged.map((s) => fmtDate(s.timestamp)).join(', ')}
            </span>
          ) : (
            <span className="muted small">Checksums consistent</span>
          )}
        </>
      }
    >
      {(w) => (
        <ProfilePlot
          width={w}
          height={height}
          profile={profile}
          lines={lines}
          axis={axis}
          mode={mode}
          unit={unit}
          label={base.ariaLabel ?? title}
        />
      )}
    </ChartFrame>
  );
}

function ProfilePlot({
  width: w,
  height,
  profile,
  lines,
  axis,
  mode,
  unit,
  label,
}: {
  width: number;
  height: number;
  profile: ProfileData;
  lines: number[][];
  axis: ProfileAxis;
  mode: ProfileMode;
  unit: string;
  label: string;
}) {
  const { depths, surveys, shear_zone: sz } = profile;
  const [hover, setHover] = useState<number | null>(null);
  const liveId = useId();
  const maxDepth = depths[depths.length - 1] ?? 1;
  const minDepth = Math.min(0, depths[0] ?? 0);
  const x = useMemo(
    () =>
      scaleLinear()
        .domain(valueExtent(lines))
        .range([M.left, w - M.right])
        .nice(),
    [lines, w],
  );
  // Depth increases downward: shallow at the top of the plot.
  const y = useMemo(
    () =>
      scaleLinear()
        .domain([minDepth, maxDepth])
        .range([M.top, height - M.bottom]),
    [minDepth, maxDepth, height],
  );
  const path = line<Pt>()
    .defined((d) => Number.isFinite(d[0]))
    .x((d) => x(d[0]))
    .y((d) => y(d[1]));
  const n = surveys.length;
  const color = (i: number) => sequential(n <= 1 ? 1 : 0.15 + (0.85 * i) / (n - 1));
  const xTicks = x.ticks(Math.max(2, Math.floor(w / 80)));
  const yTicks = y.ticks(6);
  const x0 = x(0);

  const setFromY = (py: number) => {
    if (py < M.top - 4 || py > height - M.bottom + 4) return setHover(null);
    setHover(nearestDepthIndex(depths, y.invert(py)));
  };
  const onKey = (e: React.KeyboardEvent) => {
    const last = depths.length - 1;
    const start = sz ? nearestDepthIndex(depths, sz.depth_m) : 0;
    const cur = hover ?? start;
    let next: number | null = cur;
    if (e.key === 'ArrowDown') next = hover === null ? start : Math.min(last, cur + 1);
    else if (e.key === 'ArrowUp') next = hover === null ? start : Math.max(0, cur - 1);
    else if (e.key === 'PageDown') next = Math.min(last, cur + 10);
    else if (e.key === 'PageUp') next = Math.max(0, cur - 10);
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = last;
    else if (e.key === 'Escape') next = null;
    else return;
    e.preventDefault();
    setHover(next);
  };

  const hd = hover === null ? null : depths[hover];
  const order = surveys.map((_, i) => n - 1 - i); // latest first in the tooltip
  const readout =
    hover === null || hd === undefined
      ? ''
      : `Depth ${fmt(hd, 1)} m: ` +
        order
          .slice(0, 3)
          .map((i) => `${fmtDate(surveys[i]!.timestamp)} ${fmt(lines[i]?.[hover])} ${unit}`)
          .join('; ');

  return (
    <>
      <svg
        width={w}
        height={height}
        className="ip-svg"
        tabIndex={0}
        role="img"
        aria-label={`${label}. ${MODE_LABEL[mode]} ${AXIS_LABEL[axis]} displacement for ${n} surveys, depth 0 to ${fmt(maxDepth, 1)} m downward.${sz ? ` ${shearZoneText(sz)}.` : ''} Arrow keys move along depth, Escape clears.`}
        aria-describedby={liveId}
        data-axis={axis}
        data-mode={mode}
        onMouseMove={(e) => setFromY(e.clientY - e.currentTarget.getBoundingClientRect().top)}
        onMouseLeave={() => setHover(null)}
        onKeyDown={onKey}
        onBlur={() => setHover(null)}
      >
        {/* depth axis (own ticks so they carry their depth) */}
        <g className="viz-axis" aria-hidden="true">
          {yTicks.map((t) => (
            <g
              key={t}
              className="ip-depth-tick"
              data-depth={t}
              data-y={y(t)}
              transform={`translate(${M.left},${y(t)})`}
            >
              <line className="viz-grid" x2={w - M.right - M.left} />
              <line x2="-4" />
              <text x="-7" dy="0.32em" textAnchor="end">
                {fmt(t)}
              </text>
            </g>
          ))}
          <text className="viz-axis-label" x={4} y={M.top - 2} textAnchor="start">
            Depth (m)
          </text>
        </g>
        {Number.isFinite(x0) && (
          <line className="ip-zero" x1={x0} x2={x0} y1={M.top} y2={height - M.bottom} />
        )}
        {sz && (
          <g className="ip-shear" data-depth={sz.depth_m}>
            <rect
              className="ip-shear-band"
              x={M.left}
              width={Math.max(0, w - M.right - M.left)}
              y={y(sz.depth_m - sz.depth_uncertainty_m)}
              height={Math.max(
                1,
                y(sz.depth_m + sz.depth_uncertainty_m) - y(sz.depth_m - sz.depth_uncertainty_m),
              )}
            />
            <line
              className="ip-shear-line"
              x1={M.left}
              x2={w - M.right}
              y1={y(sz.depth_m)}
              y2={y(sz.depth_m)}
            />
            <text
              className="ip-shear-label"
              x={w - M.right - 4}
              y={y(sz.depth_m - sz.depth_uncertainty_m) - 4}
              textAnchor="end"
            >
              {shearZoneText(sz)}
            </text>
          </g>
        )}
        {lines.map((vals, i) => {
          const s = surveys[i]!;
          const isLatest = i === n - 1;
          return (
            <path
              key={s.timestamp}
              className={`viz-line ip-line${isLatest ? ' is-latest' : ''}`}
              data-survey={fmtDate(s.timestamp)}
              style={{ stroke: color(i) }}
              d={path(depths.map((d, k) => [vals[k] ?? NaN, d])) ?? ''}
            />
          );
        })}
        {lines.map((vals, i) => {
          const s = surveys[i]!;
          if (!s.flags?.some((f) => f.startsWith('checksum'))) return null;
          const v = vals[0];
          if (v === undefined || !Number.isFinite(v)) return null;
          return (
            <text
              key={`flag-${s.timestamp}`}
              className="ip-flag-mark"
              x={x(v) + 4}
              y={y(depths[0]!) + 4}
            >
              ⚑<title>{`${fmtDate(s.timestamp)}: checksum flag`}</title>
            </text>
          );
        })}
        {latest(surveys) && lines[n - 1] && (
          <text
            className="ip-latest-label"
            x={Math.min(w - M.right - 2, x(lines[n - 1]![0] ?? 0) + 6)}
            y={y(depths[0]!) + 12}
            textAnchor={x(lines[n - 1]![0] ?? 0) > w * 0.7 ? 'end' : 'start'}
          >
            {fmtDate(latest(surveys)!.timestamp)}
          </text>
        )}
        <AxisBottom
          scale={x}
          y={height - M.bottom}
          x0={M.left}
          x1={w - M.right}
          ticks={xTicks}
          format={(v) => fmt(v)}
        />
        <text
          className="viz-axis-label"
          x={(M.left + w - M.right) / 2}
          y={height - 4}
          textAnchor="middle"
          aria-hidden="true"
        >
          Displacement ({unit})
        </text>
        {hd !== null && hd !== undefined && hover !== null && (
          <g className="ip-hover" aria-hidden="true">
            <line className="viz-crosshair" x1={M.left} x2={w - M.right} y1={y(hd)} y2={y(hd)} />
            {lines.map((vals, i) => {
              const v = vals[hover];
              if (v === undefined || !Number.isFinite(v)) return null;
              return (
                <circle
                  key={i}
                  cx={x(v)}
                  cy={y(hd)}
                  r={i === n - 1 ? 4 : 3}
                  className="ts-dot"
                  style={{ fill: color(i) }}
                />
              );
            })}
          </g>
        )}
      </svg>
      <span id={liveId} className="visually-hidden" aria-live="polite">
        {readout}
      </span>
      {hd !== null && hd !== undefined && hover !== null && (
        <div
          className="viz-tip ip-tip"
          role="tooltip"
          style={{ left: M.left + 8, top: Math.max(0, Math.min(height - 140, y(hd) + 10)) }}
        >
          <strong>Depth {fmt(hd, 1)} m</strong>
          {sz && Math.abs(hd - sz.depth_m) <= sz.depth_uncertainty_m + 1e-9 && (
            <div className="muted">within the shear zone</div>
          )}
          {order.slice(0, TIP_ROWS).map((i) => (
            <SurveyRow
              key={i}
              s={surveys[i]!}
              value={lines[i]?.[hover]}
              unit={unit}
              color={color(i)}
              latest={i === n - 1}
            />
          ))}
          {n > TIP_ROWS && <div className="muted">+{n - TIP_ROWS} older surveys</div>}
        </div>
      )}
    </>
  );
}

const latest = (s: ReducedSurvey[]) => s[s.length - 1];

function SurveyRow({
  s,
  value,
  unit,
  color,
  latest: isLatest,
}: {
  s: ReducedSurvey;
  value: number | undefined;
  unit: string;
  color: string;
  latest: boolean;
}) {
  const flags = s.flags ?? [];
  return (
    <div className="ts-tip-row">
      <span className="ts-tip-key" style={{ background: color }} />
      {fmtDate(s.timestamp)}
      {isLatest ? ' (latest)' : ''} <b className="mono">{fmt(value ?? null)}</b> {unit}
      {flags.length > 0 && (
        <span className="muted">
          {' '}
          · {flags.some((f) => f.startsWith('checksum')) ? '⚑ ' : ''}
          {flags.map(flagText).join(', ')}
        </span>
      )}
    </div>
  );
}
