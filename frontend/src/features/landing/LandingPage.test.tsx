import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { beforeEach, describe, expect, it } from 'vitest';
import { Shell } from '../../app/App';
import { useConsent } from '../../app/consent';
import { server } from '../../mocks/server';
import { renderWithProviders } from '../../test/utils';

beforeEach(() => {
  localStorage.clear();
  useConsent.setState({ choice: null, reopened: false });
});

describe('landing page', () => {
  it('leads into the app: assets, a filtered gallery and each task on a real asset', async () => {
    renderWithProviders(<Shell />);
    expect(
      await screen.findByRole('heading', { level: 1, name: /what the ground is doing/ }),
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open assets' })).toHaveAttribute('href', '/assets');
    await userEvent.click(screen.getByRole('button', { name: 'Dams and tailings' }));
    expect(screen.getByRole('link', { name: 'Open dams and tailings' })).toHaveAttribute(
      'href',
      '/assets?type=dam,tailings',
    );
    await waitFor(() =>
      expect(screen.getByRole('link', { name: 'Open Replay' }).getAttribute('href')).toMatch(
        /^\/assets\/[\w-]+\?mode=replay$/,
      ),
    );
    expect(screen.getByRole('link', { name: 'Open Field mode' }).getAttribute('href')).toMatch(
      /^\/field\/[\w-]+$/,
    );
    await userEvent.click(screen.getByRole('link', { name: 'Open assets' }));
    expect(await screen.findByRole('heading', { level: 1, name: 'Assets' })).toBeInTheDocument();
  });

  it('still works when the API is down: every task link falls back to the gallery', async () => {
    server.use(http.get('*/api/v1/assets', () => HttpResponse.error()));
    renderWithProviders(<Shell />);
    expect(await screen.findByRole('link', { name: 'Open Monitor' })).toHaveAttribute(
      'href',
      '/assets',
    );
    expect(screen.queryByText(/On alert now/)).not.toBeInTheDocument();
  });

  it('opens old filtered gallery links in the gallery', async () => {
    renderWithProviders(<Shell />, '/?type=mine');
    expect(await screen.findByRole('heading', { level: 1, name: 'Assets' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Clear' })).toBeInTheDocument();
  });

  it('asks about cookies again from the footer', async () => {
    useConsent.setState({ choice: 'rejected' });
    renderWithProviders(<Shell />);
    await userEvent.click(await screen.findByRole('button', { name: 'Cookie settings' }));
    expect(screen.getByRole('region', { name: /Cookies/ })).toHaveFocus();
  });
});
