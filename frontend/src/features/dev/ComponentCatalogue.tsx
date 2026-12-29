import { useMemo, useRef, useState, type ReactNode } from 'react';
import { Link } from 'react-router';
import {
  AlertTimeline,
  ClusterSwimlane,
  ConsensusChip,
  ConsistencyPanel,
  ContributionBars,
  ControlChart,
  Correlogram,
  createZoomChannel,
  DepartureHeatmap,
  EmbeddingScatter,
  FanChart,
  FindingCard,
  ForestPlot,
  HysteresisLoop,
  InclinometerProfile,
  IndexTable,
  PitHistogram,
  ReliabilityDiagram,
  TimeDomainContext,
  TimeSeriesChart,
  TrackRecordCard,
  TarpTimeline,
  interpolateEnvelope,
  fmtDate,
  PROJECTION_LABEL,
  PROJECTION_NOTE,
  type Projection,
  type TimeDomain,
} from '../../components/viz';
import type { Verdict } from '../../api/types';
import { buildAlerts, buildBehaviour, buildSynthesis } from '../../mocks/analyticsFixtures';
import { buildAsset, readingsSeries, seeds } from '../../mocks/fixtures';
import {
  buildProfile,
  reductionSeries,
  seedCalibrations,
  seedManualReadings,
} from '../../mocks/reductionFixtures';
import { seedTarp, DEFAULT_LEVELS } from '../../mocks/tarpFixtures';
import { SignalBadges } from '../../components/SignalBadges';
import { knownChanges, manualMarkers } from '../reduction/knownChanges';
import { readingChartProps } from '../analytics/charts';
import { lagRows } from '../analytics/synthesisView';
import './dev.css';

function Section({
  id,
  name,
  use,
  children,
}: {
  id: string;
  name: string;
  use: string;
  children: ReactNode;
}) {
  return (
    <section className="cat-section" id={id} aria-labelledby={`${id}-h`}>
      <header>
        <h2 id={`${id}-h`} className="mono">
          {name}
        </h2>
        <p className="muted">{use}</p>
      </header>
      <div className="cat-demo">{children}</div>
    </section>
  );
}

