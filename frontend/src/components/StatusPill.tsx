import type { Status } from '../api/types';

const LABEL: Record<Status, string> = {
  OK: 'OK',
  WATCH: 'Watch',
  ALERT: 'Alert',
  UNKNOWN: 'Unknown',
};

/** Status is always conveyed by icon + text, never colour alone. */
export function StatusIcon({ status }: { status: Status }) {
  const common = { width: 12, height: 12, viewBox: '0 0 12 12', 'aria-hidden': true } as const;
  switch (status) {
    case 'OK':
      return (
        <svg {...common}>
          <path d="M2.5 6.2 5 8.6l4.5-5" fill="none" stroke="currentColor" strokeWidth="1.8" />
        </svg>
      );
    case 'WATCH':
      return (
        <svg {...common}>
          <path d="M6 1.5 11 10.5H1z" fill="none" stroke="currentColor" strokeWidth="1.4" />
          <path d="M6 5v2.6" stroke="currentColor" strokeWidth="1.4" />
        </svg>
      );
    case 'ALERT':
      return (
        <svg {...common}>
          <circle cx="6" cy="6" r="5" fill="currentColor" />
          <path d="M6 3v3.6M6 8.2v.9" stroke="#fff" strokeWidth="1.5" />
        </svg>
      );
    default:
      return (
        <svg {...common}>
          <circle cx="6" cy="6" r="4.6" fill="none" stroke="currentColor" strokeWidth="1.3" />
          <path d="M6 8.3v.4" stroke="currentColor" strokeWidth="1.4" />
        </svg>
      );
  }
}

export function StatusPill({ status, count }: { status: Status; count?: number }) {
  const label = LABEL[status];
  return (
    <span className={`pill pill-${status}`} title={label}>
      <StatusIcon status={status} />
      {count !== undefined ? `${count} ${label}` : label}
    </span>
  );
}
