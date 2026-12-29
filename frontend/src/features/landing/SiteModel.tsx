import { useEffect, useRef, type PointerEvent } from 'react';
import data from './sites.json';
import { useScroll } from './useScroll';

/**
 * A site as a stacked contour model: horizontal slices seen in axonometric projection.
 * Every slice is one closed path, so the 3D view is an affine transform per slice painted
 * bottom to top on a 2D canvas; no 3D library and nothing drawn while it rests.
 * Slices come from scripts/build_site_contours.py.
 */
export type SiteKind = keyof typeof data;

interface Slice {
  z: number;
  d: string;
  water?: boolean;
}

const INK = '#2456c8';
const PIN = '#14233f';
const REST_TURN = -0.5; // radians
const slicesOf = (kind: SiteKind): Slice[] => data[kind].layers;

const paths = new Map<SiteKind, Path2D[]>();
function pathsOf(kind: SiteKind) {
  let p = paths.get(kind);
  if (!p) paths.set(kind, (p = slicesOf(kind).map((s) => new Path2D(s.d))));
  return p;
}

/** `rise`: 0 = the flat map seen from above, 1 = the raised model. */
function draw(ctx: CanvasRenderingContext2D, kind: SiteKind, rise: number, userTurn: number) {
  const { width, height } = ctx.canvas;
  const site = data[kind];
  const slices = slicesOf(kind);
  const tilt = 1.45 - 0.82 * rise;
  const turn = REST_TURN * rise + userTurn;
  const [sin, cos] = [Math.sin(tilt), Math.cos(tilt)];
  // Fits at any heading: the sheet's diagonal across, diagonal plus lift down.
  const diagonal = Math.hypot(1000, site.height);
  const down = diagonal * Math.sin(0.63) * 0.94 + site.lift * Math.cos(0.63);
  const s = Math.min(width / (diagonal * 1.02), height / down);
  const a = s * Math.cos(turn);
  const b = s * Math.sin(turn) * sin;
  const c = -s * Math.sin(turn);
  const d = s * Math.cos(turn) * sin;
  const ox = width / 2 - a * 500 - c * (site.height / 2);
  const oy = height / 2 - b * 500 - d * (site.height / 2) + (site.lift * s * cos * rise) / 2;
  const lift = s * cos * rise;
  const px = Math.max(1, width / 900);

  const place = (path: Path2D, dx: number, dy: number) => {
    const out = new Path2D();
    out.addPath(path, new DOMMatrix([a, b, c, d, ox + dx, oy + dy]));
    return out;
  };

  ctx.clearRect(0, 0, width, height);
  ctx.lineJoin = 'round';
  let below: Path2D | null = null;
  pathsOf(kind).forEach((path, i) => {
    const slice = slices[i]!;
    const y = -slice.z * lift;
    const face = place(path, 0, y);
    if (slice.water) {
      ctx.fillStyle = 'rgba(79, 124, 255, 0.34)';
      ctx.fill(face, 'evenodd');
    } else {
      if (below) {
        ctx.save();
        ctx.clip(below, 'evenodd');
        ctx.fillStyle = `rgba(20, 35, 63, ${0.13 * rise})`;
        ctx.fill(place(path, 9 * lift, y + 13 * lift), 'evenodd');
        ctx.restore();
      }
      ctx.fillStyle = '#b4c7ee'; // the card's cut edge
      ctx.fill(place(path, 0, y + 5 * lift), 'evenodd');
      const t = i / slices.length;
      ctx.fillStyle = `rgb(${222 + 33 * t}, ${231 + 24 * t}, ${248 + 7 * t})`;
      ctx.fill(face, 'evenodd');
      below = face;
    }
    ctx.strokeStyle = INK;
    ctx.lineWidth = px;
    ctx.stroke(face);
  });

  // Instruments stay visible through the ground, as in the app's X-ray view.
  ctx.strokeStyle = PIN;
  ctx.fillStyle = PIN;
  for (const [x = 0, y = 0, z = 0] of site.pins) {
    const sx = a * x + c * y + ox;
    const sy = b * x + d * y + oy - z * lift;
    const top = sy - 26 * s * rise;
    ctx.beginPath();
    ctx.moveTo(sx, sy);
    ctx.lineTo(sx, top);
    ctx.stroke();
    ctx.beginPath();
    ctx.arc(sx, top, Math.max(2, 5.5 * s), 0, 2 * Math.PI);
    ctx.fill();
  }
}

