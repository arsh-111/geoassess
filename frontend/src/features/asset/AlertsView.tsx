import { useMemo, useState } from 'react';
import { ApiError, errorMessage } from '../../api/client';
import { useAckAlert, useAlerts } from '../../api/hooks/analytics';
import { useExportFieldReport } from '../../api/hooks/twin';
import type { AlertAck, AlertEpisode, AlertSource, FieldCause } from '../../api/types';
import { FIELD_CAUSES, fieldCauseText } from './fieldCause';
import { readAckName, saveAckName } from './ackName';
import { DEFAULT_FILTER, filterEpisodes, type AlertFilter } from './alertFilter';
import { Dialog } from '../../components/Dialog';
import { ErrorBox, Pending } from '../../components/Feedback';
import { StatusPill } from '../../components/StatusPill';
import { toast } from '../../components/toastStore';
import { AlertTimeline, fmt, fmtDate, fmtDateTime, verdictText } from '../../components/viz';

const SOURCES: { id: AlertSource; label: string }[] = [
  { id: 'health', label: 'Sensor health' },
  { id: 'quality', label: 'Data quality' },
  { id: 'behaviour', label: 'Behaviour' },
  { id: 'mspc', label: 'Multivariate' },
  { id: 'self_check', label: 'Self-check' },
];

const readName = readAckName;
const saveName = saveAckName;

/**
 * Asset-level alert history: timeline of episodes (+ ground-truth incidents), filters,
 * episode detail with acknowledgement. Clicking an episode selects its sensor and moves
 * the time slider to its start.
 */
