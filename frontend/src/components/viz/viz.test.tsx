import { act, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { buildAlerts, buildBehaviour, buildSynthesis } from '../../mocks/analyticsFixtures';
import { buildAsset, seeds } from '../../mocks/fixtures';
import { lagRows } from '../../features/analytics/synthesisView';
import {
  AlertTimeline,
  ClusterSwimlane,
  ConsistencyPanel,
  ContributionBars,
  ControlChart,
  DepartureHeatmap,
  Correlogram,
  EmbeddingScatter,
  FanChart,
  ForestPlot,
  HysteresisLoop,
  PitHistogram,
  ReliabilityDiagram,
  TimeDomainContext,
  ewma,
  fmt,
  nearestIndex,
  type TimeDomain,
} from '.';

const asset = buildAsset(seeds[0]!, 0);
const alertSensor = asset.sensors.find((s) => s.status === 'ALERT')!;
const syn = buildSynthesis(alertSensor);
const beh = buildBehaviour(asset.detail.id, asset.sensors);
const alerts = buildAlerts(asset.detail.id, asset.sensors);
const W = 480;

describe('viz helpers', () => {
  it('formats numbers and finds the nearest index', () => {
    expect(fmt(null)).toBe('—');
    expect(fmt(1234.5)).toBe('1235');
    expect(fmt(3.14159)).toBe('3.14');
    expect(nearestIndex([0, 10, 20], 14)).toBe(1);
    expect(nearestIndex([0, 10, 20], 16)).toBe(2);
    expect(nearestIndex([], 1)).toBe(-1);
  });
  it('computes an EWMA that carries over gaps', () => {
    expect(ewma([10, null, 20], 0.5)).toEqual([10, 10, 15]);
  });
});

describe('every chart renders, has a caption and a data table', () => {
  const lag = Object.values(syn.lag)[0]!;
  const cases: [string, JSX.Element][] = [
    [
      'ForestPlot',
      <ForestPlot
        key="f"
        title="Forest"
        rows={lagRows(lag)}
        consensus={{ estimate: 6, low: 1, high: 13 }}
        width={W}
      />,
    ],
    [
      'Correlogram',
      <Correlogram
        key="c"
        title="Corr"
        lags={lag.correlogram!.lags_hours}
        values={lag.correlogram!.values}
        significance={0.11}
        width={W}
      />,
    ],
    [
      'HysteresisLoop',
      <HysteresisLoop
        key="h"
        title="Loop"
        load={syn.hysteresis!.loop!.load}
        response={syn.hysteresis!.loop!.response}
        time={syn.hysteresis!.loop!.timestamps}
        width={W}
      />,
    ],
    ['FanChart', <FanChart key="fan" title="Fan" points={syn.forecast!.points} width={W} />],
    [
      'PitHistogram',
      <PitHistogram
        key="p"
        title="PIT"
        frequencies={syn.forecast!.evaluation!.pit_histogram!}
        width={W}
      />,
    ],
    [
      'ReliabilityDiagram',
      <ReliabilityDiagram
        key="r"
        title="Rel"
        pairs={syn.forecast!.evaluation!.reliability!}
        width={W}
      />,
    ],
    [
      'ControlChart',
      <ControlChart
        key="cc"
        title="SPE"
        timestamps={beh.mspc.timestamps}
        values={beh.mspc.spe}
        limit={beh.mspc.spe_limit}
        width={W}
      />,
    ],
    [
      'EmbeddingScatter',
      <EmbeddingScatter
        key="e"
        title="Emb"
        points={beh.embeddings.pca!}
        clusters={beh.clusters}
        width={W}
      />,
    ],
    [
      'ClusterSwimlane',
      <ClusterSwimlane
        key="s"
        title="Swim"
        tracks={beh.tracks}
        windows={beh.windows}
        clusters={beh.clusters}
        width={W}
      />,
    ],
    [
      'AlertTimeline',
      <AlertTimeline
        key="a"
        title="Alerts"
        episodes={alerts.episodes}
        events={alerts.events}
        start={alerts.start}
        end={alerts.end}
        width={W}
      />,
    ],
  ];
  it.each(cases)('%s', async (_name, el) => {
    const user = userEvent.setup();
    const { container } = render(el);
    expect(container.querySelector('svg')).not.toBeNull();
    expect(container.querySelector('.viz-caption')?.textContent?.length ?? 0).toBeGreaterThan(20);
    await user.click(screen.getByRole('button', { name: 'Show data' }));
    expect(screen.getByRole('table')).toBeInTheDocument();
    expect(screen.getAllByRole('row').length).toBeGreaterThan(1);
  });
});

describe('ChartFrame states', () => {
  it('shows loading, empty and error with retry', async () => {
    const onRetry = vi.fn();
    const { rerender } = render(<PitHistogram title="P" frequencies={[]} loading width={W} />);
    expect(screen.getByRole('status')).toHaveTextContent('Loading');
    rerender(<PitHistogram title="P" frequencies={[]} width={W} />);
    expect(screen.getByRole('status')).toHaveTextContent('No data');
    rerender(
      <PitHistogram
        title="P"
        frequencies={[]}
        error={new Error('boom')}
        onRetry={onRetry}
        width={W}
      />,
    );
    expect(screen.getByRole('alert')).toHaveTextContent('boom');
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(onRetry).toHaveBeenCalled();
  });
});

describe('interactions', () => {
  it('DepartureHeatmap announces the keyboard-focused cell (score vs threshold)', async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();
    const m = beh.departure!;
    render(
      <DepartureHeatmap
        title="Departure"
        width={W}
        matrix={m}
        windows={beh.windows}
        onSelect={onSelect}
      />,
    );
    const grid = screen.getByRole('group', { name: /arrow keys move between cells/ });
    const live = screen.getByRole('status');
    expect(live).toHaveAttribute('aria-live', 'polite');
    act(() => grid.focus());
    const last = beh.windows.length;
    expect(live).toHaveTextContent(new RegExp(`window ${last} of ${last}`));
    expect(live).toHaveTextContent(new RegExp(`threshold ${fmt(m.threshold, 1)} σ`));
    await user.keyboard('{ArrowDown}{ArrowLeft}');
    expect(live).toHaveTextContent(
      new RegExp(`Row 2 of ${m.sensors.length}, window ${last - 1} of`),
    );
    expect(live).toHaveTextContent(/(above|below) threshold|no score/);
    await user.keyboard('{Enter}');
    expect(onSelect).toHaveBeenCalledWith(expect.any(String), beh.windows[last - 2]);
  });

  it('ConsistencyPanel shows pass/fail and reports the clicked check', async () => {
    const onSelect = vi.fn();
    render(
      <ConsistencyPanel
        checks={syn.checks}
        confidence={syn.confidence}
        summary={syn.summary}
        onSelectCheck={onSelect}
      />,
    );
    expect(screen.getByText(/Medium confidence/)).toBeInTheDocument();
    expect(screen.getByText('(contradicts)')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /Forecast is calibrated/ }));
    expect(onSelect).toHaveBeenCalledWith(
      expect.objectContaining({ check: 'forecast_calibrated' }),
    );
  });

  it('AlertTimeline: clicking / Enter on an episode selects it; acknowledged note in data table', async () => {
    const onSelect = vi.fn();
    render(
      <AlertTimeline
        episodes={alerts.episodes}
        events={alerts.events}
        start={alerts.start}
        end={alerts.end}
        onSelectEpisode={onSelect}
        width={W}
        title="Alerts"
      />,
    );
    const ep = screen.getByRole('button', { name: new RegExp(`${alertSensor.code}: alert`) });
    await userEvent.click(ep);
    expect(onSelect).toHaveBeenCalledWith(
      expect.objectContaining({ level: 'ALERT', sensor_code: alertSensor.code }),
    );
    ep.focus();
    fireEvent.keyDown(ep, { key: 'Enter' });
    expect(onSelect).toHaveBeenCalledTimes(2);
    await userEvent.click(screen.getByRole('button', { name: 'Show data' }));
    expect(screen.getAllByText(/Logger reset on site/).length).toBeGreaterThan(0);
  });

  it('AlertTimeline rows show "Verdict: <verdict> by <name>, <date>"', async () => {
    const withVerdict = alerts.episodes.map((e, i) =>
      i === 0
        ? {
            ...e,
            verdict: 'confirmed' as const,
            verdict_by: 'Ana',
            verdict_at: '2026-11-25T10:00:00Z',
          }
        : e,
    );
    render(
      <AlertTimeline
        episodes={withVerdict}
        start={alerts.start}
        end={alerts.end}
        width={W}
        title="Alerts"
      />,
    );
    await userEvent.click(screen.getByRole('button', { name: 'Show data' }));
    expect(screen.getByRole('columnheader', { name: 'Verdict' })).toBeInTheDocument();
    expect(screen.getByText('Verdict: Confirmed by Ana, 25 Nov 2026')).toBeInTheDocument();
  });

  it('ContributionBars sorts largest first and selects a sensor', async () => {
    const onSel = vi.fn();
    render(
      <ContributionBars
        contributions={[
          { sensor: 'A', value: 1 },
          { sensor: 'B', value: 3 },
          { sensor: 'C', value: null },
        ]}
        onSelectSensor={onSel}
        width={W}
      />,
    );
    const buttons = within(screen.getByRole('group')).getAllByRole('button');
    expect(buttons[0]).toHaveAccessibleName(/^B: 75 %/);
    await userEvent.click(buttons[1]!);
    expect(onSel).toHaveBeenCalledWith('A');
  });

  it('ControlChart click selects a time and moves the shared time domain', () => {
    const selectDate = vi.fn();
    const onSelectTime = vi.fn();
    const td: TimeDomain = {
      getSelected: () => null,
      subscribe: () => () => undefined,
      selectDate,
    };
    const { container } = render(
      <TimeDomainContext.Provider value={td}>
        <ControlChart
          timestamps={beh.mspc.timestamps}
          values={beh.mspc.t2}
          limit={beh.mspc.t2_limit}
          onSelectTime={onSelectTime}
          width={W}
        />
      </TimeDomainContext.Provider>,
    );
    const svg = container.querySelector('svg')!;
    fireEvent.click(svg, { clientX: 200, clientY: 50 });
    expect(onSelectTime).toHaveBeenCalledWith(expect.stringMatching(/^\d{4}-\d{2}-\d{2}T/));
    expect(selectDate).toHaveBeenCalledWith(expect.any(Number));
  });
});
