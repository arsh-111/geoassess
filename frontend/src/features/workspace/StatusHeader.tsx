import { DesignBadge, SignalBadges, StatisticalBadge } from '../../components/SignalBadges';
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
  openEscalations,
  onEscalations,
}: {
  attention: Attention;
  loading: boolean;
  onOpen: (code: string) => void;
  onShowAll: () => void;
  /** Count of open (non-historical) escalations; undefined while unknown. */
  openEscalations?: number;
  onEscalations?: () => void;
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
        <StatisticalBadge status={attention.level} />
        {attention.designWorst && <DesignBadge design={attention.designWorst} />}
        <h2 className="status-head-title">{attention.headline}</h2>
      </div>
      {attention.detail && <p className="status-head-detail">{attention.detail}</p>}
      {top.length > 0 && (
        <ul className="attn-cards" aria-label="Needs attention">
          {top.map((it) => (
            <li key={it.code}>
              <button
                type="button"
                className={`attn-card is-${it.status === 'ALERT' || it.status === 'WATCH' ? it.status : 'DESIGN'}`}
                onClick={() => onOpen(it.code)}
                aria-label={`${it.code}: statistical ${it.status.toLowerCase()}, TARP ${it.design?.level ?? 'no plan'}. ${it.reason}. Investigate.`}
              >
                <span className="attn-card-head">
                  <SignalBadges status={it.status} design={it.design} />
                  <strong className="mono">{it.code}</strong>
                  <span className="attn-kind">{it.kind.replace(/_/g, ' ')}</span>
                </span>
                <span className="attn-reason">{it.reason}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {openEscalations !== undefined && openEscalations > 0 && (
        <button
          type="button"
          className="btn btn-sm status-head-esc"
          onClick={onEscalations}
          title="Escalations created by TARP crossings that are not closed"
        >
          <span aria-hidden="true">⚑</span> {openEscalations} open escalation
          {openEscalations === 1 ? '' : 's'}
        </button>
      )}
      {more > 0 && (
        <button type="button" className="btn btn-ghost btn-sm" onClick={onShowAll}>
          {more} more to review
        </button>
      )}
    </section>
  );
}
