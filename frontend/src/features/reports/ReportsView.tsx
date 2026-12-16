import { useState } from 'react';
import { errorMessage } from '../../api/client';
import { downloadWithAuth } from '../../app/auth';
import {
  useCreateReportSchedule,
  useDeleteReportSchedule,
  useGeneratedReports,
  useReportNarrative,
  useReportSchedules,
} from '../../api/hooks/reports';
import type { ReportKind, ReportScheduleCreate } from '../../api/types';
import { ErrorBox, Pending } from '../../components/Feedback';
import { toast } from '../../components/toastStore';
import { fmtDateTime } from '../../components/viz';

const KIND: Record<ReportKind, string> = {
  status: 'Status report',
  gistm: 'GISTM monitoring evidence pack',
};

const CADENCE: Record<ReportScheduleCreate['cadence'], string> = {
  daily: 'Daily',
  weekly: 'Weekly (Mondays)',
  monthly: 'Monthly (1st)',
};

/**
 * v0.8 reports: preview the narrative (template, or rephrased by the assistant and kept only
 * if no number changed), download the PDF now, schedule recurring reports, download past ones.
 */
export function ReportsView({ assetId }: { assetId: string }) {
  const [kind, setKind] = useState<ReportKind>('status');
  const [assistant, setAssistant] = useState(false);
  const [preview, setPreview] = useState(false);
  const narrative = useReportNarrative(assetId, kind, assistant, preview);
  const query = new URLSearchParams({ kind, ...(assistant ? { assistant: 'true' } : {}) });
  const base = `/api/v1/assets/${encodeURIComponent(assetId)}`;

  return (
    <div className="reports-view">
      <section aria-labelledby="report-now-h">
        <h3 id="report-now-h" className="focus-h">
          Report now
        </h3>
        <label>
          Report{' '}
          <select value={kind} onChange={(e) => setKind(e.target.value as ReportKind)}>
            {Object.entries(KIND).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
        </label>
        {kind === 'gistm' && (
          <p className="small muted">
            Lists what the platform records against paraphrased GISTM monitoring requirements. It is
            not a conformance assessment.
          </p>
        )}
        <label className="inline-field">
          <input
            type="checkbox"
            checked={assistant}
            onChange={(e) => setAssistant(e.target.checked)}
          />
          Let the assistant rephrase the narrative (numbers are checked against the analyses)
        </label>
        <p>
          <button type="button" className="btn btn-sm" onClick={() => setPreview(true)}>
            Preview narrative
          </button>{' '}
          <a
            className="btn btn-sm"
            href={`${base}/report/pdf?${query.toString()}`}
            download
            onClick={onDownload}
          >
            Download PDF
          </a>
        </p>
        {preview &&
          (narrative.isPending ? (
            <Pending>Writing the report…</Pending>
          ) : narrative.isError ? (
            <ErrorBox error={narrative.error} onRetry={() => void narrative.refetch()} />
          ) : (
            <article aria-label="Report narrative">
              <p className="small muted">
                Written by {narrative.data.author === 'assistant' ? 'the assistant' : 'template'}
                {narrative.data.note ? ` — ${narrative.data.note}` : ''}
              </p>
              {narrative.data.sections.map((s) => (
                <div key={s.heading}>
                  <h4>{s.heading}</h4>
                  <p>{s.text}</p>
                </div>
              ))}
            </article>
          ))}
      </section>
      <Schedules assetId={assetId} kind={kind} />
      <Generated assetId={assetId} base={base} />
    </div>
  );
}

function Schedules({ assetId, kind }: { assetId: string; kind: ReportKind }) {
  const list = useReportSchedules(assetId);
  const create = useCreateReportSchedule(assetId);
  const remove = useDeleteReportSchedule(assetId);
  const [cadence, setCadence] = useState<ReportScheduleCreate['cadence']>('weekly');
  const [hour, setHour] = useState(6);
  const [assistant, setAssistant] = useState(false);

  return (
    <section aria-labelledby="report-sched-h">
      <h3 id="report-sched-h" className="focus-h">
        Scheduled reports
      </h3>
      <form
        className="inline-form"
        onSubmit={(e) => {
          e.preventDefault();
          create.mutate(
            { kind, cadence, hour_utc: hour, use_assistant: assistant },
            {
              onSuccess: () => toast.success('Report scheduled'),
              onError: (err) => toast.error(`Could not schedule: ${errorMessage(err)}`),
            },
          );
        }}
      >
        <label>
          Every{' '}
          <select
            value={cadence}
            onChange={(e) => setCadence(e.target.value as ReportScheduleCreate['cadence'])}
          >
            {Object.entries(CADENCE).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
        </label>{' '}
        <label>
          at{' '}
          <input
            type="number"
            min={0}
            max={23}
            value={hour}
            onChange={(e) => setHour(Math.max(0, Math.min(23, Number(e.target.value) || 0)))}
            style={{ width: '4em' }}
          />{' '}
          h UTC
        </label>{' '}
        <label className="inline-field">
          <input
            type="checkbox"
            checked={assistant}
            onChange={(e) => setAssistant(e.target.checked)}
          />
          assistant narrative
        </label>{' '}
        <button type="submit" className="btn btn-sm" disabled={create.isPending}>
          Schedule {KIND[kind].toLowerCase()}
        </button>
      </form>
      {list.isPending ? (
        <Pending>Loading schedules…</Pending>
      ) : list.isError ? (
        <ErrorBox error={list.error} onRetry={() => void list.refetch()} />
      ) : list.data.length === 0 ? (
        <p className="muted small">No scheduled report.</p>
      ) : (
        <ul aria-label="Report schedules">
          {list.data.map((r) => (
            <li key={r.id}>
              {KIND[r.kind ?? 'status']}: {CADENCE[r.cadence]} at {r.hour_utc}:00 UTC
              {r.use_assistant ? ', assistant narrative' : ''} · next {fmtDateTime(r.next_run)}
              {r.last_error ? ` · last run failed: ${r.last_error}` : ''}{' '}
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                disabled={remove.isPending}
                onClick={() => remove.mutate(r.id)}
                aria-label={`Stop the ${r.cadence} report`}
              >
                Stop
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function Generated({ assetId, base }: { assetId: string; base: string }) {
  const list = useGeneratedReports(assetId);
  return (
    <section aria-labelledby="report-gen-h">
      <h3 id="report-gen-h" className="focus-h">
        Past reports
      </h3>
      {list.isPending ? (
        <Pending>Loading reports…</Pending>
      ) : list.isError ? (
        <ErrorBox error={list.error} onRetry={() => void list.refetch()} />
      ) : list.data.length === 0 ? (
        <p className="muted small">No report generated by a schedule yet.</p>
      ) : (
        <ul aria-label="Generated reports">
          {list.data.map((r) => (
            <li key={r.id}>
              <a href={`${base}/reports/${r.id}/pdf`} download onClick={onDownload}>
                {fmtDateTime(r.created_at)}
              </a>{' '}
              <span className="small muted">
                {KIND[r.kind]} · {Math.round(r.size_bytes / 1024)} kB · {r.author}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function onDownload(e: React.MouseEvent<HTMLAnchorElement>) {
  downloadWithAuth(e)?.catch((err: unknown) => toast.error(errorMessage(err)));
}
