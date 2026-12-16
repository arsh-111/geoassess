import type { AdaptiveSignal } from '../../api/types';

/**
 * The adaptive early-detection signal in words, shown only when it is in alarm
 * (exception-based display). It never changes the statistical status next to it.
 */
export function AdaptiveLine({ signal }: { signal: AdaptiveSignal | null | undefined }) {
  if (!signal?.alarm) return null;
  const dir = signal.direction === 'down' ? 'downward' : 'upward';
  const since = signal.since ? ` since ${signal.since.slice(0, 10)}` : '';
  const zone = signal.zone_support ?? [];
  return (
    <p className="small adaptive-line" role="status">
      <span aria-hidden="true">◆ </span>
      Adaptive signal: sustained {dir} shift in the unexplained part of the reading{since}.
      {zone.length > 0
        ? ` Also in zone ${signal.zone ?? ''}: ${zone.join(', ')}.`
        : ' No other instrument in its zone shows it.'}
    </p>
  );
}
