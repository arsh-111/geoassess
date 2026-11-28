import { useEffect, useRef } from 'react';
import { cssVar } from '../viewer3d/colors';

/**
 * Driver (+ optional sensor) lines drawn once per data/theme change on a canvas; never per
 * playback frame (the replay cursor is a DOM element moved imperatively on top).
 */
export function TrackCanvas({
  driver,
  sensor,
}: {
  driver: (number | null)[];
  sensor: (number | null)[];
}) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current;
    const ctx = canvas?.getContext?.('2d');
    if (!canvas || !ctx) return;
    const line = (values: (number | null)[], color: string, width: number, alpha: number) => {
      let min = Infinity;
      let max = -Infinity;
      let n = 0;
      for (const v of values) {
        if (v === null || !Number.isFinite(v)) continue;
        n += 1;
        if (v < min) min = v;
        if (v > max) max = v;
      }
      if (n < 2) return;
      const span = max - min || 1;
      const w = canvas.width;
      const h = canvas.height;
      ctx.globalAlpha = alpha;
      ctx.strokeStyle = color;
      ctx.lineWidth = width * devicePixelRatio;
      ctx.beginPath();
      let pen = false;
      values.forEach((v, i) => {
        if (v === null || !Number.isFinite(v)) {
          pen = false;
          return;
        }
        const x = (i / Math.max(1, values.length - 1)) * w;
        const y = h - ((v - min) / span) * (h - 6) - 3;
        if (pen) ctx.lineTo(x, y);
        else ctx.moveTo(x, y);
        pen = true;
      });
      ctx.stroke();
      ctx.globalAlpha = 1;
    };
    const draw = () => {
      canvas.width = canvas.clientWidth * devicePixelRatio;
      canvas.height = canvas.clientHeight * devicePixelRatio;
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      line(sensor, cssVar('--series-2', '#eb6834'), 1.5, 0.8);
      line(driver, cssVar('--accent', '#1f6feb'), 2, 0.9);
    };
    draw();
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(draw) : null;
    ro?.observe(canvas);
    window.addEventListener('sensorsense:theme', draw);
    return () => {
      ro?.disconnect();
      window.removeEventListener('sensorsense:theme', draw);
    };
  }, [driver, sensor]);
  return <canvas ref={ref} className="rp-canvas" aria-hidden="true" />;
}
