import { useCallback, useEffect, useMemo, useState } from 'react';
import { ApiError, errorMessage } from '../../api/client';
import { useSensorKinds } from '../../api/hooks/catalog';
import { useDeleteSensor, useUpdateSensor } from '../../api/hooks/sensors';
import type { AssetType, Sensor } from '../../api/types';
import { ConfirmDialog } from '../../components/Dialog';
import { toast } from '../../components/toastStore';
import { setFormDirty } from './dirtyGuard';
import { SensorForm } from './SensorForm';
import { valuesFromSensor } from './validation';

export function SettingsTab({
  assetId,
  assetType,
  sensor,
  onDeleted,
}: {
  assetId: string;
  assetType: AssetType;
  sensor: Sensor;
  onDeleted: () => void;
}) {
  const kinds = useSensorKinds(assetType);
  const update = useUpdateSensor(assetId, sensor.code);
  const del = useDeleteSensor(assetId);
  const [confirming, setConfirming] = useState(false);
  // Baseline = last known server state (prop, or the PATCH response right after saving).
  const [base, setBase] = useState(sensor);
  useEffect(() => setBase(sensor), [sensor]);
  const initial = useMemo(() => valuesFromSensor(base), [base]);
  const onDirtyChange = useCallback((d: boolean) => setFormDirty(d), []);
  useEffect(() => () => setFormDirty(false), []);

  return (
    <div>
      <p className="muted" style={{ marginTop: 0 }}>
        <span className="mono">{sensor.code}</span> · {sensor.kind} · {sensor.unit || 'no unit'} ·{' '}
        {sensor.data_source}
      </p>
      <SensorForm
        mode="edit"
        initial={initial}
        kinds={kinds.data ?? []}
        existingCodes={[]}
        pending={update.isPending}
        serverError={update.error}
        submitLabel="Save changes"
        onDirtyChange={onDirtyChange}
        onCancel={() => {
          update.reset();
          setFormDirty(false);
        }}
        onSubmit={(body) =>
          update.mutate(body, {
            onSuccess: (s) => {
              setBase(s);
              setFormDirty(false);
              toast.success(`Saved ${s.code}`);
            },
            onError: (err) => toast.error(`Could not save: ${errorMessage(err)}`),
          })
        }
        extraActions={
          <button type="button" className="btn btn-danger" onClick={() => setConfirming(true)}>
            Delete…
          </button>
        }
      />
      {confirming && (
        <ConfirmDialog
          title={`Delete ${sensor.code}?`}
          confirmLabel={`Delete ${sensor.code}`}
          pending={del.isPending}
          onCancel={() => {
            setConfirming(false);
            del.reset();
          }}
          onConfirm={() =>
            del.mutate(sensor.code, {
              onSuccess: () => {
                setConfirming(false);
                setFormDirty(false);
                toast.success(`Deleted ${sensor.code}`);
                onDeleted();
              },
            })
          }
          error={
            del.error ? (
              <div className="form-problem" role="alert">
                {del.error instanceof ApiError && del.error.status === 409 ? (
                  <>
                    <strong>{del.error.problem.title}.</strong> {del.error.problem.detail}
                  </>
                ) : (
                  errorMessage(del.error)
                )}
              </div>
            ) : null
          }
        >
          <p>
            This deletes instrument <strong className="mono">{sensor.code}</strong> ({sensor.kind})
            and <strong>all of its readings</strong>. This cannot be undone.
          </p>
        </ConfirmDialog>
      )}
    </div>
  );
}
