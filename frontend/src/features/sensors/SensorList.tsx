import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import { isOptimistic } from '../../api/hooks/sensors';
import { STATUS_ORDER, type Sensor, type TarpStatus } from '../../api/types';
import { SignalBadges } from '../../components/SignalBadges';
import { useWorkspace } from '../workspace/workspaceStore';

function fmt(v: number | null | undefined, unit: string) {
  if (v === null || v === undefined) return '—';
  return `${Math.abs(v) >= 100 ? v.toFixed(0) : v.toFixed(2)} ${unit}`;
}

/** Keyboard-navigable instrument list (listbox): arrows move, Enter selects, F flies to. */
export function SensorList({
  sensors,
  selectedCode,
  onSelect,
  design = {},
}: {
  /** Design (TARP) signal per code; undefined = still loading. */
  design?: Record<string, TarpStatus | null | undefined>;
  sensors: Sensor[];
  selectedCode: string | null;
  onSelect: (code: string) => void;
}) {
  const [filter, setFilter] = useState('');
  const flyTo = useWorkspace((s) => s.flyTo);
  const hoverCode = useWorkspace((s) => s.hover?.code ?? null);
  const sorted = useMemo(() => {
    const q = filter.trim().toLowerCase();
    return [...sensors]
      .filter(
        (s) =>
          !q ||
          s.code.toLowerCase().includes(q) ||
          s.kind.includes(q) ||
          s.zone.toLowerCase().includes(q),
      )
      .sort(
        (a, b) => STATUS_ORDER[a.status] - STATUS_ORDER[b.status] || a.code.localeCompare(b.code),
      );
  }, [sensors, filter]);
  const [active, setActive] = useState<string | null>(selectedCode);
  useEffect(() => setActive(selectedCode), [selectedCode]);
  const listRef = useRef<HTMLUListElement>(null);

  useEffect(() => {
    if (!active) return;
    listRef.current
      ?.querySelector<HTMLElement>(`[data-code="${CSS.escape(active)}"]`)
      ?.scrollIntoView?.({ block: 'nearest' });
  }, [active]);

  const onKey = (e: KeyboardEvent) => {
    const idx = sorted.findIndex((s) => s.code === active);
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const next =
        sorted[Math.min(sorted.length - 1, Math.max(0, idx + (e.key === 'ArrowDown' ? 1 : -1)))];
      if (next) setActive(next.code);
    } else if (e.key === 'Enter' && active) {
      e.preventDefault();
      onSelect(active);
    } else if ((e.key === 'f' || e.key === 'F') && active) {
      flyTo(active);
    }
  };

  return (
    <div className="sensor-list">
      <div className="sensor-list-head">
        <h2 id="instruments-heading">Instruments ({sensors.length})</h2>
        <label>
          <span className="visually-hidden">Filter instruments</span>
          <input
            className="input"
            type="search"
            placeholder="Filter…"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />
        </label>
      </div>
      <ul
        ref={listRef}
        role="listbox"
        tabIndex={0}
        aria-labelledby="instruments-heading"
        aria-activedescendant={active ? `sensor-opt-${active}` : undefined}
        onKeyDown={onKey}
        onFocus={() => !active && sorted[0] && setActive(sorted[0].code)}
      >
        {sorted.map((s) => (
          <li
            key={s.code}
            id={`sensor-opt-${s.code}`}
            data-code={s.code}
            role="option"
            aria-selected={s.code === selectedCode}
            className={`sensor-row${s.code === active ? ' is-active' : ''}${s.code === hoverCode ? ' is-hover' : ''}${isOptimistic(s) ? ' is-pending' : ''}`}
            onClick={() => {
              setActive(s.code);
              if (!isOptimistic(s)) onSelect(s.code);
            }}
            onDoubleClick={() => flyTo(s.code)}
          >
            <span className="mono sensor-code">{isOptimistic(s) ? 'saving…' : s.code}</span>
            <span className="sensor-kind muted">
              {s.kind.replace(/_/g, ' ')}
              {s.zone ? ` · ${s.zone}` : ''}
            </span>
            <span className="sensor-value mono">{fmt(s.latest_value, s.unit)}</span>
            <SignalBadges
              status={s.status}
              design={design[s.code]}
              designLoading={s.code in design && design[s.code] === undefined}
            />
          </li>
        ))}
        {sorted.length === 0 && <li className="muted sensor-empty">No instruments match.</li>}
      </ul>
    </div>
  );
}