export function AlertsView({
  assetId,
  selectedSensor,
  onSelectSensor,
  onMoveTime,
}: {
  assetId: string;
  selectedSensor: string | null;
  onSelectSensor: (code: string) => void;
  onMoveTime: (ms: number) => void;
}) {
  const alerts = useAlerts(assetId);
  const [filter, setFilter] = useState<AlertFilter>(DEFAULT_FILTER);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [acking, setAcking] = useState<AlertEpisode | null>(null);
  const [verifying, setVerifying] = useState(false);
  const exportReport = useExportFieldReport(assetId);

  const episodes = useMemo(
    () => filterEpisodes(alerts.data?.episodes ?? [], filter),
    [alerts.data, filter],
  );
  const all = alerts.data?.episodes ?? [];
  const active = all.filter((e) => !e.end).length;
  const unacked = all.filter((e) => !e.acknowledged).length;
  const selected = all.find((e) => e.id === selectedId) ?? null;

  if (alerts.isPending) return <Pending>Loading alert history…</Pending>;
  if (alerts.isError)
    return <ErrorBox error={alerts.error} onRetry={() => void alerts.refetch()} />;
  const t = alerts.data;

  const pick = (e: AlertEpisode) => {
    setSelectedId(e.id);
    if (e.sensor_code) onSelectSensor(e.sensor_code);
    onMoveTime(Date.parse(e.start));
  };

  return (
    <div className="dock-view alerts-view">
      <div className="dock-toolbar" role="group" aria-label="Alert filters">
        <span className="muted small" role="status">
          {all.length} episodes · {active} active · {unacked} not acknowledged
        </span>
        <button
          type="button"
          className="btn btn-sm"
          disabled={exportReport.isPending}
          onClick={() =>
            exportReport.mutate(undefined, {
              onError: (err) => toast.error(`Export failed: ${errorMessage(err)}`),
            })
          }
          title="Download both signals per instrument, open escalations and field-verified alerts (JSON)"
        >
          {exportReport.isPending ? 'Exporting…' : 'Export field report'}
        </button>
        <span className="seg" role="group" aria-label="Level">
          {(['all', 'ALERT', 'WATCH'] as const).map((l) => (
            <button
              key={l}
              type="button"
              className="btn"
              aria-pressed={filter.level === l}
              onClick={() => setFilter({ ...filter, level: l })}
            >
              {l === 'all' ? 'All levels' : l === 'ALERT' ? 'Alert' : 'Watch'}
            </button>
          ))}
        </span>
        {SOURCES.map((s) => {
          const on = filter.sources.includes(s.id);
          return (
            <button
              key={s.id}
              type="button"
              className="chip-btn"
              aria-pressed={on}
              onClick={() =>
                setFilter({
                  ...filter,
                  sources: on
                    ? filter.sources.filter((x) => x !== s.id)
                    : [...filter.sources, s.id],
                })
              }
            >
              {s.label}
            </button>
          );
        })}
        <label className="inline-field small">
          <input
            type="checkbox"
            checked={filter.openOnly}
            onChange={(e) => setFilter({ ...filter, openOnly: e.target.checked })}
          />
          Active only
        </label>
        <label className="inline-field small">
          <input
            type="checkbox"
            checked={filter.unackedOnly}
            onChange={(e) => setFilter({ ...filter, unackedOnly: e.target.checked })}
          />
          Not acknowledged
        </label>
      </div>
      <div className="alerts-main">
        <AlertTimeline
          title="When alerts triggered"
          episodes={episodes}
          events={t.events ?? []}
          start={t.start}
          end={t.end}
          selectedId={selectedId}
          selectedSensor={selectedSensor}
          onSelectEpisode={(e) => {
            const ep = all.find((x) => x.id === e.id);
            if (ep) pick(ep);
          }}
        />
        <aside className="episode-detail" aria-label="Selected alert episode" aria-live="polite">
          {selected ? (
            <>
              <div className="episode-head">
                <StatusPill status={selected.level} />
                <strong>{selected.title}</strong>
              </div>
              <dl className="kv">
                <div>
                  <dt>Sensor</dt>
                  <dd className="mono">{selected.sensor_code ?? 'Asset level'}</dd>
                </div>
                <div>
                  <dt>Source</dt>
                  <dd>{SOURCES.find((s) => s.id === selected.source)?.label ?? selected.source}</dd>
                </div>
                <div>
                  <dt>Started</dt>
                  <dd className="mono">{fmtDate(selected.start)}</dd>
                </div>
                <div>
                  <dt>Ended</dt>
                  <dd className="mono">{selected.end ? fmtDate(selected.end) : 'still active'}</dd>
                </div>
                {selected.peak_z !== null && selected.peak_z !== undefined && (
                  <div>
                    <dt>Peak residual z</dt>
                    <dd className="mono">{fmt(selected.peak_z, 1)}</dd>
                  </div>
                )}
              </dl>
              {selected.reasons.length > 0 && (
                <ul className="small">
                  {selected.reasons.map((r) => (
                    <li key={r}>{r}</li>
                  ))}
                </ul>
              )}
              {selected.verdict && (
                <p className="small alert-verdict">
                  {verdictText(selected.verdict, selected.verdict_by, selected.verdict_at)}
                </p>
              )}
              {fieldCauseText(selected) && (
                <p className="small field-check">{fieldCauseText(selected)}</p>
              )}
              {selected.acknowledged ? (
                <>
                  <p className="small">
                    ✓ Acknowledged
                    {selected.acknowledged_by ? ` by ${selected.acknowledged_by}` : ''}
                    {selected.acknowledged_at ? ` on ${fmtDateTime(selected.acknowledged_at)}` : ''}
                    {selected.acknowledgement_note && (
                      <span className="ack-note">“{selected.acknowledgement_note}”</span>
                    )}
                  </p>
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => {
                      setVerifying(true);
                      setAcking(selected);
                    }}
                  >
                    Record field check…
                  </button>
                </>
              ) : (
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={() => {
                    setVerifying(false);
                    setAcking(selected);
                  }}
                >
                  Acknowledge…
                </button>
              )}
            </>
          ) : (
            <p className="muted small">
              Select an episode to see its reasons and acknowledge it. The 3D view jumps to the
              sensor and the time slider to the start date.
            </p>
          )}
        </aside>
      </div>
      {acking && (
        <AckDialog
          assetId={assetId}
          episode={acking}
          verify={verifying}
          onClose={() => setAcking(null)}
        />
      )}
    </div>
  );
}

/**
 * Acknowledge an episode (human in the loop): name required, optional note and an optional
 * field verification (cause confirmed on site + inspection date). With `verify` the dialog
 * records a field check on an already acknowledged episode and the cause is required.
 */
