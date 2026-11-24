import type { CSSProperties, ReactNode } from 'react';
import { errorMessage } from '../api/client';

export function Skeleton({ style, className }: { style?: CSSProperties; className?: string }) {
  return <div className={`skeleton ${className ?? ''}`} style={style} aria-hidden="true" />;
}

export function EmptyState({
  title,
  children,
  action,
}: {
  title: string;
  children?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="empty" role="status">
      <h2>{title}</h2>
      {children && <p>{children}</p>}
      {action}
    </div>
  );
}

export function ErrorBox({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  return (
    <div className="error-box" role="alert">
      <p>{errorMessage(error)}</p>
      {onRetry && (
        <button type="button" className="btn" onClick={onRetry}>
          Retry
        </button>
      )}
    </div>
  );
}

/** Loading text for slow analytics, so a panel is never blank. */
export function Pending({ children }: { children: ReactNode }) {
  return (
    <p className="spinner-text" role="status" aria-live="polite">
      {children}
    </p>
  );
}
