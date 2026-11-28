import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import { useAlerts } from '../../api/hooks/analytics';
import { useReadings } from '../../api/hooks/sensors';
import type { Driver, Sensor, Timeline } from '../../api/types';
import { DRIVER_LABEL, DRIVER_UNIT, initialDriver, saveDriver } from '../workspace/timebarModel';
import { replayBounds, useWorkspace } from '../workspace/workspaceStore';
import {
  adjacentEvent,
  advance,
  alignDaily,
  dayText,
  fmtVal,
  replayEvents,
  type ReplayEvent,
} from './replayModel';
import { TrackCanvas } from './TrackCanvas';
import './replay.css';

/** Days advanced per second at 1×. */
export const DAYS_PER_SECOND = 6;
const SPEEDS = [1, 4, 16] as const;
const LEVEL_ICON: Record<ReplayEvent['level'], string> = {
  ALERT: '●',
  WATCH: '▲',
  INCIDENT: '◆',
};
const LEVEL_TEXT: Record<ReplayEvent['level'], string> = {
  ALERT: 'Alert',
  WATCH: 'Watch',
  INCIDENT: 'Incident',
};

function Icon({ d }: { d: string }) {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
      <path d={d} fill="currentColor" />
    </svg>
  );
}
const ICON = {
  play: 'M4 2.5v11l9.5-5.5z',
  pause: 'M3.5 2.5h3.2v11H3.5zM9.3 2.5h3.2v11H9.3z',
  back: 'M3 3h1.8v10H3zM13.5 3v10L6 8z',
  fwd: 'M11.2 3H13v10h-1.8zM2.5 3v10L10 8z',
  start: 'M2.5 3h1.8v10H2.5zM14 3v10L5 8z',
  prevEv: 'M7.5 3v10L1 8zM15 3v10L8.5 8z',
  nextEv: 'M8.5 3v10L15 8zM1 3v10L7.5 8z',
};

/**
 * Replay (simulation) as its own panel, opened explicitly from the mode switch. Play/pause,
 * step, speed, loop, date range, a jump list of alerts and incidents, a small chart synced
 * to the 3D date and "Back to now". Playback writes only the store's day index; the date
 * readout, slider and chart cursor are painted imperatively, so React does not re-render
 * per frame (the Cesium layers subscribe to the store themselves).
 */
