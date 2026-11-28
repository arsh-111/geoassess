import type { ModelArtifact, ModelKind, ModelStoreSummary } from '../../api/types';

export const KIND_LABEL: Record<ModelKind, string> = {
  baseline: 'Expected-reading baseline',
  behaviour_reference: 'Behaviour reference',
  departure_reference: 'Departure reference',
  lag: 'Lag model',
  forecast: 'Forecast model',
};

/** Why a stored model can no longer be reused, in plain language. */
const REASON_TEXT: Record<string, string> = {
  code_changed: 'The analysis code has changed since this model was trained.',
  schema_changed: 'The stored format changed; the model must be trained again.',
  schema_version: 'The stored format changed; the model must be trained again.',
  sensor_set_changed: 'Instruments were added or removed since this model was trained.',
  data_changed: 'Readings inside the training period were changed or added.',
  training_data_changed: 'Readings inside the training period were changed or added.',
  refit_due: 'It is due for its scheduled refit (enough new data has arrived).',
  scheduled: 'It is due for its scheduled refit (enough new data has arrived).',
  manual: 'A retrain was requested; it will be replaced when the refit finishes.',
  checksum_mismatch: 'The stored file failed its integrity check and will not be used.',
  hash_mismatch: 'The stored file failed its integrity check and will not be used.',
  tampered: 'The stored file failed its integrity check and will not be used.',
  load_failed: 'The stored file could not be read.',
  fit_failed: 'Training failed, for example because there was too little data.',
  sensor_deleted: 'Instrument deleted; kept for history.',
  asset_deleted: 'Asset deleted; kept for history.',
  inputs_changed: 'The inputs of this model (drivers or settings) changed since it was trained.',
};

/** Why a model was (re)trained. */
const TRAIN_REASON_TEXT: Record<string, string> = {
  first_fit: 'first fit',
  scheduled_refit: 'scheduled refit',
  manual: 'manual retrain',
  code_changed: 'code changed',
  data_changed: 'training data changed',
  sensor_set_changed: 'instruments changed',
  schema_changed: 'stored format changed',
  checksum_mismatch: 'integrity check failed',
  load_failed: 'stored file unreadable',
  restore_failed: 'restore failed',
};

const humanize = (code: string) => {
  const s = code.replace(/[_-]+/g, ' ').trim();
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : '';
};

export function staleReasonText(a: Pick<ModelArtifact, 'status' | 'stale_reason'>): string | null {
  if (a.status !== 'stale' && a.status !== 'failed') return null;
  const code = a.stale_reason?.trim();
  if (!code) return a.status === 'failed' ? 'Training or loading failed.' : 'Needs a refit.';
  const known = REASON_TEXT[code.toLowerCase()];
  return known ?? `${humanize(code)}.`;
}

export const trainReasonText = (r: string) => TRAIN_REASON_TEXT[r] ?? humanize(r).toLowerCase();

/** "just now", "12 min ago", "5 h ago", "3 d ago". */
export function ageText(iso: string, now = Date.now()): string {
  const ms = Math.max(0, now - Date.parse(iso));
  const min = Math.floor(ms / 60_000);
  if (min < 1) return 'just now';
  if (min < 60) return `${min} min ago`;
  const h = Math.floor(min / 60);
  if (h < 48) return `${h} h ago`;
  return `${Math.floor(h / 24)} d ago`;
}

export function bytesText(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(n < 10 * 1024 ? 1 : 0)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

const METRIC_LABEL: Record<string, string> = {
  r2: 'R²',
  rmse: 'RMSE',
  cv_rmse: 'CV RMSE',
  sigma_cv: 'σ (CV)',
  sigma: 'σ',
  explained_variance: 'Explained var.',
  n_components: 'Components',
  t2_limit: 'T² limit',
  spe_limit: 'SPE limit',
  false_alarm_rate: 'False alarms',
  threshold: 'Threshold',
  n_sensors: 'Instruments',
  mae: 'MAE',
  crps: 'CRPS',
  coverage: 'Coverage',
};
const PERCENT = new Set(['explained_variance', 'false_alarm_rate', 'coverage']);
const ORDER = Object.keys(METRIC_LABEL);

/** Up to `max` metrics, known ones first in a fixed order, formatted to sensible precision. */
export function keyMetrics(metrics: Record<string, number> | undefined, max = 3) {
  const entries = Object.entries(metrics ?? {}).filter(([, v]) => Number.isFinite(v));
  entries.sort(([a], [b]) => {
    const ia = ORDER.indexOf(a);
    const ib = ORDER.indexOf(b);
    return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib) || a.localeCompare(b);
  });
  return entries.slice(0, max).map(([k, v]) => ({
    key: k,
    label: METRIC_LABEL[k] ?? humanize(k),
    value: PERCENT.has(k)
      ? `${(v * 100).toFixed(1)} %`
      : Number.isInteger(v)
        ? String(v)
        : Math.abs(v) >= 100
          ? v.toFixed(0)
          : v.toFixed(Math.abs(v) >= 10 ? 1 : 2),
  }));
}

const STATUS_RANK: Record<ModelArtifact['status'], number> = {
  failed: 0,
  stale: 1,
  active: 2,
  superseded: 3,
};

/** Problems first, then by kind and subject, newest version first. */
export function sortArtifacts(list: ModelArtifact[]) {
  const kinds = Object.keys(KIND_LABEL);
  return [...list].sort(
    (a, b) =>
      STATUS_RANK[a.status] - STATUS_RANK[b.status] ||
      kinds.indexOf(a.kind) - kinds.indexOf(b.kind) ||
      a.subject.localeCompare(b.subject) ||
      b.version - a.version,
  );
}

/** "16 active, 1 stale · trained 3 d ago" (newest training among current models). */
export function healthLine(s: ModelStoreSummary, now = Date.now()): string {
  const failed = s.artifacts.filter((a) => a.status === 'failed').length;
  const parts = [`${s.active} active`];
  if (s.stale) parts.push(`${s.stale} stale`);
  if (failed) parts.push(`${failed} failed`);
  const current = s.artifacts.filter((a) => a.status !== 'superseded');
  const newest = current.reduce<string | null>(
    (m, a) => (m === null || Date.parse(a.trained_at) > Date.parse(m) ? a.trained_at : m),
    null,
  );
  return newest ? `${parts.join(', ')} · trained ${ageText(newest, now)}` : parts.join(', ');
}
