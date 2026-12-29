import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';
import { CookieConsent } from './CookieConsent';
import { savePreference, useConsent } from './consent';
import { ThemeToggle } from './ThemeToggle';

const THEME = 'sensorsense.theme';

beforeEach(() => {
  localStorage.clear();
  useConsent.setState({ choice: null, reopened: false });
});

describe('cookie consent', () => {
  it('stores nothing optional until accepted, then keeps the setting already picked', async () => {
    const user = userEvent.setup();
    render(
      <>
        <CookieConsent />
        <ThemeToggle />
      </>,
    );
    await user.selectOptions(screen.getByLabelText('Colour theme'), 'dark');
    expect(document.documentElement).toHaveAttribute('data-theme', 'dark');
    expect(localStorage).toHaveLength(0);

    await user.click(screen.getByRole('button', { name: 'Accept' }));
    expect(screen.queryByRole('region', { name: /Cookies/ })).not.toBeInTheDocument();
    expect(localStorage.getItem('sensorsense.consent')).toBe('accepted');
    expect(localStorage.getItem(THEME)).toBe('dark');
  });

  it('rejecting deletes saved settings, keeps the sign-in, and stays rejected', async () => {
    localStorage.setItem(THEME, 'dark');
    localStorage.setItem('sensorsense:ws-prefs:demo-dam', '{}');
    localStorage.setItem('another-app', 'x');
    sessionStorage.setItem('sensorsense.token', 't');
    render(<CookieConsent />);
    await userEvent.click(screen.getByRole('button', { name: 'Reject' }));
    savePreference(THEME, 'light');
    expect({ ...localStorage }).toEqual({
      'sensorsense.consent': 'rejected',
      'another-app': 'x',
    });
    expect(sessionStorage.getItem('sensorsense.token')).toBe('t');
    sessionStorage.clear();
  });
});
