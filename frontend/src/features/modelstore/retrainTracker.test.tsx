import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { useState } from 'react';
import { Route, Routes, useLocation } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useRetrainJobs } from '../../api/hooks/retrainJobs';
import { qk } from '../../api/keys';
import type { ModelStoreSummary } from '../../api/types';
import { buildAsset, seeds } from '../../mocks/fixtures';
import { setMockModelStore } from '../../mocks/handlers';
import { buildModelArtifacts, storeSummary } from '../../mocks/modelStoreFixtures';
import { server } from '../../mocks/server';
import { renderWithProviders, testClient } from '../../test/utils';
import { WorkspacePage } from '../workspace/WorkspacePage';
import { ModelsView } from './ModelsView';
import { RetrainChip } from './RetrainChip';
import { reuseText, staleReasonText, subjectText } from './modelText';

vi.mock('../viewer3d/AssetViewer', () => ({
  AssetViewer: () => <div data-testid="viewer-stub" />,
}));

const DAM = 'alpine-dam';

afterEach(() => server.events.removeAllListeners());

/** Models view behind a toggle, like the dock. */
function Toggleable() {
  const [open, setOpen] = useState(true);
  return (
    <>
      <button type="button" onClick={() => setOpen(false)}>
        close view
      </button>
      {open && <ModelsView assetId={DAM} pollMs={20} />}
    </>
  );
}

