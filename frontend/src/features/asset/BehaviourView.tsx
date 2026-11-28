import { useEffect, useMemo, useState } from 'react';
import { errorMessage } from '../../api/client';
import { useAlerts, useBehaviour, useFindingVerdict } from '../../api/hooks/analytics';
import { useReadings } from '../../api/hooks/sensors';
import type {
  AlertTimeline,
  BehaviourAssessment,
  BehaviourFinding,
  BehaviourSummary,
  ModelHealth,
  Status,
  Verdict,
} from '../../api/types';
import { ErrorBox, Pending } from '../../components/Feedback';
import { StatusPill } from '../../components/StatusPill';
import { toast } from '../../components/toastStore';
import {
  ClusterSwimlane,
  ContributionBars,
  ControlChart,
  DAY,
  DepartureHeatmap,
  EmbeddingScatter,
  FindingCard,
  fmt,
  fmtDate,
  longDate,
  PROJECTION_LABEL,
  PROJECTION_NOTE,
  TimeSeriesChart,
  TrackRecordCard,
  VERDICT_LABEL,
  type Projection,
} from '../../components/viz';
import { readingChartProps } from '../analytics/charts';
import { useWorkspace } from '../workspace/workspaceStore';
import { readAckName, saveAckName } from './ackName';
import { verdictAck, verdictTargets } from './findingVerdict';

const HEALTH: Record<ModelHealth['status'], { icon: string; text: string; cls: string }> = {
  healthy: { icon: '✓', text: 'Model healthy', cls: 'OK' },
  degraded: { icon: '▲', text: 'Model degraded', cls: 'WATCH' },
  retrain_recommended: { icon: '●', text: 'Retrain recommended', cls: 'ALERT' },
};

