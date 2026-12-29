import { useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useParams } from 'react-router';
import { errorMessage } from '../../api/client';
import { useAsset } from '../../api/hooks/assets';
import { qk } from '../../api/keys';
import { sendOp, useInspections, useReadingFlags, useSetFlag } from '../../api/hooks/field';
import { useReadings, useSensors } from '../../api/hooks/sensors';
import type { InspectionCreate, Sensor } from '../../api/types';
import { Dialog } from '../../components/Dialog';
import { ErrorBox, Pending } from '../../components/Feedback';
import { toast } from '../../components/toastStore';
import { fmt, fmtDateTime } from '../../components/viz';
import { readAckName, saveAckName } from '../asset/ackName';
import './field.css';
import { flush, idbStore, newOpId, type FieldOp, type OpStore } from './queue';

const RECENT = 24;
const CONDITIONS = [
  ['ok', 'OK'],
  ['concern', 'Concern'],
  ['urgent', 'Urgent'],
] as const;

function useOnline() {
  const [online, setOnline] = useState(typeof navigator === 'undefined' || navigator.onLine);
  useEffect(() => {
    const on = () => setOnline(true);
    const off = () => setOnline(false);
    window.addEventListener('online', on);
    window.addEventListener('offline', off);
    return () => {
      window.removeEventListener('online', on);
      window.removeEventListener('offline', off);
    };
  }, []);
  return online;
}

/**
 * v0.8 field page (phone-first): manual readings and inspections are saved on the device and
 * sent when online; recent readings can be marked invalid (the raw value is kept).
 */
export function FieldPage({ store: injected }: { store?: OpStore }) {
  const { assetId = '' } = useParams();
  const store = useMemo(() => injected ?? idbStore(), [injected]);
  const asset = useAsset(assetId);
  const sensors = useSensors(assetId);
  const online = useOnline();
  const qc = useQueryClient();
  const [pending, setPending] = useState(0);
  const [syncing, setSyncing] = useState(false);
  const [name, setName] = useState(() => readAckName());
  const [code, setCode] = useState('');
  const response = useMemo(
    () => (sensors.data ?? []).filter((x) => x.role === 'response'),
    [sensors.data],
  );
  const sensor = response.find((x) => x.code === code);

  const refresh = useCallback(
    () => store.all().then((ops) => setPending(ops.filter((o) => o.assetId === assetId).length)),
    [store, assetId],
  );
  const sync = useCallback(async () => {
    setSyncing(true);
    try {
      const r = await flush(store, sendOp);
      if (r.sent) {
        toast.success(`Sent ${r.sent} saved item(s)`);
        void qc.invalidateQueries({ queryKey: qk.inspections(assetId) });
        void qc.invalidateQueries({ queryKey: ['sensor', assetId] });
      }
      for (const x of r.rejected) toast.error(`Not accepted by the server: ${x.reason}`);
    } finally {
      setSyncing(false);
      void refresh();
    }
  }, [store, refresh, qc, assetId]);
  useEffect(() => void refresh(), [refresh]);
  useEffect(() => {
    if (online) void sync();
  }, [online, sync]);

  const save = async (op: FieldOp) => {
    if (name.trim()) saveAckName(name.trim());
    await store.put(op);
    await refresh();
    if (online) await sync();
    else toast.success('Saved on this device; it will be sent when you are online');
  };

  if (asset.isError) return <ErrorBox error={asset.error} />;
  return (
    <div className="field-page">
      <nav aria-label="Breadcrumb" className="crumbs">
        <Link to="/assets">Assets</Link>
        <span aria-hidden="true">/</span>
        <Link to={`/assets/${assetId}`}>{asset.data?.name ?? assetId}</Link>
        <span aria-hidden="true">/</span>
        <span aria-current="page">Field</span>
      </nav>
      <header className="field-head">
        <h1>Field work</h1>
        <p className="muted" role="status">
          <span className={online ? undefined : 'field-offline'}>
            {online ? 'Online' : 'Offline: entries are kept on this device'}
          </span>
          {pending > 0 && ` · ${pending} waiting to be sent`}
          {pending > 0 && online && (
            <button type="button" className="btn btn-sm" disabled={syncing} onClick={sync}>
              {syncing ? 'Sending…' : 'Send now'}
            </button>
          )}
        </p>
      </header>
      <section className="field-card" aria-label="Who and where">
        <div className="field">
          <label htmlFor="field-name">Your name</label>
          <input
            id="field-name"
            type="text"
            value={name}
            onChange={(e) => setName(e.target.value)}
            autoComplete="name"
          />
        </div>
        <div className="field">
          <label htmlFor="field-instrument">Instrument</label>
          <select id="field-instrument" value={code} onChange={(e) => setCode(e.target.value)}>
            <option value="">None (general inspection)</option>
            {response.map((x) => (
              <option key={x.code} value={x.code}>
                {x.code} · {x.kind} · {x.zone}
              </option>
            ))}
          </select>
        </div>
      </section>
      {sensors.isPending && <Pending>Loading instruments…</Pending>}
      {sensor && (
        <ManualForm
          sensor={sensor}
          name={name}
          onSave={(reading) =>
            save({ id: newOpId(), assetId, kind: 'manual', code: sensor.code, reading })
          }
        />
      )}
      <InspectionForm
        sensor={sensor}
        name={name}
        onSave={(inspection, photos) =>
          save({ id: newOpId(), assetId, kind: 'inspection', inspection, photos })
        }
      />
      {sensor && online && <RecentReadings assetId={assetId} sensor={sensor} name={name} />}
      {online && <Inspections assetId={assetId} />}
    </div>
  );
}

