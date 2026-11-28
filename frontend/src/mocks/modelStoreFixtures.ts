import type { ModelArtifact, ModelKind, ModelStoreSummary, Sensor } from '../api/types';
import { DATA_END, DATA_START } from './fixtures';

const DAY_MS = 86_400_000;
const CODE_FP = 'c0de5e1f4a2b';

/** Deterministic pseudo-random in [0, 1) from a string (stable fixtures). */
function hash01(s: string) {
  let h = 2166136261;
  for (let i = 0; i < s.length; i += 1) h = Math.imul(h ^ s.charCodeAt(i), 16777619);
  return ((h >>> 0) % 10_000) / 10_000;
}

const hex = (s: string, n: number) =>
  Array.from({ length: n }, (_, i) => Math.floor(hash01(`${s}:${i}`) * 16).toString(16)).join('');

function artifact(
  assetId: string,
  kind: ModelKind,
  subject: string,
  version: number,
  trainedAt: number,
  extra: Partial<ModelArtifact> = {},
): ModelArtifact {
  const key = `${assetId}/${kind}/${subject}/v${version}`;
  const trainEnd = DATA_END - 30 * DAY_MS;
  return {
    id: `${assetId}:${kind}:${subject}:v${version}`,
    asset_id: assetId,
    kind,
    subject,
    version,
    status: 'active',
    trained_at: new Date(trainedAt).toISOString(),
    train_start: new Date(DATA_START).toISOString(),
    train_end: new Date(trainEnd).toISOString(),
    n_samples: Math.round((trainEnd - DATA_START) / DAY_MS) + 1,
    code_fingerprint: CODE_FP,
    data_fingerprint: hex(`data:${key}`, 12),
    size_bytes: kind === 'behaviour_reference' ? 184_320 : kind === 'baseline' ? 3_412 : 9_870,
    sha256: hex(`sha:${key}`, 64),
    metrics: {},
    reason: 'first_fit',
    stale_reason: null,
    ...extra,
  };
}

/**
 * Realistic store contents: one HST baseline per response sensor, one behaviour reference and
 * one departure reference per asset. On the dam one baseline is stale (`code_changed`), so the
 * UI shows a stale row with its reason. Assets without sensors have no stored models.
 */
export function buildModelArtifacts(assetId: string, sensors: Sensor[], now = Date.now()) {
  if (!sensors.length) return [];
  const trained = now - 3 * DAY_MS - 4 * 3_600_000;
  const responses = sensors.filter((s) => s.role === 'response');
  const out: ModelArtifact[] = responses.map((s) => {
    const r = hash01(`${assetId}:${s.code}`);
    return artifact(assetId, 'baseline', s.code, 2, trained, {
      reason: 'scheduled_refit',
      metrics: {
        r2: Number((0.86 + 0.12 * r).toFixed(3)),
        rmse: Number((0.4 + 1.6 * r).toFixed(3)),
        sigma_cv: Number((0.5 + 1.9 * r).toFixed(3)),
      },
    });
  });
  out.push(
    artifact(assetId, 'behaviour_reference', 'asset', 1, trained, {
      metrics: {
        n_components: 3,
        explained_variance: 0.912,
        t2_limit: 11.34,
        spe_limit: 2.87,
      },
    }),
    artifact(assetId, 'departure_reference', 'asset', 1, trained, {
      metrics: { threshold: 3.5, n_sensors: responses.length },
    }),
  );
  if (assetId === 'alpine-dam') {
    const i = out.findIndex((a) => a.kind === 'baseline' && a.subject === 'PZ-03');
    const prev = out[i];
    if (prev) {
      out[i] = {
        ...prev,
        version: 1,
        id: `${prev.asset_id}:baseline:PZ-03:v1`,
        status: 'stale',
        trained_at: new Date(now - 41 * DAY_MS).toISOString(),
        code_fingerprint: '9a1be07c33d1',
        reason: 'first_fit',
        stale_reason: 'code_changed',
      };
    }
  }
  return out;
}

export function storeSummary(assetId: string, artifacts: ModelArtifact[]): ModelStoreSummary {
  const now = Date.now();
  return {
    asset_id: assetId,
    artifacts,
    active: artifacts.filter((a) => a.status === 'active').length,
    stale: artifacts.filter((a) => a.status === 'stale').length,
    total_bytes: artifacts.reduce((n, a) => n + a.size_bytes, 0),
    next_scheduled_refit: artifacts.length ? new Date(now + 27 * DAY_MS).toISOString() : null,
    last_hit_ratio: artifacts.length ? 0.94 : null,
  };
}

/** Refit every stale / failed artifact (except a deleted sensor's) of the requested kinds: old -> superseded, new active. */
export function refitArtifacts(artifacts: ModelArtifact[], kinds: ModelKind[] | null) {
  const now = Date.now();
  const next: ModelArtifact[] = [];
  for (const a of artifacts) {
    const due =
      (a.status === 'stale' || a.status === 'failed') &&
      a.stale_reason !== 'sensor_deleted' && // a deleted instrument is never refit
      (!kinds || kinds.includes(a.kind));
    if (!due) {
      next.push(a);
      continue;
    }
    next.push({ ...a, status: 'superseded' });
    const v = a.version + 1;
    next.push({
      ...a,
      id: `${a.asset_id}:${a.kind}:${a.subject}:v${v}`,
      version: v,
      status: 'active',
      trained_at: new Date(now).toISOString(),
      code_fingerprint: CODE_FP,
      sha256: hex(`sha:${a.id}:v${v}`, 64),
      reason: 'manual',
      stale_reason: null,
    });
  }
  return next;
}
