import { renderHook, screen, waitFor, within, act } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { afterEach, describe, expect, it } from 'vitest';
import { retrainInProgress, useRetrainModels } from '../../api/hooks/modelStore';
import { qk } from '../../api/keys';
import type {
  ModelArtifact,
  ModelStoreSummary,
  RetrainRequest,
  RetrainResult,
} from '../../api/types';
import { setMockModelStore } from '../../mocks/handlers';
import { buildModelArtifacts, storeSummary } from '../../mocks/modelStoreFixtures';
import { server } from '../../mocks/server';
import { renderWithProviders, testClient, wrapper } from '../../test/utils';
import { ModelHealthLine } from './ModelHealthLine';
import { EMPTY_TEXT, ModelsView } from './ModelsView';
import { healthLine, keyMetrics, staleReasonText } from './modelText';

const DAM = 'alpine-dam';

afterEach(() => server.events.removeAllListeners());

/** Count GET /models requests the mock answers. */
function countModelGets() {
  const n = { gets: 0, posts: [] as RetrainRequest[] };
  server.events.on('request:start', ({ request }) => {
    const url = new URL(request.url);
    if (url.pathname.endsWith(`/assets/${DAM}/models`) && request.method === 'GET') n.gets += 1;
  });
  return n;
}

describe('Models view', () => {
  it('renders one row per stored model with kind, version, status, window and metrics', async () => {
    renderWithProviders(<ModelsView assetId={DAM} />);
    const table = await screen.findByRole('table', { name: 'Stored models' });
    const rows = within(table).getAllByRole('row').slice(1);
    // 8 response sensors on the mock dam (incl. v0.6 IP-01, VW-01) -> 8 baselines, 8 lag, 8 forecasts
    // + behaviour + departure references.
    expect(rows).toHaveLength(26);
    for (const h of [
      'Kind',
      'Subject',
      'Version',
      'Status',
      'Trained',
      'Training window',
      'Samples',
      'Key metrics',
    ])
      expect(within(table).getByRole('columnheader', { name: h })).toBeInTheDocument();
    expect(within(table).getAllByText('Behaviour reference')).toHaveLength(1);
    expect(within(table).getAllByText('Expected-reading baseline')).toHaveLength(8);
    expect(within(table).getByText('Explained var.')).toBeInTheDocument();
    expect(screen.getByText(/25 active, 1 stale · trained 3 d ago/)).toBeInTheDocument();
  });

  it('shows the stale model first, with icon + text and the reason in plain language', async () => {
    renderWithProviders(<ModelsView assetId={DAM} />);
    const table = await screen.findByRole('table', { name: 'Stored models' });
    const first = within(table).getAllByRole('row')[1]!;
    expect(within(first).getByText('PZ-03')).toBeInTheDocument();
    expect(within(first).getByText('Stale')).toBeInTheDocument();
    expect(
      within(first).getByText('The analysis code has changed since this model was trained.'),
    ).toBeInTheDocument();
    expect(within(first).getByText('Stale').querySelector('svg')).not.toBeNull();
  });

  it('Retrain confirms, posts the reason, polls until nothing is stale, then refreshes', async () => {
    const seen = countModelGets();
    server.events.on('request:start', ({ request }) => {
      if (request.method === 'POST' && request.url.endsWith('/models/retrain'))
        void request
          .clone()
          .json()
          .then((b) => seen.posts.push(b as RetrainRequest));
    });
    const user = userEvent.setup();
    const { client } = renderWithProviders(<ModelsView assetId={DAM} pollMs={20} />);
    client.setQueryData(qk.assetStatus(DAM), { stub: true });
    client.setQueryData(qk.alerts(DAM), { stub: true });
    await screen.findByRole('table', { name: 'Stored models' });

    await user.click(screen.getByRole('button', { name: 'Retrain…' }));
    const dialog = screen.getByRole('dialog', { name: 'Retrain models?' });
    await user.type(within(dialog).getByLabelText(/Reason/), 'sensor recalibrated');
    await user.click(within(dialog).getByRole('button', { name: 'Retrain' }));

    expect(screen.queryByRole('dialog')).toBeNull();
    expect(await screen.findByText(/Retrain finished: every model is current/)).toBeInTheDocument();
    expect(seen.posts).toEqual([{ reason: 'sensor recalibrated' }]);
    // initial load + at least two polls (the mock refit completes on the second poll)
    expect(seen.gets).toBeGreaterThanOrEqual(3);
    expect(screen.queryByText('Stale')).toBeNull();
    expect(client.getQueryState(qk.assetStatus(DAM))?.isInvalidated).toBe(true);
    expect(client.getQueryState(qk.alerts(DAM))?.isInvalidated).toBe(true);
    // The refitted PZ-03 is v3; the old versions are behind a toggle.
    await user.click(screen.getByRole('button', { name: /Show \d+ superseded version/ }));
    expect(screen.getAllByText('Superseded').length).toBeGreaterThan(0);
  });

  it('shows the empty state when nothing is stored yet', async () => {
    setMockModelStore(DAM, []);
    renderWithProviders(<ModelsView assetId={DAM} />);
    expect(await screen.findByText(EMPTY_TEXT)).toBeInTheDocument();
    expect(EMPTY_TEXT).toBe(
      'No stored models yet: they are created the first time an analysis runs.',
    );
    expect(screen.getByRole('button', { name: 'Retrain…' })).toBeDisabled();
  });

  it('compact health line for Investigate home', async () => {
    let opened = 0;
    renderWithProviders(<ModelHealthLine assetId={DAM} onOpen={() => (opened += 1)} />);
    const line = await screen.findByTestId('model-health');
    await waitFor(() =>
      expect(line).toHaveTextContent('Models: 25 active, 1 stale · trained 3 d ago'),
    );
    await userEvent.setup().click(within(line).getByRole('button', { name: 'Details' }));
    expect(opened).toBe(1);
  });
});

