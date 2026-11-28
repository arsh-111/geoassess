import type { ExternalModel } from '../../api/types';
import { licenceLabel } from './licence';

/** Attribution of every placed library model, shown on the 3D view while it is placed. */
export function CreditsOverlay({ models }: { models: ExternalModel[] }) {
  if (!models.length) return null;
  const unique = [...new Map(models.map((m) => [m.library_id, m])).values()];
  return (
    <div className="credits-overlay" aria-label="3D model credits">
      {unique.map((m) => (
        <div key={m.library_id}>
          {m.name}: {m.attribution} ({licenceLabel(m.licence)})
        </div>
      ))}
    </div>
  );
}
