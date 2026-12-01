import { useEffect, useId, useMemo, useState, type FormEvent, type ReactNode } from 'react';
import { ApiError, errorMessage } from '../../api/client';
import {
  DRIVERS,
  type Driver,
  type SensorCreate,
  type SensorKindInfo,
  type SensorUpdate,
} from '../../api/types';
import {
  fieldFromServer,
  suggestCode,
  validateSensor,
  type SensorErrors,
  type SensorFormValues,
} from './validation';

const DRIVER_LABEL: Record<Driver, string> = {
  rainfall: 'Rainfall',
  water_level: 'Water level',
  temperature: 'Temperature',
  excavation: 'Excavation',
  traffic: 'Traffic',
  barometric_pressure: 'Barometric pressure',
};

type Props = {
  initial: SensorFormValues;
  kinds: SensorKindInfo[];
  existingCodes: string[];
  pending: boolean;
  serverError: unknown;
  submitLabel: string;
  onCancel: () => void;
  onDirtyChange?: (dirty: boolean) => void;
  extraActions?: ReactNode;
} & (
  | { mode: 'create'; onSubmit: (body: SensorCreate) => void }
  | { mode: 'edit'; onSubmit: (body: SensorUpdate) => void }
);

/** Shared create / edit form for an instrument; shows client and 422/409 server errors inline. */
export function SensorForm(props: Props) {
  const { initial, kinds, existingCodes, pending, serverError, submitLabel, onCancel, mode } =
    props;
  const uid = useId();
  const [values, setValues] = useState(initial);
  const [errors, setErrors] = useState<SensorErrors>({});
  const [codeTouched, setCodeTouched] = useState(false);

  useEffect(() => setValues(initial), [initial]);

  const dirty = useMemo(
    () => JSON.stringify(values) !== JSON.stringify(initial),
    [values, initial],
  );
  const { onDirtyChange } = props;
  useEffect(() => onDirtyChange?.(dirty), [dirty, onDirtyChange]);

  const set = <K extends keyof SensorFormValues>(k: K, v: SensorFormValues[K]) =>
    setValues((prev) => ({ ...prev, [k]: v }));

  const onKind = (kind: string) => {
    const info = kinds.find((k) => k.kind === kind);
    setValues((prev) => ({
      ...prev,
      kind,
      drivers: info ? [...info.default_drivers] : prev.drivers,
      code: !codeTouched && info ? suggestCode(info.prefix, existingCodes) : prev.code,
    }));
  };

  const serverErrors: SensorErrors = {};
  let serverMessage: string | null = null;
  if (serverError) {
    if (serverError instanceof ApiError && serverError.fieldErrors.length) {
      for (const fe of serverError.fieldErrors) {
        const f = fieldFromServer(fe.field);
        if (f) serverErrors[f] = fe.message;
        else serverMessage = `${fe.field}: ${fe.message}`;
      }
    } else {
      serverMessage = errorMessage(serverError);
    }
    // 409 duplicate code belongs next to the code field as well.
    if (serverError instanceof ApiError && serverError.status === 409 && mode === 'create') {
      serverErrors.code = serverError.problem.detail ?? serverError.problem.title;
    }
  }
  const all: SensorErrors = { ...serverErrors, ...errors };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const res = validateSensor(values, mode, mode === 'create' ? existingCodes : []);
    setErrors(res.errors);
    if (props.mode === 'create' && res.create) props.onSubmit(res.create);
    if (props.mode === 'edit' && res.update) props.onSubmit(res.update);
  };

  const id = (f: string) => `${uid}-${f}`;
  const err = (f: keyof SensorErrors) =>
    all[f] ? (
      <span className="field-error" id={id(`${f}-err`)}>
        {all[f]}
      </span>
    ) : null;
  const a11y = (f: keyof SensorErrors) => ({
    'aria-invalid': Boolean(all[f]),
    'aria-describedby': all[f] ? id(`${f}-err`) : undefined,
  });

  const kindInfo = kinds.find((k) => k.kind === values.kind);

  return (
    <form
      onSubmit={submit}
      noValidate
      aria-label={mode === 'create' ? 'New instrument' : 'Instrument settings'}
    >
      {serverMessage && (
        <div className="form-problem" role="alert">
          {serverMessage}
        </div>
      )}
      {mode === 'create' ? (
        <>
          <div className="field" data-invalid={Boolean(all.kind) || undefined}>
            <label htmlFor={id('kind')}>Kind</label>
            <select
              id={id('kind')}
              value={values.kind}
              onChange={(e) => onKind(e.target.value)}
              {...a11y('kind')}
            >
              <option value="">Choose…</option>
              {kinds.map((k) => (
                <option key={k.kind} value={k.kind}>
                  {k.label} ({k.unit})
                </option>
              ))}
            </select>
            {err('kind')}
          </div>
          <div className="field" data-invalid={Boolean(all.code) || undefined}>
            <label htmlFor={id('code')}>Code</label>
            <input
              id={id('code')}
              type="text"
              className="mono"
              value={values.code}
              placeholder={kindInfo ? `${kindInfo.prefix}-01 (auto if empty)` : 'auto'}
              onChange={(e) => {
                setCodeTouched(true);
                set('code', e.target.value.toUpperCase());
              }}
              {...a11y('code')}
            />
            {err('code')}
          </div>
        </>
      ) : null}

      <fieldset className="field" style={{ border: 0, padding: 0, margin: '0 0 12px' }}>
        <legend>Position (local ENU, metres)</legend>
        <div className="field-row">
          {(['east', 'north', 'up'] as const).map((axis) => (
            <div
              className="field"
              key={axis}
              data-invalid={Boolean(all[axis]) || undefined}
              style={{ margin: 0 }}
            >
              <label htmlFor={id(axis)} style={{ fontWeight: 400 }}>
                {axis[0]?.toUpperCase() + axis.slice(1)}
              </label>
              <input
                id={id(axis)}
                type="number"
                step="0.01"
                value={values[axis]}
                onChange={(e) => set(axis, e.target.value)}
                {...a11y(axis)}
              />
              {err(axis)}
            </div>
          ))}
        </div>
        {err('position')}
      </fieldset>

      <div className="field" data-invalid={Boolean(all.zone) || undefined}>
        <label htmlFor={id('zone')}>Zone</label>
        <input
          id={id('zone')}
          type="text"
          maxLength={40}
          value={values.zone}
          onChange={(e) => set('zone', e.target.value)}
          {...a11y('zone')}
        />
        {err('zone')}
      </div>

      <fieldset className="field" style={{ border: 0, padding: 0, margin: '0 0 12px' }}>
        <legend>Drivers</legend>
        <div>
          {DRIVERS.map((d) => (
            <label key={d} className="check">
              <input
                type="checkbox"
                checked={values.drivers.includes(d)}
                onChange={(e) =>
                  set(
                    'drivers',
                    e.target.checked
                      ? [...values.drivers, d]
                      : values.drivers.filter((x) => x !== d),
                  )
                }
              />
              {DRIVER_LABEL[d]}
            </label>
          ))}
        </div>
        {err('drivers')}
      </fieldset>

      <div className="field" data-invalid={Boolean(all.alertLevel) || undefined}>
        <label htmlFor={id('alert')}>Alert level{kindInfo ? ` (${kindInfo.unit})` : ''}</label>
        <input
          id={id('alert')}
          type="number"
          step="any"
          value={values.alertLevel}
          onChange={(e) => set('alertLevel', e.target.value)}
          {...a11y('alertLevel')}
        />
        {err('alertLevel')}
      </div>

      {mode === 'create' && (
        <div className="field">
          <label htmlFor={id('source')}>Data source</label>
          <select
            id={id('source')}
            value={values.dataSource}
            onChange={(e) => set('dataSource', e.target.value as 'simulated' | 'manual')}
          >
            <option value="simulated">Simulated (template physics)</option>
            <option value="manual">Manual (readings posted via API)</option>
          </select>
        </div>
      )}

      <div className="field" data-invalid={Boolean(all.description) || undefined}>
        <label htmlFor={id('desc')}>Description</label>
        <textarea
          id={id('desc')}
          maxLength={200}
          value={values.description}
          onChange={(e) => set('description', e.target.value)}
          {...a11y('description')}
        />
        {err('description')}
      </div>

      <div className="form-actions">
        {props.extraActions}
        <span style={{ flex: 1 }} />
        <button type="button" className="btn" onClick={onCancel} disabled={pending}>
          Cancel
        </button>
        <button
          type="submit"
          className="btn btn-primary"
          disabled={pending || (mode === 'edit' && !dirty)}
        >
          {pending ? 'Saving…' : submitLabel}
        </button>
      </div>
    </form>
  );
}
