import { useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { prefetchAsset } from '../../api/hooks/assets';
import type { AssetSummary, Status } from '../../api/types';
import { StatusPill } from '../../components/StatusPill';
import { TypeIcon } from '../../components/TypeIcon';
import { loadWorkspace } from '../../app/lazyRoutes';

const PILL_ORDER: Status[] = ['ALERT', 'WATCH', 'OK', 'UNKNOWN'];

function relative(iso: string) {
  const diff = Date.now() - Date.parse(iso);
  const mins = Math.round(diff / 60000);
  if (!Number.isFinite(mins)) return '—';
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins} min ago`;
  const hours = Math.round(mins / 60);
  if (hours < 48) return `${hours} h ago`;
  return new Date(iso).toLocaleDateString();
}

export function AssetTile({
  asset,
  typeLabel,
  onDelete,
}: {
  asset: AssetSummary;
  typeLabel: string;
  onDelete: () => void;
}) {
  const client = useQueryClient();
  const warm = () => {
    prefetchAsset(client, asset.id);
    void loadWorkspace();
  };
  const loc = asset.location;
  return (
    <article className={`tile tile-${asset.overall_status}`} onMouseEnter={warm} onFocus={warm}>
      <Link to={`/assets/${asset.id}`} className="tile-link" aria-label={`Open ${asset.name}`}>
        <div className="tile-top">
          <span className="tile-icon" title={typeLabel}>
            <TypeIcon type={asset.type} />
          </span>
          <div className="tile-title">
            <h2>{asset.name}</h2>
            <span className="muted">{typeLabel}</span>
          </div>
        </div>
        <p className="tile-meta muted">
          {loc.latitude.toFixed(3)}°, {loc.longitude.toFixed(3)}° · {asset.sensor_count} instruments
        </p>
        <div className="tile-pills" aria-label="Instrument status">
          {PILL_ORDER.filter((s) => (asset.status_counts[s] ?? 0) > 0).map((s) => (
            <StatusPill key={s} status={s} count={asset.status_counts[s]} />
          ))}
          {asset.sensor_count === 0 && <span className="muted">No instruments</span>}
        </div>
        <p className="tile-updated muted">Updated {relative(asset.updated_at)}</p>
      </Link>
      <button
        type="button"
        className="btn btn-ghost btn-icon tile-delete"
        aria-label={`Delete ${asset.name}`}
        onClick={onDelete}
      >
        <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
          <path
            d="M3 4h10M6 4V2.5h4V4M4.5 4l.7 9.5h5.6l.7-9.5"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.4"
          />
        </svg>
      </button>
    </article>
  );
}
