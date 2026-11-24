import { useState, type FormEvent } from 'react';
import { ApiError, errorMessage } from '../../api/client';
import { useCreateAsset } from '../../api/hooks/assets';
import { ASSET_TYPES, type AssetType } from '../../api/types';
import { Dialog } from '../../components/Dialog';
import { toast } from '../../components/toastStore';
import { validateAsset, type AssetFormValues, type Errors } from './validateAsset';

export function CreateAssetDialog({
  onClose,
  labels,
}: {
  onClose: () => void;
  labels: Record<AssetType, string>;
}) {
  const create = useCreateAsset();
  const [values, setValues] = useState<AssetFormValues>({
    name: '',
    type: '',
    latitude: '',
    longitude: '',
    description: '',
    withDemoData: true,
  });
  const [errors, setErrors] = useState<Errors>({});
  const set = <K extends keyof AssetFormValues>(k: K, v: AssetFormValues[K]) =>
    setValues((prev) => ({ ...prev, [k]: v }));

  const serverFieldErrors: Errors = {};
  if (create.error instanceof ApiError) {
    for (const fe of create.error.fieldErrors) {
      const key = fe.field.split('.').pop() as keyof Errors;
      serverFieldErrors[key] = fe.message;
    }
  }
  const allErrors = { ...serverFieldErrors, ...errors };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const { errors: errs, body } = validateAsset(values);
    setErrors(errs);
    if (!body) return;
    create.mutate(body, {
      onSuccess: (asset) => {
        toast.success(`Created ${asset.name}`);
        onClose();
      },
      onError: (err) => toast.error(`Could not create asset: ${errorMessage(err)}`),
    });
  };

  const field = (k: keyof Errors) => ({
    'data-invalid': allErrors[k] ? true : undefined,
  });

  return (
    <Dialog title="New asset" onClose={onClose}>
      <form onSubmit={submit} noValidate aria-label="New asset">
        {create.error && !(create.error instanceof ApiError && create.error.fieldErrors.length) && (
          <div className="form-problem" role="alert">
            {errorMessage(create.error)}
          </div>
        )}
        <div className="field" {...field('name')}>
          <label htmlFor="asset-name">Name</label>
          <input
            id="asset-name"
            type="text"
            value={values.name}
            maxLength={80}
            onChange={(e) => set('name', e.target.value)}
            aria-invalid={Boolean(allErrors.name)}
            aria-describedby={allErrors.name ? 'asset-name-err' : undefined}
          />
          {allErrors.name && (
            <span className="field-error" id="asset-name-err">
              {allErrors.name}
            </span>
          )}
        </div>
        <div className="field" {...field('type')}>
          <label htmlFor="asset-type">Type</label>
          <select
            id="asset-type"
            value={values.type}
            onChange={(e) => set('type', e.target.value as AssetType)}
            aria-invalid={Boolean(allErrors.type)}
          >
            <option value="">Choose…</option>
            {ASSET_TYPES.map((t) => (
              <option key={t} value={t}>
                {labels[t]}
              </option>
            ))}
          </select>
          {allErrors.type && <span className="field-error">{allErrors.type}</span>}
        </div>
        <div className="field-row" style={{ gridTemplateColumns: '1fr 1fr' }}>
          <div className="field" {...field('latitude')}>
            <label htmlFor="asset-lat">Latitude</label>
            <input
              id="asset-lat"
              type="number"
              step="any"
              value={values.latitude}
              onChange={(e) => set('latitude', e.target.value)}
              aria-invalid={Boolean(allErrors.latitude)}
            />
            {allErrors.latitude && <span className="field-error">{allErrors.latitude}</span>}
          </div>
          <div className="field" {...field('longitude')}>
            <label htmlFor="asset-lon">Longitude</label>
            <input
              id="asset-lon"
              type="number"
              step="any"
              value={values.longitude}
              onChange={(e) => set('longitude', e.target.value)}
              aria-invalid={Boolean(allErrors.longitude)}
            />
            {allErrors.longitude && <span className="field-error">{allErrors.longitude}</span>}
          </div>
        </div>
        <div className="field" {...field('description')}>
          <label htmlFor="asset-desc">Description</label>
          <textarea
            id="asset-desc"
            value={values.description}
            maxLength={500}
            onChange={(e) => set('description', e.target.value)}
          />
          {allErrors.description && <span className="field-error">{allErrors.description}</span>}
        </div>
        <label className="check">
          <input
            type="checkbox"
            checked={values.withDemoData}
            onChange={(e) => set('withDemoData', e.target.checked)}
          />
          Include demo data (template instruments and simulated readings)
        </label>
        <div className="dialog-actions" style={{ padding: '16px 0 8px' }}>
          <button type="button" className="btn" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="btn btn-primary" disabled={create.isPending}>
            {create.isPending ? 'Creating…' : 'Create asset'}
          </button>
        </div>
      </form>
    </Dialog>
  );
}
