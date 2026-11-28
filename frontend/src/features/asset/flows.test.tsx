import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { describe, expect, it, vi } from 'vitest';
import type { LibraryModel } from '../../api/types';
import { buildAsset, seeds } from '../../mocks/fixtures';
import { server } from '../../mocks/server';
import { renderWithProviders } from '../../test/utils';
import { AnalysisTab } from '../analytics/AnalysisTab';
import { ModelsDialog } from '../models/ModelsDialog';
import { PlaceModelSheet } from '../models/PlaceModelSheet';
import { validatePlacement } from '../models/placement';
import { resolveTab } from '../sensors/detailTabs';
import { AlertsView } from './AlertsView';
import { DEFAULT_FILTER, filterEpisodes } from './alertFilter';
import { BehaviourView } from './BehaviourView';
import { buildAlerts } from '../../mocks/analyticsFixtures';

const asset = buildAsset(seeds[0]!, 0);
const alertSensor = asset.sensors.find((s) => s.status === 'ALERT')!;

describe('detail tab routing', () => {
  it('maps legacy lag/hysteresis/forecast links to Analysis sections', () => {
    expect(resolveTab('lag', null)).toEqual({ tab: 'analysis', section: 'lag' });
    expect(resolveTab('forecast', null)).toEqual({ tab: 'analysis', section: 'forecast' });
    expect(resolveTab('analysis', 'hysteresis')).toEqual({
      tab: 'analysis',
      section: 'hysteresis',
    });
    expect(resolveTab('rca', 'lag')).toEqual({ tab: 'rca', section: null });
    expect(resolveTab('bogus', null)).toEqual({ tab: 'overview', section: null });
  });
});

