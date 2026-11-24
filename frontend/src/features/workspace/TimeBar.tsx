import { useEffect, useMemo, useRef } from 'react';
import type { Driver, Timeline } from '../../api/types';
import { cssVar } from '../viewer3d/colors';
import { useWorkspace } from './workspaceStore';

const DAYS_PER_SECOND = 6;
const DRIVER_LABEL: Record<Driver, string> = {
  rainfall: 'Rainfall',
  water_level: 'Water level',
  temperature: 'Temperature',
  excavation: 'Excavation',
  traffic: 'Traffic',
};

/** Driver sparkline drawn once per timeline/theme on a canvas; the day cursor is a CSS line. */
function Sparkline({ values }: { values: (number | null)[] }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current;
    const ctx = canvas?.getContext?.('2d');
    if (!canvas || !ctx) return;
    const draw = () => {
      const w = (canvas.width = canvas.clientWidth * devicePixelRatio);
      const h = (canvas.height = canvas.clientHeight * devicePixelRatio);
      ctx.clearRect(0, 0, w, h);
      const finite = values.filter((v): v is number => v !== null && Number.isFinite(v));
      if (finite.length < 2) return;
      const min = Math.min(...finite);
      const max = Math.max(...finite);
      const span = max - min || 1;
      ctx.strokeStyle = cssVar('--accent', '#1f6feb');
      ctx.lineWidth = 1.5 * devicePixelRatio;
      ctx.beginPath();
      let pen = false;
      values.forEach((v, i) => {
        if (v === null || !Number.isFinite(v)) {
          pen = false;
          return;
        }
        const x = (i / Math.max(1, values.length - 1)) * w;
        const y = h - ((v - min) / span) * (h - 4) - 2;
        if (pen) ctx.lineTo(x, y);
        else ctx.moveTo(x, y);
        pen = true;
      });
      ctx.stroke();
    };
    draw();
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(draw) : null;
    ro?.observe(canvas);
    window.addEventListener('sensorsense:theme', draw);
    return () => {
      ro?.disconnect();
      window.removeEventListener('sensorsense:theme', draw);
    };
  }, [values]);
  return <canvas ref={ref} className="sparkline" aria-hidden="true" />;
}

export function TimeBar({ timeline, driver }: { timeline: Timeline; driver: Driver | undefined }) {
  const dayIndex = useWorkspace((s) => s.dayIndex);
  const dayCount = useWorkspace((s) => s.dayCount);
  const playing = useWorkspace((s) => s.playing);
  const speed = useWorkspace((s) => s.speed);
  const { setDay, setPlaying, setSpeed } = useWorkspace.getState();

  // Playback: advance on animation frames; the store coalesces to whole days.
  useEffect(() => {
    if (!playing) return;
    let raf = 0;
    let last = performance.now();
    let acc = useWorkspace.getState().dayIndex;
    if (acc >= dayCount - 1) acc = 0;
    const step = (now: number) => {
      acc += ((now - last) / 1000) * DAYS_PER_SECOND * useWorkspace.getState().speed;
      last = now;
      if (acc >= dayCount - 1) {
        setDay(dayCount - 1);
        setPlaying(false);
        return;
      }
      setDay(acc);
      raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [playing, dayCount, setDay, setPlaying]);

  const driverValues = useMemo(
    () => (driver ? (timeline.drivers[driver] ?? []) : []),
    [timeline, driver],
  );
  const date = timeline.timestamps[dayIndex]?.slice(0, 10) ?? '—';
  const driverValue = driverValues[dayIndex];
  const pct = dayCount > 1 ? (dayIndex / (dayCount - 1)) * 100 : 100;

  if (!dayCount) return <div className="timebar muted">No time series for this asset yet.</div>;

  return (
    <div className="timebar">
      <button
        type="button"
        className="btn btn-icon"
        aria-label={playing ? 'Pause' : 'Play'}
        onClick={() => setPlaying(!playing)}
      >
        {playing ? (
          <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
            <path d="M3 2h3v10H3zM8 2h3v10H8z" fill="currentColor" />
          </svg>
        ) : (
          <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
            <path d="M3 1.5v11l9-5.5z" fill="currentColor" />
          </svg>
        )}
      </button>
      <label className="visually-hidden" htmlFor="speed">
        Playback speed
      </label>
      <select
        id="speed"
        className="input speed"
        value={speed}
        onChange={(e) => setSpeed(Number(e.target.value) as 1 | 4 | 16)}
      >
        <option value={1}>1×</option>
        <option value={4}>4×</option>
        <option value={16}>16×</option>
      </select>
      <div className="timebar-track">
        {driver && <Sparkline values={driverValues} />}
        <div className="timebar-cursor" style={{ left: `${pct}%` }} aria-hidden="true" />
        <input
          type="range"
          className="timebar-slider"
          min={0}
          max={dayCount - 1}
          step={1}
          value={dayIndex}
          aria-label="Selected date"
          aria-valuetext={date}
          onChange={(e) => setDay(Number(e.target.value))}
        />
      </div>
      <div className="timebar-readout">
        <strong className="mono">{date}</strong>
        {driver && (
          <span className="muted">
            {DRIVER_LABEL[driver]}{' '}
            {driverValue === null || driverValue === undefined ? '—' : driverValue.toFixed(1)}
          </span>
        )}
      </div>
    </div>
  );
}
