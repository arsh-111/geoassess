import { useEffect, useMemo, useRef } from 'react';
import { errorMessage } from '../../api/client';
import { useSensorKinds } from '../../api/hooks/catalog';
import { useCreateSensor } from '../../api/hooks/sensors';
import type { AssetType, LocalPosition, Sensor } from '../../api/types';
import { ErrorBox, Pending } from '../../components/Feedback';
import { toast } from '../../components/toastStore';
import { SensorForm } from './SensorForm';
import { emptyValues } from './validation';

/** Side sheet opened after a position was picked on the model in placement mode. */
export function AddSensorSheet({
  assetId,
  assetType,
  position,
  sensors,
  onClose,
  onCreated,
}: {
  assetId: string;
  assetType: AssetType;
  position: LocalPosition;
  sensors: Sensor[];
  onClose: () => void;
  onCreated: (code: string) => void;
}) {
  const kinds = useSensorKinds(assetType);
  const create = useCreateSensor(assetId);
  const existing = useMemo(() => sensors.map((s) => s.code), [sensors]);
  const initial = useMemo(
    () => emptyValues(position, undefined, existing),
    // Only reset the form when a new position is picked.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [position],
  );
  const ref = useRef<HTMLElement>(null);
  useEffect(() => {
    ref.current?.querySelector<HTMLElement>('select, input')?.focus();
  }, [kinds.isSuccess]);

  return (
    <aside ref={ref} className="sheet" role="dialog" aria-modal="false" aria-label="Add instrument">
      <header className="sheet-head">
        <h2>Add instrument</h2>
        <button
          type="button"
          className="btn btn-ghost btn-icon"
          aria-label="Close"
          onClick={onClose}
        >
          ×
        </button>
      </header>
      <div className="sheet-body">
        {kinds.isPending ? (
          <Pending>Loading instrument kinds…</Pending>
        ) : kinds.isError ? (
          <ErrorBox error={kinds.error} onRetry={() => void kinds.refetch()} />
        ) : (
          <SensorForm
            mode="create"
            initial={initial}
            kinds={kinds.data}
            existingCodes={existing}
            pending={create.isPending}
            serverError={create.error}
            submitLabel="Add instrument"
            onCancel={onClose}
            onSubmit={(body) =>
              create.mutate(body, {
                onSuccess: (sensor) => {
                  toast.success(`Added ${sensor.code}`);
                  onCreated(sensor.code);
                },
                onError: (err) => toast.error(`Could not add instrument: ${errorMessage(err)}`),
              })
            }
          />
        )}
      </div>
    </aside>
  );
}
