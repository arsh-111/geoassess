import { useState } from 'react';
import { errorMessage } from '../../api/client';
import { useModelLibrary, useRemoveExternalModel } from '../../api/hooks/models';
import type { AssetType, ExternalModel, LibraryModel } from '../../api/types';
import { ConfirmDialog, Dialog } from '../../components/Dialog';
import { ErrorBox, Pending } from '../../components/Feedback';
import { toast } from '../../components/toastStore';
import { licenceLabel } from './licence';
import './models.css';

const fmtSize = (b: number | null | undefined) =>
  b === null || b === undefined
    ? null
    : b >= 1e6
      ? `${(b / 1e6).toFixed(1)} MB`
      : `${Math.max(1, Math.round(b / 1e3))} kB`;

/**
 * Placed library models (remove with confirm) + the model library (licence, attribution,
 * source) with "Place on model", which starts placement mode in the 3D view.
 */
export function ModelsDialog({
  assetId,
  assetType,
  placed,
  onClose,
  onPlace,
}: {
  assetId: string;
  assetType: AssetType;
  placed: ExternalModel[];
  onClose: () => void;
  onPlace: (m: LibraryModel) => void;
}) {
  const [all, setAll] = useState(false);
  const lib = useModelLibrary(all ? undefined : assetType);
  const [removing, setRemoving] = useState<ExternalModel | null>(null);

  // One modal at a time (Esc / focus trap): the confirm replaces the list while open.
  if (removing)
    return (
      <RemoveModelDialog assetId={assetId} model={removing} onClose={() => setRemoving(null)} />
    );

  return (
    <Dialog title="3D models on this asset" onClose={onClose}>
      <section aria-labelledby="placed-h" className="models-section">
        <h3 id="placed-h">Placed models ({placed.length})</h3>
        {placed.length === 0 ? (
          <p className="muted small">None yet. Place one from the library below.</p>
        ) : (
          <ul className="models-list">
            {placed.map((m) => (
              <li key={m.id} className="model-row">
                <div>
                  <strong>{m.name}</strong>{' '}
                  <span className="licence-badge">{licenceLabel(m.licence)}</span>
                  <div className="muted small">
                    E {m.position.east.toFixed(1)} · N {m.position.north.toFixed(1)} · U{' '}
                    {m.position.up.toFixed(1)} m · heading {m.heading_deg}° · scale {m.scale}
                  </div>
                  <div className="muted small">{m.attribution}</div>
                </div>
                <button type="button" className="btn btn-danger" onClick={() => setRemoving(m)}>
                  Remove
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section aria-labelledby="lib-h" className="models-section">
        <div className="models-head">
          <h3 id="lib-h">Model library</h3>
          <label className="inline-field small">
            <input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} />
            Show models for all asset types
          </label>
        </div>
        <p className="muted small">
          Only openly licensed models (CC0, CC BY, ODbL). Attribution is shown in the 3D view while
          a model is placed.
        </p>
        {lib.isPending ? (
          <Pending>Loading model library…</Pending>
        ) : lib.isError ? (
          <ErrorBox error={lib.error} onRetry={() => void lib.refetch()} />
        ) : lib.data.length === 0 ? (
          <p className="muted">No library models suggested for this asset type.</p>
        ) : (
          <ul className="models-list">
            {lib.data.map((m) => (
              <li key={m.id} className="model-row">
                <div>
                  <strong>{m.name}</strong>{' '}
                  <span className="format-badge">
                    {m.format === '3dtiles' ? '3D Tiles' : m.format.toUpperCase()}
                  </span>{' '}
                  <span className="licence-badge">{licenceLabel(m.licence)}</span>
                  <div className="small">{m.description}</div>
                  <div className="muted small">
                    {m.attribution} ·{' '}
                    <a href={m.source_url} target="_blank" rel="noopener noreferrer">
                      source
                    </a>
                    {fmtSize(m.size_bytes) ? ` · ${fmtSize(m.size_bytes)}` : ''}
                  </div>
                  {!m.available && (
                    <div className="small not-available">Not downloaded on the server yet.</div>
                  )}
                </div>
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={!m.available}
                  aria-label={`Place ${m.name} on the model`}
                  onClick={() => onPlace(m)}
                >
                  Place…
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>
    </Dialog>
  );
}

function RemoveModelDialog({
  assetId,
  model,
  onClose,
}: {
  assetId: string;
  model: ExternalModel;
  onClose: () => void;
}) {
  const remove = useRemoveExternalModel(assetId);
  return (
    <ConfirmDialog
      title={`Remove ${model.name}?`}
      confirmLabel="Remove model"
      pending={remove.isPending}
      onCancel={onClose}
      onConfirm={() =>
        remove.mutate(model.id, {
          onSuccess: () => {
            toast.success(`Removed ${model.name}`);
            onClose();
          },
        })
      }
      error={
        remove.error ? (
          <div className="form-problem" role="alert">
            {errorMessage(remove.error)}
          </div>
        ) : null
      }
    >
      <p>
        This removes the placed model <strong>{model.name}</strong> from the asset view. The library
        copy stays available and you can place it again.
      </p>
    </ConfirmDialog>
  );
}
