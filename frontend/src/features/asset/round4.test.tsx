import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { api, unwrap } from '../../api/client';
import type { AlertAck, BehaviourFinding } from '../../api/types';
import { FindingCard } from '../../components/viz';
import { buildAlerts } from '../../mocks/analyticsFixtures';
import { alertId, EPISODE_KEY, findingCast } from '../../mocks/behaviourFixtures';
import { buildAsset, seeds } from '../../mocks/fixtures';
import { server } from '../../mocks/server';
import { renderWithProviders } from '../../test/utils';
import { useWorkspace } from '../workspace/workspaceStore';
import { BehaviourView } from './BehaviourView';
import { verdictAck, verdictTargets } from './findingVerdict';

const asset = buildAsset(seeds[0]!, 0);
const alertSensor = asset.sensors.find((s) => s.status === 'ALERT')!;
const cast = findingCast(asset.sensors.filter((s) => s.role === 'response'));

const finding: BehaviourFinding = {
  id: 'bf-1',
  level: 'ALERT',
  zone: 'Downstream toe',
  sensors: ['PZ-03', 'PZ-04'],
  started: '2026-06-12T00:00:00Z',
  headline:
    'Downstream toe: seepage and PZ-03 rising, no longer following reservoir level since 12 Jun 2026',
  changes: [
    {
      sensor_code: 'PZ-03',
      feature: 'trend',
      driver: null,
      label: 'Trend of the unexplained part',
      before: 0.1,
      after: 6.4,
      unit: 'kPa/month',
      z: 5.8,
    },
    {
      sensor_code: 'PZ-04',
      feature: 'driver_correlation',
      driver: 'water_level',
      label: 'Correlation with water level',
      before: 0.86,
      after: 0.22,
      unit: '',
      z: -4.1,
    },
  ],
  confidence: 'high',
  confidence_reasons: ['+ 2 instruments changed together', '- model degraded'],
  warning_id: 'EW-1',
  related_alert_ids: ['a-1', 'a-2'],
  suggested_checks: ['Check the drain outlets and the seepage weir.'],
};

describe('FindingCard', () => {
  it('renders its feature changes (before -> after unit, z bar) and reports a verdict', async () => {
    const user = userEvent.setup();
    const onVerdict = vi.fn();
    const onSelectSensor = vi.fn();
    renderWithProviders(
      <FindingCard finding={finding} onVerdict={onVerdict} onSelectSensor={onSelectSensor} />,
    );
    expect(screen.getByRole('heading', { name: finding.headline })).toBeInTheDocument();
    const table = screen.getByRole('table', { name: /What changed/ });
    const rows = within(table).getAllByRole('row').slice(1);
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent('Trend of the unexplained part');
    expect(rows[0]).toHaveTextContent('0.10 → 6.40 kPa/month');
    expect(rows[0]).toHaveTextContent('+5.8 σ');
    expect(rows[1]).toHaveTextContent('-4.1 σ');
    expect(within(rows[0]!).getByRole('meter')).toHaveAttribute('aria-valuenow', '5.8');
    expect(screen.getByText('High confidence')).toBeInTheDocument();
    expect(screen.getByText('- model degraded')).toBeInTheDocument();
    expect(screen.getByText('Check the drain outlets and the seepage weir.')).toBeInTheDocument();
    await user.click(
      within(screen.getByRole('group', { name: 'Instruments involved' })).getByRole('button', {
        name: 'PZ-04',
      }),
    );
    expect(onSelectSensor).toHaveBeenCalledWith('PZ-04');
    await user.click(screen.getByRole('button', { name: 'False alarm' }));
    expect(onVerdict).toHaveBeenCalledWith('false_alarm');
  });

  it('hides verdict buttons when the finding has no related alert', () => {
    renderWithProviders(
      <FindingCard finding={{ ...finding, related_alert_ids: [] }} onVerdict={vi.fn()} />,
    );
    expect(screen.queryByRole('button', { name: 'Confirmed' })).not.toBeInTheDocument();
    expect(screen.getByText(/verdicts unavailable/)).toBeInTheDocument();
  });
});