describe('useRetrainModels', () => {
  it('reports the timeout when models stay stale (then polls slowly)', async () => {
    const stale: ModelStoreSummary = storeSummary(DAM, withStale(damArts(), 'PZ-01', 'manual'));
    server.use(http.get('*/api/v1/assets/:assetId/models', () => HttpResponse.json(stale)));
    const client = testClient();
    const { result } = renderHook(() => useRetrainModels(DAM, { pollMs: 10, timeoutMs: 60 }), {
      wrapper: wrapper(client),
    });
    act(() => result.current.retrain({ reason: 'manual' }));
    await waitFor(() => expect(result.current.phase).toBe('timeout'));
    expect(result.current.result?.queued_kinds.length).toBeGreaterThan(0);
  });

  it('reports a failed POST as an error', async () => {
    server.use(
      http.post('*/api/v1/assets/:assetId/models/retrain', () =>
        HttpResponse.json(
          {
            type: 'about:blank',
            title: 'Asset not found',
            status: 404,
            detail: null,
            instance: null,
          },
          { status: 404, headers: { 'Content-Type': 'application/problem+json' } },
        ),
      ),
    );
    const { result } = renderHook(() => useRetrainModels(DAM), { wrapper: wrapper(testClient()) });
    act(() => result.current.retrain({ reason: 'manual' }));
    await waitFor(() => expect(result.current.phase).toBe('error'));
  });
});

/** Serve a scripted sequence of /models responses (the last one repeats). */
function scriptModels(seq: ModelArtifact[][]) {
  let i = 0;
  server.use(
    http.get('*/api/v1/assets/:assetId/models', () => {
      const arts = seq[Math.min(i, seq.length - 1)]!;
      i += 1;
      return HttpResponse.json(storeSummary(DAM, arts));
    }),
  );
  return () => i;
}

function postReturns(res: Omit<RetrainResult, 'asset_id' | 'queued_at'>) {
  server.use(
    http.post('*/api/v1/assets/:assetId/models/retrain', () =>
      HttpResponse.json(
        { asset_id: DAM, queued_at: new Date().toISOString(), ...res },
        { status: 202 },
      ),
    ),
  );
}

const damArts = () => buildModelArtifacts(DAM, buildAssetSensors());
function buildAssetSensors() {
  // Sensors only matter for subjects; reuse the mock store's sensor list via a known subset.
  return ['PZ-01', 'PZ-02', 'PZ-03'].map(
    (code) =>
      ({ code, role: 'response' }) as unknown as Parameters<typeof buildModelArtifacts>[1][number],
  );
}
const withStale = (arts: ModelArtifact[], subject: string, reason: string, kind = 'baseline') =>
  arts.map((a) =>
    a.subject === subject && a.kind === kind
      ? { ...a, status: 'stale' as const, stale_reason: reason }
      : a.status === 'stale'
        ? { ...a, status: 'active' as const, stale_reason: null }
        : a,
  );