export function ModelHealthBadge({ health }: { health: ModelHealth }) {
  const h = HEALTH[health.status];
  return (
    <details className="health-badge">
      <summary
        className={`pill pill-${h.cls}`}
        title={health.notes.length ? health.notes.join('\n') : undefined}
      >
        <span aria-hidden="true">{h.icon}</span> {h.text}
      </summary>
      <div className="health-pop small">
        <p>
          Reference period {fmtDate(health.reference_start)} – {fmtDate(health.reference_end)}
        </p>
        <p>
          Explained variance {fmt(health.explained_variance_ratio * 100, 0)} % · false-alarm rate in
          reference {fmt(health.reference_false_alarm_rate * 100, 1)} %
        </p>
        <p className="muted">Updated {fmtDate(health.last_updated)}</p>
        {health.notes.length > 0 && (
          <ul>
            {health.notes.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
        )}
      </div>
    </details>
  );
}

const STEPS: { at: number; text: string }[] = [
  { at: 0, text: 'Loading the readings of every instrument' },
  { at: 3, text: 'Comparing each instrument with its own reference period' },
  { at: 8, text: 'Fitting the asset-wide model (MSPC) and the behaviour map' },
  { at: 15, text: 'Grouping changes into findings and checking their evidence' },
  { at: 24, text: 'Scoring the track record against the alert history' },
];

/**
 * "Still computing" state for the first behaviour assessment of an asset (up to ~30 s on a
 * cold backend): elapsed time and what is typically being done at that point.
 */
export function ComputingState({ expectedSeconds = 30 }: { expectedSeconds?: number }) {
  const [t0] = useState(() => Date.now());
  const [elapsed, setElapsed] = useState(0);
  useEffect(() => {
    const id = window.setInterval(() => setElapsed(Math.round((Date.now() - t0) / 1000)), 1000);
    return () => window.clearInterval(id);
  }, [t0]);
  const step = [...STEPS].reverse().find((s) => elapsed >= s.at) ?? STEPS[0]!;
  return (
    <div className="computing" role="status" aria-live="polite">
      <strong>Assessing the behaviour of all sensors…</strong>
      <span className="small">
        {step.text}… <span className="muted">(typical step at this point)</span>
      </span>
      <progress
        max={expectedSeconds}
        value={Math.min(elapsed, expectedSeconds - 1)}
        aria-label="Elapsed time of the behaviour assessment"
      />
      <span className="muted small mono">
        {elapsed} s elapsed
        {elapsed > expectedSeconds
          ? ' - taking longer than usual (busy server), still working'
          : ` · usually up to ${expectedSeconds} s the first time, then cached`}
      </span>
      <span className="muted small">
        You can keep using the 3D view and the other panels meanwhile.
      </span>
    </div>
  );
}

/** Latest time whose statistic exceeds its limit (default contribution time). */
function lastExceedance(ts: string[], vals: (number | null)[], limit: number) {
  for (let i = vals.length - 1; i >= 0; i -= 1) {
    const v = vals[i];
    if (v !== null && v !== undefined && v > limit) return ts[i] ?? null;
  }
  return ts[ts.length - 1] ?? null;
}

const SUMMARY_STATUS: Record<BehaviourSummary['status'], { status: Status; text: string }> = {
  normal: { status: 'OK', text: 'Normal' },
  changing: { status: 'WATCH', text: 'Changing' },
  abnormal: { status: 'ALERT', text: 'Abnormal' },
  unknown: { status: 'UNKNOWN', text: 'Unknown' },
};

function StatusCard({
  summary,
  health,
}: {
  summary: BehaviourSummary | null | undefined;
  health: ModelHealth;
}) {
  if (!summary)
    return (
      <div className="beh-status">
        <p className="muted small">
          This server does not provide a behaviour summary yet; see the findings and charts below.
        </p>
        <ModelHealthBadge health={health} />
      </div>
    );
  const st = SUMMARY_STATUS[summary.status];
  const share = summary.sensors_total ? summary.sensors_departed / summary.sensors_total : 0;
  return (
    <div className={`beh-status is-${st.status}`}>
      <div className="beh-status-head">
        <StatusPill status={st.status} />
        <strong className="beh-status-word">{st.text}</strong>
        {summary.since && <span className="muted small">since {longDate(summary.since)}</span>}
        <span style={{ flex: 1 }} />
        <ModelHealthBadge health={health} />
      </div>
      <p className="beh-headline">{summary.headline}</p>
      <div className="beh-departed small">
        <span
          className="beh-departed-bar"
          role="meter"
          aria-valuemin={0}
          aria-valuemax={summary.sensors_total}
          aria-valuenow={summary.sensors_departed}
          aria-label="Instruments that departed from their reference"
        >
          <span style={{ width: `${Math.round(share * 100)}%` }} />
        </span>
        <span>
          <b className="mono">{summary.sensors_departed}</b> of{' '}
          <b className="mono">{summary.sensors_total}</b> instruments behave differently from their
          reference
        </span>
      </div>
    </div>
  );
}

function HelpPopover() {
  return (
    <details className="beh-help">
      <summary className="btn btn-ghost">How to read this</summary>
      <div className="beh-help-pop small" role="note">
        <p>
          Every instrument is compared with <b>its own reference period</b> (normally the first
          year), after removing what the loads (water level, rain, temperature…) explain.
        </p>
        <ul>
          <li>
            <b>Status</b> sums up whether instruments still behave as in that period.
          </li>
          <li>
            <b>Findings</b> group instruments that changed together, in engineering units: “before →
            after” is reference vs the recent window; the bar is the size of the change in standard
            deviations (σ). Confidence lists what supports or weakens it.
          </li>
          <li>
            <b>Where and when</b>: one row per instrument, one column per window. Warm cells are
            above the threshold; click one to select the instrument and show that date in 3D.
          </li>
          <li>
            <b>Track record</b> says how often such warnings were right on this asset, and what that
            is based on.
          </li>
          <li>
            Your <b>verdicts</b> (confirmed / false alarm / known cause) are stored on the
            finding&apos;s behaviour alert and feed the track record; acknowledgements on the
            instruments&apos; health alerts are left as they are.
          </li>
        </ul>
      </div>
    </details>
  );
}

/** Evidence of a finding: the sensor's reading vs expected around the finding start. */
function EvidenceChart({
  assetId,
  finding,
  alerts,
}: {
  assetId: string;
  finding: BehaviourFinding;
  alerts: AlertTimeline | undefined;
}) {
  const [code, setCode] = useState(finding.sensors[0] ?? '');
  const readings = useReadings(assetId, code);
  const props = useMemo(() => {
    const base = readingChartProps(readings.data, alerts, code);
    if (!base) return null;
    return {
      ...base,
      events: [
        ...(base.events ?? []),
        { id: 'finding-start', at: finding.started, label: 'Finding starts' },
      ],
    };
  }, [readings.data, alerts, code, finding.started]);
  const range = useMemo<[number, number]>(() => {
    const s = Date.parse(finding.started);
    return [s - 90 * DAY, s + 60 * DAY];
  }, [finding.started]);
  return (
    <div className="evidence">
      {finding.sensors.length > 1 && (
        <span className="seg" role="group" aria-label="Evidence for instrument">
          {finding.sensors.map((s) => (
            <button
              key={s}
              type="button"
              className="btn mono"
              aria-pressed={s === code}
              onClick={() => setCode(s)}
            >
              {s}
            </button>
          ))}
        </span>
      )}
      {readings.isPending ? (
        <Pending>Loading readings of {code}…</Pending>
      ) : readings.isError ? (
        <ErrorBox error={readings.error} onRetry={() => void readings.refetch()} />
      ) : props ? (
        <TimeSeriesChart
          key={code}
          title={`${code}: reading vs expected around ${longDate(finding.started)}`}
          height={190}
          initialRange={range}
          {...props}
        />
      ) : (
        <p className="muted">No readings for {code}.</p>
      )}
    </div>
  );
}

export function FindingsSection({
  assetId,
  findings,
  selectedSensor,
  onSelectSensor,
}: {
  assetId: string;
  findings: BehaviourFinding[];
  selectedSensor: string | null;
  onSelectSensor: (code: string) => void;
}) {
  const alerts = useAlerts(assetId);
  const mutation = useFindingVerdict(assetId);
  const [name, setName] = useState(readAckName);
  const [nameError, setNameError] = useState<string | null>(null);
  const [evidence, setEvidence] = useState<string | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [pendingId, setPendingId] = useState<string | null>(null);
  const targets = useMemo(() => verdictTargets(findings, alerts.data), [findings, alerts.data]);
  const anyVerdictable = [...(targets?.values() ?? [])].some((t) => t.episodes.length > 0);

  const selectAndFly = (code: string) => {
    onSelectSensor(code);
    useWorkspace.getState().flyTo(code);
  };

  const post = (f: BehaviourFinding, verdict: Verdict) => {
    const target = targets?.get(f.id);
    if (!target?.episodes.length) return;
    const by = name.trim();
    if (!by || by.length > 80) {
      setNameError('Enter your name (1-80 characters) to record a verdict.');
      document.getElementById('verdict-name')?.focus();
      return;
    }
    setNameError(null);
    saveAckName(by);
    setPendingId(f.id);
    setErrors((e) => ({ ...e, [f.id]: '' }));
    const acks = target.episodes.map((ep) => ({
      alertId: ep.id,
      body: verdictAck(ep, f, verdict, by),
    }));
    const kept = target.episodes
      .filter(
        (ep) =>
          ep.acknowledged &&
          ep.acknowledged_by &&
          ep.acknowledged_by.trim().toLowerCase() !== by.toLowerCase(),
      )
      .map((ep) => ep.acknowledged_by!);
    mutation.mutate(acks, {
      onSuccess: () =>
        toast.success(
          `Recorded “${VERDICT_LABEL[verdict]}” for this finding` +
            (target.sharedWith.length
              ? ` and ${target.sharedWith.length} other finding(s) sharing its behaviour alert`
              : '') +
            (kept.length ? ` (${[...new Set(kept)].join(', ')}'s acknowledgement is kept)` : ''),
        ),
      onError: (err) => setErrors((e) => ({ ...e, [f.id]: errorMessage(err) })),
      onSettled: () => setPendingId(null),
    });
  };

  /** Why a finding cannot take a verdict (null = it can). */
  const unavailable = (f: BehaviourFinding): string | null => {
    if (alerts.isPending) return 'Loading the alert timeline…';
    if (alerts.isError || !targets)
      return 'Alert timeline unavailable: verdicts cannot be recorded now.';
    if (!targets.get(f.id)?.episodes.length)
      return 'No behaviour alert is linked to this finding, so no verdict can be recorded (only behaviour alerts feed the track record).';
    return null;
  };

  /** Warning shown when the verdict target is shared with other findings. */
  const sharedNote = (f: BehaviourFinding): string | null => {
    const t = targets?.get(f.id);
    if (!t?.sharedWith.length) return null;
    const ids = t.episodes.map((e) => e.id).join(', ');
    const others = t.sharedWith.map((o) => `“${o.headline}”`).join('; ');
    return `Shared behaviour alert ${ids}: a verdict here also applies to ${others}.`;
  };

  if (!findings.length)
    return (
      <p className="beh-empty">
        <StatusPill status="OK" /> No findings: every instrument behaves as in its reference period.
      </p>
    );
  return (
    <div className="beh-findings">
      {anyVerdictable && (
        <div className="verdict-name small">
          <label htmlFor="verdict-name">Record verdicts as</label>
          <input
            id="verdict-name"
            className="input"
            value={name}
            maxLength={80}
            placeholder="Your name"
            aria-invalid={Boolean(nameError)}
            aria-describedby={nameError ? 'verdict-name-err' : undefined}
            onChange={(e) => setName(e.target.value)}
          />
          {nameError && (
            <span id="verdict-name-err" className="field-error">
              {nameError}
            </span>
          )}
        </div>
      )}
      {findings.map((f) => {
        const v = targets?.get(f.id);
        return (
          <FindingCard
            key={f.id}
            finding={f}
            verdict={v?.verdict}
            verdictBy={v?.by}
            verdictAt={v?.at}
            verdictUnavailable={unavailable(f)}
            verdictWarning={sharedNote(f)}
            onVerdict={(verdict) => post(f, verdict)}
            verdictPending={pendingId === f.id}
            verdictError={errors[f.id] || null}
            onSelectSensor={selectAndFly}
            selectedSensor={selectedSensor}
            evidenceOpen={evidence === f.id}
            onToggleEvidence={() => setEvidence(evidence === f.id ? null : f.id)}
          >
            {evidence === f.id && (
              <EvidenceChart assetId={assetId} finding={f} alerts={alerts.data} />
            )}
          </FindingCard>
        );
      })}
    </div>
  );
}

/** Push the departure matrix into the store for the optional 3D colouring layer. */
function useDepartureLayer(assetId: string, b: BehaviourAssessment | undefined) {
  useEffect(() => {
    const d = b?.departure;
    if (!b || !d) return;
    const scores: Record<string, (number | null)[]> = {};
    d.sensors.forEach((s, i) => (scores[s] = d.scores[i] ?? []));
    useWorkspace.getState().setDeparture({
      assetId,
      windowEnds: b.windows.map((w) => Date.parse(w)),
      scores,
      threshold: d.threshold,
    });
  }, [assetId, b]);
}

function AdvancedSection({
  b,
  selectedSensor,
  onSelectSensor,
  pickSensorAt,
}: {
  b: BehaviourAssessment;
  selectedSensor: string | null;
  onSelectSensor: (code: string) => void;
  pickSensorAt: (code: string, iso?: string) => void;
}) {
  const [method, setMethod] = useState<Projection>('pca');
  const [selTime, setSelTime] = useState<string | null>(null);
  const m = b.mspc;
  const at = useMemo(
    () => selTime ?? lastExceedance(m.timestamps, m.spe, m.spe_limit),
    [selTime, m],
  );
  const contributions = useMemo(() => {
    if (!at) return [];
    const i = m.timestamps.indexOf(at);
    return Object.entries(m.contributions ?? {}).map(([sensor, v]) => ({
      sensor,
      value: i >= 0 ? (v[i] ?? null) : null,
    }));
  }, [m, at]);
  const points = b.embeddings[method] ?? [];
  const hasUmap = (b.embeddings.umap ?? []).length > 0;
  return (
    <>
      <p className="muted small">
        The statistics behind the findings. {b.mspc.variables.length} sensors ·{' '}
        {b.mspc.n_components} components explain{' '}
        {fmt(b.mspc.explained_variance.reduce((s, v) => s + v, 0) * 100, 0)} % of the variation.
      </p>
      {(b.warnings.length > 0 || b.corrections.length > 0) && (
        <div className="beh-cards">
          {b.warnings.map((w) => (
            <button
              key={w.id}
              type="button"
              className={`beh-card is-${w.level}`}
              onClick={() => w.sensors[0] && pickSensorAt(w.sensors[0], w.raised_at)}
            >
              <span className={`pill pill-${w.level}`}>
                <span aria-hidden="true">{w.level === 'ALERT' ? '●' : '▲'}</span> Early warning
              </span>
              <strong>{w.title}</strong>
              <span className="small">{w.detail}</span>
              <span className="muted small">
                {fmtDate(w.raised_at)} · {w.sensors.join(', ')} · {w.evidence.join('; ')}
              </span>
            </button>
          ))}
          {b.corrections.map((c) => (
            <button
              key={`${c.sensor_code}-${c.start}`}
              type="button"
              className="beh-card is-correction"
              onClick={() => pickSensorAt(c.sensor_code, c.start)}
            >
              <span className="pill pill-UNKNOWN">
                <span aria-hidden="true">⟲</span> Self-correction (data only)
              </span>
              <strong className="mono">{c.sensor_code}</strong>
              <span className="small">
                {c.reason}: values {fmtDate(c.start)} – {c.end ? fmtDate(c.end) : 'now'} replaced by
                a PCA reconstruction for analytics; raw readings unchanged.
              </span>
              <span className="muted small">validity index {fmt(c.validity_index, 2)}</span>
            </button>
          ))}
        </div>
      )}
      <div className="beh-grid">
        <div className="beh-col">
          <ControlChart
            title="Hotelling T² (size of the deviation)"
            statistic="T²"
            timestamps={b.mspc.timestamps}
            values={b.mspc.t2}
            limit={b.mspc.t2_limit}
            ewmaLambda={0.2}
            markedTime={at}
            onSelectTime={setSelTime}
            height={150}
            caption="How far the sensors as a group are from their normal operating point. Above the dashed limit = unusually large, but still in the usual pattern."
          />
          <ControlChart
            title="SPE (break of the usual pattern)"
            statistic="SPE"
            timestamps={b.mspc.timestamps}
            values={b.mspc.spe}
            limit={b.mspc.spe_limit}
            ewmaLambda={0.2}
            markedTime={at}
            onSelectTime={setSelTime}
            height={150}
            caption="How badly the usual relationships between sensors are broken. Above the limit = sensors no longer move together as before. Click a day to see which sensors drive it."
          />
          <ContributionBars
            contributions={contributions}
            at={at}
            selectedSensor={selectedSensor}
            onSelectSensor={(s) => pickSensorAt(s, at ?? undefined)}
          />
        </div>
        <div className="beh-col">
          <div className="beh-row">
            <span className="seg" role="group" aria-label="Projection">
              <button
                type="button"
                className="btn"
                aria-pressed={method === 'pca'}
                onClick={() => setMethod('pca')}
              >
                {PROJECTION_LABEL.pca}
              </button>
              <button
                type="button"
                className="btn"
                aria-pressed={method === 'umap'}
                disabled={!hasUmap}
                onClick={() => setMethod('umap')}
                title={
                  hasUmap
                    ? (PROJECTION_NOTE.umap ?? undefined)
                    : 'UMAP not available for this asset'
                }
              >
                {PROJECTION_LABEL.umap}
              </button>
            </span>
            <span className="muted small">
              {selectedSensor
                ? `Trajectory of ${selectedSensor}`
                : 'Click a dot to follow a sensor'}
            </span>
          </div>
          <EmbeddingScatter
            title={`${PROJECTION_LABEL[method]} map of sensor behaviour`}
            caption="Each dot is one sensor in one window; sensors that behave alike sit close together. A sensor moving to another group changed its behaviour."
            method={PROJECTION_LABEL[method]}
            points={points}
            clusters={b.clusters}
            windows={b.windows}
            selectedSensor={selectedSensor}
            onSelectSensor={(s) => onSelectSensor(s)}
            height={260}
          />
          {PROJECTION_NOTE[method] && (
            <p className="muted small beh-note">{PROJECTION_NOTE[method]}</p>
          )}
          <details className="beh-method small">
            <summary>Method</summary>
            <p className="muted">{b.method}</p>
          </details>
          <ClusterSwimlane
            title="Behaviour clusters over time"
            caption="One lane per sensor, coloured by its behaviour group in each window; markers show when a sensor switched group for good."
            tracks={b.tracks}
            windows={b.windows}
            clusters={b.clusters}
            transitions={b.transitions}
            selectedSensor={selectedSensor}
            onSelect={(s, iso) => pickSensorAt(s, iso)}
          />
        </div>
      </div>
    </>
  );
}

/**
 * Asset-wide behaviour, ordered by the questions an engineer asks: Is it behaving normally
 * (Status)? What changed, where, and how sure are we (Findings)? Where and when exactly
 * (departure heatmap, optional 3D colouring)? Can I trust it (Track record)? The statistics
 * behind it (MSPC, embedding, clusters) stay available under Advanced.
 */
export function BehaviourView({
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
  const [windowDays, setWindowDays] = useState(14);
  const beh = useBehaviour(assetId, windowDays);
  const colorBy = useWorkspace((s) => s.colorBy);
  useDepartureLayer(assetId, beh.data);

  if (beh.isPending) return <ComputingState />;
  if (beh.isError) return <ErrorBox error={beh.error} onRetry={() => void beh.refetch()} />;
  const b = beh.data;
  const zoneOf = Object.fromEntries(b.tracks.map((t) => [t.sensor_code, t.zone]));

  const pickSensorAt = (code: string, iso?: string) => {
    onSelectSensor(code);
    if (iso) onMoveTime(Date.parse(iso));
  };

  return (
    <div className="dock-view behaviour-view">
      <div className="dock-toolbar">
        <label className="inline-field small">
          Window
          <select
            className="input"
            value={windowDays}
            onChange={(e) => setWindowDays(Number(e.target.value))}
          >
            {[7, 14, 30].map((d) => (
              <option key={d} value={d}>
                {d} days
              </option>
            ))}
          </select>
        </label>
        {beh.isFetching && <span className="muted small">Updating…</span>}
        <span style={{ flex: 1 }} />
        <HelpPopover />
      </div>

      <div className="beh-main">
        <div className="beh-colmain">
          <section className="beh-section" aria-labelledby="beh-h-status">
            <h3 id="beh-h-status">Status</h3>
            <StatusCard summary={b.summary} health={b.model_health} />
          </section>
          <section className="beh-section" aria-labelledby="beh-h-findings">
            <h3 id="beh-h-findings">
              Findings <span className="muted small">({(b.findings ?? []).length})</span>
            </h3>
            <FindingsSection
              assetId={assetId}
              findings={b.findings ?? []}
              selectedSensor={selectedSensor}
              onSelectSensor={onSelectSensor}
            />
          </section>
        </div>
        <div className="beh-colside">
          <section className="beh-section" aria-labelledby="beh-h-where">
            <h3 id="beh-h-where">Where and when</h3>
            {b.departure ? (
              <>
                <label className="inline-field small">
                  <input
                    type="checkbox"
                    checked={colorBy === 'departure'}
                    onChange={(e) =>
                      useWorkspace.getState().setColorBy(e.target.checked ? 'departure' : 'status')
                    }
                  />
                  Colour sensors in 3D by departure on the date shown
                </label>
                <DepartureHeatmap
                  title="Departure from own reference"
                  matrix={b.departure}
                  windows={b.windows}
                  zoneOf={zoneOf}
                  selectedSensor={selectedSensor}
                  onSelect={(s, end) => pickSensorAt(s, end)}
                />
              </>
            ) : (
              <p className="muted small">No departure matrix from this server version.</p>
            )}
          </section>
          <section className="beh-section" aria-labelledby="beh-h-track">
            <h3 id="beh-h-track" className="visually-hidden">
              Track record
            </h3>
            {b.track_record ? (
              <TrackRecordCard record={b.track_record} />
            ) : (
              <p className="muted small">No track record from this server version.</p>
            )}
          </section>
        </div>
      </div>

      <details className="beh-advanced">
        <summary>Advanced: multivariate control charts, behaviour map and clusters</summary>
        <AdvancedSection
          b={b}
          selectedSensor={selectedSensor}
          onSelectSensor={onSelectSensor}
          pickSensorAt={pickSensorAt}
        />
      </details>
    </div>
  );
}
