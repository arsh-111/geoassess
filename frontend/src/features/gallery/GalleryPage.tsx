import { useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useAssetTypes } from '../../api/hooks/catalog';
import { useAssets } from '../../api/hooks/assets';
import { ASSET_TYPES, type AssetSummary, type AssetType } from '../../api/types';
import { EmptyState, ErrorBox, Skeleton } from '../../components/Feedback';
import { TypeIcon } from '../../components/TypeIcon';
import { AssetTile } from './AssetTile';
import { CreateAssetDialog } from './CreateAssetDialog';
import { DeleteAssetDialog } from './DeleteAssetDialog';
import { filterAssets } from './filterAssets';
import './gallery.css';

const FALLBACK_LABEL: Record<AssetType, string> = {
  dam: 'Dam',
  mine: 'Mining site',
  lake: 'Lake site',
  metro_station: 'Metro station',
  airport: 'Airport',
  tailings: 'Tailings facility',
};

export function GalleryPage() {
  const assets = useAssets();
  const types = useAssetTypes();
  const [params, setParams] = useSearchParams();
  const [creating, setCreating] = useState(false);
  const [deleting, setDeleting] = useState<AssetSummary | null>(null);

  // Filters live in the URL so a filtered gallery is shareable.
  const selectedTypes = (params.get('type')?.split(',') ?? []).filter((t): t is AssetType =>
    ASSET_TYPES.includes(t as AssetType),
  );
  const search = params.get('q') ?? '';

  const updateParams = (next: { type?: AssetType[]; q?: string }) => {
    const p = new URLSearchParams(params);
    if (next.type !== undefined) {
      if (next.type.length) p.set('type', next.type.join(','));
      else p.delete('type');
    }
    if (next.q !== undefined) {
      if (next.q) p.set('q', next.q);
      else p.delete('q');
    }
    setParams(p, { replace: true });
  };

  const toggleType = (t: AssetType) =>
    updateParams({
      type: selectedTypes.includes(t)
        ? selectedTypes.filter((x) => x !== t)
        : [...selectedTypes, t],
    });

  const labels = useMemo(() => {
    const map = { ...FALLBACK_LABEL };
    types.data?.forEach((t) => {
      map[t.type] = t.label;
    });
    return map;
  }, [types.data]);

  const items = assets.data?.items ?? [];
  const visible = useMemo(
    () => filterAssets(items, { types: selectedTypes, search }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [items, selectedTypes.join(','), search],
  );

  return (
    <div className="gallery">
      <div className="gallery-head">
        <div>
          <h1>Assets</h1>
          <p className="muted">
            {assets.data ? `${assets.data.total} monitored assets` : 'Loading assets…'}
          </p>
        </div>
        <button type="button" className="btn btn-primary" onClick={() => setCreating(true)}>
          + New asset
        </button>
      </div>

      <div className="gallery-toolbar">
        <div className="chips" role="group" aria-label="Filter by asset type">
          {ASSET_TYPES.map((t) => (
            <button
              key={t}
              type="button"
              className="chip"
              aria-pressed={selectedTypes.includes(t)}
              onClick={() => toggleType(t)}
            >
              <TypeIcon type={t} size={16} />
              {labels[t]}
            </button>
          ))}
          {selectedTypes.length > 0 && (
            <button
              type="button"
              className="chip chip-clear"
              onClick={() => updateParams({ type: [] })}
            >
              Clear
            </button>
          )}
        </div>
        <label className="search">
          <span className="visually-hidden">Search assets</span>
          <input
            type="search"
            className="input"
            placeholder="Search assets…"
            value={search}
            onChange={(e) => updateParams({ q: e.target.value })}
          />
        </label>
      </div>

      {assets.isError ? (
        <ErrorBox error={assets.error} onRetry={() => void assets.refetch()} />
      ) : assets.isPending ? (
        <div className="tile-grid" aria-busy="true" aria-label="Loading assets">
          {Array.from({ length: 6 }, (_, i) => (
            <Skeleton key={i} className="tile-skeleton" />
          ))}
        </div>
      ) : items.length === 0 ? (
        <EmptyState
          title="No assets yet"
          action={
            <button type="button" className="btn btn-primary" onClick={() => setCreating(true)}>
              Create your first asset
            </button>
          }
        >
          Create an asset to start monitoring its instruments.
        </EmptyState>
      ) : (
        <ul className="tile-grid" aria-label="Assets">
          {visible.map((a) => (
            <li key={a.id}>
              <AssetTile asset={a} typeLabel={labels[a.type]} onDelete={() => setDeleting(a)} />
            </li>
          ))}
          <li>
            <button type="button" className="tile tile-new" onClick={() => setCreating(true)}>
              <span aria-hidden="true">+</span>
              New asset
            </button>
          </li>
          {visible.length === 0 && (
            <li className="no-match">
              <p className="muted">No assets match the current filters.</p>
            </li>
          )}
        </ul>
      )}

      {creating && <CreateAssetDialog onClose={() => setCreating(false)} labels={labels} />}
      {deleting && <DeleteAssetDialog asset={deleting} onClose={() => setDeleting(null)} />}
    </div>
  );
}
