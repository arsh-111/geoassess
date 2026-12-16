import type { AssetSummary } from '../../api/types';
import './twin.css';

/**
 * Where an asset's readings come from: the synthetic benchmark (generated, with ground truth)
 * or external data (ingested public data or a site's own instruments, no ground truth).
 */
export function OriginBadge({
  asset,
}: {
  asset: Pick<AssetSummary, 'data_origin' | 'source_ref'>;
}) {
  const external = asset.data_origin === 'external';
  return (
    <span
      className={`origin-badge${external ? ' is-external' : ''}`}
      title={
        external
          ? `External data${asset.source_ref ? `: ${asset.source_ref}` : ''}. No ground truth.`
          : 'Synthetic benchmark data with known injected incidents (ground truth).'
      }
    >
      {external ? 'External data' : 'Synthetic'}
    </span>
  );
}
