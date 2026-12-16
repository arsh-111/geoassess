import { hasStale, useModels } from '../../api/hooks/modelStore';
import { healthLine } from './modelText';
import './modelstore.css';

/** Compact model-store health for Investigate home, e.g. "Models: 16 active, 1 stale · trained 3 d ago". */
export function ModelHealthLine({ assetId, onOpen }: { assetId: string; onOpen: () => void }) {
  const models = useModels(assetId);
  const s = models.data;
  const text = models.isPending
    ? '…'
    : models.isError
      ? 'unavailable'
      : !s || !s.artifacts.length
        ? 'none stored yet'
        : healthLine(s);
  const failed = s?.artifacts.some((a) => a.status === 'failed');
  return (
    <p className="small inv-models-line" data-testid="model-health">
      <span>
        <b>Models:</b> {text}
        {(hasStale(s) || failed) && <span className="visually-hidden"> (needs attention)</span>}
      </span>
      <button type="button" className="btn btn-ghost btn-sm" onClick={onOpen}>
        Details
      </button>
    </p>
  );
}