describe('BehaviourView findings', () => {
  beforeEach(() => localStorage.clear());

  it('posts the verdict only to the behaviour episode, warns when it is shared, keeps other acks', async () => {
    const user = userEvent.setup();
    const bodies: { id: string; body: AlertAck }[] = [];
    const listener = async ({ request }: { request: Request }) => {
      const m = /alerts\/([^/]+)\/ack$/.exec(new URL(request.url).pathname);
      if (m && request.method === 'POST')
        bodies.push({
          id: decodeURIComponent(m[1]!),
          body: (await request.clone().json()) as AlertAck,
        });
    };
    server.events.on('request:start', listener);
    const onSelectSensor = vi.fn();
    renderWithProviders(
      <BehaviourView
        assetId="alpine-dam"
        selectedSensor={null}
        onSelectSensor={onSelectSensor}
        onMoveTime={vi.fn()}
      />,
    );
    const heading = await screen.findByRole('heading', { name: /seepage and PZ-03 rising/ });
    const card = heading.closest('article') as HTMLElement;
    const c = within(card);
    expect(c.getByText('Trend of the unexplained part')).toBeInTheDocument();
    // The behaviour episode is shared with the single-instrument "first sign" finding.
    const firstSign = (
      await screen.findByRole('heading', {
        name: new RegExp(`${cast.firstSign!.code}\\) \\(single`),
      })
    ).closest('article') as HTMLElement;
    expect(await c.findByRole('note')).toHaveTextContent(/also applies to/);
    expect(within(firstSign).getByRole('note')).toHaveTextContent(/seepage and PZ-03 rising/);
    // The WATCH finding has no behaviour episode: no verdict buttons, and it says why.
    const watch = screen
      .getByRole('heading', { name: /likely storm response/ })
      .closest('article') as HTMLElement;
    expect(within(watch).queryByRole('button', { name: 'Confirmed' })).not.toBeInTheDocument();
    expect(within(watch).getByText(/No behaviour alert is linked/)).toBeInTheDocument();

    // A verdict needs a name first.
    await user.click(c.getByRole('button', { name: 'Confirmed' }));
    expect(screen.getByText(/Enter your name/)).toBeInTheDocument();
    expect(bodies).toHaveLength(0);
    await user.type(screen.getByLabelText('Record verdicts as'), 'Ana');
    await user.click(c.getByRole('button', { name: 'Confirmed' }));

    const behaviourId = alertId('alpine-dam', EPISODE_KEY.behaviour);
    await waitFor(() => expect(bodies).toHaveLength(1));
    server.events.removeListener('request:start', listener);
    expect(bodies[0]!.id).toBe(behaviourId);
    expect(bodies[0]!.body).toMatchObject({ verdict: 'confirmed', acknowledged_by: 'Ana' });
    expect(
      await c.findByText(/^Verdict: Confirmed by Ana, \d{1,2} \w{3} \d{4}$/),
    ).toBeInTheDocument();
    expect(c.getByRole('button', { name: 'Confirmed' })).toHaveAttribute('aria-pressed', 'true');
    // Same target -> the other finding shows the same verdict.
    expect(within(firstSign).getByText(/^Verdict: Confirmed by Ana/)).toBeInTheDocument();
    expect(within(watch).queryByText(/Verdict:/)).not.toBeInTheDocument();

    // Sensor chips select (and fly to) the sensor.
    await user.click(
      within(c.getByRole('group', { name: 'Instruments involved' })).getByRole('button', {
        name: alertSensor.code,
      }),
    );
    expect(onSelectSensor).toHaveBeenCalledWith(alertSensor.code);
    expect(useWorkspace.getState().flyRequest?.code).toBe(alertSensor.code);

    // "Show evidence" opens the sensor's chart around the finding start.
    await user.click(c.getByRole('button', { name: 'Show evidence' }));
    expect(
      await c.findByText(new RegExp(`${alertSensor.code}: reading vs expected around`)),
    ).toBeInTheDocument();
  }, 30_000); // heavy (full behaviour view, 8 response sensors): slow on a loaded machine

  it('a verdict on an episode someone else acknowledged keeps their acknowledgement', async () => {
    const user = userEvent.setup();
    const behaviourId = alertId('alpine-dam', EPISODE_KEY.behaviour);
    const ack = (body: AlertAck) =>
      api.POST('/api/v1/assets/{asset_id}/alerts/{alert_id}/ack', {
        params: { path: { asset_id: 'alpine-dam', alert_id: behaviourId } },
        body,
      });
    unwrap(await ack({ acknowledged_by: 'Site engineer', note: 'Checked on site' }));
    localStorage.setItem('sensorsense:ack-name', 'Ana');
    const bodies: AlertAck[] = [];
    const listener = async ({ request }: { request: Request }) => {
      if (request.method === 'POST' && request.url.endsWith(`${behaviourId}/ack`))
        bodies.push((await request.clone().json()) as AlertAck);
    };
    server.events.on('request:start', listener);
    renderWithProviders(
      <BehaviourView
        assetId="alpine-dam"
        selectedSensor={null}
        onSelectSensor={vi.fn()}
        onMoveTime={vi.fn()}
      />,
    );
    const heading = await screen.findByRole('heading', { name: /seepage and PZ-03 rising/ });
    const c = within(heading.closest('article') as HTMLElement);
    await user.click(await c.findByRole('button', { name: 'False alarm' }));
    expect(await c.findByText(/^Verdict: False alarm by Ana, /)).toBeInTheDocument();
    server.events.removeListener('request:start', listener);
    // Posted under Ana's own name, with no note to append to the engineer's.
    expect(bodies).toEqual([{ acknowledged_by: 'Ana', note: '', verdict: 'false_alarm' }]);
    const timeline = unwrap(
      await api.GET('/api/v1/assets/{asset_id}/alerts', {
        params: { path: { asset_id: 'alpine-dam' } },
      }),
    );
    expect(timeline.episodes.find((e) => e.id === behaviourId)).toMatchObject({
      acknowledged_by: 'Site engineer',
      acknowledgement_note: 'Checked on site',
      verdict: 'false_alarm',
      verdict_by: 'Ana',
      verdict_at: expect.any(String),
    });
    // A note sent with a verdict is appended to theirs as "<by>: <note>" (backend semantics).
    const again = unwrap(
      await ack({ acknowledged_by: 'Bo', note: 'Logger fixed', verdict: 'known_cause' }),
    );
    expect(again).toMatchObject({
      acknowledged_by: 'Site engineer',
      acknowledgement_note: 'Checked on site\nBo: Logger fixed',
      verdict: 'known_cause',
      verdict_by: 'Bo',
    });
  });

  it('shows a server error inline on the finding', async () => {
    const user = userEvent.setup();
    localStorage.setItem('sensorsense:ack-name', 'Ana');
    server.use(
      http.post('*/api/v1/assets/:assetId/alerts/:alertId/ack', () =>
        HttpResponse.json(
          { type: 'about:blank', title: 'Conflict', status: 409, detail: 'Alert is closed' },
          { status: 409, headers: { 'Content-Type': 'application/problem+json' } },
        ),
      ),
    );
    renderWithProviders(
      <BehaviourView
        assetId="alpine-dam"
        selectedSensor={null}
        onSelectSensor={vi.fn()}
        onMoveTime={vi.fn()}
      />,
    );
    const heading = await screen.findByRole('heading', { name: /PZ-03 rising/ });
    const card = within(heading.closest('article') as HTMLElement);
    await user.click(await card.findByRole('button', { name: 'Known cause' }));
    expect(await card.findByRole('alert')).toHaveTextContent(/Alert is closed/);
  });
});

