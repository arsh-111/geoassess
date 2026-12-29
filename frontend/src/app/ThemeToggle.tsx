import { useEffect, useState } from 'react';
import { savePreference, useConsent } from './consent';

type Theme = 'system' | 'light' | 'dark';
const KEY = 'sensorsense.theme';

function readTheme(): Theme {
  try {
    const v = localStorage.getItem(KEY);
    return v === 'light' || v === 'dark' ? v : 'system';
  } catch {
    return 'system';
  }
}

export function ThemeToggle() {
  const [theme, setTheme] = useState<Theme>(readTheme);
  const consent = useConsent((s) => s.choice);
  useEffect(() => {
    const root = document.documentElement;
    if (theme === 'system') root.removeAttribute('data-theme');
    else root.setAttribute('data-theme', theme);
    window.dispatchEvent(new Event('sensorsense:theme'));
  }, [theme]);
  // Also when consent arrives after the theme was picked.
  useEffect(() => savePreference(KEY, theme), [theme, consent]);

  return (
    <label className="theme-toggle">
      <span className="visually-hidden">Colour theme</span>
      <select className="input" value={theme} onChange={(e) => setTheme(e.target.value as Theme)}>
        <option value="system">System theme</option>
        <option value="light">Light</option>
        <option value="dark">Dark</option>
      </select>
    </label>
  );
}
