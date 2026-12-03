import { useMemo, useState, type KeyboardEvent, type MouseEvent } from 'react';
import { extent } from 'd3-array';
import { scaleLinear, scaleUtc } from 'd3-scale';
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
import {
  designTone,
  envelopeOutsideRuns,
  isBlackLevel,
  levelSegments,
  type CrossingLike,
  type DesignTone,
  type EnvelopeBand,
} from './tarp';
import { fmt, fmtDate, localPoint, nearestIndex } from './utils';

export interface TarpTimelineEscalation {
  id: string;
  at: string;
  level: string;
  status: string;
  assignee_role?: string;
  historical?: boolean;
}

export interface TarpTimelineProps extends VizBaseProps {
  /** Reading timestamps (ISO) and values; empty arrays draw the level lanes only. */
  timestamps: string[];
  values: (number | null)[];
  unit?: string;
  /** Envelope resolved at `timestamps` (see interpolateEnvelope); omit when none. */
  envelope?: EnvelopeBand | null;
  /** Ordered level names of the plan (normal first). */
  levels: string[];
  crossings: CrossingLike[];
  /** Level before the first crossing when there is no crossing at all. */
  currentLevel?: string | null;
  escalations?: TarpTimelineEscalation[];
  /** Click on a crossing / escalation marker: move the workspace time to that date. */
  onSelectTime?: (iso: string) => void;
}

const M = { top: 6, right: 14, bottom: 26, left: 84 };
const LANE_H = 20;
const MARK_H = 18;
const TONE_FILL: Record<DesignTone, string> = {
  normal: 'var(--status-normal-soft)',
  warning: 'var(--status-warning)',
  critical: 'var(--status-critical)',
};
const TONE_STROKE: Record<DesignTone, string> = {
  normal: 'var(--border)',
  warning: 'color-mix(in srgb, var(--status-warning) 70%, var(--text-primary))',
  critical: 'var(--status-critical)',
};
const TONE_TEXT: Record<DesignTone, string> = {
  normal: 'var(--text-secondary)',
  warning: '#3d2a00',
  critical: '#fff',
};

function pathOf(
  t: number[],
  v: (number | null | undefined)[],
  x: (n: number) => number,
  y: (n: number) => number,
) {
  let d = '';
  let pen = false;
  for (let i = 0; i < t.length; i += 1) {
    const val = v[i];
    if (val === null || val === undefined || !Number.isFinite(val)) {
      pen = false;
      continue;
    }
    d += `${pen ? 'L' : 'M'}${x(t[i]!).toFixed(1)},${y(val).toFixed(1)}`;
    pen = true;
  }
  return d;
}

function bandPath(
  t: number[],
  lo: (number | null)[],
  hi: (number | null)[],
  x: (n: number) => number,
  y: (n: number) => number,
) {
  // One closed polygon per covered run (gaps where the envelope does not cover the time).
  let d = '';
  let run: number[] = [];
  const flush = () => {
    if (run.length > 1) {
      d += `M${run.map((i) => `${x(t[i]!).toFixed(1)},${y(hi[i]!).toFixed(1)}`).join('L')}`;
      d += `L${[...run]
        .reverse()
        .map((i) => `${x(t[i]!).toFixed(1)},${y(lo[i]!).toFixed(1)}`)
        .join('L')}Z`;
    }
    run = [];
  };
  for (let i = 0; i < t.length; i += 1) {
    if (lo[i] === null || hi[i] === null || lo[i] === undefined || hi[i] === undefined) flush();
    else run.push(i);
  }
  flush();
  return d;
}

function onActivate(fn: () => void) {
  return (e: KeyboardEvent) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      fn();
    }
  };
}

/**
 * Design signal over time: the TARP level band (grey normal, amber, red), crossing markers
 * with the trigger that fired, escalation markers, and the reading against the design
 * envelope with the periods outside it shaded. Independent of the statistical signal.
 */
