import { StatusPill } from '../../components/StatusPill';
import type { Attention } from './attention';

/**
 * Monitor mode's single, calm answer: "All normal" or "N instruments need attention", with
 * the top 1-3 items as cards that open Investigate. Neutral when normal (ISA-101); colour,
 * icon and text only for abnormal items.
 */
export function StatusHeader({
  attention,
  loading,
  onOpen,
  onShowAll,
}: {
  attention: Attention;
  loading: boolean;
  onOpen: (code: string) => void;
  onShowAll: () => void;
}) {
  if (loading)
    return (
      <section className="status-head is-loading" aria-label="Asset status" aria-busy="true">
        <p className="status-head-title">Checking the current state…</p>
      </section>
    );
  const top = attention.items.slice(0, 3);
  const more = attention.items.length - top.length;
  return (
    <section
      className={`status-head is-${attention.level}`}
      aria-label="Asset status"
      aria-live="polite"
    >
      <div className="status-head-line">
        <StatusPill status={attention.level} />
        <h2 className="status-head-title">{attention.headline}</h2>
      </div>
      {attention.detail && <p className="status-head-detail">{attention.detail}</p>}
      {top.length > 0 && (
        <ul className="attn-cards" aria-label="Needs attention">
          {top.map((it) => (
            <li key={it.code}>
              <button
                type="button"
                className={`attn-card is-${it.status}`}
                onClick={() => onOpen(it.code)}
                aria-label={`${it.status === 'ALERT' ? 'Alert' : 'Watch'}: ${it.code}, ${it.reason}. Investigate.`}
              >
                <span className="attn-card-head">
                  <StatusPill status={it.status} />
                  <strong className="mono">{it.code}</strong>
                  <span className="attn-kind">{it.kind.replace(/_/g, ' ')}</span>
                </span>
                <span className="attn-reason">{it.reason}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {more > 0 && (
        <button type="button" className="btn btn-ghost btn-sm" onClick={onShowAll}>
          {more} more to review
        </button>
      )}
    </section>
  );
}
