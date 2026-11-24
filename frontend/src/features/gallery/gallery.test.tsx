import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import type { AssetSummary } from '../../api/types';
import { renderWithProviders } from '../../test/utils';
import { validateAsset } from './validateAsset';
import { filterAssets } from './filterAssets';
import { GalleryPage } from './GalleryPage';

const asset = (over: Partial<AssetSummary>): AssetSummary => ({
  id: 'a',
  name: 'A',
  type: 'dam',
  location: { longitude: 0, latitude: 0, height: 0 },
  description: '',
  sensor_count: 0,
  status_counts: {},
  overall_status: 'OK',
  updated_at: '2026-01-01T00:00:00Z',
  ...over,
});

describe('filterAssets', () => {
  const items = [
    asset({ id: 'b-dam', name: 'Beta Dam', type: 'dam', overall_status: 'OK' }),
    asset({ id: 'a-mine', name: 'Alpha Mine', type: 'mine', overall_status: 'WATCH' }),
    asset({
      id: 'c-air',
      name: 'Gamma Airport',
      type: 'airport',
      overall_status: 'ALERT',
      description: 'runway',
    }),
  ];

  it('sorts by severity first, then name', () => {
    expect(filterAssets(items, { types: [], search: '' }).map((a) => a.id)).toEqual([
      'c-air',
      'a-mine',
      'b-dam',
    ]);
  });

  it('filters by type chips and free text (name, id, description)', () => {
    expect(filterAssets(items, { types: ['dam', 'mine'], search: '' }).map((a) => a.id)).toEqual([
      'a-mine',
      'b-dam',
    ]);
    expect(filterAssets(items, { types: [], search: 'RUNWAY' }).map((a) => a.id)).toEqual([
      'c-air',
    ]);
    expect(filterAssets(items, { types: ['dam'], search: 'alpha' })).toEqual([]);
  });
});

describe('validateAsset', () => {
  const base = {
    name: 'X',
    type: 'dam' as const,
    latitude: '',
    longitude: '',
    description: '',
    withDemoData: true,
  };
  it('requires name and type', () => {
    expect(validateAsset({ ...base, name: ' ', type: '' }).errors).toMatchObject({
      name: expect.any(String),
      type: expect.any(String),
    });
  });
  it('requires both coordinates and range-checks them', () => {
    expect(validateAsset({ ...base, latitude: '10' }).errors.longitude).toBeDefined();
    expect(
      validateAsset({ ...base, latitude: '95', longitude: '0' }).errors.latitude,
    ).toBeDefined();
    expect(validateAsset({ ...base, latitude: '46.5', longitude: '8.3' }).body?.location).toEqual({
      latitude: 46.5,
      longitude: 8.3,
      height: 0,
    });
  });
});

describe('GalleryPage', () => {
  it('shows skeletons, then seeded tiles sorted by severity', async () => {
    renderWithProviders(<GalleryPage />);
    expect(screen.getByLabelText('Loading assets')).toBeInTheDocument();
    const list = await screen.findByRole('list', { name: 'Assets' });
    const names = within(list)
      .getAllByRole('heading', { level: 2 })
      .map((h) => h.textContent);
    expect(names).toHaveLength(5);
    // ALERT assets first.
    expect(names.slice(0, 2).sort()).toEqual(['Alpine Dam', 'Central Station']);
  });

  it('filters with type chips and search', async () => {
    const user = userEvent.setup();
    renderWithProviders(<GalleryPage />);
    await screen.findByRole('list', { name: 'Assets' });
    await user.click(screen.getByRole('button', { name: /Airport/ }));
    expect(screen.getByRole('button', { name: /Airport/ })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getAllByRole('article')).toHaveLength(1);
    expect(screen.getByText('North Runway')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Clear' }));
    await user.type(screen.getByRole('searchbox', { name: 'Search assets' }), 'lake');
    expect(screen.getAllByRole('article')).toHaveLength(1);
    expect(screen.getByText('Lakeshore Wall')).toBeInTheDocument();
    await user.type(screen.getByRole('searchbox', { name: 'Search assets' }), 'zzz');
    expect(screen.getByText('No assets match the current filters.')).toBeInTheDocument();
  });

  it('creates an asset through the dialog, with inline validation first', async () => {
    const user = userEvent.setup();
    renderWithProviders(<GalleryPage />);
    await screen.findByRole('list', { name: 'Assets' });
    await user.click(screen.getAllByRole('button', { name: /New asset/ })[0]!);
    const dialog = screen.getByRole('dialog', { name: 'New asset' });
    await user.click(within(dialog).getByRole('button', { name: 'Create asset' }));
    expect(within(dialog).getByText('Name is required')).toBeInTheDocument();
    expect(within(dialog).getByText('Choose an asset type')).toBeInTheDocument();

    await user.type(within(dialog).getByLabelText('Name'), 'Harbour Quay');
    await user.selectOptions(within(dialog).getByLabelText('Type'), 'lake');
    await user.click(within(dialog).getByRole('button', { name: 'Create asset' }));

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(await screen.findByText('Harbour Quay')).toBeInTheDocument();
    expect(screen.getAllByRole('article')).toHaveLength(6);
  });

  it('shows a 409 problem from the server inline', async () => {
    const user = userEvent.setup();
    renderWithProviders(<GalleryPage />);
    await screen.findByRole('list', { name: 'Assets' });
    await user.click(screen.getAllByRole('button', { name: /New asset/ })[0]!);
    const dialog = screen.getByRole('dialog', { name: 'New asset' });
    await user.type(within(dialog).getByLabelText('Name'), 'Alpine Dam');
    await user.selectOptions(within(dialog).getByLabelText('Type'), 'dam');
    await user.click(within(dialog).getByRole('button', { name: 'Create asset' }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(/already exists/);
  });

  it('deletes an asset only after confirmation', async () => {
    const user = userEvent.setup();
    renderWithProviders(<GalleryPage />);
    await screen.findByRole('list', { name: 'Assets' });
    await user.click(screen.getByRole('button', { name: 'Delete North Runway' }));
    const dialog = screen.getByRole('alertdialog', { name: 'Delete North Runway?' });
    expect(dialog).toHaveTextContent(/cannot be undone/);
    // Focus starts on Cancel so Enter does not delete.
    expect(within(dialog).getByRole('button', { name: 'Cancel' })).toHaveFocus();
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(screen.getByText('North Runway')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Delete North Runway' }));
    await user.click(screen.getByRole('button', { name: 'Delete asset' }));
    await waitFor(() => expect(screen.queryByText('North Runway')).not.toBeInTheDocument());
    expect(screen.getAllByRole('article')).toHaveLength(4);
  });
});