describe('finding verdict targets', () => {
  const alerts = buildAlerts('alpine-dam', asset.sensors);
  const beh = alerts.episodes.find((e) => e.source === 'behaviour')!;
  const health = alerts.episodes.find((e) => e.source === 'health')!;
  const f1: BehaviourFinding = { ...finding, id: 'f1', related_alert_ids: [health.id, beh.id] };
  const f2: BehaviourFinding = { ...finding, id: 'f2', related_alert_ids: [beh.id] };

  it('targets only behaviour episodes and flags a shared target', () => {
    const t = verdictTargets([f1, f2], alerts)!;
    expect(t.get('f1')!.episodes.map((e) => e.id)).toEqual([beh.id]);
    expect(t.get('f1')!.sharedWith.map((f) => f.id)).toEqual(['f2']);
    expect(t.get('f2')!.sharedWith.map((f) => f.id)).toEqual(['f1']);
    expect(verdictTargets([f1], undefined)).toBeUndefined();
  });

  it('handles unique targets (one behaviour episode per finding, R-review-11d)', () => {
    const beh2 = {
      ...beh,
      id: 'al-000000000002',
      verdict: 'false_alarm' as const,
      acknowledged: true,
      acknowledged_by: 'Bo',
    };
    const own = { ...alerts, episodes: [...alerts.episodes, beh2] };
    const t = verdictTargets([f1, { ...f2, related_alert_ids: [beh2.id] }], own)!;
    expect(t.get('f1')!.sharedWith).toEqual([]);
    expect(t.get('f2')!.sharedWith).toEqual([]);
    expect(t.get('f1')!.verdict).toBeNull();
    expect(t.get('f2')).toMatchObject({ verdict: 'false_alarm', by: 'Bo', at: null });
    // verdict_by / verdict_at win over the acknowledger when the server reports them.
    const withBy = {
      ...own,
      episodes: own.episodes.map((e) =>
        e.id === beh2.id ? { ...e, verdict_by: 'Ana', verdict_at: '2026-11-25T10:00:00Z' } : e,
      ),
    };
    expect(
      verdictTargets([{ ...f2, related_alert_ids: [beh2.id] }], withBy)!.get('f2'),
    ).toMatchObject({ by: 'Ana', at: '2026-11-25T10:00:00Z' });
  });

  it('reads the verdict from behaviour episodes only, never from a health alert', () => {
    const withHealthVerdict = {
      ...alerts,
      episodes: alerts.episodes.map((e) =>
        e.id === health.id ? { ...e, verdict: 'confirmed' as const, acknowledged_by: 'Cy' } : e,
      ),
    };
    expect(verdictTargets([f1], withHealthVerdict)!.get('f1')!.verdict).toBeNull();
    const noBehaviour = { ...f1, related_alert_ids: [health.id] };
    expect(verdictTargets([noBehaviour], alerts)!.get('f1')!.episodes).toEqual([]);
  });

  it("posts under the analyst's own name; no note on an existing acknowledgement", () => {
    const acked = {
      ...beh,
      acknowledged: true,
      acknowledged_by: 'Site engineer',
      acknowledgement_note: 'Checked',
    };
    expect(verdictAck(acked, f1, 'known_cause', 'Ana')).toEqual({
      acknowledged_by: 'Ana',
      note: '',
      verdict: 'known_cause',
    });
    expect(verdictAck(beh, f1, 'confirmed', 'Ana')).toEqual({
      acknowledged_by: 'Ana',
      note: `Verdict on finding: ${f1.headline}`,
      verdict: 'confirmed',
    });
  });
});
