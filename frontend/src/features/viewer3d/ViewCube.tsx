import { useEffect, useRef } from 'react';
import { useWorkspace, type ViewPreset } from '../workspace/workspaceStore';
import { cameraBus, projectAxes } from './inspection';

const R = 30; // axis length in px
const C = 40; // centre

const AXES = [
  {
    k: 'e' as const,
    label: 'E',
    name: 'east (x)',
    color: '#d03b3b',
    preset: 'right' as ViewPreset,
  },
  {
    k: 'n' as const,
    label: 'N',
    name: 'north (y)',
    color: '#0ca30c',
    preset: 'back' as ViewPreset,
  },
  { k: 'u' as const, label: 'U', name: 'up (z)', color: '#2a78d6', preset: 'top' as ViewPreset },
];

const PRESETS: { p: ViewPreset; label: string; title: string }[] = [
  { p: 'top', label: 'Top', title: 'Look straight down (plan view)' },
  { p: 'front', label: 'Front', title: 'From the south, looking north' },
  { p: 'right', label: 'Side', title: 'From the east, looking west' },
  { p: 'iso', label: 'Iso', title: 'Isometric view from the south-west' },
  { p: 'bottom', label: 'Below', title: 'Look up from underground' },
  { p: 'reset', label: 'Reset', title: 'Fit the whole asset' },
];

/**
 * Axis gizmo (E red, N green, U blue) synced to the camera via cameraBus - updated
 * imperatively, never through React state - plus view preset buttons. Clicking an axis tip
 * looks along that axis (E: from east, N: from north, U: from above).
 */
export function ViewCube() {
  const lines = useRef<Record<string, SVGLineElement | null>>({});
  const tips = useRef<Record<string, SVGGElement | null>>({});
  const requestView = useWorkspace((s) => s.requestView);

  useEffect(
    () =>
      cameraBus.subscribe((pose) => {
        const p = projectAxes(pose);
        for (const a of AXES) {
          const v = p[a.k];
          const x = C + v.x * R;
          const y = C + v.y * R;
          lines.current[a.k]?.setAttribute('x2', x.toFixed(1));
          lines.current[a.k]?.setAttribute('y2', y.toFixed(1));
          const g = tips.current[a.k];
          if (g) {
            g.setAttribute('transform', `translate(${x.toFixed(1)},${y.toFixed(1)})`);
            // Axes pointing away from the viewer are drawn faded.
            g.style.opacity = v.depth > 0.35 ? '0.55' : '1';
          }
        }
      }),
    [],
  );

  return (
    <div className="viewcube" role="group" aria-label="View orientation">
      <svg width={C * 2} height={C * 2} viewBox={`0 0 ${C * 2} ${C * 2}`}>
        <circle cx={C} cy={C} r={C - 2} className="viewcube-bg" />
        {AXES.map((a) => (
          <line
            key={a.k}
            ref={(el) => {
              lines.current[a.k] = el;
            }}
            x1={C}
            y1={C}
            x2={C}
            y2={C}
            stroke={a.color}
            strokeWidth={2.5}
            strokeLinecap="round"
          />
        ))}
        {AXES.map((a) => (
          <g
            key={a.k}
            ref={(el) => {
              tips.current[a.k] = el;
            }}
            className="viewcube-tip"
            role="button"
            tabIndex={0}
            aria-label={`Look along the ${a.name} axis`}
            onClick={() => requestView(a.preset)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                requestView(a.preset);
              }
            }}
          >
            <circle r={9} fill={a.color} />
            <text dy="0.35em" textAnchor="middle">
              {a.label}
            </text>
          </g>
        ))}
      </svg>
      <div className="viewcube-presets">
        {PRESETS.map((x) => (
          <button
            key={x.p}
            type="button"
            className="btn viewcube-btn"
            title={x.title}
            onClick={() => requestView(x.p)}
          >
            {x.label}
          </button>
        ))}
      </div>
    </div>
  );
}
