import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { App } from './app/App';
import './app/theme.css';
import './components/components.css';

async function bootstrap() {
  // `npm run dev:mock` runs the whole app against MSW; any other mode talks to /api.
  if (import.meta.env.MODE === 'mock') {
    const { startMockWorker } = await import('./mocks/browser');
    await startMockWorker();
  }
  const root = document.getElementById('root');
  if (!root) throw new Error('#root missing');
  createRoot(root).render(
    <StrictMode>
      <App />
    </StrictMode>,
  );
}

void bootstrap();

// Offline app shell for field mode; dev and mock builds keep MSW's worker instead.
if (import.meta.env.PROD && import.meta.env.MODE !== 'mock' && 'serviceWorker' in navigator) {
  window.addEventListener('load', () => void navigator.serviceWorker.register('/sw.js'));
}