export function ReplayPanel({
  assetId,
  timeline,
  sensors = [],
  selected = null,
  driverSensors = {},
  onExit,
  onCommitDay,
  onSelectSensor,
}: {
  assetId: string;
  timeline: Timeline;
  sensors?: Sensor[];
  selected?: Sensor | null;
  driverSensors?: Partial<Record<Driver, string>>;
  /** "Back to now": leave Replay and restore the current state. */
  onExit: () => void;
  /** Called when the shown day settles (paused / jumped), for the shareable URL. */
  onCommitDay?: (iso: string) => void;
  onSelectSensor?: (code: string) => void;
}) {
  const dayCount = useWorkspace((s) => s.dayCount);
  const playing = useWorkspace((s) => s.playing);
  const speed = useWorkspace((s) => s.speed);
  const loop = useWorkspace((s) => s.loop);
  const range = useWorkspace((s) => s.replayRange);
  const [a, b] = replayBounds({ replayRange: range, dayCount });
  const st = useWorkspace.getState;
  const ts = timeline.timestamps;

  // ------------------------------------------------ driver + sensor lines
  const available = useMemo(() => Object.keys(timeline.drivers) as Driver[], [timeline]);
  const [driver, setDriver] = useState<Driver | undefined>(() => initialDriver(assetId, available));
  useEffect(() => setDriver(initialDriver(assetId, available)), [assetId, available]);
  const unitOf = (d: Driver) =>
    sensors.find((s) => s.code === driverSensors[d])?.unit || DRIVER_UNIT[d];
  const driverUnit = driver ? unitOf(driver) : '';
  const driverAll = useMemo(
    () => (driver ? (timeline.drivers[driver] ?? []) : []),
    [timeline, driver],
  );
  const [sensorMode, setSensorMode] = useState<'reading' | 'residual'>('reading');
  const readings = useReadings(assetId, selected?.code);
  const residual = selected ? timeline.residual_z[selected.code] : undefined;
  const mode = sensorMode === 'residual' && residual ? 'residual' : 'reading';
  const sensorAll = useMemo(() => {
    if (!selected) return [];
    if (mode === 'residual') return residual ?? [];
    return alignDaily(ts, readings.data);
  }, [selected, mode, residual, ts, readings.data]);
  const sensorUnit = mode === 'residual' ? 'σ' : (selected?.unit ?? '');
  const driverSlice = useMemo(() => driverAll.slice(a, b + 1), [driverAll, a, b]);
  const sensorSlice = useMemo(() => sensorAll.slice(a, b + 1), [sensorAll, a, b]);

  // ------------------------------------------------ events (jump list)
  const alerts = useAlerts(assetId);
  const [mineOnly, setMineOnly] = useState(false);
  const events = useMemo(
    () =>
      replayEvents(
        ts,
        alerts.data?.episodes ?? [],
        alerts.data?.events ?? [],
        mineOnly && selected ? selected.code : null,
      ),
    [ts, alerts.data, mineOnly, selected],
  );
  const inRange = useMemo(() => events.filter((e) => e.day >= a && e.day <= b), [events, a, b]);
  const [activeKey, setActiveKey] = useState<string | null>(null);
  const current =
    activeKey && inRange.some((e) => e.key === activeKey) ? activeKey : (inRange[0]?.key ?? null);
  const evRefs = useRef(new Map<string, HTMLButtonElement>());
  const listHintId = useId();

  const jumpDay = (i: number) => {
    st().setPlaying(false);
    st().setDay(i);
  };
  const jumpEvent = (e: ReplayEvent) => {
    jumpDay(e.day);
    if (e.sensor && onSelectSensor) onSelectSensor(e.sensor);
  };
  const onListKey = (e: KeyboardEvent) => {
    const n = inRange.length;
    if (!n || !current) return;
    const i = inRange.findIndex((x) => x.key === current);
    let j = i;
    if (e.key === 'ArrowDown' || e.key === 'ArrowRight') j = Math.min(n - 1, i + 1);
    else if (e.key === 'ArrowUp' || e.key === 'ArrowLeft') j = Math.max(0, i - 1);
    else if (e.key === 'Home') j = 0;
    else if (e.key === 'End') j = n - 1;
    else return;
    e.preventDefault();
    const key = inRange[j]!.key;
    setActiveKey(key);
    evRefs.current.get(key)?.focus();
  };

  // ------------------------------------------------ imperative paint (no React per frame)
  const cursorRef = useRef<HTMLDivElement>(null);
  const sliderRef = useRef<HTMLInputElement>(null);
  const dateRef = useRef<HTMLElement>(null);
  const driverValRef = useRef<HTMLElement>(null);
  const sensorValRef = useRef<HTMLElement>(null);
  const live = useRef({ ts, a, b, driverAll, driverUnit, sensorAll, sensorUnit });
  live.current = { ts, a, b, driverAll, driverUnit, sensorAll, sensorUnit };
  const paint = useRef<(i: number) => void>(() => undefined);
  paint.current = (i: number) => {
    const L = live.current;
    const pct = L.b > L.a ? ((i - L.a) / (L.b - L.a)) * 100 : 100;
    if (cursorRef.current) cursorRef.current.style.left = `${Math.min(100, Math.max(0, pct))}%`;
    const iso = L.ts[i];
    if (sliderRef.current) {
      if (Number(sliderRef.current.value) !== i) sliderRef.current.value = String(i);
      sliderRef.current.setAttribute('aria-valuetext', dayText(iso));
    }
    if (dateRef.current) dateRef.current.textContent = dayText(iso);
    if (driverValRef.current)
      driverValRef.current.textContent = fmtVal(L.driverAll[i], L.driverUnit);
    if (sensorValRef.current)
      sensorValRef.current.textContent = fmtVal(L.sensorAll[i], L.sensorUnit);
  };
  useEffect(() => {
    paint.current(st().dayIndex);
  });
  useEffect(() => {
    let raf = 0;
    const unsub = useWorkspace.subscribe((s, prev) => {
      if (s.dayIndex === prev.dayIndex || raf) return;
      raf = requestAnimationFrame(() => {
        raf = 0;
        paint.current(useWorkspace.getState().dayIndex);
      });
    });
    return () => {
      unsub();
      cancelAnimationFrame(raf);
    };
  }, []);

  // Commit the settled day to the URL (never while playing).
  const commit = useRef(onCommitDay);
  commit.current = onCommitDay;
  useEffect(() => {
    let timer = 0;
    const unsub = useWorkspace.subscribe((s, prev) => {
      if (s.playing || (s.dayIndex === prev.dayIndex && s.playing === prev.playing)) return;
      window.clearTimeout(timer);
      timer = window.setTimeout(() => {
        const iso = live.current.ts[useWorkspace.getState().dayIndex];
        if (iso && !useWorkspace.getState().playing) commit.current?.(iso);
      }, 250);
    });
    return () => {
      unsub();
      window.clearTimeout(timer);
    };
  }, []);

  // Keep the shown day inside the range.
  useEffect(() => {
    const d = st().dayIndex;
    if (d < a || d > b) st().setDay(Math.min(b, Math.max(a, d)));
  }, [a, b, st]);

  // ------------------------------------------------ playback
  useEffect(() => {
    if (!playing) return;
    let raf = 0;
    let last = performance.now();
    let acc = st().dayIndex;
    if (acc >= b || acc < a) acc = a;
    st().setDay(acc);
    const step = (now: number) => {
      const s = st();
      const r = advance(
        acc,
        (Math.max(0, now - last) / 1000) * DAYS_PER_SECOND * s.speed,
        a,
        b,
        s.loop,
      );
      last = now;
      acc = r.pos;
      s.setDay(Math.floor(acc));
      if (!r.playing) {
        s.setPlaying(false);
        return;
      }
      raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [playing, a, b, st]);

  // Space toggles play when the panel (not a text field) has focus.
  const onPanelKey = (e: KeyboardEvent) => {
    const tag = (e.target as HTMLElement).tagName;
    if (e.key === ' ' && tag !== 'INPUT' && tag !== 'SELECT' && tag !== 'BUTTON') {
      e.preventDefault();
      st().setPlaying(!st().playing);
    }
  };

  if (!dayCount) return <p className="muted">No time series for this asset yet.</p>;

  const step = (d: number) => jumpDay(Math.min(b, Math.max(a, st().dayIndex + d)));
  const eventStep = (dir: 1 | -1) => {
    const e = adjacentEvent(inRange, st().dayIndex, dir);
    if (e) jumpEvent(e);
  };
  const setRangeDates = (from: string, to: string) => {
    const idx = (iso: string, fallback: number) => {
      if (!iso) return fallback;
      const t = Date.parse(`${iso}T00:00:00Z`);
      let best = fallback;
      let bestD = Infinity;
      ts.forEach((x, i) => {
        const dd = Math.abs(Date.parse(x) - t);
        if (dd < bestD) {
          bestD = dd;
          best = i;
        }
      });
      return best;
    };
    st().setReplayRange([idx(from, 0), idx(to, dayCount - 1)]);
  };
  const preset = (days: number | null) =>
    st().setReplayRange(days === null ? null : [Math.max(0, dayCount - 1 - days), dayCount - 1]);

  return (
    <section
      className="replay-panel"
      aria-label="Replay"
      onKeyDown={onPanelKey}
      data-testid="replay-panel"
    >
      <header className="rp-head">
        <div>
          <h2>Replay</h2>
          <p className="rp-sub">The 3D model replays the selected period.</p>
        </div>
        <button type="button" className="btn" onClick={onExit}>
          <Icon d="M8 1.5a6.5 6.5 0 1 0 6.5 6.5h-1.6A4.9 4.9 0 1 1 8 3.1V5l3-2.6L8 0z" />
          Back to now
        </button>
      </header>

      <div className="rp-date" aria-live="off">
        <span className="rp-caption">Date shown in 3D</span>
        <strong ref={dateRef} className="mono">
          —
        </strong>
      </div>

      <div className="rp-transport" role="group" aria-label="Playback">
        <button
          type="button"
          className="btn btn-icon"
          aria-label="Go to range start"
          onClick={() => jumpDay(a)}
        >
          <Icon d={ICON.start} />
        </button>
        <button
          type="button"
          className="btn btn-icon"
          aria-label="Previous event"
          disabled={!inRange.length}
          onClick={() => eventStep(-1)}
        >
          <Icon d={ICON.prevEv} />
        </button>
        <button
          type="button"
          className="btn btn-icon"
          aria-label="Step back one day"
          onClick={() => step(-1)}
        >
          <Icon d={ICON.back} />
        </button>
        <button
          type="button"
          className="btn btn-primary rp-play"
          aria-label={playing ? 'Pause' : 'Play'}
          onClick={() => st().setPlaying(!playing)}
        >
          <Icon d={playing ? ICON.pause : ICON.play} />
          {playing ? 'Pause' : 'Play'}
        </button>
        <button
          type="button"
          className="btn btn-icon"
          aria-label="Step forward one day"
          onClick={() => step(1)}
        >
          <Icon d={ICON.fwd} />
        </button>
        <button
          type="button"
          className="btn btn-icon"
          aria-label="Next event"
          disabled={!inRange.length}
          onClick={() => eventStep(1)}
        >
          <Icon d={ICON.nextEv} />
        </button>
      </div>

      <div className="rp-options">
        <span className="seg" role="group" aria-label="Playback speed">
          {SPEEDS.map((s) => (
            <button
              key={s}
              type="button"
              className="btn"
              aria-pressed={speed === s}
              onClick={() => st().setSpeed(s)}
            >
              {s}×
            </button>
          ))}
        </span>
        <span className="seg" role="group" aria-label="At the end">
          <button
            type="button"
            className="btn"
            aria-pressed={loop}
            onClick={() => st().setLoop(true)}
          >
            Loop
          </button>
          <button
            type="button"
            className="btn"
            aria-pressed={!loop}
            onClick={() => st().setLoop(false)}
          >
            Stop at end
          </button>
        </span>
      </div>

      <div className="rp-plot">
        <TrackCanvas driver={driverSlice} sensor={sensorSlice} />
        <div ref={cursorRef} className="rp-cursor" aria-hidden="true" />
        {inRange.map((e) => (
          <span
            key={e.key}
            className={`rp-tick is-${e.level}`}
            style={{ left: `${b > a ? ((e.day - a) / (b - a)) * 100 : 0}%` }}
            aria-hidden="true"
          />
        ))}
        <input
          ref={sliderRef}
          type="range"
          className="rp-slider"
          min={a}
          max={b}
          step={1}
          defaultValue={st().dayIndex}
          aria-label="Date shown in 3D"
          onChange={(e) => jumpDay(Number(e.target.value))}
        />
      </div>
      <div className="rp-axis small">
        <span className="mono">{ts[a]?.slice(0, 10)}</span>
        <span className="mono">{ts[b]?.slice(0, 10)}</span>
      </div>

      <div className="rp-readouts">
        <div className="rp-readout">
          <label className="rp-caption" htmlFor="rp-driver">
            <span className="rp-swatch is-driver" aria-hidden="true" />
            Driver line
          </label>
          <span className="rp-pair">
            <select
              id="rp-driver"
              className="input"
              value={driver ?? ''}
              disabled={!available.length}
              onChange={(e) => {
                const d = e.target.value as Driver;
                setDriver(d);
                saveDriver(assetId, d);
              }}
            >
              {available.length === 0 && <option value="">No drivers</option>}
              {available.map((d) => (
                <option key={d} value={d}>
                  {DRIVER_LABEL[d]} ({unitOf(d)})
                </option>
              ))}
            </select>
            <b ref={driverValRef} className="mono" data-testid="rp-driver-value">
              —
            </b>
          </span>
        </div>
        {selected ? (
          <div className="rp-readout">
            <span className="rp-caption">
              <span className="rp-swatch is-sensor" aria-hidden="true" />
              {selected.code}
            </span>
            <span className="rp-pair">
              {residual && selected.role === 'response' && (
                <span className="seg" role="group" aria-label={`${selected.code} line`}>
                  <button
                    type="button"
                    className="btn"
                    aria-pressed={mode === 'reading'}
                    onClick={() => setSensorMode('reading')}
                  >
                    Reading
                  </button>
                  <button
                    type="button"
                    className="btn"
                    aria-pressed={mode === 'residual'}
                    onClick={() => setSensorMode('residual')}
                    title="Residual = reading minus the load-based expectation, in standard deviations"
                  >
                    Residual
                  </button>
                </span>
              )}
              <b ref={sensorValRef} className="mono">
                —
              </b>
            </span>
          </div>
        ) : (
          <p className="rp-hint">Click an instrument in 3D to add its line to this chart.</p>
        )}
      </div>

      <details className="rp-range">
        <summary>
          Period: <span className="mono">{ts[a]?.slice(0, 10)}</span> –{' '}
          <span className="mono">{ts[b]?.slice(0, 10)}</span>
        </summary>
        <div className="rp-range-body">
          <span className="seg" role="group" aria-label="Period presets">
            <button type="button" className="btn" onClick={() => preset(90)}>
              Last 90 d
            </button>
            <button type="button" className="btn" onClick={() => preset(365)}>
              Last year
            </button>
            <button
              type="button"
              className="btn"
              aria-pressed={!range}
              onClick={() => preset(null)}
            >
              All
            </button>
          </span>
          <div className="rp-range-dates">
            <label className="field">
              <span>From</span>
              <input
                type="date"
                className="input"
                min={ts[0]?.slice(0, 10)}
                max={ts[dayCount - 1]?.slice(0, 10)}
                value={ts[a]?.slice(0, 10) ?? ''}
                onChange={(e) => setRangeDates(e.target.value, ts[b]?.slice(0, 10) ?? '')}
              />
            </label>
            <label className="field">
              <span>To</span>
              <input
                type="date"
                className="input"
                min={ts[0]?.slice(0, 10)}
                max={ts[dayCount - 1]?.slice(0, 10)}
                value={ts[b]?.slice(0, 10) ?? ''}
                onChange={(e) => setRangeDates(ts[a]?.slice(0, 10) ?? '', e.target.value)}
              />
            </label>
          </div>
        </div>
      </details>

      <section className="rp-events" aria-labelledby="rp-events-h">
        <div className="rp-events-head">
          <h3 id="rp-events-h">Alerts and incidents ({inRange.length})</h3>
          {selected && (
            <label className="inline-field small">
              <input
                type="checkbox"
                checked={mineOnly}
                onChange={(e) => setMineOnly(e.target.checked)}
              />
              Only {selected.code}
            </label>
          )}
        </div>
        <span id={listHintId} className="visually-hidden">
          Up and down arrow keys move between events, Home and End jump to the first and last, Enter
          shows the date in 3D.
        </span>
        {alerts.isPending ? (
          <p className="muted small" role="status">
            Loading alerts…
          </p>
        ) : inRange.length === 0 ? (
          <p className="muted small">No alerts or incidents in this period.</p>
        ) : (
          <div
            className="rp-event-list"
            role="toolbar"
            aria-orientation="vertical"
            aria-label="Jump to an alert or incident"
            aria-describedby={listHintId}
            onKeyDown={onListKey}
          >
            {inRange.map((e) => (
              <button
                key={e.key}
                ref={(el) => {
                  if (el) evRefs.current.set(e.key, el);
                  else evRefs.current.delete(e.key);
                }}
                type="button"
                className={`rp-event is-${e.level}`}
                tabIndex={e.key === current ? 0 : -1}
                onFocus={() => setActiveKey(e.key)}
                aria-label={e.label}
                title={`${LEVEL_TEXT[e.level]} · ${e.sensor ?? 'asset'} · ${e.title} · ${e.start.slice(0, 10)}`}
                onClick={() => jumpEvent(e)}
              >
                <span className="rp-event-level">
                  <span aria-hidden="true">{LEVEL_ICON[e.level]}</span> {LEVEL_TEXT[e.level]}
                </span>
                <span className="rp-event-title">
                  {e.sensor && <b className="mono">{e.sensor} </b>}
                  {e.title}
                </span>
                <span className="rp-event-date mono">{e.start.slice(0, 10)}</span>
              </button>
            ))}
          </div>
        )}
      </section>
    </section>
  );
}