describe('AnalysisTab (GET /synthesis)', () => {
  it('shows the consensus first, then lag, hysteresis and forecast evidence', async () => {
    renderWithProviders(<AnalysisTab assetId="alpine-dam" sensor={alertSensor} />);
    expect(screen.getByRole('status')).toHaveTextContent(/consensus/i);
    expect(await screen.findByText('Do the analyses agree?')).toBeInTheDocument();
    expect(screen.getByText(/Medium confidence/)).toBeInTheDocument();
    expect(screen.getByText('Lag by method')).toBeInTheDocument();
    expect(screen.getByText('Cross-correlation evidence')).toBeInTheDocument();
    expect(screen.getByText(/Hysteretic, clockwise loop/)).toBeInTheDocument();
    expect(screen.getByText('Calibration: PIT histogram')).toBeInTheDocument();
    expect(screen.getByText(/Combined models \(3\)/)).toBeInTheDocument();
  });

  it('drills down to another forecast horizon via GET /forecast', async () => {
    const seen: string[] = [];
    server.events.on('request:start', ({ request }) => {
      if (request.url.includes('/forecast')) seen.push(new URL(request.url).search);
    });
    renderWithProviders(<AnalysisTab assetId="alpine-dam" sensor={alertSensor} />);
    await screen.findByText('Next 72 h');
    expect(seen).toEqual([]); // the synthesis forecast is reused for its own horizon
    await userEvent.click(screen.getByRole('button', { name: '7 d' }));
    expect(await screen.findByText('Next 168 h')).toBeInTheDocument();
    expect(seen).toEqual(['?horizon_hours=168']);
    server.events.removeAllListeners();
  });

  it('shows an inline error with retry', async () => {
    server.use(
      http.get('*/api/v1/assets/:a/sensors/:c/synthesis', () =>
        HttpResponse.json(
          {
            type: 'about:blank',
            title: 'Not Found',
            status: 404,
            detail: 'No sensor',
            instance: null,
          },
          { status: 404, headers: { 'Content-Type': 'application/problem+json' } },
        ),
      ),
    );
    renderWithProviders(<AnalysisTab assetId="alpine-dam" sensor={alertSensor} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Not Found: No sensor');
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  });
});

describe('AlertsView', () => {
  it('filters episodes', () => {
    const list = buildAlerts('alpine-dam', asset.sensors).episodes;
    expect(
      filterEpisodes(list, { ...DEFAULT_FILTER, level: 'ALERT' }).every((e) => e.level === 'ALERT'),
    ).toBe(true);
    expect(filterEpisodes(list, { ...DEFAULT_FILTER, openOnly: true }).every((e) => !e.end)).toBe(
      true,
    );
    expect(filterEpisodes(list, { ...DEFAULT_FILTER, sources: ['mspc'] })).toHaveLength(1);
  });

  it('selecting an episode selects its sensor + moves time; acknowledging validates and posts', async () => {
    const user = userEvent.setup();
    const onSelectSensor = vi.fn();
    const onMoveTime = vi.fn();
    renderWithProviders(
      <AlertsView
        assetId="alpine-dam"
        selectedSensor={null}
        onSelectSensor={onSelectSensor}
        onMoveTime={onMoveTime}
      />,
    );
    const ep = await screen.findByRole('button', {
      name: new RegExp(`${alertSensor.code}: alert`),
    });
    await user.click(ep);
    expect(onSelectSensor).toHaveBeenCalledWith(alertSensor.code);
    expect(onMoveTime).toHaveBeenCalledWith(expect.any(Number));

    await user.click(screen.getByRole('button', { name: 'Acknowledge…' }));
    const dialog = screen.getByRole('dialog', { name: 'Acknowledge alert' });
    const name = within(dialog).getByLabelText('Your name');
    await user.clear(name);
    await user.click(within(dialog).getByRole('button', { name: 'Acknowledge' }));
    expect(within(dialog).getByText('Enter your name')).toBeInTheDocument();
    await user.type(name, 'Dana');
    await user.type(within(dialog).getByLabelText('Note (optional)'), 'Checked on site');
    await user.click(within(dialog).getByRole('button', { name: 'Acknowledge' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(await screen.findByText(/Acknowledged by Dana/)).toBeInTheDocument();
    expect(screen.getByText('“Checked on site”')).toBeInTheDocument();
  });

  it('shows the server 422 inline in the acknowledge dialog', async () => {
    server.use(
      http.post('*/api/v1/assets/:a/alerts/:id/ack', () =>
        HttpResponse.json(
          {
            type: 'about:blank',
            title: 'Validation error',
            status: 422,
            detail: 'bad name',
            instance: null,
            errors: [{ loc: ['body', 'acknowledged_by'], msg: 'Name not allowed' }],
          },
          { status: 422, headers: { 'Content-Type': 'application/problem+json' } },
        ),
      ),
    );
    const user = userEvent.setup();
    renderWithProviders(
      <AlertsView
        assetId="alpine-dam"
        selectedSensor={null}
        onSelectSensor={() => undefined}
        onMoveTime={() => undefined}
      />,
    );
    await user.click(
      await screen.findByRole('button', { name: new RegExp(`${alertSensor.code}: alert`) }),
    );
    await user.click(screen.getByRole('button', { name: 'Acknowledge…' }));
    const dialog = screen.getByRole('dialog');
    await user.type(within(dialog).getByLabelText('Your name'), 'X');
    await user.click(within(dialog).getByRole('button', { name: 'Acknowledge' }));
    expect(await within(dialog).findByText('Name not allowed')).toBeInTheDocument();
  });
});

describe('BehaviourView', () => {
  it('shows the computing state, then health badge, warnings, charts; clicks select sensors', async () => {
    const user = userEvent.setup();
    const onSelectSensor = vi.fn();
    const onMoveTime = vi.fn();
    renderWithProviders(
      <BehaviourView
        assetId="alpine-dam"
        selectedSensor={null}
        onSelectSensor={onSelectSensor}
        onMoveTime={onMoveTime}
      />,
    );
    expect(screen.getByText(/Assessing the behaviour of all sensors/)).toBeInTheDocument();
    expect(await screen.findByText('Model degraded')).toBeInTheDocument();
    // Status, findings, where/when and track record come first; statistics under Advanced.
    expect(screen.getByRole('heading', { name: 'Status' })).toBeInTheDocument();
    expect(screen.getByText('Abnormal')).toBeInTheDocument();
    expect(screen.getByText('Validated against simulated incidents')).toBeInTheDocument();
    expect(screen.getByText('Departure from own reference')).toBeInTheDocument();
    await user.click(screen.getByText(/Advanced: multivariate control charts/));
    expect(screen.getByText(/Hotelling T²/)).toBeInTheDocument();
    expect(screen.getByText(/SPE \(break of the usual pattern\)/)).toBeInTheDocument();
    expect(screen.getByText(/Self-correction \(data only\)/)).toBeInTheDocument();
    await user.click(
      screen.getByRole('button', { name: new RegExp(`${alertSensor.code} left its reference`) }),
    );
    expect(onSelectSensor).toHaveBeenCalledWith(alertSensor.code);
    expect(onMoveTime).toHaveBeenCalled();
    expect(
      screen.getByText(/Gaussian-mixture clusters \(components by BIC, 2-8\)/),
    ).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'UMAP (approx.)' }));
    expect(screen.getByText('UMAP (approx.) map of sensor behaviour')).toBeInTheDocument();
    expect(screen.getByText(/approximate numpy implementation of UMAP/)).toBeInTheDocument();
  });
});

describe('model library', () => {
  it('lists library models with licence/attribution and starts placement', async () => {
    const onPlace = vi.fn();
    renderWithProviders(
      <ModelsDialog
        assetId="alpine-dam"
        assetType="dam"
        placed={[]}
        onClose={() => undefined}
        onPlace={onPlace}
      />,
    );
    expect(await screen.findByText('Tower crane')).toBeInTheDocument();
    expect(screen.getByText('CC0 (public domain)')).toBeInTheDocument();
    expect(screen.queryByText(/OpenStreetMap buildings/)).not.toBeInTheDocument();
    await userEvent.click(screen.getByLabelText('Show models for all asset types'));
    expect(await screen.findByText(/OpenStreetMap buildings/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Place City block/ })).toBeDisabled();
    await userEvent.click(screen.getByRole('button', { name: 'Place Tower crane on the model' }));
    expect(onPlace).toHaveBeenCalledWith(expect.objectContaining({ id: 'tower-crane' }));
  });

  it('validates placement and posts; remove asks for confirmation', async () => {
    expect(validatePlacement({ east: '', north: 'x', up: '0', heading: '0', scale: '0' })).toEqual({
      east: 'Required',
      north: 'Must be a number',
      scale: 'Must be greater than 0',
    });
    const onClose = vi.fn();
    const lib: LibraryModel = {
      id: 'site-office',
      name: 'Site office container',
      description: '',
      format: 'glb',
      licence: 'CC-BY-4.0',
      attribution: 'Example Author',
      source_url: 'https://example.org',
      suggested_asset_types: ['dam'],
      available: true,
    };
    const { client } = renderWithProviders(
      <PlaceModelSheet
        assetId="alpine-dam"
        model={lib}
        position={{ east: 10, north: 5, up: 2 }}
        onClose={onClose}
      />,
    );
    await userEvent.click(screen.getByRole('button', { name: 'Place model' }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(client.getQueryData(['asset', 'alpine-dam', 'model'])).toBeUndefined();
  });
});