export function TarpTimeline({
  timestamps,
  values,
  unit = '',
  envelope,
  levels,
  crossings,
  currentLevel,
  escalations = [],
  onSelectTime,
  title,
  caption = 'Top band: the TARP level over time (grey = normal, amber, red). ◆ = a level crossing with the trigger that fired (⚠ = data-quality caveat); ⚑ = an escalation. Below: the reading (blue) against the design envelope (grey band, dashed = design expectation); red columns are outside the design envelope.',
  height: plotHeight = 180,
  ...base
}: TarpTimelineProps) {
  const [tip, setTip] = useState<TipState | null>(null);
  const t = useMemo(() => timestamps.map((s) => Date.parse(s)), [timestamps]);
  const markTimes = [
    ...crossings.map((c) => Date.parse(c.at)),
    ...escalations.map((e) => Date.parse(e.at)),
  ];
  const tMin = Math.min(t[0] ?? Infinity, ...markTimes);
  const tMax = Math.max(t[t.length - 1] ?? -Infinity, ...markTimes);
  const domain: [number, number] = Number.isFinite(tMin)
    ? tMin === tMax
      ? [tMin - 86_400_000, tMax + 86_400_000]
      : [tMin, tMax]
    : [0, 1];
  const hasReadings = values.some((v) => v !== null && v !== undefined);
  const hasEsc = escalations.length > 0;
  const segments = useMemo(
    () => levelSegments(crossings, domain[0], domain[1], currentLevel ?? levels[0] ?? null),
    [crossings, domain[0], domain[1], currentLevel, levels], // eslint-disable-line react-hooks/exhaustive-deps
  );
  const outside = useMemo(() => envelopeOutsideRuns(values, envelope), [values, envelope]);
  const laneBottom = M.top + LANE_H + 2 + MARK_H + (hasEsc ? MARK_H : 0);
  const plotTop = laneBottom + 6;
  const plotH = hasReadings ? plotHeight : 0;
  const total = plotTop + plotH + M.bottom;
  const toneOf = (lvl: string) => designTone(lvl, undefined, levels);
  const sortedCrossings = useMemo(
    () => [...crossings].sort((a, b) => Date.parse(a.at) - Date.parse(b.at)),
    [crossings],
  );
  const table = {
    columns: ['Date', 'Event', 'From', 'To', 'Trigger / detail', 'Value', 'Data quality'],
    rows: [
      ...sortedCrossings.map((c) => [
        fmtDate(c.at),
        'crossing',
        c.from_level,
        c.to_level,
        c.trigger,
        c.value ?? null,
        c.data_quality_caveat ? 'caveat' : '',
      ]),
      ...escalations.map((e) => [
        fmtDate(e.at),
        `escalation (${e.status}${e.historical ? ', historical' : ''})`,
        '',
        e.level,
        e.assignee_role ?? '',
        null,
        '',
      ]),
    ],
  };
  const levelAt = (ms: number) => segments.find((s) => ms >= s.start && ms <= s.end)?.level;

  return (
    <ChartFrame
      {...base}
      title={title}
      caption={caption}
      height={total}
      empty={!segments.length && !hasReadings}
      emptyText="No TARP plan or readings to show."
      table={table}
      plotRole="group"
      legend={
        <>
          {levels.map((l) => {
            const tone = toneOf(l);
            return (
              <LegendItem
                key={l}
                color={TONE_FILL[tone]}
                shape="box"
                label={`${tone === 'normal' ? '✓' : tone === 'warning' ? '▲' : '●'} ${l}`}
              />
            );
          })}
          {hasReadings && <LegendItem color="var(--accent)" label="reading" />}
          {envelope && <LegendItem color="var(--viz-neutral)" dashed label="design expectation" />}
          {envelope && (
            <LegendItem
              color="var(--status-critical-soft)"
              shape="box"
              label="outside design envelope"
            />
          )}
        </>
      }
    >
      {(w) => {
        const x = scaleUtc()
          .domain(domain)
          .range([M.left, w - M.right])
          .clamp(true);
        const ticks = x.ticks(Math.max(2, Math.floor(w / 100)));
        const fmtTick = x.tickFormat(ticks.length);
        const all: number[] = [];
        for (let i = 0; i < values.length; i += 1) {
          const v = values[i];
          if (v !== null && v !== undefined) all.push(v);
          const lo = envelope?.lower[i];
          const hi = envelope?.upper[i];
          if (lo !== null && lo !== undefined) all.push(lo);
          if (hi !== null && hi !== undefined) all.push(hi);
        }
        const [y0 = 0, y1 = 1] = extent(all);
        const pad = (y1 - y0) * 0.08 || 1;
        const y = scaleLinear()
          .domain([y0 - pad, y1 + pad])
          .range([plotTop + plotH, plotTop])
          .nice();
        const plotBottom = plotTop + plotH;
        const right = w - M.right;
        const markY = M.top + LANE_H + 2;
        const escY = markY + MARK_H;
        const onMove = (e: MouseEvent<SVGRectElement>) => {
          const p = localPoint(e);
          const ms = x.invert(p.x).getTime();
          const i = nearestIndex(t, ms);
          if (i < 0) return;
          const lo = envelope?.lower[i];
          const hi = envelope?.upper[i];
          setTip({
            x: x(t[i]!),
            y: p.y,
            content: (
              <>
                <strong>{fmtDate(t[i]!)}</strong>
                <div>
                  Reading: {fmt(values[i])} {unit}
                </div>
                {envelope && (
                  <div className="muted">
                    {lo === null || lo === undefined || hi === null || hi === undefined
                      ? 'Envelope: not covered'
                      : `Envelope: ${fmt(lo)} to ${fmt(hi)} ${unit}`}
                  </div>
                )}
                <div className="muted">TARP level: {levelAt(t[i]!) ?? '—'}</div>
              </>
            ),
          });
        };
        return (
          <>
            <svg width={w} height={total} onMouseLeave={() => setTip(null)}>
              {/* ---- level band */}
              <text
                x={M.left - 6}
                y={M.top + LANE_H / 2}
                dy="0.32em"
                textAnchor="end"
                className="viz-row-label"
              >
                TARP level
              </text>
              {segments.map((s) => {
                const tone = toneOf(s.level);
                const xs = x(s.start);
                const bw = Math.max(1, x(s.end) - xs);
                return (
                  <g
                    key={`${s.level}-${s.start}`}
                    aria-label={`${s.level} from ${fmtDate(s.start)} to ${fmtDate(s.end)}`}
                    role="img"
                  >
                    <rect
                      x={xs}
                      y={M.top}
                      width={bw}
                      height={LANE_H}
                      fill={TONE_FILL[tone]}
                      stroke={TONE_STROKE[tone]}
                      strokeWidth={isBlackLevel(s.level) ? 2.5 : 1}
                    />
                    {bw > 44 && (
                      <text
                        x={xs + 5}
                        y={M.top + LANE_H / 2}
                        dy="0.32em"
                        className="viz-tarp-label"
                        fill={TONE_TEXT[tone]}
                      >
                        {tone === 'normal' ? '✓' : tone === 'warning' ? '▲' : '●'} {s.level}
                      </text>
                    )}
                  </g>
                );
              })}

              {/* ---- crossing markers */}
              <text
                x={M.left - 6}
                y={markY + MARK_H / 2}
                dy="0.32em"
                textAnchor="end"
                className="viz-row-label"
              >
                Crossings
              </text>
              {sortedCrossings.map((c, i) => {
                const px = x(Date.parse(c.at));
                const next = sortedCrossings[i + 1];
                const room = (next ? x(Date.parse(next.at)) : right) - px - 12;
                const tone = toneOf(c.to_level);
                const label = `${c.from_level} → ${c.to_level}: ${c.trigger}`;
                const maxChars = Math.floor(room / 6);
                const shown =
                  maxChars >= label.length
                    ? label
                    : maxChars > 8
                      ? `${label.slice(0, maxChars - 1)}…`
                      : '';
                const select = () => onSelectTime?.(c.at);
                return (
                  <g
                    key={`${c.at}-${i}`}
                    className={`viz-episode${onSelectTime ? ' is-clickable' : ''}`}
                    role="button"
                    tabIndex={0}
                    aria-label={`Crossing on ${fmtDate(c.at)} from ${c.from_level} to ${c.to_level}: ${c.trigger}${c.value !== null && c.value !== undefined ? ` (value ${fmt(c.value)} ${unit})` : ''}${c.data_quality_caveat ? ', data-quality caveat' : ''}`}
                    onClick={select}
                    onKeyDown={onActivate(select)}
                    onMouseMove={() =>
                      setTip({
                        x: px,
                        y: markY,
                        content: (
                          <>
                            <strong>
                              ◆ {c.from_level} → {c.to_level} · {fmtDate(c.at)}
                            </strong>
                            <div>{c.trigger}</div>
                            {c.value !== null && c.value !== undefined && (
                              <div className="muted">
                                value {fmt(c.value)} {unit}
                              </div>
                            )}
                            {c.data_quality_caveat && (
                              <div>
                                ⚠ data-quality caveat: the reading was flagged by quality checks
                              </div>
                            )}
                          </>
                        ),
                      })
                    }
                  >
                    <line
                      x1={px}
                      x2={px}
                      y1={M.top}
                      y2={plotBottom || markY + MARK_H}
                      className="viz-mark"
                    />
                    <path
                      d={`M${px},${markY + 2} l6,7 l-6,7 l-6,-7z`}
                      fill={c.data_quality_caveat ? 'var(--surface-1)' : TONE_FILL[tone]}
                      stroke={TONE_STROKE[tone]}
                      strokeWidth={1.5}
                    />
                    {c.data_quality_caveat && (
                      <text
                        x={px}
                        y={markY + MARK_H / 2 + 1}
                        dy="0.32em"
                        textAnchor="middle"
                        className="viz-tarp-caveat"
                      >
                        !
                      </text>
                    )}
                    {shown && (
                      <text
                        x={px + 9}
                        y={markY + MARK_H / 2}
                        dy="0.32em"
                        className="viz-tarp-trigger"
                      >
                        {shown}
                      </text>
                    )}
                    <rect x={px - 7} y={markY} width={14} height={MARK_H} className="viz-hit" />
                  </g>
                );
              })}

              {/* ---- escalation markers */}
              {hasEsc && (
                <text
                  x={M.left - 6}
                  y={escY + MARK_H / 2}
                  dy="0.32em"
                  textAnchor="end"
                  className="viz-row-label"
                >
                  Escalations
                </text>
              )}
              {escalations.map((e) => {
                const px = x(Date.parse(e.at));
                const tone = toneOf(e.level);
                const select = () => onSelectTime?.(e.at);
                return (
                  <g
                    key={e.id}
                    className={`viz-episode${onSelectTime ? ' is-clickable' : ''}`}
                    role="button"
                    tabIndex={0}
                    aria-label={`Escalation ${e.level} on ${fmtDate(e.at)}, ${e.status}${e.historical ? ', historical (replayed)' : ''}`}
                    onClick={select}
                    onKeyDown={onActivate(select)}
                    onMouseMove={() =>
                      setTip({
                        x: px,
                        y: escY,
                        content: (
                          <>
                            <strong>
                              ⚑ Escalation · {e.level} · {fmtDate(e.at)}
                            </strong>
                            <div>
                              {e.status}
                              {e.assignee_role ? ` · ${e.assignee_role}` : ''}
                            </div>
                            {e.historical && <div className="muted">historical (replayed)</div>}
                          </>
                        ),
                      })
                    }
                  >
                    <path
                      d={`M${px},${escY + 2} v14`}
                      stroke="var(--text-primary)"
                      strokeWidth={1.5}
                    />
                    <path
                      d={`M${px},${escY + 2} h9 l-2.5,3.5 l2.5,3.5 h-9z`}
                      fill={e.status === 'closed' ? 'var(--surface-1)' : TONE_FILL[tone]}
                      stroke={TONE_STROKE[tone]}
                      strokeWidth={1.2}
                    />
                    <rect x={px - 4} y={escY} width={16} height={MARK_H} className="viz-hit" />
                  </g>
                );
              })}

              {/* ---- reading vs envelope */}
              {hasReadings && (
                <>
                  <AxisLeft
                    scale={y}
                    x={M.left}
                    ticks={y.ticks(Math.max(2, Math.floor(plotH / 40)))}
                    grid={right}
                    label={unit}
                  />
                  {outside.map(([a, b]) => {
                    const xa = x(t[a]!) - 1;
                    const xb = x(t[b]!) + 1;
                    return (
                      <rect
                        key={`o-${a}`}
                        x={xa}
                        y={plotTop}
                        width={Math.max(2, xb - xa)}
                        height={plotH}
                        className="viz-tarp-outside"
                      >
                        <title>
                          Outside design envelope {fmtDate(t[a]!)} to {fmtDate(t[b]!)}
                        </title>
                      </rect>
                    );
                  })}
                  {envelope && (
                    <>
                      <path
                        d={bandPath(t, envelope.lower, envelope.upper, x, y)}
                        className="viz-tarp-band"
                      />
                      <path
                        d={pathOf(t, envelope.expected, x, y)}
                        className="viz-ref"
                        fill="none"
                      />
                    </>
                  )}
                  <path d={pathOf(t, values, x, y)} className="viz-line" />
                  <rect
                    x={M.left}
                    y={plotTop}
                    width={Math.max(0, right - M.left)}
                    height={plotH}
                    fill="transparent"
                    onMouseMove={onMove}
                  />
                  <TimeCursor
                    x={(ms) => (ms < domain[0] || ms > domain[1] ? NaN : x(ms))}
                    y0={plotTop}
                    y1={plotBottom}
                  />
                </>
              )}
              <AxisBottom
                scale={x as unknown as (v: number) => number}
                y={plotTop + plotH}
                ticks={ticks.map((d) => d.getTime())}
                format={(v) => fmtTick(new Date(v))}
                x0={M.left}
                x1={right}
              />
            </svg>
            <Tooltip tip={tip} width={w} />
          </>
        );
      }}
    </ChartFrame>
  );
}