export function SiteModel({ kind, label }: { kind: SiteKind; label: string }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const wake = useRef<() => void>(() => undefined);
  // `aim` is what the visitor asked for (scroll, choice, drag); `now` eases towards it.
  const aim = useRef({ kind, rise: 0, turn: 0 });
  const drag = useRef<number | null>(null);

  useEffect(() => {
    const el = canvas.current;
    const ctx = el?.getContext('2d');
    if (!el || !ctx) return;
    const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const now = { kind: aim.current.kind, rise: 0, turn: 0 };
    let frame = 0;
    let last = 0;
    const step = (t: number) => {
      const dt = Math.min(0.05, last ? (t - last) / 1000 : 1 / 60);
      last = t;
      const to = aim.current;
      if (reduce) Object.assign(now, to, { rise: 1 });
      // A new site: fold the old one flat, swap, raise the new one.
      const swapping = now.kind !== to.kind;
      const rise = swapping ? 0 : reduce ? 1 : to.rise;
      const ease = reduce ? 1 : 1 - Math.exp(-dt * (swapping ? 14 : 6));
      now.rise += (rise - now.rise) * ease;
      now.turn += (to.turn - now.turn) * (reduce ? 1 : 1 - Math.exp(-dt * 12));
      if (swapping && now.rise < 0.03) now.kind = to.kind;
      const moving =
        now.kind !== to.kind ||
        Math.abs(rise - now.rise) > 0.001 ||
        Math.abs(to.turn - now.turn) > 0.001;
      if (!moving) Object.assign(now, { rise, turn: to.turn });
      draw(ctx, now.kind, now.rise, now.turn);
      frame = moving ? requestAnimationFrame(step) : 0;
    };
    wake.current = () => {
      if (frame) return;
      last = 0;
      frame = requestAnimationFrame(step);
    };
    const observer = new ResizeObserver(() => {
      const ratio = Math.min(window.devicePixelRatio || 1, 2);
      el.width = Math.max(1, Math.round(el.clientWidth * ratio));
      el.height = Math.max(1, Math.round(el.clientHeight * ratio));
      wake.current();
    });
    observer.observe(el);
    return () => {
      observer.disconnect();
      cancelAnimationFrame(frame);
      wake.current = () => undefined;
    };
  }, []);

  useEffect(() => {
    aim.current.kind = kind;
    wake.current();
  }, [kind]);

  useScroll(() => {
    const box = canvas.current?.getBoundingClientRect();
    if (!box) return;
    // Rises while its middle travels from the bottom edge to 60 % of the window.
    const middle = (box.top + box.height / 2) / window.innerHeight;
    aim.current.rise = Math.min(1, Math.max(0, (1 - middle) / 0.4));
    wake.current();
  });

  const turnBy = (radians: number) => {
    aim.current.turn += radians;
    wake.current();
  };
  const onMove = (e: PointerEvent) => {
    if (drag.current === null) return;
    turnBy((drag.current - e.clientX) / 220);
    drag.current = e.clientX;
  };
  const endDrag = () => {
    drag.current = null;
  };

  return (
    <div className="site-model">
      <canvas
        ref={canvas}
        role="img"
        aria-label={label}
        onPointerDown={(e) => {
          drag.current = e.clientX;
          e.currentTarget.setPointerCapture(e.pointerId);
        }}
        onPointerMove={onMove}
        onPointerUp={endDrag}
        onPointerCancel={endDrag}
      />
      <div className="site-model-turn">
        <button type="button" className="btn" onClick={() => turnBy(Math.PI / 4)}>
          Turn left
        </button>
        <button type="button" className="btn" onClick={() => turnBy(-Math.PI / 4)}>
          Turn right
        </button>
      </div>
    </div>
  );
}
