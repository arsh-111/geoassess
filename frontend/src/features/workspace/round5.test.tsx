import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Route, Routes, useLocation } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AssetStatus } from '../../api/types';
import { buildAlerts } from '../../mocks/analyticsFixtures';
import { buildAsset, buildModel, buildTimeline, seeds } from '../../mocks/fixtures';
import { FLY_MAX_RANGE, FLY_MIN_RANGE, flyRange } from '../viewer3d/framing';
import { renderWithProviders } from '../../test/utils';
import { ReplayPanel, DAYS_PER_SECOND } from '../replay/ReplayPanel';
import { adjacentEvent, advance, replayEvents } from '../replay/replayModel';
import { attentionOf, tileReason } from './attention';
import { useConsent } from '../../app/consent';
import { dayIndexOf, readPrefs, savePrefs } from './modes';
import { WorkspacePage } from './WorkspacePage';
import { useWorkspace } from './workspaceStore';

// Cesium does not run in jsdom: the 3D viewer is replaced by a stub. Everything else is real.
vi.mock('../viewer3d/AssetViewer', () => ({
  AssetViewer: () => <div data-testid="viewer-stub" />,
}));

const asset = buildAsset(seeds[0]!, 0);
const timeline = buildTimeline(asset);
const ts = timeline.timestamps;
const last = ts.length - 1;
const alertSensor = asset.sensors.find((s) => s.status === 'ALERT')!;

function Probe() {
  const loc = useLocation();
  return <output data-testid="url">{loc.search}</output>;
}
function renderWorkspace(search = '') {
  return renderWithProviders(
    <Routes>
      <Route
        path="/assets/:assetId"
        element={
          <>
            <WorkspacePage />
            <Probe />
          </>
        }
      />
    </Routes>,
    `/assets/${asset.detail.id}${search}`,
  );
}
const url = () => new URLSearchParams(screen.getByTestId('url').textContent ?? '');

/** Drive requestAnimationFrame by hand so playback is deterministic. */
function manualFrames() {
  const queue: FrameRequestCallback[] = [];
  vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => {
    queue.push(cb);
    return queue.length;
  });
  vi.stubGlobal('cancelAnimationFrame', () => undefined);
  return (now: number) => {
    const cbs = queue.splice(0);
    act(() => cbs.forEach((cb) => cb(now)));
  };
}

