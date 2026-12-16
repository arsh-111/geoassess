import { useProfile } from '../../api/hooks/reduction';
import type { Sensor } from '../../api/types';
import { ErrorBox, Pending } from '../../components/Feedback';
import { InclinometerProfile, shearZoneText } from '../../components/viz';
import { ProvenanceDisclosure } from './ProvenanceDisclosure';
import './reduction.css';

/** Main chart of a profile instrument: the reduced inclinometer profile + its provenance. */
export function ProfileChart({
  assetId,
  sensor,
  height = 340,
  compact = false,
}: {
  assetId: string;
  sensor: Sensor;
  height?: number;
  compact?: boolean;
}) {
  const q = useProfile(assetId, sensor.code);
  if (q.isPending) return <Pending>Reducing inclinometer surveys…</Pending>;
  if (q.isError) return <ErrorBox error={q.error} onRetry={() => void q.refetch()} />;
  return (
    <div className="reading-block">
      <InclinometerProfile
        profile={q.data}
        title="Displacement profile"
        ariaLabel={`Inclinometer profile of ${sensor.code}`}
        height={height}
        compact={compact}
      />
      <ProvenanceDisclosure provenance={q.data.provenance} />
    </div>
  );
}

/** One summary line for a profile instrument: "Shear zone 12.5 m ± 0.5 m, 0.8 mm/day". */
export function ShearZoneLine({ assetId, code }: { assetId: string; code: string }) {
  const q = useProfile(assetId, code);
  if (q.isPending)
    return (
      <p className="muted small" role="status">
        Locating the shear zone…
      </p>
    );
  if (q.isError) return null;
  const sz = q.data.shear_zone;
  return (
    <p className="shear-line">
      {sz ? (
        <>
          <strong>{shearZoneText(sz)}</strong>
          <span className="muted small">
            {' '}
            · {sz.displacement_mm.toFixed(1)} mm at the shear zone on the latest survey
          </span>
        </>
      ) : (
        <span className="muted">No shear zone identified.</span>
      )}
    </p>
  );
}