// UI flows with real polling: allow for a loaded machine (full suite runs files in parallel).
describe('app-level retrain tracker', { timeout: 40_000 }, () => {
  it('keeps polling after the Models view is closed and finishes the job', async () => {
    // The refit stays in progress until the view has been closed, then ends 2 polls later.
    const sensors = buildAsset(seeds[0]!, 0).sensors;
    const base = buildModelArtifacts(DAM, sensors).map((a) => ({
      ...a,
      status: 'active' as const,
      stale_reason: null,
    }));
    const running = base.map((a) =>
      a.kind === 'baseline' ? { ...a, status: 'stale' as const, stale_reason: 'manual' } : a,
    );
    let closed = false;
    let pollsAfterClose = 0;
    server.use(
      http.get('*/api/v1/assets/:assetId/models', () => {
        if (closed) pollsAfterClose += 1;
        const done = closed && pollsAfterClose >= 2;
        return HttpResponse.json(storeSummary(DAM, done ? base : running));
      }),
    );
    const user = userEvent.setup();
    const { client } = renderWithProviders(<Toggleable />);
    client.setQueryData(qk.assetStatus(DAM), { stub: true });
    await screen.findByRole('table', { name: 'Stored models' });
    await user.click(screen.getByRole('button', { name: 'Retrain…' }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Retrain' }));
    await waitFor(() =>
      expect(['queued', 'running']).toContain(useRetrainJobs.getState().jobs[DAM]?.phase),
    );

    await user.click(screen.getByRole('button', { name: 'close view' }));
    closed = true;
    expect(screen.queryByRole('table')).toBeNull();
    expect(useRetrainJobs.getState().jobs[DAM]?.phase).not.toBe('done');

    await waitFor(() => expect(useRetrainJobs.getState().jobs[DAM]?.phase).toBe('done'));
    expect(pollsAfterClose).toBe(2); // polled while no view was mounted, then stopped
    expect(client.getQueryState(qk.assetStatus(DAM))?.isInvalidated).toBe(true);
    // The polls wrote the refitted store into the cache: nothing stale any more.
    const cached = client.getQueryData<ModelStoreSummary>(qk.modelStore(DAM));
    expect(cached?.artifacts.some((a) => a.status === 'stale')).toBe(false);
  });

  it('one job per asset: a second start replaces the first loop', async () => {
    const client = testClient();
    const s = useRetrainJobs.getState();
    await act(() => s.start(client, DAM, { reason: 'a' }, { pollMs: 10 }));
    const first = useRetrainJobs.getState().jobs[DAM]!.token;
    await act(() => s.start(client, DAM, { reason: 'b' }, { pollMs: 10 }));
    const job = useRetrainJobs.getState().jobs[DAM]!;
    expect(job.token).not.toBe(first);
    // The mock's job is pending already: the second POST is "already running".
    expect(job.result?.queued_kinds).toEqual([]);
    expect(Object.keys(useRetrainJobs.getState().jobs)).toEqual([DAM]);
    await waitFor(() => expect(useRetrainJobs.getState().jobs[DAM]?.phase).toBe('done'));
  });
});

/** /models answers "still refitting" until `finished()` says otherwise; records poll times. */
function scriptedStore(finished: (polls: number) => boolean) {
  const sensors = buildAsset(seeds[0]!, 0).sensors;
  const base = buildModelArtifacts(DAM, sensors).map((a) => ({
    ...a,
    status: 'active' as const,
    stale_reason: null,
  }));
  const running = base.map((a) =>
    a.kind === 'baseline' ? { ...a, status: 'stale' as const, stale_reason: 'manual' } : a,
  );
  const times: number[] = [];
  server.use(
    http.get('*/api/v1/assets/:assetId/models', () => {
      times.push(Date.now());
      return HttpResponse.json(storeSummary(DAM, finished(times.length) ? base : running));
    }),
  );
  return times;
}

describe('slow polling after the timeout', { timeout: 40_000 }, () => {
  it('keeps polling with backoff and turns the chip into "Models retrained"', async () => {
    let slowFrom = 0; // poll count when the job timed out
    const times = scriptedStore((n) => slowFrom > 0 && n >= slowFrom + 3);
    const unsub = useRetrainJobs.subscribe((s) => {
      if (!slowFrom && s.jobs[DAM]?.phase === 'timeout') slowFrom = times.length;
    });
    renderWithProviders(<RetrainChip assetId={DAM} onOpen={() => undefined} />);
    await act(() =>
      useRetrainJobs.getState().start(
        testClient(),
        DAM,
        { reason: 'manual' },
        {
          pollMs: 10,
          timeoutMs: 50,
          slowPollMs: 40,
          slowMaxMs: 80,
        },
      ),
    );
    await waitFor(() =>
      expect(screen.getByTestId('retrain-chip')).toHaveTextContent('Retrain still running'),
    );
    await waitFor(() =>
      expect(screen.getByTestId('retrain-chip')).toHaveTextContent('Models retrained'),
    );
    unsub();
    expect(useRetrainJobs.getState().jobs[DAM]?.phase).toBe('done');
    // Slow polls: 40 ms, then 80 ms, then capped at 80 ms (timers only fire late, never early).
    const gaps = times
      .slice(slowFrom - 1)
      .map((t, i, a) => (i ? t - a[i - 1]! : 0))
      .slice(1);
    expect(gaps).toHaveLength(3);
    expect(gaps[0]).toBeGreaterThanOrEqual(35);
    expect(gaps[1]).toBeGreaterThanOrEqual(75);
    expect(gaps[2]).toBeGreaterThanOrEqual(75);
    const n = times.length;
    await new Promise((r) => setTimeout(r, 150));
    expect(times.length).toBe(n); // stopped once done
  });

  it('pauses while the tab is hidden and resumes when it is visible', async () => {
    let state: DocumentVisibilityState = 'hidden';
    const spy = vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => state);
    try {
      const times = scriptedStore(() => true);
      await act(() =>
        useRetrainJobs.getState().start(testClient(), DAM, { reason: 'manual' }, { pollMs: 10 }),
      );
      await waitFor(() => expect(useRetrainJobs.getState().jobs[DAM]?.paused).toBe(true));
      await new Promise((r) => setTimeout(r, 60));
      expect(times).toHaveLength(0); // no poll while hidden
      state = 'visible';
      act(() => {
        document.dispatchEvent(new Event('visibilitychange'));
      });
      await waitFor(() => expect(useRetrainJobs.getState().jobs[DAM]?.phase).toBe('done'));
      expect(times).toHaveLength(1);
    } finally {
      spy.mockRestore();
    }
  });
});

describe('Retrain chip', { timeout: 40_000 }, () => {
  it('appears while retraining, announces politely, finishes and opens Models', async () => {
    let opened = 0;
    const client = testClient();
    const user = userEvent.setup();
    renderWithProviders(
      <RetrainChip assetId={DAM} onOpen={() => (opened += 1)} hideAfterMs={150} />,
    );
    expect(screen.queryByTestId('retrain-chip')).toBeNull();

    await act(() =>
      useRetrainJobs.getState().start(client, DAM, { reason: 'manual' }, { pollMs: 20 }),
    );
    const chip = await screen.findByTestId('retrain-chip');
    expect(chip).toHaveTextContent('Retraining models…');
    const live = screen.getByRole('status');
    expect(live).toHaveAttribute('aria-live', 'polite');
    expect(live).toHaveTextContent('Retraining models in the background.');

    await waitFor(() =>
      expect(screen.getByTestId('retrain-chip')).toHaveTextContent('Models retrained'),
    );
    expect(live).toHaveTextContent(/Models retrained/);
    await user.click(screen.getByRole('button', { name: /Models retrained\. Open Models/ }));
    expect(opened).toBe(1);
    // A finished chip hides itself; the announcement stays in the live region.
    await waitFor(() => expect(screen.queryByTestId('retrain-chip')).toBeNull());
  });

  it('says "Retrain still running" after the timeout and can be dismissed', async () => {
    const stale = storeSummary(
      DAM,
      buildModelArtifacts(DAM, buildAsset(seeds[0]!, 0).sensors).map((a) =>
        a.kind === 'baseline' ? { ...a, status: 'stale' as const, stale_reason: 'manual' } : a,
      ),
    );
    server.use(http.get('*/api/v1/assets/:assetId/models', () => HttpResponse.json(stale)));
    const user = userEvent.setup();
    renderWithProviders(<RetrainChip assetId={DAM} onOpen={() => undefined} />);
    await act(() =>
      useRetrainJobs
        .getState()
        .start(testClient(), DAM, { reason: 'manual' }, { pollMs: 10, timeoutMs: 60 }),
    );
    await waitFor(() =>
      expect(screen.getByTestId('retrain-chip')).toHaveTextContent('Retrain still running'),
    );
    await user.click(screen.getByRole('button', { name: 'Dismiss retrain status' }));
    expect(screen.queryByTestId('retrain-chip')).toBeNull();
    expect(useRetrainJobs.getState().jobs[DAM]).toBeUndefined(); // slow polling stopped
  });

  it('workspace: survives closing the dock and switching modes; chip opens Models', async () => {
    const asset = buildAsset(seeds[0]!, 0);
    const id = asset.detail.id;
    function Probe() {
      return <output data-testid="url">{useLocation().search}</output>;
    }
    const user = userEvent.setup();
    const { client } = renderWithProviders(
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
      `/assets/${id}?mode=investigate&view=models`,
    );
    // Slow the mock down so the job outlives the dock and the mode switch.
    let polls = 0;
    const finishAfter = 4;
    server.use(
      http.get('*/api/v1/assets/:assetId/models', async ({ request }) => {
        polls += 1;
        if (polls < finishAfter) {
          const arts = buildModelArtifacts(id, asset.sensors).map((a) =>
            a.kind === 'baseline' ? { ...a, status: 'stale' as const, stale_reason: 'manual' } : a,
          );
          return HttpResponse.json(storeSummary(id, arts));
        }
        return passthroughStore(request.url, id, asset);
      }),
    );
    await screen.findByRole('table', { name: 'Stored models' }, { timeout: 10_000 });
    // Start through the tracker with a short poll (the view's own poll is 3 s).
    await act(() =>
      useRetrainJobs.getState().start(client, id, { reason: 'manual' }, { pollMs: 30 }),
    );
    expect(await screen.findByTestId('retrain-chip')).toHaveTextContent('Retraining models…');

    await user.click(screen.getByRole('button', { name: 'Close asset analytics' }));
    expect(screen.queryByRole('table', { name: 'Stored models' })).toBeNull();
    await user.click(screen.getByRole('button', { name: /Monitor/ }));
    expect(screen.getByTestId('retrain-chip')).toBeInTheDocument();

    await waitFor(() =>
      expect(screen.getByTestId('retrain-chip')).toHaveTextContent('Models retrained'),
    );
    await user.click(screen.getByRole('button', { name: /Models retrained\. Open Models/ }));
    const q = new URLSearchParams(screen.getByTestId('url').textContent ?? '');
    expect(q.get('view')).toBe('models');
    expect(q.get('mode')).toBe('investigate');
  });
});

/** The refit has been written: every model of the asset is current. */
function passthroughStore(_url: string, id: string, asset: ReturnType<typeof buildAsset>) {
  const arts = buildModelArtifacts(id, asset.sensors).map((a) => ({
    ...a,
    status: 'active' as const,
    stale_reason: null,
  }));
  return HttpResponse.json(storeSummary(id, arts));
}

describe('persisted counters', () => {
  it('render as "Reused stored models … since …"', async () => {
    renderWithProviders(<ModelsView assetId={DAM} />);
    expect(await screen.findByTestId('model-reuse')).toHaveTextContent(
      'Reused stored models 1,240 times (96 %) since 28 Nov',
    );
  });

  it('fall back to last_hit_ratio on an older server', async () => {
    const s = storeSummary(DAM, buildModelArtifacts(DAM, buildAsset(seeds[0]!, 0).sensors));
    const old: ModelStoreSummary = { ...s, hits: undefined, misses: undefined };
    delete old.counters_since;
    server.use(http.get('*/api/v1/assets/:assetId/models', () => HttpResponse.json(old)));
    renderWithProviders(<ModelsView assetId={DAM} />);
    expect(await screen.findByTestId('model-reuse')).toHaveTextContent(
      '94 % of recent analyses reused a stored model',
    );
  });

  it('text helper', () => {
    expect(reuseText({ hits: 1, misses: 0, counters_since: null, last_hit_ratio: null })).toBe(
      'Reused stored models 1 time (100 %)',
    );
    expect(
      reuseText({
        hits: 0,
        misses: 0,
        counters_since: '2026-11-28T00:00:00Z',
        last_hit_ratio: 0.5,
      }),
    ).toBe('No analysis has used the store yet since 28 Nov');
    expect(reuseText({ last_hit_ratio: null })).toBeNull();
  });
});

describe('lag and forecast kinds', () => {
  it('render with their labels, lag subject and the forecast refit-due reason', async () => {
    const arts = buildModelArtifacts(DAM, buildAsset(seeds[0]!, 0).sensors).map((a) =>
      a.kind === 'forecast' && a.subject === 'PZ-01'
        ? { ...a, status: 'stale' as const, stale_reason: 'refit_due' }
        : a,
    );
    setMockModelStore(DAM, arts);
    renderWithProviders(<ModelsView assetId={DAM} />);
    const table = await screen.findByRole('table', { name: 'Stored models' });
    const nLag = arts.filter((a) => a.kind === 'lag').length;
    const nFc = arts.filter((a) => a.kind === 'forecast').length;
    expect(nLag).toBeGreaterThan(0);
    expect(within(table).getAllByText('Response lag')).toHaveLength(nLag);
    expect(within(table).getAllByText('Forecast')).toHaveLength(nFc);
    expect(within(table).getAllByText(/^PZ-01 ← /)).toHaveLength(1);
    expect(within(table).getAllByText('Lag (d)').length).toBe(nLag);
    expect(
      within(table).getByText(
        'Due for its scheduled refit: 7 days of new data (forecasts must use recent data).',
      ),
    ).toBeInTheDocument();
  });

  it('text helpers', () => {
    expect(subjectText({ kind: 'lag', subject: 'PZ-01|RL-01' })).toBe('PZ-01 ← RL-01');
    expect(subjectText({ kind: 'baseline', subject: 'asset' })).toBe('whole asset');
    expect(
      staleReasonText({
        kind: 'forecast',
        status: 'stale',
        stale_reason: 'refit_due: 7 days of new data',
      }),
    ).toBe('Due for its scheduled refit: 7 days of new data.');
    expect(staleReasonText({ kind: 'lag', status: 'stale', stale_reason: 'refit_due' })).toBe(
      'It is due for its scheduled refit (enough new data has arrived).',
    );
  });
});
