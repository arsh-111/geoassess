import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Route, Routes } from 'react-router';
import { describe, expect, it } from 'vitest';
import { renderWithProviders } from '../../test/utils';
import { FieldPage } from './FieldPage';
import { memoryStore } from './queue';

function renderPage() {
  const store = memoryStore();
  renderWithProviders(
    <Routes>
      <Route path="/field/:assetId" element={<FieldPage store={store} />} />
    </Routes>,
    '/field/alpine-dam',
  );
  return store;
}

describe('FieldPage', () => {
  it('saves and sends an inspection, then lists it', async () => {
    const user = userEvent.setup();
    const store = renderPage();
    await user.type(screen.getByRole('textbox', { name: 'Your name' }), 'J. Field');
    const form = screen.getByRole('form', { name: 'Inspection' });
    await user.click(within(form).getByRole('radio', { name: 'Concern' }));
    await user.type(within(form).getByRole('textbox', { name: /what did you see/i }), 'New crack');
    await user.click(within(form).getByRole('button', { name: 'Save inspection' }));
    const list = await screen.findByRole('list', { name: 'Inspections' });
    expect(within(list).getByText(/J\. Field: New crack/)).toBeInTheDocument();
    expect(within(list).getByText('Concern')).toBeInTheDocument();
    await waitFor(async () => expect(await store.all()).toHaveLength(0));
  });

  it('marks a recent reading invalid with a reason', async () => {
    const user = userEvent.setup();
    renderPage();
    await user.type(screen.getByRole('textbox', { name: 'Your name' }), 'J. Field');
    const select = screen.getByRole('combobox', { name: 'Instrument' });
    await waitFor(() => expect(within(select).getAllByRole('option').length).toBeGreaterThan(1));
    const code = within(select).getAllByRole('option')[1]!.getAttribute('value')!;
    await user.selectOptions(select, code);
    expect(screen.getByRole('form', { name: 'Manual reading' })).toBeInTheDocument();
    const readings = await screen.findByRole('list', { name: 'Recent readings' });
    await user.click(within(readings).getAllByRole('button', { name: 'Mark invalid' })[0]!);
    const dialog = await screen.findByRole('dialog');
    const confirm = within(dialog).getByRole('button', { name: 'Mark invalid' });
    expect(confirm).toBeDisabled(); // a reason is required
    await user.type(within(dialog).getByRole('textbox', { name: 'Reason' }), 'Logger glitch');
    await user.click(confirm);
    expect(await within(readings).findByRole('button', { name: 'Mark valid' })).toBeInTheDocument();
  });
});
