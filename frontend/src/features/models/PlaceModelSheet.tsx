import { useEffect, useRef, useState } from 'react';
import { ApiError, errorMessage } from '../../api/client';
import { useAddExternalModel } from '../../api/hooks/models';
import type { LibraryModel, LocalPosition } from '../../api/types';
import { toast } from '../../components/toastStore';
import { licenceLabel } from './licence';
import { validatePlacement, type PlaceValues } from './placement';

/** Side sheet after a model position was picked: position, heading, scale -> POST. */
export function PlaceModelSheet({
  assetId,
  model,
  position,
  onClose,
}: {
  assetId: string;
  model: LibraryModel;
  position: LocalPosition;
  onClose: () => void;
}) {
  const add = useAddExternalModel(assetId);
  const [v, setV] = useState<PlaceValues>({
    east: String(position.east),
    north: String(position.north),
    up: String(position.up),
    heading: '0',
    scale: '1',
  });
  const [touched, setTouched] = useState(false);
  const errors = validatePlacement(v);
  const server = add.error instanceof ApiError ? add.error : null;
  const serverField = (f: string) =>
    server?.fieldErrors.find((e) => e.field === f || e.field.endsWith(`.${f}`))?.message;
  const ref = useRef<HTMLElement>(null);
  useEffect(() => {
    ref.current?.querySelector<HTMLElement>('input')?.focus();
  }, []);

  const submit = () => {
    setTouched(true);
    if (Object.keys(errors).length) return;
    add.mutate(
      {
        library_id: model.id,
        position: { east: Number(v.east), north: Number(v.north), up: Number(v.up) },
        heading_deg: Number(v.heading),
        scale: Number(v.scale),
      },
      {
        onSuccess: (m) => {
          toast.success(`Placed ${m.name}`);
          onClose();
        },
      },
    );
  };

  const field = (k: keyof PlaceValues, label: string, step = '0.1') => {
    const err = (touched && errors[k]) || serverField(k === 'heading' ? 'heading_deg' : k);
    return (
      <label className="field" key={k}>
        <span>{label}</span>
        <input
          type="number"
          step={step}
          value={v[k]}
          onChange={(e) => setV({ ...v, [k]: e.target.value })}
          aria-invalid={Boolean(err)}
          aria-describedby={`pm-${k}-err`}
        />
        <span id={`pm-${k}-err`} className="field-error">
          {err || ''}
        </span>
      </label>
    );
  };

  return (
    <aside ref={ref} className="sheet" aria-label={`Place ${model.name}`}>
      <header className="sheet-head">
        <h2>Place {model.name}</h2>
        <button
          type="button"
          className="btn btn-ghost btn-icon"
          aria-label="Cancel"
          onClick={onClose}
        >
          ×
        </button>
      </header>
      <form
        className="sheet-body form"
        noValidate
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
      >
        <p className="small">
          <span className="licence-badge">{licenceLabel(model.licence)}</span> {model.attribution}
        </p>
        <div className="form-grid-3">
          {field('east', 'East (m)')}
          {field('north', 'North (m)')}
          {field('up', 'Up (m)')}
        </div>
        <div className="form-grid-3">
          {field('heading', 'Heading (° from north)', '1')}
          {field('scale', 'Scale', '0.1')}
        </div>
        {add.isError && !server?.fieldErrors.length && (
          <div className="form-problem" role="alert">
            {errorMessage(add.error)}
          </div>
        )}
        <div className="form-actions">
          <button type="submit" className="btn btn-primary" disabled={add.isPending}>
            {add.isPending ? 'Placing…' : 'Place model'}
          </button>
          <button type="button" className="btn" onClick={onClose}>
            Cancel
          </button>
        </div>
      </form>
    </aside>
  );
}
