import type { Status, TarpStatus } from '../api/types';
import { StatusIcon } from './StatusPill';
import { designTone, isBlackLevel, type DesignTone } from './viz/tarp';
import './signals.css';

/**
 * The two independent signals of an instrument (tarp-escalation skill), always side by side
 * and never merged into one score:
 *  - Statistical: residual / changepoint health (OK / WATCH / ALERT / UNKNOWN);
 *  - Design / TARP: the level of the instrument's Trigger Action Response Plan.
 * Each badge has its own icon and text; colour only marks WATCH/ALERT and Amber/Red/Black.
 */

const STAT_LABEL: Record<Status, string> = {
  OK: 'OK',
  WATCH: 'Watch',
  ALERT: 'Alert',
  UNKNOWN: 'Unknown',
};
const STAT_TONE: Record<Status, DesignTone | 'unknown'> = {
  OK: 'normal',
  WATCH: 'warning',
  ALERT: 'critical',
  UNKNOWN: 'unknown',
};

export function StatisticalBadge({ status }: { status: Status }) {
  const label = STAT_LABEL[status];
  return (
    <span
      className={`sig-badge sig-stat tone-${STAT_TONE[status]}`}
      title={`Statistical signal (residual health): ${label}`}
      data-signal="statistical"
    >
      <span className="visually-hidden">{`Statistical: ${label}`}</span>
      <StatusIcon status={status} />
      <span className="sig-k" aria-hidden="true">
        Stat
      </span>
      <span aria-hidden="true">{label}</span>
    </span>
  );
}

/** Design-signal icon: a flag (the plan's level), filled for Red, octagon for Black. */
function DesignIcon({ tone, black, none }: { tone: DesignTone; black: boolean; none: boolean }) {
  const common = { width: 12, height: 12, viewBox: '0 0 12 12', 'aria-hidden': true } as const;
  if (none)
    return (
      <svg {...common}>
        <path d="M2.5 1.5v9" stroke="currentColor" strokeWidth="1.3" />
        <path
          d="M2.5 2h6.5l-1.6 2.2L9 6.4H2.5"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.1"
          strokeDasharray="1.6 1.2"
        />
      </svg>
    );
  if (black)
    return (
      <svg {...common}>
        <path d="M4 1h4l3 3v4l-3 3H4L1 8V4z" fill="currentColor" />
        <path d="M4 6h4" stroke="#fff" strokeWidth="1.6" />
      </svg>
    );
  return (
    <svg {...common}>
      <path d="M2.5 1.5v9" stroke="currentColor" strokeWidth="1.4" />
      <path
        d="M2.5 2h6.5l-1.6 2.2L9 6.4H2.5z"
        fill={tone === 'normal' ? 'none' : 'currentColor'}
        stroke="currentColor"
        strokeWidth="1.1"
      />
    </svg>
  );
}

export function DesignBadge({
  design,
  loading = false,
}: {
  /** TARP status; null/undefined level = no plan defined. */
  design: TarpStatus | null | undefined;
  loading?: boolean;
}) {
  if (loading && !design)
    return (
      <span className="sig-badge sig-design tone-none" data-signal="design">
        <span className="visually-hidden">Design / TARP: loading</span>
        <span className="sig-k" aria-hidden="true">
          TARP
        </span>
        <span aria-hidden="true">…</span>
      </span>
    );
  const level = design?.level ?? null;
  const none = !level;
  const tone = designTone(level, design?.rank, design?.levels);
  const label = none ? 'no plan' : level;
  const envelope =
    design?.envelope === 'above' || design?.envelope === 'below'
      ? ' · outside design envelope'
      : '';
  return (
    <span
      className={`sig-badge sig-design tone-${none ? 'none' : tone}${isBlackLevel(level) ? ' is-black' : ''}`}
      title={`Design / TARP level: ${label}${envelope}`}
      data-signal="design"
    >
      <span className="visually-hidden">{`Design / TARP: ${label}`}</span>
      <DesignIcon tone={tone} black={isBlackLevel(level)} none={none} />
      <span className="sig-k" aria-hidden="true">
        TARP
      </span>
      <span aria-hidden="true">{label}</span>
    </span>
  );
}

/** Both signals side by side (instrument list, Monitor cards, Investigate summary). */
export function SignalBadges({
  status,
  design,
  designLoading,
}: {
  status: Status;
  design: TarpStatus | null | undefined;
  designLoading?: boolean;
}) {
  return (
    <span className="sig-badges">
      <StatisticalBadge status={status} />
      <DesignBadge design={design} loading={designLoading} />
    </span>
  );
}
