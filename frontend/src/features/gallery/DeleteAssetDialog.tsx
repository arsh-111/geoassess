import { errorMessage } from '../../api/client';
import { useDeleteAsset } from '../../api/hooks/assets';
import type { AssetSummary } from '../../api/types';
import { ConfirmDialog } from '../../components/Dialog';
import { toast } from '../../components/toastStore';

export function DeleteAssetDialog({
  asset,
  onClose,
  onDeleted,
}: {
  asset: AssetSummary;
  onClose: () => void;
  onDeleted?: () => void;
}) {
  const del = useDeleteAsset();
  return (
    <ConfirmDialog
      title={`Delete ${asset.name}?`}
      confirmLabel="Delete asset"
      pending={del.isPending}
      onCancel={onClose}
      onConfirm={() =>
        del.mutate(asset.id, {
          onSuccess: () => {
            toast.success(`Deleted ${asset.name}`);
            onClose();
            onDeleted?.();
          },
        })
      }
      error={
        del.error ? (
          <div className="form-problem" role="alert">
            {errorMessage(del.error)}
          </div>
        ) : null
      }
    >
      <p>
        This permanently deletes <strong>{asset.name}</strong>, its {asset.sensor_count}{' '}
        instruments, all their readings and the 3D model. This cannot be undone.
      </p>
    </ConfirmDialog>
  );
}
