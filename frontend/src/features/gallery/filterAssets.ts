import { STATUS_ORDER, type AssetSummary, type AssetType } from '../../api/types';

export interface GalleryFilter {
  types: AssetType[]; // empty = all
  search: string;
}

/** Filter by type chips + free text (name, id, description), then sort by severity, name. */
export function filterAssets(items: AssetSummary[], { types, search }: GalleryFilter) {
  const q = search.trim().toLowerCase();
  return items
    .filter((a) => types.length === 0 || types.includes(a.type))
    .filter(
      (a) =>
        !q ||
        a.name.toLowerCase().includes(q) ||
        a.id.includes(q) ||
        a.description.toLowerCase().includes(q),
    )
    .sort(
      (a, b) =>
        STATUS_ORDER[a.overall_status] - STATUS_ORDER[b.overall_status] ||
        a.name.localeCompare(b.name),
    );
}