describe('retrain completion rule', () => {
  it('ignores sensor_deleted and kinds that were not queued', async () => {
    const base = damArts();
    // poll 1: PZ-01 still being refit; poll 2: only a deleted sensor's baseline and a
    // non-queued behaviour reference are stale -> done.
    const running = withStale(base, 'PZ-01', 'manual');
    const finished = withStale(base, 'PZ-02', 'sensor_deleted').map((a) =>
      a.kind === 'behaviour_reference'
        ? { ...a, status: 'stale' as const, stale_reason: 'code_changed' }
        : a,
    );
    const polls = scriptModels([running, finished]);
    postReturns({ queued_kinds: ['baseline'], message: 'Refit queued for baseline.' });
    const { result } = renderHook(() => useRetrainModels(DAM, { pollMs: 10, timeoutMs: 5000 }), {
      wrapper: wrapper(testClient()),
    });
    act(() => result.current.retrain({ reason: 'manual' }));
    await waitFor(() => expect(result.current.phase).toBe('done'));
    expect(polls()).toBe(2);
  });

  it('with empty queued_kinds waits for manual / refit_due and shows the server message', async () => {
    const base = damArts();
    const polls = scriptModels([
      base, // initial load of the view
      withStale(base, 'PZ-01', 'refit_due'),
      withStale(base, 'PZ-01', 'manual'),
      // code_changed is not a running job -> the earlier job has finished
      withStale(base, 'PZ-03', 'code_changed'),
    ]);
    postReturns({ queued_kinds: [], message: 'A retrain of alpine-dam is already running.' });
    const user = userEvent.setup();
    renderWithProviders(<ModelsView assetId={DAM} pollMs={10} />);
    await screen.findByRole('table', { name: 'Stored models' });
    await user.click(screen.getByRole('button', { name: 'Retrain…' }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Retrain' }));
    expect(await screen.findByText(/already running\./)).toBeInTheDocument();
    expect(await screen.findByText(/Retrain finished/)).toBeInTheDocument();
    // initial load + 3 polls: refit_due and manual keep it waiting, code_changed does not
    expect(polls()).toBe(4);
  });

  it('pure rule', () => {
    const s = (arts: ModelArtifact[]) => storeSummary(DAM, arts);
    const base = damArts();
    expect(retrainInProgress(s(withStale(base, 'PZ-01', 'sensor_deleted')), ['baseline'])).toBe(
      false,
    );
    expect(retrainInProgress(s(withStale(base, 'PZ-01', 'code_changed')), ['baseline'])).toBe(true);
    expect(retrainInProgress(s(withStale(base, 'PZ-01', 'manual')), ['forecast'])).toBe(false);
    expect(retrainInProgress(s(withStale(base, 'PZ-01', 'code_changed')), [])).toBe(false);
    expect(retrainInProgress(s(withStale(base, 'PZ-01', 'refit_due')), [])).toBe(true);
  });

  it('mock: a deleted sensor keeps a stale baseline that a retrain does not wait for', async () => {
    const user = userEvent.setup();
    const res = await fetch('http://localhost/api/v1/assets/alpine-dam/models');
    expect(res.ok).toBe(true);
    const del = await fetch('http://localhost/api/v1/assets/alpine-dam/sensors/PZ-04', {
      method: 'DELETE',
    });
    expect(del.status).toBe(204);
    renderWithProviders(<ModelsView assetId={DAM} pollMs={10} />);
    await screen.findByRole('table', { name: 'Stored models' });
    // baseline, lag and forecast of the deleted instrument
    expect(screen.getAllByText('Instrument deleted; kept for history.')).toHaveLength(3);
    await user.click(screen.getByRole('button', { name: 'Retrain…' }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Retrain' }));
    expect(await screen.findByText(/Retrain finished/)).toBeInTheDocument();
    expect(screen.getAllByText('Instrument deleted; kept for history.')).toHaveLength(3);
  });
});

describe('model text helpers', () => {
  it('plain-language reasons, metrics and the health line', () => {
    expect(staleReasonText({ status: 'stale', stale_reason: 'sensor_set_changed' })).toMatch(
      /Instruments were added or removed/,
    );
    expect(staleReasonText({ status: 'stale', stale_reason: 'weird_new_code' })).toBe(
      'Weird new code.',
    );
    expect(staleReasonText({ status: 'active', stale_reason: null })).toBeNull();
    expect(staleReasonText({ status: 'stale', stale_reason: 'sensor_deleted' })).toBe(
      'Instrument deleted; kept for history.',
    );
    expect(keyMetrics({ explained_variance: 0.912, n_components: 3 })).toEqual([
      { key: 'explained_variance', label: 'Explained var.', value: '91.2 %' },
      { key: 'n_components', label: 'Components', value: '3' },
    ]);
    const now = Date.parse('2026-11-29T12:00:00Z');
    const s = storeSummary(DAM, buildModelArtifacts(DAM, [], now));
    expect(healthLine(s, now)).toBe('0 active');
  });
});