beforeEach(() => {
  localStorage.clear();
  useConsent.getState().choose('accepted');
  useWorkspace.getState().reset(0);
  useWorkspace.getState().setLoop(true);
  useWorkspace.getState().setSpeed(4);
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe('attention summary (Monitor)', () => {
  const status = (rows: AssetStatus['sensors']): AssetStatus => ({
    asset_id: 'a',
    counts: { OK: 0, WATCH: 0, ALERT: 0, UNKNOWN: 0 },
    sensors: rows,
  });
  it('says "All normal" when nothing is abnormal', () => {
    const a = attentionOf(
      status([
        { code: 'PZ-01', kind: 'piezometer', status: 'OK', reasons: [], residual_z_30d: 0.2 },
      ]),
      [],
    );
    expect(a.level).toBe('OK');
    expect(a.headline).toBe('All normal');
    expect(a.items).toEqual([]);
  });
  it('ranks ALERT before WATCH and by |z|, with a one-line reason', () => {
    const a = attentionOf(
      status([
        { code: 'A', kind: 'k', status: 'WATCH', reasons: ['drifting'], residual_z_30d: 2.5 },
        { code: 'B', kind: 'k', status: 'ALERT', reasons: [], residual_z_30d: 3.1 },
        { code: 'C', kind: 'k', status: 'ALERT', reasons: ['big'], residual_z_30d: -4 },
        { code: 'D', kind: 'k', status: 'OK', reasons: [], residual_z_30d: 0 },
      ]),
      [],
    );
    expect(a.items.map((i) => i.code)).toEqual(['C', 'B', 'A']);
    expect(a.headline).toBe('3 instruments need attention');
    expect(a.detail).toBe('2 alerts · 1 watch of 4 instruments');
    expect(a.items[1]!.reason).toMatch(/outside its expected range/);
  });
  it('gives gallery tiles one line', () => {
    expect(tileReason({ OK: 5 }, 5)).toBe('All 5 instruments normal');
    expect(tileReason({ ALERT: 1, WATCH: 2, OK: 3 }, 6)).toBe(
      '1 alert, 2 on watch of 6 instruments',
    );
    expect(tileReason({}, 0)).toBe('No instruments yet');
  });
});

describe('fly-to framing (integrator review)', () => {
  const model = buildModel(seeds[0]!);
  const el = (id: string, size: number) => ({
    ...model.elements[0]!,
    id,
    global_id: id,
    mesh: { positions: [0, 0, 0, size, size / 2, size / 4], indices: [] },
  });
  it('frames ~3x the host element, clamped to 60-250 m', () => {
    const m = { ...model, elements: [el('small', 5), el('mid', 40), el('huge', 900)] };
    expect(flyRange(m, { host_element: 'small' })).toBe(FLY_MIN_RANGE);
    expect(flyRange(m, { host_element: 'mid' })).toBe(120);
    expect(flyRange(m, { host_element: 'huge' })).toBe(FLY_MAX_RANGE);
  });
  it('falls back to a third of the asset size without a host', () => {
    const r = flyRange(model, { host_element: null });
    expect(r).toBeGreaterThanOrEqual(FLY_MIN_RANGE);
    expect(r).toBeLessThanOrEqual(FLY_MAX_RANGE);
  });
});

describe('replay model', () => {
  it('loops within the range or stops at its end', () => {
    expect(advance(5, 2, 0, 10, false)).toEqual({ pos: 7, playing: true });
    expect(advance(9, 3, 0, 10, false)).toEqual({ pos: 10, playing: false });
    expect(advance(10.5, 0.4, 0, 10, true).playing).toBe(true);
    const wrapped = advance(10.5, 1, 2, 10, true);
    expect(wrapped.playing).toBe(true);
    expect(wrapped.pos).toBeGreaterThanOrEqual(2);
    expect(wrapped.pos).toBeLessThan(3);
  });
  it('lists alerts and incidents in time order and finds the adjacent one', () => {
    const al = buildAlerts(asset.detail.id, asset.sensors);
    const evs = replayEvents(ts, al.episodes, al.events ?? []);
    expect(evs.length).toBe(al.episodes.length + (al.events ?? []).length);
    expect(evs.every((e, i) => i === 0 || evs[i - 1]!.day <= e.day)).toBe(true);
    const mid = evs[1]!.day;
    expect(adjacentEvent(evs, mid, 1)!.day).toBeGreaterThan(mid);
    expect(adjacentEvent(evs, evs[0]!.day, -1)).toBeNull();
    const mine = replayEvents(ts, al.episodes, al.events ?? [], alertSensor.code);
    expect(mine.every((e) => e.sensor === null || e.sensor === alertSensor.code)).toBe(true);
  });
  it('maps URL dates to timeline days', () => {
    expect(dayIndexOf(ts, ts[40]!.slice(0, 10))).toBe(40);
    expect(dayIndexOf(ts, 'nonsense')).toBe(-1);
  });
});

describe('ReplayPanel', () => {
  const props = {
    assetId: asset.detail.id,
    timeline,
    sensors: asset.sensors,
    driverSensors: asset.detail.drivers,
  };
  beforeEach(() => useWorkspace.getState().reset(ts.length));

  it('plays without re-rendering per frame, loops, and pauses', async () => {
    const frame = manualFrames();
    let renders = 0;
    const onExit = vi.fn();
    const Counted = () => {
      renders += 1;
      return <ReplayPanel {...props} onExit={onExit} />;
    };
    renderWithProviders(<Counted />);
    await screen.findByRole('toolbar', { name: 'Jump to an alert or incident' });
    act(() => useWorkspace.getState().setDay(10));
    const before = renders;
    fireEvent.click(screen.getByRole('button', { name: 'Play' }));
    expect(useWorkspace.getState().playing).toBe(true);
    const start = useWorkspace.getState().dayIndex;
    const t0 = performance.now();
    frame(t0 + 1); // first frame
    frame(t0 + 1001); // one second later
    const moved = useWorkspace.getState().dayIndex - start;
    expect(moved).toBe(DAYS_PER_SECOND * 4);
    for (let k = 2; k < 40; k += 1) frame(t0 + k * 1000); // far past the end: loops
    expect(useWorkspace.getState().playing).toBe(true);
    // Play -> one render (button label); frames themselves never re-render the panel.
    expect(renders - before).toBeLessThanOrEqual(2);
    fireEvent.click(screen.getByRole('button', { name: 'Pause' }));
    expect(useWorkspace.getState().playing).toBe(false);
  });

  it('stops at the end when "Stop at end" is chosen', async () => {
    const frame = manualFrames();
    renderWithProviders(<ReplayPanel {...props} onExit={() => undefined} />);
    await userEvent.click(screen.getByRole('button', { name: 'Stop at end' }));
    act(() => useWorkspace.getState().setDay(last - 3));
    fireEvent.click(screen.getByRole('button', { name: 'Play' }));
    const t0 = performance.now();
    frame(t0 + 1);
    frame(t0 + 5000);
    expect(useWorkspace.getState().dayIndex).toBe(last);
    expect(useWorkspace.getState().playing).toBe(false);
  });

  it('jumps to an event, steps, and the event list has one tab stop', async () => {
    const user = userEvent.setup();
    const onSelectSensor = vi.fn();
    renderWithProviders(
      <ReplayPanel {...props} onExit={() => undefined} onSelectSensor={onSelectSensor} />,
    );
    const list = await screen.findByRole('toolbar', { name: 'Jump to an alert or incident' });
    const alertBtn = within(list).getByRole('button', {
      name: new RegExp(`^ALERT ${alertSensor.code}`),
    });
    await user.click(alertBtn);
    const start = /(\d{4}-\d{2}-\d{2}) to/.exec(alertBtn.getAttribute('aria-label') ?? '')![1];
    const day = useWorkspace.getState().dayIndex;
    expect(ts[day]!.slice(0, 10)).toBe(start);
    expect(onSelectSensor).toHaveBeenCalledWith(alertSensor.code);

    await user.click(screen.getByRole('button', { name: 'Step forward one day' }));
    expect(useWorkspace.getState().dayIndex).toBe(day + 1);
    await user.click(screen.getByRole('button', { name: 'Step back one day' }));
    expect(useWorkspace.getState().dayIndex).toBe(day);
    await user.click(screen.getByRole('button', { name: 'Next event' }));
    expect(useWorkspace.getState().dayIndex).toBeGreaterThan(day);

    const buttons = within(list).getAllByRole('button');
    expect(buttons.filter((b) => b.tabIndex === 0)).toHaveLength(1);
    buttons.find((b) => b.tabIndex === 0)!.focus();
    const first = document.activeElement;
    await user.keyboard('{ArrowDown}');
    expect(document.activeElement).not.toBe(first);
    expect(list.contains(document.activeElement)).toBe(true);
    await user.keyboard('{End}');
    expect(document.activeElement).toBe(buttons[buttons.length - 1]);
    await user.keyboard('{Home}');
    expect(document.activeElement).toBe(buttons[0]);
  });

  it('remembers the driver line per asset and narrows the period', async () => {
    const user = userEvent.setup();
    const { unmount } = renderWithProviders(<ReplayPanel {...props} onExit={() => undefined} />);
    const select = screen.getByLabelText('Driver line') as HTMLSelectElement;
    expect(select.value).toBe('water_level');
    await user.selectOptions(select, 'rainfall');
    expect(screen.getByTestId('rp-driver-value').textContent).toMatch(/ mm$/);
    expect(localStorage.getItem(`sensorsense:timebar-driver:${asset.detail.id}`)).toBe('rainfall');
    await user.click(screen.getByText(/^Period:/));
    await user.click(screen.getByRole('button', { name: 'Last 90 d' }));
    expect(useWorkspace.getState().replayRange).toEqual([last - 90, last]);
    unmount();
    renderWithProviders(<ReplayPanel {...props} onExit={() => undefined} />);
    expect((screen.getByLabelText('Driver line') as HTMLSelectElement).value).toBe('rainfall');
  });
});

describe('WorkspacePage (Round 5 modes)', () => {
  it('opens on the current state: calm status header, no timeline footer', async () => {
    renderWorkspace();
    const head = await screen.findByRole('region', { name: 'Asset status' });
    expect(await within(head).findByText(/instruments? needs? attention/)).toBeInTheDocument();
    expect(
      within(head).getAllByRole('button', { name: /Investigate\.$/ }).length,
    ).toBeLessThanOrEqual(3);
    expect(screen.getByRole('button', { name: 'Monitor' })).toHaveAttribute('aria-pressed', 'true');
    // No permanent timeline: no date slider, no footer, no Replay panel.
    expect(screen.queryByRole('slider', { name: 'Date shown in 3D' })).not.toBeInTheDocument();
    expect(screen.queryByTestId('replay-panel')).not.toBeInTheDocument();
    expect(document.querySelector('footer')).toBeNull();
    await waitFor(() => expect(useWorkspace.getState().dayCount).toBe(ts.length));
    expect(useWorkspace.getState().dayIndex).toBe(last);
  });

  it('Replay opens explicitly, jumps to an event (URL at=) and "Back to now" restores now', async () => {
    const user = userEvent.setup();
    renderWorkspace();
    await waitFor(() => expect(useWorkspace.getState().dayCount).toBe(ts.length));
    await user.click(screen.getByRole('button', { name: 'Replay' }));
    expect(await screen.findByTestId('replay-panel')).toBeInTheDocument();
    expect(url().get('mode')).toBe('replay');
    expect(screen.queryByRole('region', { name: 'Asset status' })).not.toBeInTheDocument();

    const list = await screen.findByRole('toolbar', { name: 'Jump to an alert or incident' });
    const incident = within(list).getByRole('button', { name: /^Incident EV-01/ });
    await user.click(incident);
    const at = /on (\d{4}-\d{2}-\d{2})/.exec(incident.getAttribute('aria-label') ?? '')![1];
    await waitFor(() => expect(url().get('at')).toBe(at));
    expect(useWorkspace.getState().dayIndex).toBeLessThan(last);

    await user.click(screen.getByRole('button', { name: 'Back to now' }));
    expect(screen.queryByTestId('replay-panel')).not.toBeInTheDocument();
    expect(useWorkspace.getState().dayIndex).toBe(last);
    expect(useWorkspace.getState().playing).toBe(false);
    expect(url().get('at')).toBeNull();
    expect(url().get('mode')).toBe('monitor');
  });

  it('restores a shared replay link at its date', async () => {
    const at = ts[100]!.slice(0, 10);
    renderWorkspace(`?mode=replay&at=${at}`);
    expect(await screen.findByTestId('replay-panel')).toBeInTheDocument();
    await waitFor(() => expect(useWorkspace.getState().dayIndex).toBe(100));
  });

  it('Investigate: summary first, advanced analysis behind "More analysis"', async () => {
    const user = userEvent.setup();
    renderWorkspace();
    const head = await screen.findByRole('region', { name: 'Asset status' });
    const card = await within(head).findByRole('button', {
      name: new RegExp(`^${alertSensor.code}: statistical alert`),
    });
    await user.click(card);
    expect(url().get('mode')).toBe('investigate');
    expect(url().get('sensor')).toBe(alertSensor.code);
    const panel = await screen.findByRole('region', { name: `Instrument ${alertSensor.code}` });
    expect(await within(panel).findByRole('heading', { name: 'Why' })).toBeInTheDocument();
    expect(within(panel).getByRole('heading', { name: 'What to check' })).toBeInTheDocument();
    expect(await within(panel).findByText(/Most likely:/)).toBeInTheDocument();
    const more = within(panel).getByRole('button', { name: /More analysis/ });
    expect(more).toHaveAttribute('aria-expanded', 'false');
    expect(within(panel).queryByRole('tab')).not.toBeInTheDocument();

    await user.click(more);
    expect(more).toHaveAttribute('aria-expanded', 'true');
    expect(within(panel).getByRole('tab', { name: 'Root cause' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    expect(url().get('tab')).toBe('rca');
    await user.click(within(panel).getByRole('tab', { name: 'Settings' }));
    expect(url().get('tab')).toBe('settings');
  });

  it('Investigate home lists attention, active alerts and on-demand findings', async () => {
    const user = userEvent.setup();
    renderWorkspace('?mode=investigate');
    const home = await screen.findByRole('region', { name: 'Investigate' });
    expect(
      await within(home).findByRole('heading', { name: /Needs attention/ }),
    ).toBeInTheDocument();
    expect(within(home).getByRole('heading', { name: /Active alerts/ })).toBeInTheDocument();
    // Behaviour is expensive: only computed on request.
    await user.click(within(home).getByRole('button', { name: 'Assess behaviour' }));
    const findings = await within(home).findByRole('list', { name: 'Behaviour findings' });
    await user.click(within(findings).getAllByRole('button')[0]!);
    expect(url().get('finding')).toBeTruthy();
    expect(await screen.findByRole('region', { name: 'Behaviour finding' })).toBeInTheDocument();
    // The heavy views stay reachable.
    await user.click(screen.getByRole('button', { name: /All items/ }));
    const home2 = await screen.findByRole('region', { name: 'Investigate' });
    await user.click(within(home2).getByText('More analysis'));
    await user.click(within(home2).getByRole('button', { name: /Alert history/ }));
    expect(url().get('view')).toBe('alerts');
    expect(await screen.findByRole('region', { name: 'Asset analytics' })).toBeInTheDocument();
  });

  it('remembers the mode and x-ray per asset (never Replay)', async () => {
    const user = userEvent.setup();
    const { unmount } = renderWorkspace();
    await screen.findByRole('region', { name: 'Asset status' });
    await user.click(screen.getByRole('button', { name: 'Investigate' }));
    await user.click(screen.getByRole('button', { name: 'X-ray' }));
    expect(readPrefs(asset.detail.id)).toMatchObject({ mode: 'investigate', xray: true });
    unmount();
    useWorkspace.getState().resetInspection();
    renderWorkspace();
    expect(await screen.findByRole('region', { name: 'Investigate' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'X-ray' })).toHaveAttribute('aria-pressed', 'true');
    savePrefs(asset.detail.id, { mode: 'monitor', xray: false });
  });
});