function nowLocal() {
  const d = new Date();
  d.setSeconds(0, 0);
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

function ManualForm({
  sensor,
  name,
  onSave,
}: {
  sensor: Sensor;
  name: string;
  onSave: (r: { timestamp: string; value: number; reader_id: string; notes?: string }) => void;
}) {
  const [value, setValue] = useState('');
  const [at, setAt] = useState(nowLocal);
  const [notes, setNotes] = useState('');
  const v = Number(value.replace(',', '.'));
  const ok = value.trim() !== '' && Number.isFinite(v) && name.trim() !== '';
  return (
    <form
      className="field-card"
      aria-label="Manual reading"
      onSubmit={(e) => {
        e.preventDefault();
        if (!ok) return;
        onSave({
          timestamp: new Date(at).toISOString(),
          value: v,
          reader_id: name.trim(),
          ...(notes.trim() ? { notes: notes.trim() } : {}),
        });
        setValue('');
        setNotes('');
        setAt(nowLocal());
      }}
    >
      <h2>Manual reading: {sensor.code}</h2>
      <div className="field">
        <label htmlFor="manual-value">Value ({sensor.unit})</label>
        <input
          id="manual-value"
          type="text"
          inputMode="decimal"
          value={value}
          onChange={(e) => setValue(e.target.value)}
        />
      </div>
      <div className="field">
        <label htmlFor="manual-at">Taken at</label>
        <input
          id="manual-at"
          type="datetime-local"
          className="input"
          value={at}
          onChange={(e) => setAt(e.target.value)}
        />
      </div>
      <div className="field">
        <label htmlFor="manual-notes">Notes</label>
        <input
          id="manual-notes"
          type="text"
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
          maxLength={500}
        />
      </div>
      {!name.trim() && <p className="small muted">Enter your name first.</p>}
      <button type="submit" className="btn btn-primary" disabled={!ok}>
        Save reading
      </button>
    </form>
  );
}

function InspectionForm({
  sensor,
  name,
  onSave,
}: {
  sensor?: Sensor;
  name: string;
  onSave: (i: InspectionCreate, photos: Blob[]) => void;
}) {
  const [condition, setCondition] = useState<InspectionCreate['condition']>('ok');
  const [note, setNote] = useState('');
  const [photos, setPhotos] = useState<File[]>([]);
  const ok = name.trim() !== '';
  return (
    <form
      className="field-card"
      aria-label="Inspection"
      onSubmit={(e) => {
        e.preventDefault();
        if (!ok) return;
        onSave(
          {
            condition,
            note: note.trim(),
            inspector: name.trim(),
            observed_at: new Date().toISOString(),
            ...(sensor ? { sensor_code: sensor.code, zone: sensor.zone } : {}),
          },
          photos,
        );
        setNote('');
        setPhotos([]);
      }}
    >
      <h2>Inspection{sensor ? `: ${sensor.code}` : ''}</h2>
      <fieldset className="field">
        <legend>Condition</legend>
        <div>
          {CONDITIONS.map(([c, label]) => (
            <label key={c} className="check">
              <input
                type="radio"
                name="condition"
                checked={condition === c}
                onChange={() => setCondition(c)}
              />
              {label}
            </label>
          ))}
        </div>
      </fieldset>
      <div className="field">
        <label htmlFor="insp-note">What did you see?</label>
        <textarea
          id="insp-note"
          value={note}
          onChange={(e) => setNote(e.target.value)}
          maxLength={4000}
        />
      </div>
      <div className="field">
        <label htmlFor="insp-photos">Photos</label>
        <input
          id="insp-photos"
          type="file"
          accept="image/jpeg,image/png,image/webp"
          capture="environment"
          multiple
          onChange={(e) => setPhotos([...(e.target.files ?? [])])}
        />
        {photos.length > 0 && (
          <span className="muted small">{photos.length} photo(s) attached</span>
        )}
      </div>
      <button type="submit" className="btn btn-primary" disabled={!ok}>
        Save inspection
      </button>
    </form>
  );
}

function RecentReadings({
  assetId,
  sensor,
  name,
}: {
  assetId: string;
  sensor: Sensor;
  name: string;
}) {
  const readings = useReadings(assetId, sensor.code, 'h', 'raw');
  const flags = useReadingFlags(assetId, sensor.code);
  const setFlag = useSetFlag(assetId, sensor.code);
  const flagged = new Set((flags.data ?? []).map((f) => Date.parse(f.timestamp)));
  const [asking, setAsking] = useState<{ timestamp: string; clear: boolean } | null>(null);
  if (readings.isPending) return <Pending>Loading readings…</Pending>;
  if (readings.isError) return <ErrorBox error={readings.error} />;
  // newest first: the reading just taken is the one to check
  const ts = readings.data.timestamps.slice(-RECENT).reverse();
  const vals = readings.data.values.slice(-RECENT).reverse();
  return (
    <section className="field-card" aria-labelledby="recent-h">
      <h2 id="recent-h">Recent readings: {sensor.code}</h2>
      <p className="small muted">
        Newest first. Marking a reading invalid keeps the stored value; analyses leave it out.
        {!name.trim() && ' Enter your name to mark readings.'}
      </p>
      <ul className="field-readings" aria-label="Recent readings">
        {ts.map((t, i) => {
          const bad = flagged.has(Date.parse(t));
          return (
            <li key={t} className={bad ? 'flagged' : undefined}>
              <span>{fmtDateTime(t)}</span>
              <span className="mono">
                {vals[i] == null ? '—' : fmt(vals[i]!)} {sensor.unit}
              </span>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                disabled={setFlag.isPending || !name.trim()}
                onClick={() => setAsking({ timestamp: t, clear: bad })}
              >
                {bad ? 'Mark valid' : 'Mark invalid'}
              </button>
            </li>
          );
        })}
      </ul>
      {asking && (
        <FlagDialog
          clear={asking.clear}
          when={fmtDateTime(asking.timestamp)}
          pending={setFlag.isPending}
          onCancel={() => setAsking(null)}
          onConfirm={(reason) =>
            setFlag.mutate(
              { timestamp: asking.timestamp, reason, by: name.trim(), clear: asking.clear },
              {
                onSuccess: () => {
                  toast.success(asking.clear ? 'Reading marked valid' : 'Reading marked invalid');
                  setAsking(null);
                },
                onError: (err) => toast.error(errorMessage(err)),
              },
            )
          }
        />
      )}
    </section>
  );
}

function FlagDialog({
  clear,
  when,
  pending,
  onConfirm,
  onCancel,
}: {
  clear: boolean;
  when: string;
  pending: boolean;
  onConfirm: (reason: string) => void;
  onCancel: () => void;
}) {
  const [reason, setReason] = useState('');
  const ok = reason.trim().length >= 3;
  const action = clear ? 'Mark valid' : 'Mark invalid';
  return (
    <Dialog
      title={`${action}: reading of ${when}`}
      onClose={onCancel}
      initialFocus="#flag-reason"
      actions={
        <>
          <button type="button" className="btn" onClick={onCancel}>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={!ok || pending}
            onClick={() => onConfirm(reason.trim())}
          >
            {action}
          </button>
        </>
      }
    >
      <p>
        {clear
          ? 'Analyses will use this reading again.'
          : 'The stored value is kept; analyses leave this reading out.'}
      </p>
      <div className="field">
        <label htmlFor="flag-reason">Reason</label>
        <input
          id="flag-reason"
          type="text"
          maxLength={500}
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          aria-describedby="flag-reason-hint"
        />
        <span id="flag-reason-hint" className="muted small">
          At least 3 characters. Recorded in the audit log with your name.
        </span>
      </div>
    </Dialog>
  );
}

function Inspections({ assetId }: { assetId: string }) {
  const list = useInspections(assetId);
  if (list.isPending || list.isError || list.data.length === 0) return null;
  return (
    <section className="field-card" aria-labelledby="insp-h">
      <h2 id="insp-h">Recent inspections</h2>
      <ul className="field-list" aria-label="Inspections">
        {list.data.slice(0, 10).map((i) => (
          <li key={i.id}>
            <span className={`field-cond is-${i.condition}`}>
              {CONDITIONS.find(([c]) => c === i.condition)?.[1] ?? i.condition}
            </span>
            <span>
              {fmtDateTime(i.observed_at)}
              {i.sensor_code ? ` · ${i.sensor_code}` : ''} · {i.inspector}
              {i.note ? `: ${i.note}` : ''}
              {(i.photos ?? []).length > 0 && ` (${(i.photos ?? []).length} photo(s))`}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}