/** A small observable used to demo the TimeDomainContext cursor sync. */
function useDemoTimeDomain(timestamps: string[]) {
  const listeners = useRef(new Set<(ms: number | null) => void>());
  const [index, setIndex] = useState(Math.max(0, timestamps.length - 60));
  const valueRef = useRef<number | null>(null);
  valueRef.current = timestamps[index] ? Date.parse(timestamps[index]!) : null;
  const domain = useMemo<TimeDomain>(
    () => ({
      ...createZoomChannel(),
      domain: timestamps.length
        ? [Date.parse(timestamps[0]!), Date.parse(timestamps[timestamps.length - 1]!)]
        : undefined,
      getSelected: () => valueRef.current,
      subscribe: (cb) => {
        listeners.current.add(cb);
        return () => listeners.current.delete(cb);
      },
      selectDate: (ms) => {
        let best = 0;
        timestamps.forEach((t, i) => {
          if (Math.abs(Date.parse(t) - ms) < Math.abs(Date.parse(timestamps[best]!) - ms)) best = i;
        });
        setIndexAndNotify(best);
      },
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [timestamps],
  );
  const setIndexAndNotify = (i: number) => {
    setIndex(i);
    const ms = timestamps[i] ? Date.parse(timestamps[i]!) : null;
    valueRef.current = ms;
    listeners.current.forEach((cb) => cb(ms));
  };
  return { domain, index, setIndex: setIndexAndNotify };
}

const COMPONENTS = [
  ['consistency', 'ConsistencyPanel'],
  ['consensus', 'ConsensusChip / IndexTable'],
  ['forest', 'ForestPlot'],
  ['correlogram', 'Correlogram'],
  ['hysteresis', 'HysteresisLoop'],
  ['fan', 'FanChart'],
  ['calibration', 'PitHistogram / ReliabilityDiagram'],
  ['control', 'ControlChart'],
  ['contrib', 'ContributionBars'],
  ['embedding', 'EmbeddingScatter'],
  ['swimlane', 'ClusterSwimlane'],
  ['alerts', 'AlertTimeline'],
  ['timeseries', 'TimeSeriesChart'],
  ['profile', 'InclinometerProfile'],
  ['reduced', 'TimeSeriesChart: gaps, manual, changes'],
  ['finding', 'FindingCard'],
  ['departure', 'DepartureHeatmap'],
  ['track', 'TrackRecordCard'],
  ['states', 'ChartFrame states'],
] as const;

/** `/dev/components`: every visualisation component with fixture data from src/mocks. */
export function ComponentCatalogue() {
  const asset = useMemo(() => buildAsset(seeds[0]!, 0), []);
  const sensor = asset.sensors.find((s) => s.status === 'ALERT') ?? asset.sensors[0]!;
  const syn = useMemo(() => buildSynthesis(sensor), [sensor]);
  const alerts = useMemo(() => buildAlerts(asset.detail.id, asset.sensors), [asset]);
  const beh = useMemo(() => buildBehaviour(asset.detail.id, asset.sensors), [asset]);
  const tarp = useMemo(() => {
    const seeded = seedTarp(asset.detail.id, asset.sensors, true);
    const pz02 = asset.sensors.find((s) => s.code === 'PZ-02')!;
    const series = readingsSeries(asset, pz02);
    const env = seeded.envelopes.get('PZ-02')!;
    return {
      series,
      band: interpolateEnvelope(
        env.points,
        series.timestamps.map((t) => Date.parse(t)),
        'time',
      ),
      crossings: seeded.crossings.get('PZ-02') ?? [],
      crossings3: seeded.crossings.get('PZ-03') ?? [],
      escalations: seeded.escalations
        .filter((e) => e.sensor_code === 'PZ-02')
        .map((e) => ({ ...e, at: e.triggered_at })),
    };
  }, [asset]);
  const time = useDemoTimeDomain(beh.mspc.timestamps);
  const [selSensor, setSelSensor] = useState<string | null>(sensor.code);
  const [selTime, setSelTime] = useState<string | null>(null);
  const [method, setMethod] = useState<Projection>('pca');
  const [lastEvent, setLastEvent] = useState('—');
  const [verdict, setVerdict] = useState<Verdict | null>(null);
  const [evidenceOpen, setEvidenceOpen] = useState(false);
  const reading = useMemo(
    () => readingChartProps(readingsSeries(asset, sensor), alerts, sensor.code),
    [asset, sensor, alerts],
  );
  const finding = beh.findings?.[0];
  const profile = useMemo(() => buildProfile('IP-01'), []);
  const vw = asset.sensors.find((s) => s.data_type === 'vibrating_wire');
  const vwDemo = useMemo(() => {
    if (!vw) return null;
    const cals = seedCalibrations(vw.code);
    const series = reductionSeries(vw, 'reduced', cals);
    const manual = seedManualReadings(vw.code);
    return series
      ? {
          series,
          markers: manualMarkers(manual),
          changes: knownChanges(cals, manual),
        }
      : null;
  }, [vw]);

  const lag = syn.lag.water_level ?? Object.values(syn.lag)[0];
  const hyst = syn.hysteresis;
  const fc = syn.forecast;
  const contribAt = selTime ?? beh.mspc.timestamps[beh.mspc.timestamps.length - 1] ?? null;
  const contribIdx = contribAt ? beh.mspc.timestamps.indexOf(contribAt) : -1;
  const contributions = Object.entries(beh.mspc.contributions ?? {}).map(([s, v]) => ({
    sensor: s,
    value: v[contribIdx] ?? null,
  }));

  return (
    <TimeDomainContext.Provider value={time.domain}>
      <div className="catalogue">
        <header className="cat-head">
          <div>
            <nav aria-label="Breadcrumb" className="crumbs">
              <Link to="/assets">Assets</Link> <span aria-hidden="true">/</span>{' '}
              <span aria-current="page">Component catalogue</span>
            </nav>
            <p className="muted">
              Reusable charts from <code>src/components/viz</code> rendered with fixture data from{' '}
              <code>src/mocks</code>. Fixture sensor: <span className="mono">{sensor.code}</span>.
            </p>
          </div>
          <label className="cat-time">
            Shared time cursor
            <input
              type="range"
              min={0}
              max={beh.mspc.timestamps.length - 1}
              value={time.index}
              onChange={(e) => time.setIndex(Number(e.target.value))}
              aria-valuetext={beh.mspc.timestamps[time.index]?.slice(0, 10)}
            />
            <span className="mono">{beh.mspc.timestamps[time.index]?.slice(0, 10)}</span>
          </label>
          <p className="muted cat-event" role="status">
            Last interaction: {lastEvent}
          </p>
        </header>
        <nav className="cat-toc" aria-label="Components">
          {COMPONENTS.map(([id, name]) => (
            <a key={id} href={`#${id}`}>
              {name}
            </a>
          ))}
        </nav>

        <Section
          id="consistency"
          name="ConsistencyPanel"
          use="Cross-feature synthesis: do lag, hysteresis and forecast agree?"
        >
          <ConsistencyPanel
            checks={syn.checks}
            confidence={syn.confidence}
            summary={syn.summary}
            onSelectCheck={(c) => setLastEvent(`check ${c.check ?? c.title}`)}
          />
        </Section>

        <Section
          id="consensus"
          name="ConsensusChip / IndexTable"
          use="Confidence chips; named indices with a consensus verdict."
        >
          <p>
            <ConsensusChip confidence="high" /> <ConsensusChip confidence="medium" />{' '}
            <ConsensusChip confidence="low" /> <ConsensusChip confidence="none" />{' '}
            <ConsensusChip confidence="high" label="3/4 methods" />
          </p>
          {hyst && (
            <IndexTable
              title="Hysteresis indices"
              indices={hyst.indices ?? {}}
              descriptions={hyst.descriptions ?? undefined}
              consensus={{
                verdict: `Hysteretic, ${hyst.consensus?.direction ?? 'unknown'} loop`,
                agreement: hyst.consensus?.agreement,
                confidence: 'high',
              }}
            />
          )}
        </Section>

        <Section
          id="forest"
          name="ForestPlot"
          use="Lag methods with confidence intervals and the consensus band."
        >
          {lag && (
            <ForestPlot
              title={`Lag to ${lag.driver.replace('_', ' ')}`}
              rows={lagRows(lag)}
              consensus={{
                estimate: lag.lag_hours,
                low: lag.consensus_ci_hours?.[0],
                high: lag.consensus_ci_hours?.[1],
              }}
              unit="h"
              onSelectRow={(r) => setLastEvent(`forest row ${r}`)}
            />
          )}
        </Section>

        <Section
          id="correlogram"
          name="Correlogram"
          use="Cross-correlation evidence behind the lag."
        >
          {lag?.correlogram && (
            <Correlogram
              title="Cross-correlation"
              lags={lag.correlogram.lags_hours}
              values={lag.correlogram.values}
              significance={lag.correlogram.significance}
              markLag={lag.lag_hours}
            />
          )}
        </Section>

        <Section
          id="hysteresis"
          name="HysteresisLoop"
          use="Load vs response with old→new colour and arrows."
        >
          {hyst?.loop && (
            <HysteresisLoop
              title="Water level vs response"
              load={hyst.loop.load}
              response={hyst.loop.response}
              time={hyst.loop.timestamps}
              direction={hyst.consensus?.direction}
              loadLabel="Water level"
              loadUnit="m"
              responseLabel={sensor.code}
              responseUnit={sensor.unit}
            />
          )}
        </Section>

        <Section id="fan" name="FanChart" use="Probabilistic forecast with nested quantile bands.">
          {fc && (
            <FanChart
              title="72 h forecast"
              points={fc.points}
              coverage={fc.coverage_target}
              unit={sensor.unit}
              history={{
                timestamps: Array.from({ length: 10 }, (_, i) =>
                  new Date(Date.parse(fc.origin) - (9 - i) * 6 * 3_600_000).toISOString(),
                ),
                values: Array.from({ length: 10 }, (_, i) => fc.latest - 0.4 + i * 0.05),
              }}
            />
          )}
        </Section>

        <Section
          id="calibration"
          name="PitHistogram / ReliabilityDiagram"
          use="Is the forecast calibrated?"
        >
          <div className="cat-grid">
            <PitHistogram title="PIT histogram" frequencies={fc?.evaluation?.pit_histogram ?? []} />
            <ReliabilityDiagram title="Reliability" pairs={fc?.evaluation?.reliability ?? []} />
          </div>
        </Section>

        <Section
          id="control"
          name="ControlChart"
          use="MSPC T² / SPE with limits, EWMA and exceedances; click selects a time."
        >
          <ControlChart
            title="SPE (squared prediction error)"
            statistic="SPE"
            timestamps={beh.mspc.timestamps}
            values={beh.mspc.spe}
            limit={beh.mspc.spe_limit}
            ewmaLambda={0.2}
            markedTime={selTime}
            onSelectTime={(t) => {
              setSelTime(t);
              setLastEvent(`control chart ${fmtDate(t)}`);
            }}
          />
        </Section>

        <Section
          id="contrib"
          name="ContributionBars"
          use="Which sensors drive an exceedance at the selected time."
        >
          <ContributionBars
            contributions={contributions}
            at={contribAt}
            selectedSensor={selSensor}
            onSelectSensor={(s) => {
              setSelSensor(s);
              setLastEvent(`contribution ${s}`);
            }}
          />
        </Section>

        <Section
          id="embedding"
          name="EmbeddingScatter"
          use="PCA / UMAP of behaviour windows with the selected sensor's trajectory."
        >
          <div className="seg" role="group" aria-label="Projection">
            {(['pca', 'umap'] as const).map((m) => (
              <button
                key={m}
                type="button"
                className="btn"
                aria-pressed={method === m}
                onClick={() => setMethod(m)}
                title={PROJECTION_NOTE[m] ?? undefined}
              >
                {PROJECTION_LABEL[m]}
              </button>
            ))}
          </div>
          <EmbeddingScatter
            title={`${PROJECTION_LABEL[method]} embedding`}
            method={PROJECTION_LABEL[method]}
            points={beh.embeddings[method] ?? []}
            clusters={beh.clusters}
            windows={beh.windows}
            selectedSensor={selSensor}
            onSelectSensor={(s) => {
              setSelSensor(s);
              setLastEvent(`embedding ${s}`);
            }}
          />
          {PROJECTION_NOTE[method] && <p className="muted small">{PROJECTION_NOTE[method]}</p>}
          <p className="muted small">Method (from the API): {beh.method}</p>
        </Section>

        <Section
          id="swimlane"
          name="ClusterSwimlane"
          use="Behaviour cluster per sensor over time with transitions."
        >
          <ClusterSwimlane
            title="Behaviour clusters"
            tracks={beh.tracks}
            windows={beh.windows}
            clusters={beh.clusters}
            transitions={beh.transitions}
            selectedSensor={selSensor}
            onSelect={(s, at) => {
              setSelSensor(s);
              setLastEvent(`swimlane ${s} @ ${fmtDate(at)}`);
            }}
          />
        </Section>

        <Section
          id="alerts"
          name="AlertTimeline"
          use="When alerts triggered, with ground-truth incidents and acknowledgement state."
        >
          <AlertTimeline
            title="Alert history"
            episodes={alerts.episodes}
            events={alerts.events}
            start={alerts.start}
            end={alerts.end}
            selectedSensor={selSensor}
            onSelectEpisode={(e) => {
              if (e.sensor_code) setSelSensor(e.sensor_code);
              setLastEvent(`episode ${e.id}`);
            }}
          />
        </Section>

        <Section
          id="timeseries"
          name="TimeSeriesChart"
          use="Reading vs expected (and any time series): drag to zoom, ctrl+wheel zoom, shift+drag or overview to pan, presets, double-click / Reset zoom. The two charts share zoom through TimeDomainContext."
        >
          {reading && (
            <>
              <TimeSeriesChart
                title={`${sensor.code}: reading vs expected`}
                height={220}
                linkZoom
                {...reading}
              />
              <TimeSeriesChart
                title="SPE (linked zoom, no band)"
                height={140}
                linkZoom
                presets={false}
                overview={false}
                timestamps={beh.mspc.timestamps}
                series={[{ id: 'spe', label: 'SPE', values: beh.mspc.spe, role: 'primary' }]}
                caption="Second chart linked to the same zoom: zoom either chart and both follow."
              />
            </>
          )}
        </Section>

        <Section
          id="profile"
          name="InclinometerProfile"
          use="Traversing-inclinometer profile: displacement against depth (downward) for monthly surveys, A / B / resultant and cumulative / incremental toggles, shear-zone marker with its ± interval band, checksum-flag indicator, hover or arrow keys to read a depth."
        >
          <InclinometerProfile profile={profile} title="IP-01 displacement profile" height={380} />
        </Section>

        <Section
          id="reduced"
          name="TimeSeriesChart: gaps, manual readings, known changes"
          use="Reduced VW-01 pressure: gaps from gap_mask drawn as breaks (never interpolated), hand-taken readings as hollow markers (reader / probe / notes in the tooltip) and the certificate change as a known instrument change."
        >
          {vwDemo && (
            <TimeSeriesChart
              title="VW-01: reduced pore pressure"
              height={220}
              timestamps={vwDemo.series.timestamps}
              series={[
                { id: 'reading', label: 'Reading', values: vwDemo.series.values, role: 'primary' },
                {
                  id: 'expected',
                  label: 'Expected',
                  values: vwDemo.series.expected ?? [],
                  role: 'expected',
                },
              ]}
              unit={vwDemo.series.unit}
              gapMask={vwDemo.series.gap_mask ?? null}
              markers={vwDemo.markers}
              changes={vwDemo.changes}
            />
          )}
        </Section>

        <Section
          id="finding"
          name="FindingCard"
          use="A behaviour finding in engineering terms: headline, confidence + reasons, before → after per feature with a z bar, sensor chips, suggested checks, verdict."
        >
          {finding ? (
            <FindingCard
              finding={finding}
              verdict={verdict}
              verdictBy={verdict ? 'catalogue' : null}
              onVerdict={(v) => {
                setVerdict(v);
                setLastEvent(`verdict ${v}`);
              }}
              onSelectSensor={(c) => {
                setSelSensor(c);
                setLastEvent(`sensor chip ${c}`);
              }}
              selectedSensor={selSensor}
              evidenceOpen={evidenceOpen}
              onToggleEvidence={() => setEvidenceOpen((o) => !o)}
            >
              {reading && (
                <TimeSeriesChart
                  title="Evidence"
                  height={160}
                  initialRange={[
                    Date.parse(finding.started) - 90 * 86_400_000,
                    Date.parse(finding.started) + 60 * 86_400_000,
                  ]}
                  {...reading}
                />
              )}
            </FindingCard>
          ) : (
            <p className="muted">No finding in the fixture.</p>
          )}
        </Section>

        <Section
          id="departure"
          name="DepartureHeatmap"
          use="Sensor × window departure from its own reference, grouped by zone, threshold marked; click selects sensor + window."
        >
          {beh.departure && (
            <DepartureHeatmap
              title="Departure from own reference"
              matrix={beh.departure}
              windows={beh.windows}
              selectedSensor={selSensor}
              onSelect={(s, end) => {
                setSelSensor(s);
                setLastEvent(`cell ${s} @ ${fmtDate(end)}`);
              }}
            />
          )}
        </Section>

        <Section
          id="tarp"
          name="TarpTimeline + SignalBadges"
          use="Design signal of one instrument: TARP level band, crossings with their trigger, escalations, reading vs design envelope. Badges: statistical and design side by side, never merged."
        >
          <p>
            <SignalBadges
              status="OK"
              design={{
                sensor_code: 'PZ-02',
                level: 'Amber',
                rank: 1,
                levels: DEFAULT_LEVELS,
                envelope: 'above',
                crossings: [],
              }}
            />{' '}
            <SignalBadges
              status="ALERT"
              design={{
                sensor_code: 'PZ-03',
                level: 'Red',
                rank: 2,
                levels: DEFAULT_LEVELS,
                envelope: 'none',
                crossings: [],
              }}
            />{' '}
            <SignalBadges
              status="WATCH"
              design={{
                sensor_code: 'X',
                level: 'Black',
                rank: 3,
                levels: DEFAULT_LEVELS,
                envelope: 'none',
                crossings: [],
              }}
            />{' '}
            <SignalBadges
              status="OK"
              design={{
                sensor_code: 'X',
                level: 'Green',
                rank: 0,
                levels: DEFAULT_LEVELS,
                envelope: 'none',
                crossings: [],
              }}
            />{' '}
            <SignalBadges status="UNKNOWN" design={null} />
          </p>
          <TarpTimeline
            title="PZ-02: statistical OK, design Amber"
            timestamps={tarp.series.timestamps}
            values={tarp.series.values}
            unit={tarp.series.unit}
            envelope={tarp.band}
            levels={DEFAULT_LEVELS}
            crossings={tarp.crossings}
            escalations={tarp.escalations}
            onSelectTime={(iso) => setLastEvent(`TARP marker ${fmtDate(iso)}`)}
          />
          <TarpTimeline
            title="PZ-03: levels only (crossing with a data-quality caveat), no envelope"
            timestamps={[]}
            values={[]}
            levels={DEFAULT_LEVELS}
            crossings={tarp.crossings3}
          />
        </Section>

        <Section
          id="track"
          name="TrackRecordCard"
          use="How the early-warning model did on this asset, with an honest basis label."
        >
          <div className="cat-grid">
            {beh.track_record && <TrackRecordCard record={beh.track_record} />}
            <TrackRecordCard
              title="Track record (verdicts)"
              record={{
                basis: 'analyst_verdicts',
                warnings: 4,
                confirmed: 2,
                false_alarms: 1,
                missed: 0,
                period_start: beh.windows[12] ?? null,
                period_end: beh.windows[beh.windows.length - 1] ?? null,
                median_lead_days_vs_health_alert: 3,
                median_lead_days_vs_onset: null,
                notes: [],
              }}
            />
            <TrackRecordCard
              title="Track record (new asset)"
              record={{
                basis: 'none',
                warnings: 0,
                confirmed: 0,
                false_alarms: 0,
                missed: 0,
                notes: [],
              }}
            />
          </div>
        </Section>

        <Section
          id="states"
          name="ChartFrame states"
          use="Shared loading / empty / error states of every chart."
        >
          <div className="cat-grid">
            <PitHistogram title="Loading" frequencies={[]} loading />
            <PitHistogram title="Empty" frequencies={[]} />
            <PitHistogram
              title="Error"
              frequencies={[]}
              error={new Error('Analytics service unavailable')}
              onRetry={() => setLastEvent('retry')}
            />
          </div>
        </Section>
      </div>
    </TimeDomainContext.Provider>
  );
}

export default ComponentCatalogue;