export function AckDialog({
  assetId,
  episode,
  verify = false,
  onClose,
}: {
  assetId: string;
  episode: AlertEpisode;
  verify?: boolean;
  onClose: () => void;
}) {
  const ack = useAckAlert(assetId);
  const [name, setName] = useState(readName);
  const [note, setNote] = useState('');
  const [cause, setCause] = useState<FieldCause | ''>(episode.field_cause ?? '');
  const [inspected, setInspected] = useState(() => new Date().toISOString().slice(0, 10));
  const [touched, setTouched] = useState(false);
  const causeError = verify && !cause ? 'Choose what the inspection found' : null;
  const dateError =
    cause && (!/^\d{4}-\d{2}-\d{2}$/.test(inspected) || Date.parse(inspected) > Date.now())
      ? 'Enter the inspection date (not in the future)'
      : null;
  const nameError =
    name.trim().length === 0
      ? 'Enter your name'
      : name.trim().length > 80
        ? 'Max 80 characters'
        : null;
  const noteError = note.length > 500 ? 'Max 500 characters' : null;
  const server = ack.error instanceof ApiError ? ack.error : null;
  const fieldErr = (f: string) => server?.fieldErrors.find((e) => e.field === f)?.message;
  const submit = () => {
    setTouched(true);
    if (nameError || noteError || causeError || dateError) return;
    const body: AlertAck = { acknowledged_by: name.trim(), note };
    if (cause) {
      body.field_cause = cause;
      body.inspected_at = `${inspected}T00:00:00Z`;
    }
    ack.mutate(
      { alertId: episode.id, body },
      {
        onSuccess: () => {
          saveName(name.trim());
          toast.success(`${verify ? 'Field check recorded' : 'Acknowledged'}: ${episode.title}`);
          onClose();
        },
      },
    );
  };
  return (
    <Dialog
      title={verify ? 'Record field check' : 'Acknowledge alert'}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="btn" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={ack.isPending}
            onClick={submit}
          >
            {ack.isPending ? 'Saving…' : verify ? 'Record field check' : 'Acknowledge'}
          </button>
        </>
      }
    >
      <form
        className="form"
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
        noValidate
      >
        <p className="small">
          <strong>{episode.sensor_code ?? 'Asset'}</strong> · {episode.title} · since{' '}
          {fmtDate(episode.start)}
        </p>
        <label className="field">
          <span>Your name</span>
          <input
            className="input"
            value={name}
            maxLength={120}
            onChange={(e) => setName(e.target.value)}
            aria-invalid={Boolean((touched && nameError) || fieldErr('acknowledged_by'))}
            aria-describedby="ack-name-err"
            autoComplete="name"
          />
          <span id="ack-name-err" className="field-error">
            {(touched && nameError) || fieldErr('acknowledged_by') || ''}
          </span>
        </label>
        <label className="field">
          <span>Note (optional)</span>
          <textarea
            className="input"
            rows={3}
            value={note}
            onChange={(e) => setNote(e.target.value)}
            aria-invalid={Boolean(noteError || fieldErr('note'))}
            aria-describedby="ack-note-err"
          />
          <span id="ack-note-err" className="field-error">
            {noteError || fieldErr('note') || ''}
          </span>
        </label>
        <label className="field">
          <span>Field verification{verify ? '' : ' (optional)'}</span>
          <select
            className="input"
            value={cause}
            onChange={(e) => setCause(e.target.value as FieldCause | '')}
            aria-invalid={Boolean((touched && causeError) || fieldErr('field_cause'))}
            aria-describedby="ack-cause-err"
          >
            <option value="">{verify ? 'Choose…' : 'Not inspected yet'}</option>
            {FIELD_CAUSES.map((c) => (
              <option key={c.id} value={c.id}>
                {c.label}
              </option>
            ))}
          </select>
          <span id="ack-cause-err" className="field-error">
            {(touched && causeError) || fieldErr('field_cause') || ''}
          </span>
        </label>
        {cause && (
          <label className="field">
            <span>Inspection date</span>
            <input
              className="input"
              type="date"
              value={inspected}
              max={new Date().toISOString().slice(0, 10)}
              onChange={(e) => setInspected(e.target.value)}
              aria-invalid={Boolean(touched && dateError)}
              aria-describedby="ack-date-err"
            />
            <span id="ack-date-err" className="field-error">
              {(touched && dateError) || ''}
            </span>
          </label>
        )}
        {ack.isError && !server?.fieldErrors.length && (
          <p className="field-error" role="alert">
            {errorMessage(ack.error)}
          </p>
        )}
      </form>
    </Dialog>
  );
}
