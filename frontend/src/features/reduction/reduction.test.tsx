import { describe, expect, it } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { renderHook } from '@testing-library/react';
import {
  InclinometerProfile,
  TimeSeriesChart,
  applyGapMask,
  maskRuns,
  shearZoneText,
  surveyValues,
} from '../../components/viz';
import { useManualReadings, useProfile } from '../../api/hooks/reduction';
import { ApiError } from '../../api/client';
import { buildAsset, seeds } from '../../mocks/fixtures';
import { buildProfile, IP_DEPTHS, VW_SWAP_DAY } from '../../mocks/reductionFixtures';
import { renderWithProviders, testClient, wrapper } from '../../test/utils';
import { ReadingChart } from '../analytics/AnalyticsTabs';
import { SensorDetail } from '../sensors/SensorDetail';
import { CalibrationsTab } from './CalibrationsTab';
import { knownChanges } from './knownChanges';

const DAM = 'alpine-dam';
const damSensors = buildAsset(seeds[0]!, 0).sensors;
const sensor = (code: string) => damSensors.find((s) => s.code === code)!;

function latestPath() {
  return document.querySelector('.ip-line.is-latest')!.getAttribute('d');
}

describe('InclinometerProfile', () => {
  const profile = buildProfile('IP-01');

  it('draws depth increasing downward with one line per survey', () => {
    render(<InclinometerProfile profile={profile} width={480} height={360} />);
    const ticks = [...document.querySelectorAll('.ip-depth-tick')].map((g) => ({
      depth: Number(g.getAttribute('data-depth')),
      y: Number(g.getAttribute('data-y')),
    }));
    expect(ticks.length).toBeGreaterThan(2);
    for (let i = 1; i < ticks.length; i += 1) {
      expect(ticks[i]!.depth).toBeGreaterThan(ticks[i - 1]!.depth);
      expect(ticks[i]!.y).toBeGreaterThan(ticks[i - 1]!.y); // deeper = lower on screen
    }
    expect(document.querySelectorAll('.ip-line')).toHaveLength(profile.surveys.length);
    expect(document.querySelectorAll('.ip-line.is-latest')).toHaveLength(1);
    expect(screen.getByText('Depth (m)')).toBeInTheDocument();
  });

  it('marks the shear zone with its ± band and label', () => {
    render(<InclinometerProfile profile={profile} width={480} height={360} />);
    const sz = profile.shear_zone!;
    expect(sz.depth_m).toBe(12.5);
    const label = shearZoneText(sz);
    expect(label).toMatch(/^Shear zone 12\.5 m ± 0\.5 m, [\d.]+ mm\/day$/);
    expect(screen.getByText(label)).toBeInTheDocument();
    const band = document.querySelector('.ip-shear rect.ip-shear-band')!;
    const line = document.querySelector('.ip-shear line.ip-shear-line')!;
    const y0 = Number(band.getAttribute('y'));
    const h = Number(band.getAttribute('height'));
    const yl = Number(line.getAttribute('y1'));
    expect(h).toBeGreaterThan(0);
    expect(yl).toBeGreaterThan(y0);
    expect(yl).toBeLessThan(y0 + h);
  });

  it('toggles A / B / resultant and cumulative / incremental', async () => {
    const user = userEvent.setup();
    render(<InclinometerProfile profile={profile} width={480} height={360} />);
    const svg = document.querySelector('.ip-svg')!;
    expect(svg.getAttribute('data-axis')).toBe('resultant');
    expect(svg.getAttribute('data-mode')).toBe('cumulative');
    const resultant = latestPath();
    const axis = screen.getByRole('group', { name: 'Axis' });
    await user.click(within(axis).getByRole('button', { name: 'A axis' }));
    expect(within(axis).getByRole('button', { name: 'A axis' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(svg.getAttribute('data-axis')).toBe('A');
    expect(latestPath()).not.toBe(resultant);
    const a = latestPath();
    await user.click(within(axis).getByRole('button', { name: 'B axis' }));
    expect(latestPath()).not.toBe(a);
    const mode = screen.getByRole('group', { name: 'Displacement' });
    const cumB = latestPath();
    await user.click(within(mode).getByRole('button', { name: 'Incremental' }));
    expect(svg.getAttribute('data-mode')).toBe('incremental');
    expect(latestPath()).not.toBe(cumB);
  });

  it('computes the incremental resultant from the A/B increments', () => {
    const s = profile.surveys[profile.surveys.length - 1]!;
    const inc = surveyValues(s, 'resultant', 'incremental');
    const i = IP_DEPTHS.indexOf(12.5);
    expect(inc[i]).toBeCloseTo(Math.hypot(s.incremental_a[i]!, s.incremental_b[i]!));
    expect(surveyValues(s, 'A', 'cumulative')).toBe(s.cumulative_a);
  });

  it('shows the checksum-flag indicator with icon and text', () => {
    render(<InclinometerProfile profile={profile} width={480} height={360} />);
    const note = screen.getByRole('note');
    expect(note).toHaveTextContent(/⚑\s*Checksum flag on 1 survey/);
  });

  it('reads values at a depth with the keyboard', () => {
    render(<InclinometerProfile profile={profile} width={480} height={360} />);
    const svg = document.querySelector('.ip-svg') as SVGSVGElement;
    svg.focus();
    fireEvent.keyDown(svg, { key: 'ArrowDown' });
    const tip = screen.getByRole('tooltip');
    expect(tip).toHaveTextContent('Depth 12.5 m');
    expect(tip).toHaveTextContent('within the shear zone');
    expect(tip).toHaveTextContent('(latest)');
    fireEvent.keyDown(svg, { key: 'ArrowDown' });
    expect(screen.getByRole('tooltip')).toHaveTextContent('Depth 13.0 m');
    fireEvent.keyDown(svg, { key: 'Home' });
    expect(screen.getByRole('tooltip')).toHaveTextContent('Depth 0.5 m');
    fireEvent.keyDown(svg, { key: 'Escape' });
    expect(screen.queryByRole('tooltip')).toBeNull();
  });
});

describe('gaps', () => {
  it('maskRuns / applyGapMask find and blank gap bins', () => {
    const mask = [false, true, true, false, true];
    expect(maskRuns(mask)).toEqual([
      [1, 2],
      [4, 4],
    ]);
    expect(applyGapMask([1, 2, 3, 4, 5], mask)).toEqual([1, null, null, 4, null]);
  });

  it('draws a gap as a break, never interpolated, with a gap legend', () => {
    const n = 40;
    const ts = Array.from({ length: n }, (_, i) =>
      new Date(Date.UTC(2026, 0, 1 + i)).toISOString(),
    );
    // Values exist inside the gap: the mask alone must break the line there.
    const values = ts.map((_, i) => 10 + i * 0.1);
    const gapMask = ts.map((_, i) => i >= 15 && i <= 24);
    render(
      <TimeSeriesChart
        width={600}
        timestamps={ts}
        series={[{ id: 'reading', label: 'Reading', values, role: 'primary' }]}
        gapMask={gapMask}
        presets={false}
        overview={false}
      />,
    );
    const d = document.querySelector('.ts-line')!.getAttribute('d')!;
    expect(d.match(/M/g)).toHaveLength(2); // two separate segments, nothing across the gap
    const gap = document.querySelector('rect.ts-gap[data-gap-start]')!;
    expect(gap.getAttribute('data-gap-start')).toBe('2026-01-16');
    expect(gap.getAttribute('data-gap-end')).toBe('2026-01-25');
    expect(screen.getByRole('button', { name: /gap \(1\)/ })).toBeInTheDocument();
  });
});

describe('Readings chart (v0.6)', () => {
  it('defaults to reduced, toggles to raw digits, shows provenance, gaps, manual readings and known changes', async () => {
    const user = userEvent.setup();
    renderWithProviders(<ReadingChart assetId={DAM} sensor={sensor('VW-01')} />);
    const layer = await screen.findByRole('group', { name: 'Reading layer' });
    expect(within(layer).getByRole('button', { name: 'Reduced' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(await screen.findByText('Reading vs expected')).toBeInTheDocument();
    // gap legend, manual markers, known instrument change
    expect(await screen.findByRole('button', { name: /^gap \(1\)/ })).toBeInTheDocument();
    expect(
      await screen.findByRole('button', { name: /manual readings \(\d+\)/ }),
    ).toBeInTheDocument();
    expect(
      await screen.findByRole('button', { name: /known instrument change \(1\)/ }),
    ).toBeInTheDocument();
    expect(document.querySelectorAll('.ts-change text')[0]).toHaveTextContent(
      'known instrument change',
    );
    expect(document.querySelector('.ts-marker title')?.textContent).toMatch(/Reader: /);

    // provenance disclosure (details on demand)
    const summary = screen.getByText('Provenance');
    const details = summary.closest('details')!;
    expect(details).not.toHaveAttribute('open');
    await user.click(summary);
    expect(details).toHaveAttribute('open');
    const prov = within(details).getByLabelText('Provenance');
    expect(prov).toHaveTextContent('vw_polynomial+thermal+barometric');
    expect(prov).toHaveTextContent('0.6.0');
    expect(prov).toHaveTextContent('calibration VW-4411');
    expect(prov).toHaveTextContent('BP-01 barometer');

    await user.click(within(layer).getByRole('button', { name: 'Raw' }));
    expect(await screen.findByText('Raw readings (digits)')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /manual readings/ })).toBeNull();
    await waitFor(() => expect(screen.getByText(/^identity$/)).toBeInTheDocument());
  });

  it('has no raw toggle for an ordinary scalar sensor', async () => {
    renderWithProviders(<ReadingChart assetId={DAM} sensor={sensor('PZ-01')} />);
    expect(await screen.findByText('Reading vs expected')).toBeInTheDocument();
    expect(screen.queryByRole('group', { name: 'Reading layer' })).toBeNull();
  });
});

describe('Calibrations', () => {
  it('lists the certificates and marks the change as a known instrument change', async () => {
    renderWithProviders(<CalibrationsTab assetId={DAM} sensor={sensor('VW-01')} />);
    const table = await screen.findByRole('table', { name: 'Calibration certificates' });
    const rows = within(table).getAllByRole('row').slice(1);
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent('VW-4411');
    expect(rows[1]).toHaveTextContent('VW-5120');
    expect(rows[1]).toHaveTextContent('known instrument change');
    expect(rows[1]).toHaveTextContent('open');
    expect(screen.getByText(/1 known instrument change is marked/)).toBeInTheDocument();
  });

  it('shows an empty state for an instrument without certificates', async () => {
    renderWithProviders(<CalibrationsTab assetId={DAM} sensor={sensor('PZ-01')} />);
    expect(await screen.findByText(/No calibration certificates recorded/)).toBeInTheDocument();
  });

  it('turns certificate boundaries and probe changes into known changes', () => {
    const base = {
      method: 'linear' as const,
      coefficients: [1],
      sensor_code: 'VW-09',
      created_at: '2026-01-01T00:00:00Z',
      source: '',
    };
    const changes = knownChanges(
      [
        {
          ...base,
          id: 'a',
          serial: 'S1',
          valid_from: '2026-01-01T00:00:00Z',
          valid_to: '2026-03-01T00:00:00Z',
        },
        { ...base, id: 'b', serial: 'S2', valid_from: '2026-03-01T00:00:00Z', valid_to: null },
      ],
      [
        { timestamp: '2026-05-01T00:00:00Z', value: 1, reader_id: 'x', probe_serial: 'P1' },
        { timestamp: '2026-07-01T00:00:00Z', value: 1, reader_id: 'x', probe_serial: 'P2' },
      ],
    );
    expect(changes.map((c) => c.at.slice(0, 10))).toEqual(['2026-03-01', '2026-07-01']);
    expect(changes[0]!.label).toMatch(/S1 → S2/);
    expect(changes[1]!.label).toMatch(/P1 → P2/);
    expect(VW_SWAP_DAY).toBeGreaterThan(0);
  });
});

describe('Investigate: profile instruments', () => {
  it('summary shows the shear-zone line and the profile plot is the main chart', async () => {
    renderWithProviders(
      <SensorDetail
        assetId={DAM}
        assetType="dam"
        sensor={sensor('IP-01')}
        tab="overview"
        onTab={() => undefined}
        onClose={() => undefined}
        onDeleted={() => undefined}
      />,
    );
    const line = await screen.findByText(/^Shear zone 12\.5 m ± 0\.5 m, [\d.]+ mm\/day$/, {
      selector: '.shear-line strong',
    });
    expect(line).toBeInTheDocument();
    expect(await screen.findByText('Displacement profile')).toBeInTheDocument();
    expect(screen.getByText('Shear-zone displacement over time')).toBeInTheDocument();
  });
});

describe('reduction hooks against MSW', () => {
  it('useProfile returns 60 depths and a shear zone for IP-01', async () => {
    const client = testClient();
    const { result } = renderHook(() => useProfile(DAM, 'IP-01'), {
      wrapper: wrapper(client),
    });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(result.current.data!.depths).toHaveLength(60);
    expect(result.current.data!.surveys.length).toBeGreaterThan(6);
    expect(result.current.data!.shear_zone?.depth_m).toBe(12.5);
  });
  it('useManualReadings returns hand-taken readings through the typed client', async () => {
    const client = testClient();
    const { result } = renderHook(() => useManualReadings(DAM, 'VW-01'), {
      wrapper: wrapper(client),
    });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    const list = result.current.data!;
    expect(list.length).toBeGreaterThan(6);
    expect(list[0]).toMatchObject({ reader_id: expect.any(String), probe_serial: 'VW-4411' });
    const ts = list.map((m) => Date.parse(m.timestamp));
    expect([...ts].sort((x, y) => x - y)).toEqual(ts);
  });

  it('useManualReadings surfaces a 404 as an error (no silent fallback)', async () => {
    const client = testClient();
    const { result } = renderHook(() => useManualReadings(DAM, 'ZZ-99'), {
      wrapper: wrapper(client),
    });
    await waitFor(() => expect(result.current.isError).toBe(true));
    expect(result.current.error).toBeInstanceOf(ApiError);
    expect((result.current.error as ApiError).status).toBe(404);
  });
});
