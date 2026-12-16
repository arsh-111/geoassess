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
import { verdictText } from './findingText';
import { fmtDate, useTimeDomain } from './utils';

export interface TimelineEpisode {
  id: string;
  sensor_code: string | null;
  source: string;
  level: 'WATCH' | 'ALERT';
  start: string;
  end?: string | null;
  title: string;
  reasons?: string[];
  acknowledged?: boolean;
  acknowledged_by?: string | null;
  acknowledgement_note?: string | null;
  verdict?: 'confirmed' | 'false_alarm' | 'known_cause' | null;
  verdict_by?: string | null;
  verdict_at?: string | null;
}

export interface TimelineEvent {
  event_id: string;
  category: string;
  start: string;
  description: string;
  sensors: string[];
}

export interface AlertTimelineProps extends VizBaseProps {
  episodes: TimelineEpisode[];
  events?: TimelineEvent[];
  start: string;
  end: string;
  selectedId?: string | null;
  selectedSensor?: string | null;
  onSelectEpisode?: (episode: TimelineEpisode) => void;
  /** Label of the lane for asset-level episodes (sensor_code null). */
  assetLaneLabel?: string;
}

const ROW_H = 22;
const M = { top: 16, right: 14, bottom: 26, left: 82 };
const SOURCE_LABEL: Record<string, string> = {
  health: 'Sensor health',
  quality: 'Data quality',
  behaviour: 'Behaviour',
  mspc: 'Multivariate (MSPC)',
  self_check: 'Model self-check',
};

function LevelGlyph({ level, x, y }: { level: 'WATCH' | 'ALERT'; x: number; y: number }) {
  return level === 'ALERT' ? (
    <g transform={`translate(${x},${y})`} aria-hidden="true">
      <circle r="5" fill="#fff" />
      <path d="M0,-2.8 V0.8 M0,2.2 V3" stroke="var(--status-critical)" strokeWidth="1.6" />
    </g>
  ) : (
    <g transform={`translate(${x},${y})`} aria-hidden="true">
      <path d="M0,-4.6 L5,4 L-5,4 z" fill="#fff" />
      <path d="M0,-1.6 V1.4" stroke="#6b4a00" strokeWidth="1.4" />
    </g>
  );
}

/**
 * When alerts were active: one lane per sensor (plus one for asset-level alerts), bars from
 * start to end (arrow = still open), ground-truth incidents as dashed markers, acknowledged
 * episodes drawn hollow with a check mark.
 */
export function AlertTimeline({
  episodes,
  events = [],
  start,
  end,
  selectedId,
  selectedSensor,
  onSelectEpisode,
  assetLaneLabel = 'Asset',
  title,
  caption = 'Each bar is one alert episode from when it started to when it cleared (→ = still active). Orange = watch, red = alert; hollow bars are acknowledged. Dashed lines mark known incidents. Click a bar to inspect that sensor on that date.',
  ...base
}: AlertTimelineProps) {
  const [tip, setTip] = useState<TipState | null>(null);
  const ctx = useTimeDomain();
  const lanes = useMemo(() => {
    const key = (e: TimelineEpisode) => e.sensor_code ?? '';
    const by = new Map<string, TimelineEpisode[]>();
    for (const e of episodes) {
      const k = key(e);
      by.set(k, [...(by.get(k) ?? []), e]);
    }
    const severity = (list: TimelineEpisode[]) =>
      Math.max(...list.map((e) => (e.level === 'ALERT' ? 2 : 1) + (e.end ? 0 : 0.5)));
    return [...by.entries()]
      .sort((a, b) => {
        if (a[0] === '') return -1;
        if (b[0] === '') return 1;
        return severity(b[1]) - severity(a[1]) || a[0].localeCompare(b[0]);
      })
      .map(([k, list]) => ({ key: k, label: k || assetLaneLabel, episodes: list }));
  }, [episodes, assetLaneLabel]);
  const height = base.height ?? M.top + M.bottom + Math.max(1, lanes.length) * ROW_H;
  const t0 = Date.parse(start);
  const t1 = Date.parse(end);
  const domain: [number, number] = ctx?.domain ?? [t0, t1];
  const table = {
    columns: [
      'Sensor',
      'Level',
      'Source',
      'Start',
      'End',
      'Title',
      'Acknowledged',
      'Note',
      'Verdict',
    ],
    rows: episodes.map((e) => [
      e.sensor_code ?? assetLaneLabel,
      e.level,
      SOURCE_LABEL[e.source] ?? e.source,
      fmtDate(e.start),
      e.end ? fmtDate(e.end) : 'active',
      e.title,
      e.acknowledged ? `yes${e.acknowledged_by ? ` (${e.acknowledged_by})` : ''}` : 'no',
      e.acknowledgement_note ?? '',
      e.verdict ? verdictText(e.verdict, e.verdict_by, e.verdict_at) : '',
    ]),
  };
  return (
    <ChartFrame
      {...base}
      title={title}
      caption={caption}
      height={height}
      empty={!episodes.length && !events.length}
      emptyText="No alerts in this period."
      table={table}
      plotRole={onSelectEpisode ? 'group' : 'img'}
      legend={
        <>
          <LegendItem color="var(--status-warning)" shape="box" label="▲ Watch" />
          <LegendItem color="var(--status-critical)" shape="box" label="● Alert" />
          <span className="viz-legend-item">
            <svg width="16" height="10" aria-hidden="true">
              <rect
                x="2"
                y="1"
                width="12"
                height="8"
                fill="none"
                stroke="var(--text-muted)"
                strokeWidth="1.5"
              />
            </svg>
            ✓ acknowledged
          </span>
          {events.length > 0 && (
            <LegendItem
              color="var(--text-primary)"
              dashed
              label="◆ known incident (ground truth)"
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
        const bottom = M.top + lanes.length * ROW_H;
        const right = w - M.right;
        return (
          <>
            <svg width={w} height={height} onMouseLeave={() => setTip(null)}>
              {lanes.map((lane, r) => {
                const y0 = M.top + r * ROW_H;
                const sel = lane.key !== '' && lane.key === selectedSensor;
                return (
                  <g key={lane.key || '__asset'}>
                    <rect
                      x={0}
                      y={y0}
                      width={w}
                      height={ROW_H}
                      className={sel ? 'viz-lane-bg' : r % 2 ? 'viz-lane-alt' : 'viz-lane-plain'}
                    />
                    <text
                      x={M.left - 6}
                      y={y0 + ROW_H / 2}
                      dy="0.32em"
                      textAnchor="end"
                      className={`viz-row-label${lane.key ? ' mono' : ''}`}
                    >
                      {lane.label}
                    </text>
                    {lane.episodes.map((e) => {
                      const xs = x(Date.parse(e.start));
                      const open = !e.end;
                      const xe = open ? right : x(Date.parse(e.end!));
                      const bw = Math.max(4, xe - xs);
                      const color =
                        e.level === 'ALERT' ? 'var(--status-critical)' : 'var(--status-warning)';
                      const isSel = e.id === selectedId;
                      return (
                        <g
                          key={e.id}
                          className={`viz-episode${onSelectEpisode ? ' is-clickable' : ''}${isSel ? ' is-selected' : ''}`}
                          role={onSelectEpisode ? 'button' : undefined}
                          tabIndex={onSelectEpisode ? 0 : undefined}
                          aria-label={`${lane.label}: ${e.level.toLowerCase()} ${e.title} from ${fmtDate(e.start)}${open ? ', still active' : ` to ${fmtDate(e.end!)}`}${e.acknowledged ? ', acknowledged' : ''}`}
                          onClick={onSelectEpisode ? () => onSelectEpisode(e) : undefined}
                          onKeyDown={
                            onSelectEpisode
                              ? (ev) => {
                                  if (ev.key === 'Enter' || ev.key === ' ') {
                                    ev.preventDefault();
                                    onSelectEpisode(e);
                                  }
                                }
                              : undefined
                          }
                          onMouseMove={() =>
                            setTip({
                              x: xs + bw / 2,
                              y: y0,
                              content: (
                                <>
                                  <strong>
                                    {e.level === 'ALERT' ? '● Alert' : '▲ Watch'} · {lane.label}
                                  </strong>
                                  <div>{e.title}</div>
                                  <div className="muted">
                                    {SOURCE_LABEL[e.source] ?? e.source} · {fmtDate(e.start)} →{' '}
                                    {open ? 'active' : fmtDate(e.end!)}
                                  </div>
                                  {e.reasons?.slice(0, 2).map((rsn) => (
                                    <div key={rsn} className="muted">
                                      {rsn}
                                    </div>
                                  ))}
                                  <div className="muted">
                                    {e.acknowledged
                                      ? `✓ acknowledged${e.acknowledged_by ? ` by ${e.acknowledged_by}` : ''}`
                                      : 'not acknowledged'}
                                  </div>
                                  {e.acknowledged && e.acknowledgement_note && (
                                    <div className="viz-ack-note">“{e.acknowledgement_note}”</div>
                                  )}
                                  {e.verdict && (
                                    <div>{verdictText(e.verdict, e.verdict_by, e.verdict_at)}</div>
                                  )}
                                </>
                              ),
                            })
                          }
                        >
                          <rect
                            x={xs}
                            y={y0 + 4}
                            width={bw}
                            height={ROW_H - 8}
                            rx={3}
                            fill={e.acknowledged ? 'var(--surface-1)' : color}
                            stroke={color}
                            strokeWidth={e.acknowledged ? 1.8 : isSel ? 2.5 : 0}
                            fillOpacity={e.acknowledged ? 1 : 0.9}
                          />
                          {!e.acknowledged && bw >= 12 && (
                            <LevelGlyph level={e.level} x={xs + 8} y={y0 + ROW_H / 2} />
                          )}
                          {e.acknowledged && bw >= 12 && (
                            <text x={xs + 4} y={y0 + ROW_H / 2} dy="0.32em" className="viz-ack">
                              ✓
                            </text>
                          )}
                          {open && (
                            <path
                              d={`M${right - 1},${y0 + 4} L${right + 6},${y0 + ROW_H / 2} L${right - 1},${y0 + ROW_H - 4} z`}
                              fill={color}
                            />
                          )}
                          {isSel && (
                            <rect
                              x={xs - 2}
                              y={y0 + 2}
                              width={bw + 4}
                              height={ROW_H - 4}
                              rx={4}
                              className="viz-sel-ring"
                            />
                          )}
                        </g>
                      );
                    })}
                  </g>
                );
              })}
              {events.map((ev) => {
                const px = x(Date.parse(ev.start));
                return (
                  <g
                    key={ev.event_id}
                    className="viz-event"
                    onMouseMove={() =>
                      setTip({
                        x: px,
                        y: M.top,
                        content: (
                          <>
                            <strong>◆ Known incident {ev.event_id}</strong>
                            <div>{ev.description}</div>
                            <div className="muted">
                              {ev.category.replace(/_/g, ' ')} · {fmtDate(ev.start)}
                            </div>
                            {ev.sensors.length > 0 && (
                              <div className="muted">affects {ev.sensors.join(', ')}</div>
                            )}
                          </>
                        ),
                      })
                    }
                  >
                    <line x1={px} x2={px} y1={M.top - 6} y2={bottom} />
                    <path d={`M${px},${M.top - 12} l5,5 l-5,5 l-5,-5 z`} />
                    <rect
                      x={px - 6}
                      y={M.top - 12}
                      width={12}
                      height={bottom - M.top + 12}
                      fill="transparent"
                    />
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
                x1={right}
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
